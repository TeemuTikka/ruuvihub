"""Uninstall removes only the chosen installation's local state."""

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from uninstall_data import purge_data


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
