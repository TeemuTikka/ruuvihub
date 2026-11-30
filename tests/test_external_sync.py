"""Exercise two independent collectors exchanging immutable batches."""

import json
from pathlib import Path
import sys
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

import external_storage
from settings import SettingsStore
from storage import Storage
from uploader import Uploader
from mock_ruuvi import MAC_1, MAC_2, make_record


def store_at(directory, folder, destination="network_share"):
    directory.mkdir()
    store = SettingsStore(settings_path=str(directory / "settings.local.json"))
    store._settings.cloud_upload_destination = destination
    store._settings.network_share_path = str(folder)
    store._settings.external_sync_enabled = True
    return store


@pytest.mark.asyncio
async def test_two_collectors_converge_without_echo_and_keep_independent_settings(tmp_path):
    folder = tmp_path / "share"
    folder.mkdir()
    first_store = store_at(tmp_path / "first", folder)
    second_store = store_at(tmp_path / "second", folder)
    first = Storage(db_path=str(tmp_path / "first.db"))
    second = Storage(db_path=str(tmp_path / "second.db"))
    a, b = make_record(mac=MAC_1), make_record(mac=MAC_2)
    await first.add(MAC_1, a)
    await second.add(MAC_2, b)
    for store, storage in ((first_store, first), (second_store, second)):
        batch = await storage.get_pending()
        assert await Uploader(store).upload(batch)
        await storage.clear_pending(batch)
    assert await Uploader(first_store).sync(first) == 1
    assert await Uploader(second_store).sync(second) == 1
    assert sorted(await first.get_all(), key=lambda r: r["mac"]) == sorted(await second.get_all(), key=lambda r: r["mac"])
    assert await first.get_pending() == await second.get_pending() == []
    assert len(list(folder.glob("*.json"))) == 2
    # Different filenames can contain the same batch after an ambiguous retry.
    assert await Uploader(first_store).upload([a])
    restarted = Storage(db_path=str(tmp_path / "second.db"))
    assert await Uploader(second_store).sync(restarted) == 0
    assert len(await restarted.get_history(MAC_1)) == 1
    assert len(await restarted.get_latest_readings()) == 2
    assert await restarted.get_pending() == []
    # Removing an archive file never deletes local readings.
    next(folder.glob("*.json")).unlink()
    assert await Uploader(second_store).sync(restarted) == 0
    assert len(await restarted.get_all()) == 2


@pytest.mark.asyncio
async def test_offline_share_keeps_pending_and_test_does_not_touch_settings(tmp_path):
    folder = tmp_path / "share"
    folder.mkdir()
    store = store_at(tmp_path / "collector", folder)
    storage = Storage(db_path=str(tmp_path / "local.db"))
    await storage.add(MAC_1, make_record())
    before = await storage.get_pending()
    assert (await Uploader(store).test_upload())[0]
    assert await storage.get_pending() == before
    assert await Uploader(store).sync(storage) == 0  # test files are excluded
    folder.rename(tmp_path / "offline")
    assert not await Uploader(store).upload(before)
    assert await storage.get_pending() == before
    assert not folder.exists()  # do not create a local substitute for an absent share


@pytest.mark.asyncio
async def test_partial_and_invalid_batches_are_not_acknowledged_or_partially_imported(tmp_path):
    folder = tmp_path / "share"
    folder.mkdir()
    store = store_at(tmp_path / "collector", folder)
    storage = Storage(db_path=str(tmp_path / "local.db"))
    (folder / ".ruuvihub-partial.json.tmp").write_text("[")
    bad = folder / "ruuvihub-bad.json"
    bad.write_text(json.dumps([make_record(), {"mac": "invalid"}]))
    (folder / "ruuvihub-good.json").write_text(json.dumps([make_record(mac=MAC_2)]))
    assert await Uploader(store).sync(storage) == 1
    assert await storage.get_by_mac(MAC_1) == []
    key = external_storage.destination_key(await store.get())
    assert not await storage.has_imported_batch(key, bad.name)
    bad.write_text(json.dumps([make_record()]))
    assert await Uploader(store).sync(storage) == 1
    assert await storage.has_imported_batch(key, bad.name)


@pytest.mark.asyncio
async def test_import_recognizes_legacy_local_rows_and_preserves_pending_status(tmp_path):
    import sqlite3
    db = str(tmp_path / "legacy.db")
    record = make_record()
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE readings (id INTEGER PRIMARY KEY, mac TEXT, timestamp TEXT, data TEXT)")
        conn.execute("INSERT INTO readings VALUES (1, ?, ?, ?)", (record["mac"], record["timestamp"], json.dumps(record)))
    storage = Storage(db_path=db)
    assert await storage.import_batch("share", "batch", [record, record]) == 0
    assert len(await storage.get_history(MAC_1)) == 1
    assert len(await storage.get_pending()) == 1


@pytest.mark.asyncio
async def test_import_respects_local_retention_and_disabled_sync(tmp_path):
    folder = tmp_path / "share"
    folder.mkdir()
    store = store_at(tmp_path / "collector", folder)
    await store.update(db_retention_days=1)
    old = make_record(timestamp="2020-01-01T00:00:00+00:00")
    (folder / "ruuvihub-old.json").write_text(json.dumps([old]))
    storage = Storage(db_path=str(tmp_path / "local.db"))
    assert await Uploader(store).sync(storage) == 0
    assert await storage.has_imported_batch(external_storage.destination_key(await store.get()), "ruuvihub-old.json")
    await store.update(external_sync_enabled=False)
    with patch("uploader.list_batches") as listing:
        assert await Uploader(store).sync(storage) == 0
    listing.assert_not_called()


@pytest.mark.asyncio
async def test_sync_to_new_destination_publishes_existing_history_once(tmp_path):
    folder = tmp_path / "share"
    folder.mkdir()
    store = store_at(tmp_path / "collector", folder)
    db = str(tmp_path / "local.db")
    storage = Storage(db_path=db)
    await storage.add(MAC_1, make_record())
    await storage.clear_pending(await storage.get_pending())
    uploader = Uploader(store)
    await uploader.prepare_sync(storage)
    batch = await storage.get_pending()
    assert len(batch) == 1
    assert await uploader.upload(batch)
    await storage.clear_pending(batch)
    await uploader.sync(storage)
    restarted = Storage(db_path=db)
    await uploader.prepare_sync(restarted)
    assert await restarted.get_pending() == []
    other = tmp_path / "other-share"
    other.mkdir()
    await store.update(network_share_path=str(other))
    await uploader.prepare_sync(restarted)
    assert len(await restarted.get_pending()) == 1


def response(content, status=200):
    result = Mock()
    result.__enter__ = Mock(return_value=result)
    result.__exit__ = Mock(return_value=False)
    result.status_code = status
    result.raise_for_status = Mock()
    result.iter_content.return_value = [content]
    return result


@pytest.mark.asyncio
async def test_azure_sync_paginates_retries_deduplicates_and_skips_test_blobs(tmp_path):
    store = store_at(tmp_path / "collector", tmp_path, "azure_blob")
    await store.update(azure_blob_container_url="https://example.blob.core.windows.net/data?sr=c&sp=rcwl&sig=fake")
    storage = Storage(db_path=str(tmp_path / "local.db"))
    first = b'<EnumerationResults><Blobs><Blob><Name>ruuvihub-test-a.json</Name></Blob><Blob><Name>ruuvihub-a.json</Name></Blob></Blobs><NextMarker>page2</NextMarker></EnumerationResults>'
    last = b'<EnumerationResults><Blobs><Blob><Name>ruuvihub-b.json</Name></Blob></Blobs><NextMarker /></EnumerationResults>'
    reading = make_record()
    with patch("external_storage.requests.get", side_effect=[response(first), response(json.dumps([reading]).encode()), response(last), response(json.dumps([reading]).encode())]) as get:
        assert await Uploader(store).sync(storage) == 1
    assert len(await storage.get_history(MAC_1)) == 1
    assert await storage.get_pending() == []
    assert parse_qs(urlsplit(get.call_args_list[2].args[0]).query)["marker"] == ["page2"]
    assert all(call.kwargs["allow_redirects"] is False for call in get.call_args_list)
    with patch("external_storage.requests.get", side_effect=[response(first), response(last)]) as get:
        assert await Uploader(store).sync(storage) == 0
    assert get.call_count == 2  # durable checkpoints avoid downloading again


@pytest.mark.asyncio
async def test_azure_download_failure_redacts_sas_and_remains_retryable(tmp_path, caplog):
    store = store_at(tmp_path / "collector", tmp_path, "azure_blob")
    url = "https://example.blob.core.windows.net/data?sr=c&sig=secret-value"
    await store.update(azure_blob_container_url=url)
    storage = Storage(db_path=str(tmp_path / "local.db"))
    listing = b'<EnumerationResults><Blobs><Blob><Name>ruuvihub-a.json</Name></Blob></Blobs></EnumerationResults>'
    with patch("external_storage.requests.get", side_effect=[response(listing), requests.ConnectionError(url)]):
        assert await Uploader(store).sync(storage) == 0
    assert "secret-value" not in caplog.text
    key = external_storage.destination_key(await store.get())
    assert not await storage.has_imported_batch(key, "ruuvihub-a.json")


def test_download_limits_and_traversal(tmp_path, monkeypatch):
    store = store_at(tmp_path / "collector", tmp_path).get_sync()
    with pytest.raises(ValueError, match="batch name"):
        external_storage.read_batch(store, "../ruuvihub-a.json")
    (tmp_path / "ruuvihub-large.json").write_bytes(b" " * 11)
    monkeypatch.setattr(external_storage, "MAX_BATCH_BYTES", 10)
    with pytest.raises(ValueError, match="size limit"):
        external_storage.read_batch(store, "ruuvihub-large.json")


def test_share_path_validation_does_not_access_filesystem(tmp_path):
    missing = str(tmp_path / "offline-share")
    with patch.object(Path, "is_dir", side_effect=AssertionError("validation must not probe a share")), \
         patch.object(Path, "stat", side_effect=AssertionError("validation must not stat a share")):
        assert external_storage.validate_share_path(missing) == Path(missing)
        for invalid in ("", "relative/share", missing + "\x00"):
            with pytest.raises(ValueError):
                external_storage.validate_share_path(invalid)
    with pytest.raises(ValueError, match="existing"):
        external_storage.share_directory(missing)


def test_os_folder_batches_reject_reparse_files_before_opening(tmp_path, monkeypatch):
    import stat
    from types import SimpleNamespace

    settings = store_at(tmp_path / "collector", tmp_path).get_sync()
    name = "ruuvihub-reparse.json"
    (tmp_path / name).write_text("[]")
    lstat = Path.lstat
    def attributes(path, *args, **kwargs):
        if path.name == name:
            return SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        return lstat(path, *args, **kwargs)
    monkeypatch.setattr(Path, "lstat", attributes)
    names, _ = external_storage.list_batches(settings)
    assert name not in names
    with pytest.raises(ValueError, match="regular files"):
        external_storage.read_batch(settings, name)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows OS-folder UNC syntax")
def test_os_folder_unc_requires_server_and_share_without_filesystem_access():
    with patch.object(Path, "stat", side_effect=AssertionError("validation must not access the share")):
        for invalid in (r"\\server", "\\\\server\\", r"\\server\\folder", r"\\server\.."):
            with pytest.raises(ValueError):
                external_storage.validate_share_path(invalid)
        assert external_storage.validate_share_path(r"\\server\share\folder") == Path(r"\\server\share\folder")


@pytest.mark.parametrize("kind", ["directory", "symlink"])
def test_os_folder_batches_reject_nonregular_entries(tmp_path, kind):
    settings = store_at(tmp_path / "collector", tmp_path).get_sync()
    batch = tmp_path / "ruuvihub-nonregular.json"
    if kind == "directory":
        batch.mkdir()
    else:
        target = tmp_path / "outside.json"
        target.write_text("[]")
        try:
            batch.symlink_to(target)
        except OSError:
            pytest.skip("file symlinks are unavailable for this account")
    assert batch.name not in external_storage.list_batches(settings)[0]
    with pytest.raises(ValueError, match="regular files"):
        external_storage.read_batch(settings, batch.name)


def test_os_folder_batch_swap_is_rejected_before_read_and_closes_file(tmp_path, monkeypatch):
    import os

    settings = store_at(tmp_path / "collector", tmp_path).get_sync()
    batch = tmp_path / "ruuvihub-swap.json"
    batch.write_text("[]")
    outside = tmp_path / "outside.json"
    outside.write_text('[{"synthetic": true}]')
    real_open = os.open
    descriptors = []
    def replaced_file(path, flags):
        assert path == batch
        descriptor = real_open(outside, flags)
        descriptors.append(descriptor)
        return descriptor
    monkeypatch.setattr(external_storage.os, "open", replaced_file)
    with pytest.raises(ValueError, match="changed while opening"):
        external_storage.read_batch(settings, batch.name)
    assert descriptors
    with pytest.raises(OSError):
        os.fstat(descriptors[0])


@pytest.mark.asyncio
async def test_azure_sync_connection_test_checks_list_and_read_access(tmp_path):
    store = store_at(tmp_path / "collector", tmp_path, "azure_blob")
    container = "https://example.blob.core.windows.net/data?sr=c&sp=rcwl&sig=fake"
    created = requests.Response()
    created.status_code = 201
    listing = b"<EnumerationResults><Blobs /></EnumerationResults>"
    with patch("uploader.requests.put", return_value=created), patch("external_storage.requests.get", side_effect=[response(listing), response(b'[{"test":true}]')]) as get:
        success, _ = await Uploader(store).test_upload(azure_blob_container_url=container)
    assert success
    assert get.call_count == 2
    assert "/ruuvihub-test-" in get.call_args.args[0]
    with patch("uploader.requests.put", return_value=created), patch("external_storage.requests.get", side_effect=[response(listing), requests.ConnectionError(container)]):
        success, message = await Uploader(store).test_upload(azure_blob_container_url=container)
    assert not success and "sig=" not in message
