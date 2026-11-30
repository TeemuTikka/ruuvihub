"""Credential-scoped SMB3 access without mounting a share or changing OS sessions."""

from contextlib import contextmanager, suppress
import json
import ntpath
from pathlib import PureWindowsPath
import stat
from uuid import uuid4

import smbclient
from smbprotocol.exceptions import SMBException
from spnego.exceptions import SpnegoError

_ACCESS_ERROR = "SMB access failed. Check the folder, username/password, permissions, and SMB3 encryption support."


def validate_smb_path(value: str) -> PureWindowsPath:
    path = PureWindowsPath(value)
    unc_root = path.drive[2:].split("\\")
    if (not value.strip() or "\x00" in value or not path.is_absolute()
            or not path.drive.startswith("\\\\") or path.drive.startswith(("\\\\?\\", "\\\\.\\"))
            or len(unc_root) != 2 or any(part in ("", ".", "..") for part in unc_root)
            or ".." in path.parts):
        raise ValueError("Credentials require a UNC folder path such as \\\\server\\share\\ruuvihub.")
    return path


@contextmanager
def _access(folder: str, username: str, password: str):
    root = validate_smb_path(folder)
    if not username.strip() or not password:
        raise ValueError("Enter a network-share username and password.")
    # A candidate connection test must not replace credentials used by an
    # upload in another thread. Never use smbclient's global session cache.
    cache = {}
    options = dict(username=username, password=password, encrypt=True,
                   connection_timeout=30, connection_cache=cache)
    try:
        smbclient.register_session(root.drive.split("\\")[2], **options)
        yield str(root), options
    except (SMBException, SpnegoError, OSError, ValueError):
        # Library errors may contain account names or authentication material.
        raise OSError(_ACCESS_ERROR) from None
    finally:
        with suppress(SMBException, SpnegoError, OSError, ValueError):
            smbclient.reset_connection_cache(connection_cache=cache)


def write_smb_batch(folder: str, records: list[dict], username: str, password: str,
                    *, test: bool = False, verify_read: bool = False) -> None:
    name = f"ruuvihub-{'test-' if test else ''}{uuid4().hex}.json"
    with _access(folder, username, password) as (root, options):
        temporary = ntpath.join(root, "." + name + ".tmp")
        final = ntpath.join(root, name)
        created = False
        try:
            with smbclient.open_file(temporary, mode="xb", **options) as output:
                created = True
                output.write(json.dumps(records, default=str, allow_nan=False).encode("utf-8"))
                output.flush()
            smbclient.rename(temporary, final, **options)
            created = False
            if verify_read:
                with smbclient.scandir(root, **options) as entries:
                    for _ in entries:
                        pass
                with smbclient.open_file(final, mode="rb", **options) as source:
                    json.load(source)
        finally:
            if created:
                with suppress(SMBException, OSError):
                    smbclient.remove(temporary, **options)


def list_smb_batches(folder: str, username: str, password: str) -> list[str]:
    with _access(folder, username, password) as (root, options):
        with smbclient.scandir(root, search_pattern="ruuvihub-*.json", **options) as entries:
            return [entry.name for entry in entries if entry.is_file(follow_symlinks=False) and not entry.is_symlink()]


def read_smb_batch(folder: str, name: str, username: str, password: str, limit: int) -> bytes:
    # Callers filter batch names; enforce containment again at the I/O boundary.
    if not name or ntpath.basename(name) != name or name in (".", "..") or "/" in name or ":" in name or "\x00" in name:
        raise ValueError("Invalid SMB batch name.")
    with _access(folder, username, password) as (root, options):
        path = ntpath.join(root, name)
        info = smbclient.stat(path, follow_symlinks=False, **options)
        if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("SMB batches must be regular files.")
        with smbclient.open_file(path, mode="rb", **options) as source:
            return source.read(limit + 1)
