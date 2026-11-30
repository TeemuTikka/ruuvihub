"""Credential isolation, failure handling and bounded SMB file operations."""

import io
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import stat

import pytest
from smbprotocol.exceptions import SMBAuthenticationError

import external_storage
import smb_storage
from settings import SettingsStore
from storage import Storage
from uploader import Uploader
from mock_ruuvi import make_record

SHARE = r"\\server\readings\ruuvihub"


@pytest.fixture
def smb():
    with patch.multiple(smb_storage.smbclient, register_session=MagicMock(),
                        reset_connection_cache=MagicMock(), open_file=MagicMock(),
                        rename=MagicMock(), remove=MagicMock(), scandir=MagicMock(), stat=MagicMock()):
        yield smb_storage.smbclient


def test_smb_upload_uses_encryption_and_publishes_complete_batch(smb):
    record = make_record()
    smb_storage.write_smb_batch(SHARE, [record], r"DOMAIN\user", "synthetic-password")
    session = smb.register_session.call_args
    assert session.args == ("server",)
    assert session.kwargs["username"] == r"DOMAIN\user"
    assert session.kwargs["password"] == "synthetic-password"
    assert session.kwargs["encrypt"] is True
    opened = smb.open_file.call_args
    assert opened.args[0].startswith(SHARE + r"\.ruuvihub-")
    assert opened.args[0].endswith(".json.tmp")
    assert opened.kwargs["mode"] == "xb"
    writer = smb.open_file.return_value.__enter__.return_value
    assert json.loads(writer.write.call_args.args[0]) == [record]
    writer.flush.assert_called_once()
    source, destination = smb.rename.call_args.args
    assert source == opened.args[0] and destination.endswith(".json")
    smb.reset_connection_cache.assert_called_once_with(connection_cache=session.kwargs["connection_cache"])
    smb.remove.assert_not_called()


def test_each_smb_operation_has_its_own_credential_cache(smb):
    smb_storage.write_smb_batch(SHARE, [], "saved-user", "saved-password")
    smb_storage.write_smb_batch(SHARE, [], "test-user", "test-password", test=True)
    first, second = smb.register_session.call_args_list
    assert first.kwargs["connection_cache"] is not second.kwargs["connection_cache"]
    assert first.kwargs["username"] == "saved-user"
    assert second.kwargs["username"] == "test-user"
    assert smb.reset_connection_cache.call_count == 2


@pytest.mark.asyncio
async def test_smb_failure_keeps_pending_and_redacts_credentials(tmp_path, smb, caplog):
    store = SettingsStore(settings_path=str(tmp_path / "settings.local.json"))
    await store.update(cloud_upload_destination="network_share", network_share_path=SHARE,
                       network_share_username="synthetic-user", network_share_password="synthetic-secret")
    storage = Storage(db_path=str(tmp_path / "readings.db"))
    record = make_record()
    await storage.add(record["mac"], record)
    before = await storage.get_pending()
    smb.register_session.side_effect = SMBAuthenticationError("synthetic-user synthetic-secret")
    with patch("external_storage.share_directory", side_effect=AssertionError("must not fall back to OS access")):
        assert not await Uploader(store).upload(before)
        success, message = await Uploader(store).test_upload()
    assert not success and "SMB access failed" in message
    assert "synthetic-secret" not in message + caplog.text
    assert "synthetic-user" not in message + caplog.text
    assert await storage.get_pending() == before
    assert smb.reset_connection_cache.call_count == 2


def test_smb_write_failure_cleans_unfinished_file(smb):
    smb.rename.side_effect = OSError("do not expose this error")
    with pytest.raises(OSError, match="SMB access failed"):
        smb_storage.write_smb_batch(SHARE, [], "user", "password")
    assert smb.remove.call_args.args[0].endswith(".json.tmp")


def test_smb_download_is_bounded_and_uses_supplied_credentials(smb):
    smb.stat.return_value = SimpleNamespace(st_mode=stat.S_IFREG)
    smb.open_file.return_value = io.BytesIO(b"0123456789")
    assert smb_storage.read_smb_batch(SHARE, "ruuvihub-a.json", "user", "password", 4) == b"01234"
    assert smb.stat.call_args.kwargs["follow_symlinks"] is False
    assert smb.open_file.call_args.kwargs["username"] == "user"


@pytest.mark.parametrize("name", [r"..\file.json", "../file.json", "file.json:stream", r"C:\file.json"])
def test_smb_download_rejects_path_escape_before_connecting(smb, name):
    with pytest.raises(ValueError, match="Invalid SMB batch name"):
        smb_storage.read_smb_batch(SHARE, name, "user", "password", 10)
    smb.register_session.assert_not_called()


@pytest.mark.parametrize("path", [
    "/mnt/share", r"C:\share", r"\\server\share\..\other", r"\\?\UNC\server\share",
    r"\\server", "\\\\server\\", r"\\server\\folder", r"\\server\..",
])
def test_smb_credentials_require_a_regular_unc_path(path):
    with pytest.raises(ValueError, match="UNC"):
        smb_storage.validate_smb_path(path)


@pytest.mark.asyncio
async def test_smb_connection_test_uses_transient_credentials_and_preserves_settings(tmp_path, smb):
    store = SettingsStore(settings_path=str(tmp_path / "settings.local.json"))
    await store.update(network_share_username="saved-user", network_share_password="saved-password")
    success, _ = await Uploader(store).test_upload(destination="network_share", network_share_path=SHARE,
                                                 network_share_username="candidate-user", network_share_password="candidate-password")
    assert success
    assert smb.register_session.call_args.kwargs["username"] == "candidate-user"
    assert smb.register_session.call_args.kwargs["password"] == "candidate-password"
    assert store.get_sync().network_share_username == "saved-user"
    assert store.get_sync().network_share_password == "saved-password"


def test_smb_sync_uses_saved_credentials_and_filters_batch_names(tmp_path, smb):
    store = SettingsStore(settings_path=str(tmp_path / "settings.local.json"))
    settings = store.get_sync()
    settings.cloud_upload_destination = "network_share"
    settings.network_share_path = SHARE
    settings.network_share_username = "user"
    settings.network_share_password = "password"
    entries = []
    for name in ("ruuvihub-a.json", "ruuvihub-test-a.json", "../escape.json"):
        entry = MagicMock()
        entry.name = name
        entry.is_file.return_value = True
        entry.is_symlink.return_value = False
        entries.append(entry)
    smb.scandir.return_value.__enter__.return_value = iter(entries)
    assert external_storage.list_batches(settings) == (["ruuvihub-a.json"], "")
    assert smb.register_session.call_args.kwargs["password"] == "password"
    first_key = external_storage.destination_key(settings)
    settings.network_share_password = "new-password"
    assert external_storage.destination_key(settings) == first_key
