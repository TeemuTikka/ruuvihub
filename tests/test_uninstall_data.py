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


def test_purge_preserves_data_and_backups_beneath_configured_archive(tmp_path):
    archive = tmp_path / "archive"
    data = archive / "collector/data"
    backups = archive / "collector/backups"
    data.mkdir(parents=True)
    backups.mkdir()
    settings = data / "settings.local.json"
    settings.write_text(json.dumps({"network_share_path": str(archive), "db_path": str(data / "readings.db")}))
    database = data / "readings.db"
    database.write_text("preserve")
    backup = backups / "backup.db"
    backup.write_text("preserve backup")
    purge_data(data, additional_directories=(backups,))
    assert settings.exists()
    assert database.read_text() == "preserve"
    assert backup.read_text() == "preserve backup"


def test_unc_files_and_trees_are_protected_without_accessing_the_share(tmp_path, monkeypatch):
    remote = Path(r"\\server\share\collector\readings.db")
    def no_access(*args, **kwargs):
        pytest.fail("cleanup accessed a UNC share")
    monkeypatch.setattr(Path, "lstat", no_access)
    monkeypatch.setattr(Path, "unlink", no_access)
    monkeypatch.setattr(uninstall_data.os.path, "ismount", no_access)
    assert uninstall_data._protected_file(remote, tmp_path, set(), set())
    assert not uninstall_data._remove_local_tree(remote, set())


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


def test_explicit_files_and_sidecars_inside_mount_are_preserved(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    mounted = tmp_path / "mounted"
    nested = mounted / "nested"
    nested.mkdir(parents=True)
    fields = {"db_path": nested / "readings.db", "log_path": nested / "app.log",
              "tls_cert_path": nested / "app.crt", "tls_key_path": nested / "app.key"}
    paths = [*fields.values(), *(Path(str(fields["db_path"]) + suffix) for suffix in ("-wal", "-shm", "-journal"))]
    for path in paths:
        path.write_text("preserve")
    (data / "settings.local.json").write_text(json.dumps({key: str(value) for key, value in fields.items()}))
    monkeypatch.setattr(uninstall_data, "_mount_points", lambda: {Path(data.anchor), mounted})
    purge_data(data)
    assert all(path.read_text() == "preserve" for path in paths)
    assert not data.exists()


def test_explicit_sidecar_bind_mount_is_preserved_independently(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    database = tmp_path / "readings.db"
    sidecar = Path(str(database) + "-wal")
    database.touch()
    sidecar.write_text("mounted sidecar")
    (data / "settings.local.json").write_text(json.dumps({"db_path": str(database)}))
    monkeypatch.setattr(uninstall_data, "_mount_points", lambda: {sidecar, Path(data.anchor)})
    purge_data(data)
    assert not database.exists()
    assert sidecar.read_text() == "mounted sidecar"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows junction behavior")
def test_explicit_database_under_junction_is_preserved(tmp_path):
    data, target = tmp_path / "data", tmp_path / "target"
    data.mkdir()
    target.mkdir()
    junction = tmp_path / "junction"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(target)], check=True, capture_output=True)
    (target / "readings.db").write_text("preserve")
    (data / "settings.local.json").write_text(json.dumps({"db_path": str(junction / "readings.db")}))
    purge_data(data)
    assert (target / "readings.db").read_text() == "preserve"
