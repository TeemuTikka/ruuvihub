"""Verify that installer payloads cannot replace the selected release or its data."""

from contextlib import nullcontext
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import windows_setup


@pytest.fixture
def setup(tmp_path, monkeypatch):
    base = tmp_path / "app"
    data = tmp_path / "data"
    data.mkdir()
    (data / "settings.local.json").write_text("persisted settings")
    payload = tmp_path / "payload"
    (payload / "runtime").mkdir(parents=True)
    (payload / "runtime/python.exe").write_text("new Python")
    (payload / "VERSION").write_text("v1.3.0")
    actions = []

    class Controller:
        selected = (None, None)

        def versions(self):
            return self.selected

        def first_start(self, version):
            assert (base / "releases" / version / "runtime/python.exe").read_text() == "new Python"
            actions.append(("first", version))

        def switch(self, version, *, backup):
            assert (base / "releases" / version / "runtime/python.exe").read_text() == "new Python"
            assert callable(backup)
            actions.append(("switch", version))

    controller = Controller()
    monkeypatch.setattr(windows_setup, "Activation", lambda task: controller)
    monkeypatch.setattr(windows_setup, "install_lock", lambda base: nullcontext())
    return base, data, payload, controller, actions


def test_fresh_setup_publishes_payload_and_preserves_existing_data(setup):
    base, data, payload, _, actions = setup
    windows_setup.install_payload(payload, base, data, "v1.3.0", expected_current=None)
    assert actions == [("first", "v1.3.0")]
    assert (data / "settings.local.json").read_text() == "persisted settings"


def test_backup_is_a_separate_sqlite_snapshot_including_wal(tmp_path):
    from contextlib import closing
    import json
    import sqlite3

    database = tmp_path / "custom readings.db"
    settings = tmp_path / "settings.local.json"
    settings.write_text(json.dumps({"db_path": str(database)}))
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE readings (id INTEGER)")
        connection.execute("INSERT INTO readings VALUES (1)")
        connection.commit()
        windows_setup.backup_data(tmp_path)
        connection.execute("INSERT INTO readings VALUES (2)")
        connection.commit()
    backup, = (tmp_path / "backups").iterdir()
    assert (backup / settings.name).read_bytes() == settings.read_bytes()
    with closing(sqlite3.connect(backup / "ruuvi_data.db")) as snapshot:
        assert snapshot.execute("SELECT id FROM readings").fetchall() == [(1,)]


def test_controlled_update_refuses_stale_selection_then_installs_new_version(setup):
    base, data, payload, controller, actions = setup
    controller.selected = ("v1.2.0", None)
    retained = base / "releases/v1.2.0"
    retained.mkdir(parents=True)
    (retained / "VERSION").write_text("v1.2.0")
    with pytest.raises(ValueError, match="installed release changed"):
        windows_setup.install_payload(payload, base, data, "v1.3.0", expected_current="v1.1.0")
    assert not actions and not (base / "releases/v1.3.0").exists()
    windows_setup.install_payload(payload, base, data, "v1.3.0", expected_current="v1.2.0")
    assert actions == [("switch", "v1.3.0")]
    assert (retained / "VERSION").read_text() == "v1.2.0"
    assert (data / "settings.local.json").read_text() == "persisted settings"


@pytest.mark.parametrize("remove_data", [False, True])
def test_uninstall_stops_task_before_optional_data_removal(setup, monkeypatch, remove_data):
    import json
    base, data, _, _, _ = setup
    (data / "settings.local.json").write_text(json.dumps({"db_path": str(data / "readings.db")}))
    (data / "readings.db").touch()
    actions = []

    class Task:
        def selected(self):
            return "v1.3.0"

        def stop(self):
            assert data.exists()
            actions.append("stop")

        def remove(self):
            assert data.exists() is not remove_data
            actions.append("remove")

    monkeypatch.setattr(windows_setup, "UserTask", lambda *args: Task())
    windows_setup.uninstall(base, data, remove_data=remove_data)
    assert actions == ["stop", "remove"]
    assert data.exists() is not remove_data


def test_failed_task_stop_preserves_data(setup, monkeypatch):
    base, data, _, _, _ = setup

    class Task:
        def selected(self):
            return "v1.3.0"

        def stop(self):
            raise RuntimeError("cannot stop")

    monkeypatch.setattr(windows_setup, "UserTask", lambda *args: Task())
    with pytest.raises(RuntimeError, match="cannot stop"):
        windows_setup.uninstall(base, data, remove_data=True)
    assert (data / "settings.local.json").exists()


@pytest.mark.parametrize("failure", [ValueError("unsafe path"), PermissionError("access denied")])
def test_failed_purge_preserves_registered_task_and_application(setup, monkeypatch, failure):
    base, data, _, _, _ = setup
    base.mkdir()
    installed = base / "application"
    installed.write_text("installed code")
    actions = []

    class Task:
        def selected(self):
            return "v1.3.0"

        def stop(self):
            actions.append("stop")

        def remove(self):
            pytest.fail("failed purge removed the scheduled task")

    def fail_purge(path):
        assert actions == ["stop"]
        raise failure

    monkeypatch.setattr(windows_setup, "UserTask", lambda *args: Task())
    monkeypatch.setattr(windows_setup, "purge_data", fail_purge)
    with pytest.raises(type(failure), match=str(failure)):
        windows_setup.uninstall(base, data, remove_data=True)
    assert installed.read_text() == "installed code"
    assert (data / "settings.local.json").exists()


@pytest.mark.parametrize("remove_data", [False, True])
def test_missing_task_blocks_uninstall_before_any_cleanup(setup, monkeypatch, remove_data):
    base, data, _, _, _ = setup
    class Task:
        def selected(self):
            return None

        def stop(self):
            pytest.fail("missing task must not be treated as stoppable")

        def remove(self):
            pytest.fail("missing task must not be treated as removed")

    monkeypatch.setattr(windows_setup, "UserTask", lambda *args: Task())
    monkeypatch.setattr(windows_setup, "purge_data", lambda *args: pytest.fail("missing task must block purge"))
    with pytest.raises(ValueError, match="repair or reinstall"):
        windows_setup.uninstall(base, data, remove_data=remove_data)
    assert (data / "settings.local.json").exists()
