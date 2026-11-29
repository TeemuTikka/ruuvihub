"""External uploads and optional additive sync for RuuviHub readings.

HTTP is upload-only. Azure Blob and OS-accessible network folders exchange
immutable JSON batches while every collector keeps its own local SQLite.
Blocking I/O runs outside the event loop. Enabled uploads without a valid
destination fail without acknowledging the local queue.
"""

import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from dataclasses import replace
from email.utils import format_datetime
from functools import partial
from typing import Optional
from urllib.parse import parse_qs, urlsplit, urlunsplit
from uuid import uuid4

import requests

from external_storage import destination_key, list_batches, read_batch, read_blob_bytes, write_batch
from settings import Settings, SettingsStore, UPLOAD_DESTINATIONS

logger = logging.getLogger(__name__)


def validate_azure_blob_container_url(url: str) -> None:
    """Accept a container SAS URL, without putting its secret in errors."""
    try:
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        valid = (
            parts.scheme == "https" and parts.hostname
            and parts.hostname.endswith((".blob.core.windows.net", ".blob.core.usgovcloudapi.net", ".blob.core.chinacloudapi.cn"))
            and not parts.username and not parts.password and not parts.fragment
            and len(parts.path.strip("/").split("/")) == 1
            and bool(parts.path.strip("/"))
            and bool(query.get("sig")) and query.get("sr") == ["c"]
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Enter an HTTPS Azure Blob container SAS URL (container scope), including its SAS token.")


class Uploader:
    """Upload readings to a configured cloud endpoint."""

    def __init__(self, settings_store: SettingsStore) -> None:
        self._settings_store = settings_store

    async def upload(self, records: list[dict]) -> bool:
        """Upload records to cloud or log them when no endpoint is configured."""
        if not records:
            logger.debug("Nothing to upload")
            return True

        settings = await self._settings_store.get()
        if settings.cloud_upload_destination == "network_share":
            try:
                await asyncio.to_thread(write_batch, settings.network_share_path, records,
                                        username=settings.network_share_username, password=settings.network_share_password)
            except (OSError, ValueError) as exc:
                logger.error("Network folder upload failed: %s", self._format_error_message(exc))
                return False
            logger.info("Network folder upload successful (%d record(s))", len(records))
            return True
        if settings.cloud_upload_destination == "azure_blob":
            try:
                response = await self._put_blob(settings.azure_blob_container_url.strip(), records)
                response.raise_for_status()
            except (requests.RequestException, ValueError) as exc:
                logger.error("Azure Blob upload failed: %s", self._format_error_message(exc))
                return False
            logger.info("Azure Blob upload successful: %s (%d record(s))", response.status_code, len(records))
            return True
        endpoint = settings.cloud_endpoint_url.strip()
        if not endpoint:
            if settings.cloud_upload_enabled:
                logger.error(
                    "Cloud upload is enabled but no endpoint is configured – "
                    "refusing to report success for %d pending record(s)",
                    len(records),
                )
                return False
            payload = json.dumps(records, indent=2, default=str)
            logger.info(
                "UPLOAD STUB – would POST %d record(s):\n%s", len(records), payload
            )
            return True

        try:
            response = await self._post(endpoint, records, self._build_headers(settings))
            response.raise_for_status()
        except requests.RequestException as exc:
            logger.error("Upload failed: %s", self._format_error_message(exc))
            return False

        logger.info(
            "Upload successful: %s (%d record(s))", response.status_code, len(records)
        )
        return True

    async def test_upload(
        self,
        endpoint_url: Optional[str] = None,
        auth_header_name: Optional[str] = None,
        auth_header_value: Optional[str] = None,
        destination: Optional[str] = None,
        azure_blob_container_url: Optional[str] = None,
        network_share_path: Optional[str] = None,
        network_share_username: Optional[str] = None,
        network_share_password: Optional[str] = None,
        external_sync_enabled: Optional[bool] = None,
    ) -> tuple[bool, str]:
        """Send a synthetic test payload to validate endpoint connectivity.

        Accepts optional transient overrides so the Config page's "Test
        connection" button can validate candidate values *before* they are
        saved, without ever persisting an unverified (possibly broken)
        endpoint/credential to disk -- if cloud upload were already
        enabled, persisting first would let the background upload loop
        immediately send real pending readings to an unverified endpoint,
        and a failed test would silently clobber a previously working
        configuration.
        """
        settings = await self._settings_store.get()
        selected = destination if destination is not None else settings.cloud_upload_destination
        if selected not in UPLOAD_DESTINATIONS:
            return False, "Select a supported upload destination."
        sync = settings.external_sync_enabled if external_sync_enabled is None else external_sync_enabled
        if selected == "http" and sync:
            return False, "Two-way sync is available for Azure Blob Storage and network folders."
        if selected == "network_share":
            folder = settings.network_share_path if network_share_path is None else network_share_path
            username = settings.network_share_username if network_share_username is None else network_share_username.strip()
            password = settings.network_share_password if network_share_password is None else network_share_password
            try:
                await asyncio.to_thread(write_batch, folder, [{"test": True}], test=True, verify_read=sync,
                                        username=username, password=password)
            except (OSError, ValueError) as exc:
                return False, self._format_error_message(exc)
            return True, "Success — test JSON file created in the network folder."
        if selected == "azure_blob":
            container = azure_blob_container_url if azure_blob_container_url is not None else settings.azure_blob_container_url
            payload = [{"mac": "TEST", "timestamp": datetime.now(timezone.utc).isoformat(), "test": True}]
            try:
                response = await self._put_blob(container.strip(), payload, test=True)
                response.raise_for_status()
                if sync:
                    candidate = replace(settings, cloud_upload_destination=selected, azure_blob_container_url=container)
                    await asyncio.to_thread(list_batches, candidate)
                    await asyncio.to_thread(read_blob_bytes, container, response._ruuvihub_blob_name)
            except (requests.RequestException, ValueError) as exc:
                return False, self._format_error_message(exc)
            return True, f"Success ({response.status_code}) — test JSON blob created in the container."
        endpoint = (endpoint_url if endpoint_url is not None else settings.cloud_endpoint_url).strip()
        if not endpoint:
            return False, "No cloud endpoint configured"

        header_name = (
            auth_header_name if auth_header_name is not None else settings.cloud_auth_header_name
        ).strip()
        header_value = (
            auth_header_value if auth_header_value is not None else settings.cloud_auth_header_value
        )
        headers = {header_name: header_value} if header_name else {}

        record = [
            {
                "mac": "TEST",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "test": True,
            }
        ]
        try:
            response = await self._post(endpoint, record, headers)
            response.raise_for_status()
        except requests.RequestException as exc:
            return False, self._format_error_message(exc)

        return True, f"Success ({response.status_code})"

    async def prepare_sync(self, storage) -> None:
        settings = await self._settings_store.get()
        if settings.external_sync_enabled and settings.cloud_upload_destination in ("azure_blob", "network_share"):
            if settings.cloud_upload_destination == "azure_blob":
                validate_azure_blob_container_url(settings.azure_blob_container_url.strip())
            destination = await asyncio.to_thread(destination_key, settings)
            await storage.prepare_sync_destination(destination)

    async def sync(self, storage) -> int:
        """Download unseen immutable batches; never mirror external deletions."""
        settings = await self._settings_store.get()
        if not settings.external_sync_enabled:
            return 0
        if settings.cloud_upload_destination not in ("azure_blob", "network_share"):
            logger.error("Two-way sync requires Azure Blob Storage or a network folder")
            return 0
        imported = 0
        try:
            if settings.cloud_upload_destination == "azure_blob":
                validate_azure_blob_container_url(settings.azure_blob_container_url.strip())
            destination = await asyncio.to_thread(destination_key, settings)
            marker = ""
            seen_markers = set()
            while True:
                names, next_marker = await asyncio.to_thread(list_batches, settings, marker)
                for name in names:
                    if await storage.has_imported_batch(destination, name):
                        continue
                    try:
                        records = await asyncio.to_thread(read_batch, settings, name)
                        imported += await storage.import_batch(destination, name, records, settings.db_retention_days)
                    except (OSError, ValueError, requests.RequestException) as exc:
                        logger.error("External batch %s import failed: %s", name, self._format_error_message(exc))
                if not next_marker:
                    break
                if next_marker in seen_markers:
                    raise ValueError("External storage repeated a listing marker.")
                seen_markers.add(next_marker)
                marker = next_marker
        except (OSError, ValueError, requests.RequestException) as exc:
            logger.error("External sync failed: %s", self._format_error_message(exc))
        if imported:
            logger.info("External sync imported %d missing reading(s)", imported)
        return imported

    async def _post(
        self, url: str, payload: list[dict], headers: dict[str, str]
    ) -> requests.Response:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            None,
            partial(requests.post, url, json=payload, headers=headers, timeout=10),
        )

    async def _put_blob(self, container: str, payload: list[dict], test: bool = False) -> requests.Response:
        validate_azure_blob_container_url(container)
        now = datetime.now(timezone.utc)
        name = f"ruuvihub-{'test-' if test else ''}{now:%Y%m%dT%H%M%S%fZ}-{uuid4().hex}.json"
        parts = urlsplit(container)
        url = urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/") + "/" + name, parts.query, ""))
        headers = {
            "x-ms-blob-type": "BlockBlob",
            "x-ms-version": "2026-02-06",
            "x-ms-date": format_datetime(now, usegmt=True),
            "Content-Type": "application/json",
            "If-None-Match": "*",
        }
        response = await asyncio.get_running_loop().run_in_executor(
            None, partial(requests.put, url, json=payload, headers=headers, timeout=30, allow_redirects=False),
        )
        response.raise_for_status()
        if response.status_code != 201:
            raise requests.RequestException("Azure did not confirm blob creation.", response=response)
        response._ruuvihub_blob_name = name
        return response

    @staticmethod
    def _build_headers(settings: Settings) -> dict[str, str]:
        header_name = settings.cloud_auth_header_name.strip()
        if not header_name:
            return {}
        return {header_name: settings.cloud_auth_header_value}

    @staticmethod
    def _format_error_message(exc: Exception) -> str:
        response = getattr(exc, "response", None)
        if response is not None:
            code = response.headers.get("x-ms-error-code", "")
            message = f"HTTP {response.status_code}" + (f" ({code})" if code else "")
            if code == "AuthorizationPermissionMismatch":
                message += ". Check SAS permissions and the SAS creator's Azure data access."
            return message[:200]
        message = str(exc).strip() or exc.__class__.__name__
        # requests exceptions include request URLs. Never expose SAS tokens
        # or URL credentials in either the UI test result or persisted logs.
        message = re.sub(r"https?://[^\s]+", "[upload URL]", message)
        # urllib3 sometimes reports only the relative path/query rather
        # than an absolute URL in connection and timeout errors.
        message = re.sub(r"(?i)(\bsig=)[^&\s'\"()]+", r"\1[redacted]", message)
        return message[:200]
