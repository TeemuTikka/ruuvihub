"""Uninstall removes only the chosen installation's local state."""

import json
import subprocess
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from uninstall_data import purge_data
import uninstall_data


def test_purge_removes_database_sidecars_and_local_data_but_keeps_uploaded_archive(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    database = tmp_path / "custom.db"
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(str(database) + suffix).write_bytes(b"synthetic")
    archive = tmp_path / "network-share"
    archive.mkdir()
    (archive / "ruuvihub-a.json").write_text("[]")
    (data / "settings.local.json").write_text(json.dumps({"db_path": str(database), "network_share_path": str(archive)}))
    (data / "backups").mkdir()
    (data / "backups/backup.db").touch()
    purge_data(data)
    assert not data.exists()
    assert not any(tmp_path.glob("custom.db*"))
    assert (archive / "ruuvihub-a.json").read_text() == "[]"


def test_purge_does_not_follow_links_to_other_directories(tmp_path):
    data, other = tmp_path / "data", tmp_path / "other"
    data.mkdir()
    other.mkdir()
    (other / "keep").touch()
    (data / "linked-directory").symlink_to(other, target_is_directory=True)
    purge_data(data)
    assert (other / "keep").exists()
    data.symlink_to(other, target_is_directory=True)
    with pytest.raises(ValueError, match="unsafe"):
        purge_data(data)
    assert (other / "keep").exists()


def test_invalid_configured_directory_aborts_before_deletion(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "settings.local.json").write_text(json.dumps({"db_path": str(tmp_path)}))
    with pytest.raises(ValueError, match="configured as db_path"):
        purge_data(data)
    assert data.exists()


def test_service_user_can_leave_empty_data_root_for_privileged_caller(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "readings.db").touch()
    purge_data(data, remove_directory=False)
    assert data.exists()
    assert not list(data.iterdir())


@pytest.mark.parametrize("location", ["archive", "nested/archive", "."])
def test_purge_preserves_upload_folder_inside_data_root(tmp_path, location):
    data = tmp_path / "data"
    data.mkdir()
    archive = data / location
    archive.mkdir(parents=True, exist_ok=True)
    batch = archive / "ruuvihub-a.json"
    batch.write_text("[]")
    (data / "settings.local.json").write_text(json.dumps({"network_share_path": str(archive)}))
    (data / "readings.db").touch()
    purge_data(data)
    assert batch.read_text() == "[]"
    assert data.exists()
    if location != ".":
        assert not (data / "readings.db").exists()
        assert not (data / "settings.local.json").exists()


def test_purge_preserves_mounted_subtrees_even_when_not_configured(tmp_path, monkeypatch):
    data = tmp_path / "data"
    mount = data / "nested/mount"
    mount.mkdir(parents=True)
    (mount / "archive.json").write_text("keep")
    (data / "readings.db").touch()
    real_ismount = uninstall_data.os.path.ismount
    monkeypatch.setattr(uninstall_data.os.path, "ismount", lambda path: path == mount or real_ismount(path))
    purge_data(data)
    assert (mount / "archive.json").read_text() == "keep"
    assert not (data / "readings.db").exists()


def test_purge_preserves_same_device_bind_mounts(tmp_path, monkeypatch):
    data = tmp_path / "data"
    mount = data / "bind"
    mount.mkdir(parents=True)
    (mount / "archive.json").touch()
    monkeypatch.setattr(uninstall_data, "_mount_points", lambda: {mount})
    purge_data(data)
    assert (mount / "archive.json").exists()


def test_purge_protects_configured_archive_files_from_explicit_file_cleanup(tmp_path):
    data, archive = tmp_path / "data", tmp_path / "share"
    data.mkdir()
    archive.mkdir()
    database = archive / "readings.db"
    database.touch()
    (data / "settings.local.json").write_text(json.dumps({"network_share_path": str(archive), "db_path": str(database)}))
    purge_data(data)
    assert database.exists()
    assert not data.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows junction behavior")
def test_purge_does_not_traverse_windows_junction(tmp_path):
    data, other = tmp_path / "data", tmp_path / "other"
    data.mkdir()
    other.mkdir()
    (other / "archive.json").touch()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(data / "junction"), str(other)],
                   check=True, capture_output=True)
    purge_data(data)
    assert (other / "archive.json").exists()


def test_local_purge_does_not_connect_to_authenticated_smb_archive(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "settings.local.json").write_text(json.dumps({
        "network_share_path": r"\\server\share\readings", "network_share_username": "user",
        "network_share_password": "synthetic-secret",
    }))
    resolve = Path.resolve

    def local_only(path, *args, **kwargs):
        assert not str(path).startswith("\\\\"), "uninstall must not contact an SMB destination"
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", local_only)
    purge_data(data)
    assert not data.exists()
