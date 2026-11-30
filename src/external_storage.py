"""Immutable JSON batch files shared by independent RuuviHub installations."""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import quote, urlencode, urlsplit, urlunsplit
from uuid import uuid4
from xml.etree import ElementTree

import requests

from smb_storage import validate_smb_path, write_smb_batch, list_smb_batches, read_smb_batch

MAX_BATCH_BYTES = 16 * 1024 * 1024
MAX_BATCH_RECORDS = 10_000


def is_reading_batch(name: str) -> bool:
    return bool(re.fullmatch(r"ruuvihub-[A-Za-z0-9_-]+\.json", name)) and not name.startswith("ruuvihub-test-")


def validate_share_path(value: str) -> Path:
    """Validate administrator configuration without accessing the filesystem."""
    path = Path(value)
    if not value.strip() or not path.is_absolute() or "\x00" in value:
        raise ValueError("Use an absolute network folder path accessible to the app account.")
    if path.drive.startswith("\\\\"):
        try:
            validate_smb_path(value)
        except ValueError:
            raise ValueError("Use a UNC folder path containing both server and share names.") from None
    return path


def share_directory(value: str) -> Path:
    """Open the filesystem boundary only for transfer/connection operations."""
    path = validate_share_path(value)
    if not path.is_dir():
        raise ValueError("Use an existing absolute network folder path accessible to the app account.")
    return path


def write_batch(folder: str, records: list[dict], *, test: bool = False, verify_read: bool = False,
                username: str = "", password: str = "") -> None:
    if username:
        write_smb_batch(folder, records, username, password, test=test, verify_read=verify_read)
        return
    directory = share_directory(folder)
    name = f"ruuvihub-{'test-' if test else ''}{uuid4().hex}.json"
    temporary = directory / ("." + name + ".tmp")
    try:
        with temporary.open("xb") as output:
            output.write(json.dumps(records, default=str, allow_nan=False).encode("utf-8"))
            output.flush()
            os.fsync(output.fileno())
        temporary.replace(directory / name)
        if verify_read:
            # Connection tests must check the read/list permissions sync needs.
            with os.scandir(directory) as entries:
                for _ in entries:
                    pass
            with (directory / name).open("rb") as source:
                json.load(source)
    finally:
        temporary.unlink(missing_ok=True)


def destination_key(settings) -> str:
    if settings.cloud_upload_destination == "network_share":
        if settings.network_share_username:
            location = str(validate_smb_path(settings.network_share_path)).casefold()
        else:
            location = str(share_directory(settings.network_share_path).resolve())
    else:
        parts = urlsplit(settings.azure_blob_container_url.strip())
        location = urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))
    return hashlib.sha256(location.encode("utf-8")).hexdigest()


def _blob_url(container: str, name: str = "", **query) -> str:
    parts = urlsplit(container.strip())
    path = parts.path.rstrip("/") + ("/" + quote(name, safe="") if name else "")
    parameters = parts.query + ("&" + urlencode(query) if query else "")
    return urlunsplit((parts.scheme, parts.netloc, path, parameters, ""))


def _get_bytes(url: str, limit: int = MAX_BATCH_BYTES) -> bytes:
    with requests.get(url, timeout=30, allow_redirects=False, stream=True,
                      headers={"x-ms-version": "2026-02-06"}) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("External storage did not confirm a successful download.")
        chunks = bytearray()
        for chunk in response.iter_content(64 * 1024):
            chunks.extend(chunk)
            if len(chunks) > limit:
                raise ValueError("External batch exceeds the download size limit.")
        return bytes(chunks)


def read_blob_bytes(container: str, name: str) -> bytes:
    return _get_bytes(_blob_url(container, name))


def _regular_batch_file(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def list_batches(settings, marker: str = "") -> tuple[list[str], str]:
    if settings.cloud_upload_destination == "network_share":
        if settings.network_share_username:
            names = list_smb_batches(settings.network_share_path, settings.network_share_username, settings.network_share_password)
            return sorted(name for name in names if is_reading_batch(name)), ""
        directory = share_directory(settings.network_share_path)
        names = []
        for path in directory.iterdir():
            if not is_reading_batch(path.name):
                continue
            try:
                if _regular_batch_file(path.lstat()):
                    names.append(path.name)
            except FileNotFoundError:
                continue  # A concurrent collector may have removed an entry.
        return sorted(names), ""
    document = _get_bytes(_blob_url(settings.azure_blob_container_url,
        restype="container", comp="list", prefix="ruuvihub-", maxresults=1000, marker=marker))
    if b"<!DOCTYPE" in document.upper() or b"<!ENTITY" in document.upper():
        raise ValueError("Invalid external batch listing.")
    try:
        root = ElementTree.fromstring(document)
    except ElementTree.ParseError:
        raise ValueError("Invalid external batch listing.") from None
    names = [node.text for node in root.findall("./Blobs/Blob/Name") if node.text and is_reading_batch(node.text)]
    return names, root.findtext("NextMarker") or ""


def read_batch(settings, name: str) -> list[dict]:
    if not is_reading_batch(name):
        raise ValueError("Invalid external batch name.")
    if settings.cloud_upload_destination == "network_share":
        if settings.network_share_username:
            content = read_smb_batch(settings.network_share_path, name, settings.network_share_username,
                                     settings.network_share_password, MAX_BATCH_BYTES)
        else:
            path = share_directory(settings.network_share_path) / name
            expected = path.lstat()
            if not _regular_batch_file(expected):
                raise ValueError("External batches must be regular files.")
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(path, flags), "rb") as source:
                opened = os.fstat(source.fileno())
                if not _regular_batch_file(opened) or not os.path.samestat(expected, opened):
                    raise ValueError("External batch changed while opening it.")
                content = source.read(MAX_BATCH_BYTES + 1)
    else:
        content = read_blob_bytes(settings.azure_blob_container_url, name)
    if len(content) > MAX_BATCH_BYTES:
        raise ValueError("External batch exceeds the download size limit.")
    records = json.loads(content)
    if not isinstance(records, list) or len(records) > MAX_BATCH_RECORDS:
        raise ValueError("External batch must be a JSON array of at most 10000 readings.")
    return records
