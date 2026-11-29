"""Remove installation data after the app is stopped, as its unprivileged user."""

import json
from pathlib import Path
import shutil


def purge_data(directory: Path, *, remove_directory: bool = True) -> None:
    if not directory.is_absolute() or directory.resolve() != directory or directory == Path.home() or len(directory.parents) < 2:
        raise ValueError("refusing to remove an unsafe data directory")
    if not directory.exists():
        return
    # Never recursively remove a directory named by a settings field. Only
    # the known installation data directory and specifically configured files.
    settings_path = directory / "settings.local.json"
    settings = json.loads(settings_path.read_bytes()) if settings_path.exists() else {}
    files = []
    for field in ("db_path", "log_path", "tls_cert_path", "tls_key_path"):
        value = settings.get(field)
        if not value:
            continue
        path = Path(value)
        if not path.is_absolute():
            raise ValueError(f"full removal requires an absolute {field}")
        if path.is_relative_to(directory):
            continue
        if path.is_dir():
            raise ValueError(f"refusing to remove a directory configured as {field}")
        files.append(path)
        if field == "db_path":
            files.extend(Path(str(path) + suffix) for suffix in ("-wal", "-shm", "-journal"))
    for path in files:
        path.unlink(missing_ok=True)
    # A Pi data directory belongs to the service account, but its parent
    # belongs to root. Empty it as that user; the caller removes the root.
    for child in directory.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()
    if remove_directory:
        directory.rmdir()
