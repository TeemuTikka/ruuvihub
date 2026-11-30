"""Remove installation data after the app is stopped, as its unprivileged user."""

import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat


def _validate_directory(directory: Path) -> None:
    if not directory.is_absolute() or directory.resolve() != directory or directory == Path.home() or len(directory.parents) < 2:
        raise ValueError("refusing to remove an unsafe data directory")


def _mount_points() -> set[Path]:
    """Include Linux bind mounts, which ismount alone cannot always detect."""
    mountinfo = Path("/proc/self/mountinfo")
    if not mountinfo.exists():
        return set()
    mounts = set()
    for line in mountinfo.read_text(encoding="utf-8").splitlines():
        fields = line.split()
        if len(fields) > 4:
            value = re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields[4])
            mounts.add(Path(value))
    return mounts


def _remove_local_tree(path: Path, protected: set[Path], *, remove_root: bool = True) -> bool:
    if PureWindowsPath(str(path)).drive.startswith("\\\\"):
        return False  # UNC shares are never local uninstall targets.
    if path in protected or os.path.ismount(path) or getattr(path, "is_junction", lambda: False)():
        return False
    if path.is_symlink():
        path.unlink()
        return True
    # Python 3.11 has no Path.is_junction(). Do not traverse any other
    # Windows reparse directory (junctions and volume mount points included).
    if getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    if not path.is_dir():
        path.unlink(missing_ok=True)
        return True
    retained = False
    for child in path.iterdir():
        if not _remove_local_tree(child, protected):
            retained = True
    if retained:
        return False
    if remove_root:
        path.rmdir()
    return True


def _protected_file(path: Path, directory: Path, mounts: set[Path], shares: set[Path]) -> bool:
    """Apply the same boundaries to individually configured files and sidecars."""
    if PureWindowsPath(str(path)).drive.startswith("\\\\"):
        return True
    path = Path(os.path.abspath(path))
    if any(path.is_relative_to(root) for root in shares):
        return True
    for ancestor in (path, *path.parents):
        # The filesystem containing the installation is our local baseline;
        # other mount points, including bind mounts, must remain untouched.
        if (ancestor in mounts or os.path.ismount(ancestor)) and not directory.is_relative_to(ancestor):
            return True
        try:
            info = ancestor.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return True  # Cannot prove that this path is safe to remove.
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return True
    return False


def purge_data(directory: Path, *, remove_directory: bool = True, additional_directories: tuple[Path, ...] = ()) -> None:
    _validate_directory(directory)
    if not directory.exists():
        return
    # Never recursively remove a directory named by a settings field. Only
    # the known installation data directory and specifically configured files.
    settings_path = directory / "settings.local.json"
    settings = json.loads(settings_path.read_bytes()) if settings_path.exists() else {}
    if not isinstance(settings, dict):
        raise ValueError("full removal requires valid settings")
    mounts = _mount_points()
    protected = mounts.copy()
    share_roots = set()
    share = settings.get("network_share_path")
    if share:
        remote = PureWindowsPath(share) if isinstance(share, str) else None
        direct_smb = bool(settings.get("network_share_username") and remote and remote.is_absolute() and remote.drive.startswith("\\\\"))
        if not isinstance(share, str) or (not direct_smb and not Path(share).is_absolute()):
            raise ValueError("full removal requires an absolute network_share_path")
        if direct_smb:
            # An authenticated UNC destination is remote, including on Pi;
            # do not attempt OS access or resolution during local cleanup.
            if Path(share).is_absolute():
                share_roots.add(Path(share))
        else:
            share_roots.update((Path(share), Path(share).resolve()))
        protected.update(share_roots)
    for extra in additional_directories:
        _validate_directory(extra)
    # A configured archive can contain the installation's data directory,
    # not just be a child of it. Preserve those known cleanup roots as well.
    for root in (directory, *additional_directories):
        if any(root.is_relative_to(share) for share in share_roots):
            protected.add(root)
    files = []
    for field in ("db_path", "log_path", "tls_cert_path", "tls_key_path"):
        value = settings.get(field)
        if not value:
            continue
        path = Path(value)
        if not path.is_absolute():
            raise ValueError(f"full removal requires an absolute {field}")
        if path.is_relative_to(directory) or _protected_file(path, directory, mounts, share_roots):
            continue
        if path.is_dir():
            raise ValueError(f"refusing to remove a directory configured as {field}")
        files.append(path)
        if field == "db_path":
            files.extend(Path(str(path) + suffix) for suffix in ("-wal", "-shm", "-journal"))
    for path in files:
        if not _protected_file(path, directory, mounts, share_roots):
            path.unlink(missing_ok=True)
    # Preserve archive/mount directories and their ancestors. All traversal
    # runs as the app user; privileged callers only remove empty roots later.
    _remove_local_tree(directory, protected, remove_root=remove_directory)
    for extra in additional_directories:
        if extra.exists():
            _remove_local_tree(extra, protected, remove_root=False)
