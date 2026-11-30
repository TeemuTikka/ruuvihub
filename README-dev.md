# RuuviHub – Developer Guide

This guide covers how the codebase is organized, what each module/class
is responsible for, the runtime architecture, and how to develop/debug
RuuviHub locally — including with no real BLE hardware at all.

For installing/running the app, see [README.md](README.md),
[README-windows.md](README-windows.md), or [README-pi.md](README-pi.md).

---

## Start here: first code change

This path is for a first contribution, whether you write the code yourself
or work with an AI coding agent. Start in the repository root, the folder
that contains `src/`, `tests/`, and `requirements.txt`.

1. Read the task and agree on what a finished change should do. For a
   GitHub issue, use its description and acceptance criteria as the scope.
2. Create and activate a virtual environment, then install the test
   requirements. This file includes both runtime and test dependencies:

   ```bash
   python -m venv .venv
   # Windows PowerShell: .venv\Scripts\Activate.ps1
   # macOS/Linux:        source .venv/bin/activate
   python -m pip install -r tests/requirements.txt
   ```

3. Make a small change and add or update tests for the behavior. Most tests
   use mocks and need no RuuviTag or Bluetooth adapter.
4. Run the hardware-free test suite from the repository root:

   ```bash
   python -m pytest tests/ -q --ignore=tests/test_connection.py
   ```

5. Review `git diff`, fix any failures, and summarize the change and test
   result. Run `python -m pytest tests/test_connection.py -q` only when a
   Bluetooth adapter and a RuuviTag are available; that test uses real
   hardware.

`pyproject.toml` is the dependency source of truth and `uv.lock` pins the
resolved versions. `requirements.txt` and `tests/requirements.txt` are
generated, hash-verified exports for pip-based installs. Install the pinned
uv version and regenerate them from the repository root after changing
dependencies:

```bash
python -m pip install uv==0.13.9
python -m uv lock
python -m uv export --locked --no-emit-project --no-default-groups --no-dev -o requirements.txt
python -m uv export --locked --no-emit-project --no-default-groups --group test -o tests/requirements.txt
```

For Windows-specific setup and troubleshooting, see
[README-windows.md](README-windows.md). For how the application is put
together, continue with the architecture and module reference below.

## Using AI coding agents

Use the same contribution process with any assistant: provide the issue or
task, ask it to inspect the relevant code and tests, then review its diff
and run the checks above. Keep secrets, `settings.local.json`, database
files, and private sensor data out of prompts and generated commits.

| Tool | Repository setup |
|---|---|
| GitHub Copilot | Open this repository in VS Code, enable Copilot, and use Copilot Chat. Repository guidance is in [`.github/copilot-instructions.md`](.github/copilot-instructions.md). |
| OpenAI Codex CLI | Install and sign in to Codex CLI, open a terminal at the repository root, then run `codex`. Codex CLI automatically loads this repository's [`AGENTS.md`](AGENTS.md); see the [official AGENTS.md guidance](https://developers.openai.com/api/docs/guides/latest-model#using-agents-md). |
| Other coding agents | Open the repository root as the workspace and provide this guide, the relevant issue, and the test command. The project has no provider-specific setup requirement for other agents. |

Workspace-specific guidance in [`.github/instructions/`](.github/instructions/)
covers settings, web administration/security, and sensor data. The on-demand
skills in [`.agents/skills/`](.agents/skills/) include Pi deployment and
dashboard validation workflows. Automatic discovery and file-scoped
instructions depend on the agent/tool; provide these files as context
explicitly when the tool does not load them.

For example, give your agent a bounded task and a way to check its work:

```text
Implement <GitHub issue URL> in this repository. Read AGENTS.md and
README-dev.md, inspect the relevant code and tests, make the smallest
complete change, run the documented hardware-free tests, and summarize
the result and any remaining uncertainty.
```

Agents can run the app from the repository root with `python src/main.py`.
This starts scanning, so live sensor readings require a supported Bluetooth
adapter and nearby tags. For routine code work, prefer the mocked tests;
see [Developing without any BLE hardware](#developing-without-any-ble-hardware-at-all).

## VS Code

The checked-in `.vscode` folder provides Python test discovery and debug
launch configurations:

1. Install the Microsoft Python extension and open the repository root in
   VS Code.
2. Create the `.venv` and install dependencies using the commands above.
3. Open the Command Palette and choose **Python: Select Interpreter**;
   select `.venv` (`.venv\Scripts\python.exe` on Windows,
   `.venv/bin/python` on macOS/Linux).
4. Use **Run and Debug** and select **RuuviHub: Demo dashboard (F5)**,
   then press **F5**. VS Code opens `http://localhost:8080` when the server
   is ready. Three dummy sensors have 24 hours of seeded chart history;
   one is deliberately stale. The synthetic readings and scan cadence are
   both five minutes, so trend lines reflect continuous demo history.
   The demo binds only to `127.0.0.1`, uses
   temporary settings/data that are removed when it stops normally, and
   starts no scanning, backfill, or cloud-upload loops. Each launch starts
   fresh and leaves your regular settings/database untouched.
   The demo reads only the datetime display preference from the project's
   `config.json`; its sensor data and other settings remain disposable.
   To debug with real sensors and your regular settings, select
   **RuuviHub: Real sensors + Browser**, which launches `src/main.py`
   with HTTPS disabled for local use. VS Code remembers the last selected
   launch configuration. Before either app launch, the **Install Python
   dependencies** task creates `.venv` if needed and installs runtime
   dependencies there. Both launches explicitly use that environment,
   even if VS Code previously selected another interpreter. The task
   requires `python3` on macOS/Linux or `python` on Windows to start the
   setup script, and an installed Python 3.11+ for the app. It checks that
   `.venv` actually runs and has pip. If the environment is broken (for
   example, after a Homebrew Python upgrade), it preserves it in an ignored
   `.venv.broken-*` folder and creates a fresh environment using a working
   Python 3.11+. On Windows it also checks the `py -3` launcher; on macOS it
   checks the standard Homebrew paths even when they are missing from PATH.
   Old `.venv.broken-*` folders can be deleted after a successful launch. The task
   is also available through **Terminal → Run Task**.
5. Open the Testing view to discover and run pytest tests. The workspace
   settings exclude `tests/test_connection.py`, which requires real BLE
   hardware. Install `tests/requirements.txt` first if pytest reports a
   missing test dependency.

The terminal route also works in VS Code: run `python scripts/run_demo.py`
for dummy data (optionally `--port 8081`), `python src/main.py` for real
sensors, or the pytest command in the first-code-change section. On
first app startup, the ignored `settings.local.json` and `ruuvi_data.db`
files are created in the repository root.

## 1. Architecture: four independent asyncio tasks

`src/main.py`'s `main()` starts four coroutines with
`asyncio.gather(..., return_exceptions=True)`:

| Task | Function | What it does |
|---|---|---|
| Scan | `scan_loop` | Every `scan_interval_seconds`, scans for tags (`scanner.scan`) and stores readings (`Storage.add`). |
| Upload | `upload_loop` | Every `upload_interval_seconds`, if `cloud_upload_enabled` is on, uploads pending readings (`Uploader.upload`), optionally imports external batches (`Uploader.sync`), and prunes old DB rows (`Storage.prune`). |
| History backfill | `history_backfill_loop` | On by default (startup pass). If `history_backfill_enabled`, pulls each known tag's on-device GATT history log (`history_backfill.run_backfill_for_known_tags`) to fill gaps, on startup and/or on an interval. |
| Web | `web_server_loop` | Runs the embedded FastAPI app (`web.app.run_web_server`), which starts one or two uvicorn `Server.serve()` coroutines (HTTPS + an optional plain-HTTP redirect, see `src/web/app.py` below). |

`src/external_storage.py` handles immutable JSON batches in an OS-accessible
network folder or Azure Blob container. Each collector retains its own local
SQLite database. `Storage` fingerprints readings for import deduplication,
records imported batch names transactionally, and updates its dashboard cache
after each successful import. Imported rows start acknowledged to prevent
upload/download loops. A durable destination marker queues existing local
history once when enabling sync to a new destination. These additive schema
changes preserve compatibility with older releases' named-column inserts.
Sync supports Azure listing pagination and bounded downloads; generic HTTP
endpoints remain upload-only. See [upload destinations](README.md#upload-destinations)
for permissions and retention semantics.
OS-folder imports use non-following file metadata and reject Windows reparse
files. The opened descriptor must match the inspected regular file before
any contents are read. Direct SMB paths require both server and share names.
Saving a network-folder setting validates its absolute-path syntax without
filesystem access. Availability checks and file access happen only during
transfer or an authenticated connection test, so offline shares do not
prevent saving or disabling uploads.
`src/smb_storage.py` provides direct credential-based UNC access using the
locked `smbprotocol` dependency on Windows and Pi. Each operation uses its
own SMB3-encrypted connection cache and supplies credentials to every request;
connection tests cannot replace a concurrent transfer's session. SMB errors
are converted to generic messages before reaching logs/UI. Blank usernames
retain the existing OS-folder backend. Credentials live only in local settings,
never in uploaded batches or sync destination identities.

Uninstall helpers run after stopping the service/task. `scripts/uninstall_data.py`
removes the selected local data directory and specifically configured database,
log and TLS files, including SQLite sidecars. It never recursively deletes a
directory taken from a settings field or deletes uploaded archives. Pi runs
this helper as the service user. Windows bundles it with the installer;
the Inno uninstaller offers preservation or explicit permanent removal.
Cleanup preserves the configured upload folder even when nested in local
data, and skips mount points, Linux bind mounts and Windows junctions.
Known data/backup roots inside the upload folder are also preserved; explicit
UNC file/tree targets are excluded before filesystem access.
Ancestors needed to retain those folders remain on disk. The privileged
Pi step only removes empty data directories after the service-user cleanup;
it never recursively deletes `shared/`.
Individually configured database/log/TLS files and SQLite sidecars obey those
same boundaries, including mounted or junction ancestors outside the data root.

**Crash isolation** is deliberate and layered:
- Each task's loop body is wrapped in its own `try/except Exception:
  logger.exception(...)` so an unexpected bug in one iteration is
  logged and the loop just retries next cycle instead of dying.
- `asyncio.gather(..., return_exceptions=True)` in `main()` is
  defense-in-depth: even if something escapes a loop's own try/except
  (e.g. a bug inside the except block itself), it can't cancel or crash
  the sibling tasks. `main()` logs any such escaped exception afterwards.
- `web_server_loop` additionally retries the whole web server after a
  5s delay if it ever exits, since a long-lived server task exiting is
  itself unexpected.

**Live config reload:** `scan_loop`/`upload_loop` call
`await settings_store.get()` at the top of every iteration instead of
using a config snapshot captured once at startup, so changes made from
the Config page (intervals, tag whitelist, retention,
`max_entries_per_tag`, `cloud_upload_enabled`, ...) take effect on the
next cycle with no restart. The two exceptions are `db_path` and
`log_path`, which are only read once at startup — changing where the
SQLite file or log file lives requires fully re-initializing `Storage`
or reconfiguring logging handlers, which is out of scope for live
reload (see `Storage.set_max_entries_per_tag` below for the one thing
that *is* live-resized without a restart).

**File logging:** `main.py` configures a `TimedRotatingFileHandler` (via
`configure_file_logging()`) in addition to the stdout handler set up at
import time, once `Settings.log_path` is known (default:
`logs/ruuvihub.log` next to `main.py`; rotates at midnight local time,
14 daily files kept). This runs after `SettingsStore()` bootstraps, so
the very first bootstrap log line only reaches stdout — every log line
from then on goes to both. Before attaching the handler, `main()` also
runs `_migrate_log_path_to_logs_subfolder()`, an idempotent startup
migration: if an existing `settings.local.json` has `log_path` pointing
directly at a flat file (installs from before the `logs/` folder
existed), it moves that file (and any already-rotated siblings) into a
sibling `logs/` folder and repoints `log_path` there. This runs at
application startup rather than as a shell migration step in
`scripts/update.sh` specifically so it takes effect during the very
update that introduces `logs/`, not just the one after (a shell-side
migration would rely on the previous release's already-installed
`update.sh`, which doesn't have the new logic yet).

**BLE radio serialization:** `scan_loop` (passive advertisement
scanning) and `history_backfill_loop` (GATT connection-based history
pulls) share a single `asyncio.Lock` (`ble_lock`, created in `main()`)
because scanning and GATT connections use the same BLE radio.
`scan_loop` **skips** its scan
for a cycle if the lock is already held, otherwise it holds `ble_lock`
for the *entire* scan call (not just the pre-check) so a backfill pass
can never start mid-scan; `history_backfill_loop` **waits** for the lock
instead of skipping, since scans are quick and backfill runs far less
often.

---

## 2. Module & class reference

### `src/config.py` — `Config`, `load_config()`
Loads `config.json`. Only used once, by `SettingsStore`, to bootstrap
`settings.local.json` on a fresh install (see next section) — nothing
else in the app reads `config.json` directly.

### `src/settings.py` — `Settings`, `SettingsStore`
The live runtime settings store, backed by `settings.local.json`
(git-ignored).

- **`Settings`** — a dataclass with every editable field: scan/upload
  intervals & timeout, `tag_addresses`, `max_entries_per_tag`,
  `db_path` and `log_path` (both stored but excluded from live edits —
  see above), `db_retention_days`, cloud upload fields
  (`cloud_upload_enabled`, `cloud_upload_destination`, `cloud_endpoint_url`,
  `azure_blob_container_url`, `cloud_auth_header_name`,
  `cloud_auth_header_value`), `dashboard_refresh_seconds`,
  `dashboard_show_storage_info`, `dashboard_visible_metrics`,
  `dashboard_hidden_tags`, `dashboard_change_hours`, `tag_names`
  (MAC → friendly name), file-only `datetime_format` (`fi` by default,
  or `iso`, both 24-hour), history backfill fields
  (`history_backfill_enabled`, `history_backfill_on_startup`,
  `history_backfill_periodic`, `history_backfill_interval_seconds`,
  `history_backfill_failure_limit_enabled`, `history_backfill_failure_threshold`,
  `history_backfill_failure_exempt_tags`, `history_backfill_disabled_tags`),
  HTTPS fields (`https_enabled`, `https_port`, `tls_cert_path`/
  `tls_key_path` — file-only like `db_path`/`log_path`,
  `https_redirect_http`), and the account/session fields (`ui_username`,
  `ui_password_hash`, `session_secret`).
- **`SettingsStore`** — async-safe (`asyncio.Lock`) load/update wrapper:
  - `get()` / `get_sync()` return an independent copy
    (`dataclasses.replace`) so callers can't mutate internal state.
  - `update(**fields)` persists to disk atomically (temp file + `os.replace`)
    and updates the in-memory copy immediately; unknown field names are
    logged and ignored rather than raising, since web form submissions
    are loosely validated.
    The temporary file is created with owner-only permissions before any
    secrets are written on POSIX; failed writes remove the temporary file
    and preserve the previous on-disk settings. On Windows, access follows
    the parent folder's ACL, so use a folder restricted to your account.
  - On construction: if `settings.local.json` exists and parses, it's
    used as-is (**never** overwritten by `config.json` afterwards). If
    it's missing, a fresh `Settings` is bootstrapped from `config.json`
    + a freshly generated `session_secret` + the default admin account.
    A corrupt existing file is backed up and startup fails closed with
    `SettingsCorruptError`; restore a good backup or explicitly remove
    the file to reset it. Corruption never silently resets the admin login.
- **`hash_password()` / `verify_password()`** — stdlib
  `hashlib.pbkdf2_hmac("sha256", ..., 260_000 iterations)` with a random
  16-byte salt, stored as `"<salt_hex>$<digest_hex>"`. No external
  dependency (no bcrypt/passlib).
- **`DEFAULT_UI_USERNAME` / `DEFAULT_UI_PASSWORD`** — `"admin"` /
  `"ruuvihub"`, the documented first-run credentials.

### `src/storage.py` — `Storage`
Two views over the data, plus a third for full history:

- **`_data`** — a bounded in-memory ring buffer per tag (`deque(maxlen=
  max_entries_per_tag)`), used by `get_all()`/`get_by_mac()` for fast
  reads. `get_latest_readings()` returns one entry per sorted buffer
  under the cache lock, so dashboard reads scale with tag count rather
  than the number of buffered readings. Backfill, tied timestamps,
  startup loading, and resizing retain measurement-time ordering.
- **Pending uploads** — SQLite rows with `uploaded = 0`, read in batches
  of at most 10,000. `get_pending()` returns a list-compatible payload with
  private row IDs; `clear_pending(batch)` acknowledges exactly those IDs.
  Pending readings and acknowledgements survive restarts. Delivery is at
  least once: a crash after remote acceptance but before acknowledgement
  can resend a batch. Legacy databases have no upload status, so migration
  queues existing history once, potentially resending previously uploaded
  readings. Configured history retention also applies to pending readings.

- **`get_history(mac, since=None, until=None, limit=None)`** — queries
  the full on-disk SQLite history directly for one tag (bypasses the
  bounded ring buffer entirely), used by the sensor history page/API and
  CSV export.
- **`get_weather_summaries(...)`** — computes exact numeric temperature minima
  and maxima over the rolling window, independently of the cache and sampling.
  It samples at most 60 trend records per tag using the existing gap-aware
  chart query. Extrema and chart selection share one connection/read snapshot
  and executor call. Query work still grows with the selected history.
  `get_temperature_summaries(...)` remains a legacy helper for day/night and
  nearest-time comparisons; dashboard cards use the rolling summaries.
- **`get_chart_history(...)`** — samples at most 500 records by default.
  SQL detects gaps over the complete selected range, groups gap counts
  into sampling buckets, and computes cumulative segment counters over
  those buckets. It retrieves JSON payloads for selected IDs afterward.
  Count and selection share a read transaction. Query work still grows
  with selected history; output bounds do not bound SQLite working memory.
- **`set_max_entries_per_tag(new_max)`** — the one live-editable storage
  setting that needs more than re-reading a value: it recreates each
  tag's deque with the new `maxlen`, preserving the newest readings.
  Called once per `scan_loop` iteration (a no-op if unchanged).
- **`prune(retention_days=None)`** — deletes DB rows older than the
  retention window. Accepts a live override so `upload_loop` can pass
  the current setting each cycle without reconstructing `Storage`.
- All SQLite calls (`_save_record`, `_prune_db`, `_get_history_sync`,
  `_load_from_db`) are synchronous and run via
  `loop.run_in_executor(None, ...)` so they never block the event loop.
  Each transaction explicitly closes its connection on success or failure;
  cleanup does not rely on garbage collection. This also lets Windows
  remove the disposable demo database when the server stops.

### `src/scanner.py` — `scan(config)`
Wraps `ruuvitag_sensor.RuuviTagSensor.get_data_for_sensors_async()`.
Takes any object with `.tag_addresses` and `.scan_timeout_seconds`
(duck-typed — both `Config` and `Settings` satisfy this, which is how
`scan_loop` passes a live `Settings` snapshot straight through without
scanner.py needing to import `settings.py` at all).

### `src/history_backfill.py` — GATT history backfill
Enabled by default (startup pass only; periodic backfill remains opt-in). Wraps
`tag_history.download_history()` with a per-tag timeout controlled by
`history_backfill_timeout_seconds` (120s by default), so one unreachable
tag cannot stall a whole cycle indefinitely:

- **`merge_history_entries(entries)`** — the GATT log yields one entry
  per measurement type (temperature *or* humidity *or* pressure) with
  its own Unix timestamp; the transport does not merge these itself, and
  timestamps for "the same" sample aren't guaranteed to be identical.
  This sorts entries by timestamp and greedily groups each one into the
  current group if it's within ~10s of that group's starting timestamp
  and doesn't repeat a measurement type already in the group, converting
  the group to an ISO-8601 UTC timestamp — same shape as a live scan row
  (minus battery/RSSI/acceleration, which the GATT log doesn't carry).
  Grouping by proximity (rather than independently rounding each entry to
  a fixed-width bucket) avoids splitting close entries that straddle a
  bucket boundary.
- **`backfill_tag(mac, since)`** — pulls + merges history for one tag,
  converting compact advertisement sensor IDs to colon-separated Bluetooth addresses
  for the connection while retaining the original ID in stored records,
  filtered to strictly after `since` (dedup against already-stored
  data). Raises `BackfillError` on any failure (BLE error, firmware
  < 3.30.0, timeout) rather than swallowing it, so the caller can count
  consecutive failures.
- **`initialize_pre_scan_backfill_cursors(settings, storage)`** — called
  once at process startup, *before* `scan_loop` runs its first
  iteration, to seed each known tag's persisted backfill cursor
  (`Storage.get_backfill_cursor`/`set_backfill_cursor`) from its current
  latest live-scan reading. This cursor is deliberately separate from
  "latest live-scan reading": if backfill used the live value directly,
  a single live advertisement received right after BLE connectivity
  resumes would make the just-ended outage gap invisible to backfill
  (scanning and backfill run independently). The cursor only ever
  advances when a backfill pass for that tag actually completes.
- **`run_backfill_for_known_tags(settings, storage, settings_store)`** —
  returns and logs counts of successful, failed and disabled tags and
  recovered records. The manual sync status displays these counts, including
  when no tags synced, and reports unexpected errors explicitly. Both sync
  paths read settings after acquiring the BLE lock. This function
  orchestrates a full pass: builds the eligible tag list (whitelist or
  `storage.known_macs()`, excluding tags suspended by the active failure limit), processes tags
  sequentially (GATT connections are exclusive on a single BLE radio
  anyway) using each tag's backfill cursor (falling back to its latest
  live-scan reading if no cursor is recorded yet) as the GATT range's
  lower bound, and auto-disables a tag (persisted via
  `SettingsStore.record_backfill_result`) after
  `history_backfill_failure_threshold` consecutive failures. Success resets
  the persisted count. Turning off the limit or exempting a tag clears the
  affected suspension and count. The manual pass instead requests a rolling 10-day
  range and advances an existing cursor only if the range covered it.
  Failed transfers and database writes never advance the cursor.
  `Storage.add_history()` inserts missing readings in one transaction
  per tag, matching existing rows by tag, timestamp and environmental
  values. Only new rows enter the upload queue.

Backfill requires firmware 3.30.0 or newer and recovers only temperature,
humidity, and pressure. The tag retains a rolling log, so readings older
than its available history cannot be recovered. GATT reads run from the
requested start time to the end of the log; they cannot select an arbitrary
missing interval. See the upstream [GATT protocol](https://github.com/ruuvi/ruuvi-sensor-protocols/blob/56978e49afbeff2e1d19373ee05d0a419c4da0b4/gatt_formats.md)
and [library implementation](https://github.com/ttu/ruuvitag-sensor/blob/ba861e53bdb896a5d4d752e51163dc600c4543a3/ruuvitag_sensor/ruuvi.py)
for the wire format and history API.

### `src/tag_history.py` — strict GATT transport

Uses Bleak directly for RuuviTag environmental history. Each connection retry
discovers a fresh `BLEDevice` and creates a fresh client. Discovery stays active
until connection succeeds, avoiding BlueZ removing the device when discovery
stops; the regular scan loop remains excluded by the shared BLE lock.
Discovery and connection have 10s and 20s timeouts, with at most three attempts,
all within the configured per-tag backfill timeout.

Only the exact protocol end marker completes a download, including an empty
log. An idle notification timeout (10s), disconnect, device error or malformed
history packet fails the download, discards its partial result and leaves the
cursor unchanged so the range can be retried. The reader decodes full 32-bit
values: signed temperature in hundredths of a degree, humidity in hundredths
of a percent, and pressure in pascals converted to hPa. This bypasses the
ruuvitag-sensor 4.1.0 history reader's silent partial returns, truncated values
and reuse of a client with a stale BlueZ device path. Advertisement scanning
continues to use ruuvitag-sensor.

### `src/uploader.py` — `Uploader`
Constructed with a `SettingsStore` (`Uploader(settings_store)`), so it
always reads the current cloud endpoint/auth on every call:

- **`upload(records)`** reads `cloud_upload_destination` on each call.
  `http` (the backward-compatible default) posts JSON to `cloud_endpoint_url`
  using the optional configured header. `azure_blob` creates a unique JSON
  block blob in `azure_blob_container_url`, preserving the SAS query string.
  Azure uploads require HTTP 201 and do not follow redirects or use HTTP
  endpoint credentials. `network_share` writes a unique JSON file to the
  existing `network_share_path` using a temporary file and rename.
  Blocking requests and filesystem operations run in the executor.
  Upload failures return `False`, leaving readings pending for retry.
  HTTP's disabled-upload/no-endpoint logging stub remains available.
- **`test_upload()`** accepts transient destination/URL overrides and sends
  a synthetic record without changing settings or the pending queue. Azure
  tests create a uniquely named `ruuvihub-test-*.json` blob. Errors shown in
  the UI and upload logs redact request URLs to keep SAS credentials private.
- **`prepare_sync(storage)` / `sync(storage)`** queue retained history once
  per destination and download unseen batches when `external_sync_enabled`
  is true. The upload loop runs them before upload and after acknowledgement,
  including cycles with no pending local readings. Downloads update local
  SQLite and its in-memory cache without entering the outbound queue.
- `cloud_upload_destination` is validated against `http`, `azure_blob`, and `network_share`;
  older settings files default to `http`. The Azure field accepts an HTTPS
  container SAS URL (`sr=c`), saved in the existing private settings file.

### `src/tls.py` — self-signed certificate generation
`ensure_self_signed_cert(cert_path, key_path)` — idempotent (no-op if
both files already exist, so it never invalidates a cert a browser or
operator has already trusted; raises if only one of the two exists,
rather than silently regenerating and overwriting the other). Uses the
`cryptography` package (its certificate-generation APIs don't shell out
to the OpenSSL CLI, though the package itself ships compiled Rust/
OpenSSL-backed extensions and may need a build toolchain on platforms
without a prebuilt wheel) to generate an RSA-2048 key and a 10-year
self-signed X.509 cert with SANs covering `localhost`,
`127.0.0.1`, `::1`, the machine's hostname, and its best-guess LAN IP
(found via a connect-less UDP socket trick, not real network traffic).
The private key file is created with `0600` permissions from the start
(no permissive-umask window). Called from
`web.app.run_web_server` on every startup when HTTPS is enabled and no
user-supplied cert exists yet at `tls_cert_path`/`tls_key_path`.

### `src/web/` — the embedded FastAPI app

- **`app.py`** — `create_app(storage, settings_store)` factory. Stores
  shared instances on `app.state` (`storage`, `settings_store`,
  `uploader`, `templates`, `login_throttle`, `log_stream`) instead of module globals,
  so routes access them via `request.app.state.*` and tests can spin up
  independent app instances with throwaway `Storage`/`SettingsStore`.
  Mounts `/static`, registers all routers, and defines `/healthz`.
  `run_web_server()` binds `0.0.0.0:<port>` via uvicorn's `Server` API
  (not `uvicorn.run()`) so each server is a plain awaitable that fits
  into `main.py`'s `asyncio.gather`. When `Settings.https_enabled` is
  true (the default), it resolves/generates the TLS cert (see
  `tls.py` above) and runs the real app over TLS on `https_port`; if
  `https_redirect_http` is also true, a second minimal uvicorn server
  (`create_redirect_app()` — a bare FastAPI app with one catch-all
  route) serves 308 redirects to HTTPS on the plain `port` (except for
  `/healthz`, served directly there too so older pre-HTTPS `update.sh`
  scripts can still read version JSON during an upgrade), and both
  servers run concurrently via an internal `asyncio.gather`. Setting
  `RUUVIHUB_DISABLE_HTTPS` (any of `1`/`true`/`yes`) in the environment
  forces plain-HTTP-only regardless of `https_enabled` — used by the
  VS Code debug configs in `.vscode/launch.json` so local debugging
  never has to click through a self-signed cert warning.
- **`auth.py`** — `router` with `GET/POST /login`, `POST /logout`.
  Session cookie is signed with `itsdangerous.URLSafeTimedSerializer`
  keyed on `Settings.session_secret`, 30-day max age, `httponly`,
  `samesite=lax`. `LoginThrottle` implements the escalating-delay
  throttle (1s per consecutive failure, capped at 10s, reset on
  success) — lives on `app.state` so each app instance/test has its
  own. `require_login_page` (redirects to `/login`) and
  `require_login_api` (401 JSON) protect admin-only Config pages and
  actions; the dashboard and sensor history are public, read-only
  routes. `require_login_ws` is the WebSocket
  equivalent used by `logstream.py`'s `/ws/logs` route (a WS handshake
  can't be redirected or answered with a 401, so the route itself
  closes the connection when this returns `None`).
- **`dashboard.py`** — `GET /` and `GET /api/current`. Uses
  `Storage.get_latest_readings()` to build one latest-reading card per
  tag without copying/scanning all buffered readings. The stale badge appears
  when the reading's age reaches the greater of five minutes and three times
  `scan_interval_seconds + scan_timeout_seconds`. Friendly-name
  lookup builds one normalized name map per request, preserving the first
  saved name for equivalent keys and matching MACs case/separator-insensitively
  via `mac_utils.compact_upper()` (see below) so a name saved when a
  tag's MAC was recorded in a different textual shape still resolves.
  Cards show rolling temperature extrema and an SVG trend for the last
  1, 3, 6, or 12 hours or 1, 2, 3, 5, or 7 days, defaulting to 1 day.
  `?hours=` selects the window in hours for both
  the HTML and `/api/current`; unsupported values fall back to 24. Windows
  subtract elapsed hours in UTC, so midnight and daylight-saving changes do
  not create empty or shortened periods. Trends use actual sample timestamps
  and break at missing values and segment changes, with now on the right.
  Temperature scale labels and guide lines show the high, midpoint, and low
  used to draw each trend; polling updates the labels with the graph.
  A single View history link opens that range on the sensor page.
  Sensor cards appear first; optional storage metadata appears as small,
  inline text in the footer, with no separate heading or panel.
  The footer sits at the bottom of short pages and follows the content
  on longer pages without covering sensor data.
  It includes the running release version (`dev` for a source checkout).
  Hidden sensor MACs are matched case/separator-insensitively before
  summary queries. `GET /api/current` includes `dashboard_options` with
  visible metrics, selected `history_hours`, and refresh seconds. Cards return
  `temperature_low`, `temperature_high`, `reading_count`, and `trend_path`. Polling applies new
  preferences to existing nodes and adjusts its timer without a reload.
  Shared timestamp formatting applies the configured Finnish or ISO
  display to initial HTML, dashboard polling, charts, and live logs.
  Templates version changed styles/scripts by file modification time to
  prevent cached assets from retaining old display behavior.
- **`sensor.py`** — `GET /sensor/{mac}`, `GET /api/history/{mac}`
  (JSON, simple downsampling for large ranges), `GET
  /api/history/{mac}/export` (raw CSV, no downsampling). All three
  resolve the URL's `mac` against `Storage.known_macs()` so the history
  and CSV queries use the exact stored key. The sensor page separately
  resolves the friendly name against `Settings.tag_names`. Both lookups
  match MAC addresses regardless of case or separators.
  The sensor view defaults to the last 3 days and offers the dashboard windows
  plus 14, 30, 180, and 360 days. It displays the latest reading in that window
  above temperature, humidity and pressure charts, with now on the right and
  older readings to the left. Polling reuses chart instances and refreshes
  the bounds through now. Legacy 24h/48h/72h/all URLs and battery CSV fields
  remain supported.
  Signed-in admins can use the CSRF-protected rename form to edit the same
  friendly name that appears in System settings.
  The chart request adds `?chart=true` to receive `{records, since, until}`.
  The bounds cover the full selected time window through the server's current
  time, including empty periods. Each record's `_chart_segments` tracks gaps
  separately for each metric before downsampling. The browser plots epoch
  timestamps on a linear axis and breaks lines when segment IDs change;
  missing values stay blank. GATT history's five-minute cadence is accounted
  for separately from live scans.
- **`mac_utils.py`** — shared helpers for the MAC-format reconciliation
  described above: `compact_upper()` (comparison key), `canonicalize_mac()`
  (best-effort uppercase colon-separated form for a never-before-seen
  MAC), and `resolve_known_mac()` (resolve to an existing key if one
  matches, else fall back to `canonicalize_mac()`). Used by both
  `dashboard.py` and `sensor.py` so both stay consistent.
- **`config.py`** — `GET/POST /config`, `POST
  /api/config/test-upload`. Notable behaviors: the cloud auth header
  *value* input is always left blank on page load and an empty
  submission means "keep the existing secret" (never overwritten with
  blank); a blank tag friendly-name removes that MAC from `tag_names`
  entirely so the mac-as-fallback logic (`tag_names.get(mac, mac)`)
  keeps working elsewhere; password fields are only applied if a
  non-empty new password was submitted and it matches the confirmation
  field; `db_path` has no input on this page at all (file-only).
- **`dashboard_config.py`** — admin-only `GET/POST /config/dashboard`.
  Saves only dashboard preferences, with CSRF protection and validation.
  Legacy day/night visibility keys migrate to `temperature_range`, and
  `temperature_change` migrates to `temperature_trend` when settings are loaded
  or updated, preserving empty selections. The legacy comparison-hours field
  remains readable but has no dashboard control.
  Metrics can all be deselected; new sensors remain visible when they
  arrive after a form was loaded. System saves do not change dashboard
  preferences.
- **`releases.py`** — admin-only `GET/POST /config/releases`. The POST
  requires CSRF and starts a check without waiting on GitHub.
  `src/release_check.py` checks the public latest-release API at app startup
  and every 24 hours. HTTP requests run off the event loop with timeouts
  and checks never overlap. The app keeps the last result in memory; on
  failure, it marks any previously seen release as stale. No settings are
  written and the web UI never installs releases.
- **`templates/`** — `base.html` (shared layout + admin-only
  "using default credentials" reminder, Settings menu, Logs toggle,
  logout form, and slide-in `#log-panel` drawer; public pages show an
  admin login link instead). `login.html` hides the shared navigation.
  `base.html`'s `<head>` also has a small synchronous
  (non-`defer`, non-`async`) inline `<script>` that reads
  `localStorage["ruuvihub.logPanel.open"]` and adds a `log-panel-open`
  class to `<html>` before first paint — this is what prevents the
  drawer from flashing closed-then-open on every navigation, since the
  `defer`red `logstream.js` only runs after first paint. A second tiny
  inline script right after the checkbox sets its initial `.checked`
  from that same `<html>` class (not a second `localStorage` read) so
  the two inline scripts can't disagree. `login.html`, `dashboard.html`,
  `sensor.html`, `config.html`, `dashboard_config.html`, `releases.html`,
  and the admin pages' shared `config_nav.html` navigation.
- **`static/`** — `style.css` (minimal, no framework; `--topbar-height`
  custom property sizes the sticky `.topbar` and is also used as
  `.log-panel`'s `top` offset so the drawer starts exactly below the
  topbar instead of overlapping it; `.log-panel`'s width comes from
  the `--log-panel-width` custom property, draggable via the
  `#log-panel-resize-handle` strip on its left edge),
  `chart.umd.min.js` (Chart.js v4.4.4, vendored — no CDN, works
  offline on a Pi), `app.js` (shared `fetchJSON`/`startPolling`/
  `formatTimestamp`/`timeAgo` helpers), `logstream.js` (drives the log
  panel: connects to `/ws/logs`, client-side level filtering, and
  auto-reconnect with backoff while the panel is open; persists
  open/closed state, the selected level, and the dragged width in
  `localStorage` under `ruuvihub.logPanel.open`/`.level`/`.width`,
  synced across tabs via the `storage` event (width is also
  pre-applied by the same pre-paint inline script in `base.html` that
  sets the open-state class, avoiding a resize flash on navigation);
  caps the DOM at `MAX_RENDERED_LINES`
  (500) rows, dropping the oldest so long sessions don't bloat the
  page; on load, `setOpen()` also removes the pre-paint
  `log-panel-open` class from `<html>` as its first action, becoming
  the sole runtime owner of the drawer's open/closed state), plus one
  JS file per page (`dashboard.js`, `sensor.js`, `config.js`).
  Public static assets of at least 1,000 bytes are gzip-compressed at
  level 6 when the client accepts gzip; conditional cache revalidation
  remains available. Compression is scoped to `/static`. Sensor charts
  disable animations and parsing of their numeric `{x, y}` data while
  retaining point markers, tooltips, and null gap markers.
  Dashboard polling reuses cards by MAC and updates changed text/stale
  state, adds/removes cards as needed, and follows API sort order. An
  unchanged refresh retains its DOM nodes and keyboard focus.
- **`logstream.py`** — `LogStreamHandler`, a `logging.Handler`
  attached to the root logger (via `attach_to_root()`, called once
  from `create_app()`) that keeps the last `LOG_BUFFER_SIZE` (200)
  records in an in-memory ring buffer and fans new ones out to any
  connected WebSocket subscriber. `attach_to_root()` first detaches any
  previously-attached `LogStreamHandler` (removing it from the root
  logger and clearing its subscribers) so repeated `create_app()`
  calls (every test in the suite) never stack duplicate handlers or
  leak orphaned subscriber queues on the root logger. `router`'s
  `GET /ws/logs` (a WebSocket route) calls `require_login_ws()` and
  closes the socket (code 1008) before accepting if not logged in,
  otherwise calls `subscribe_with_snapshot()` (captures the backlog
  and registers the subscriber under one lock hold, so no record is
  ever duplicated between the backlog and the live queue, or dropped)
  and sends a `{"type": "backlog", ...}` message with that buffer
  followed by `{"type": "log", "entry": ...}` messages as new records
  arrive. Note: `main.py`'s `logging.basicConfig(level=logging.INFO,
  ...)` sets the root logger's level, which this module does not
  change — DEBUG-level records are only ever fanned out if something
  else lowers that level, since a handler's `emit()` only runs for
  records the logger already decided to pass through.

---

## 3. Local development & debugging

### Running the app locally

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   |   Linux: source .venv/bin/activate
pip install -r requirements.txt
python src/main.py
```

On first run this creates `settings.local.json` (bootstrapped from
`config.json`) and `ruuvi_data.db` next to `main.py`. Delete
`settings.local.json` to reset all web-UI-editable settings (including
your login) back to the `config.json` defaults + a freshly generated
session secret — this does **not** touch `ruuvi_data.db`.

### Running tests

```bash
cd tests
python -m venv .venv
# Windows: .venv\Scripts\activate   |   Linux: source .venv/bin/activate
pip install -r requirements.txt
cd ..
python -m pytest tests/ -v
```

Only one test file is expected to fail if a dependency/hardware
prerequisite is missing — this is normal, not a regression:

| File | Why it might fail |
|---|---|
| `test_connection.py` | A manual, live integration test — requires an actual USB/onboard Bluetooth adapter and a RuuviTag in range. `test_scanner.py` (mocked BLE library, no hardware needed) runs fine on Windows and Linux alike, since `ruuvitag-sensor` installs on both (via `bleak`/WinRT on Windows, `bluez`/`bleak` on Linux). |

Run everything else with:

```bash
python -m pytest tests/ -q --ignore=tests/test_connection.py
```

For a repeatable UI storage/asset baseline on Linux or macOS, run from
the repository root (Python standard library only):

```bash
python scripts/benchmark_ui.py --rows 1000 --repetitions 30 > baseline-1k.json
python scripts/benchmark_ui.py --rows 100000 --repetitions 30 > baseline-100k.json
```

Each invocation creates and removes its own synthetic SQLite database;
it does not access the deployed database or BLE hardware. Run each size
in a fresh process. Results include fixed-date chart-history timings,
response sizes, asset gzip level 6 estimates matching static serving,
and process lifetime peak RSS
(including fixture creation, not isolated query memory). This is not an
HTTP/browser benchmark. For deployment comparisons, repeat the same sizes
on the target Pi, record the hardware and revision, and measure authenticated
HTTP response times separately. Include concurrent dashboard/history requests
and browser responsiveness; synthetic query timings alone do not establish
the deployed user experience.

Measure dashboard server construction separately (app dependencies required):

```bash
python scripts/benchmark_dashboard.py --tags 1 10 50 --buffered 100 1000 --repetitions 30
```

For optional browser rendering checks and render-plus-layout timings,
install Playwright in a development environment, then run:

```bash
python -m pip install playwright
python -m playwright install chromium
python scripts/benchmark_dashboard_browser.py --tags 1 10 50 --repetitions 30
```

This verifies node reuse, unchanged-refresh focus, safe text rendering,
metric/stale/name updates, ordering, removal, and empty-state recovery.
Playwright is optional tooling, not a runtime or normal CI dependency.
To compare an old dashboard script, pass `--dashboard-js PATH --skip-checks`
(the old renderer fails the node-preservation checks).

### Developing without any BLE hardware at all

`ruuvitag-sensor` (via `bleak`) installs and imports fine on both
Windows and Linux, and real scanning works on both once you have a
Bluetooth adapter and at least one RuuviTag in range. But if you're
developing without any adapter/tag at hand (e.g. in CI, or a machine
with Bluetooth disabled), every test file that touches
`main.py`/`scanner.py` (e.g. `test_main.py`, all the `web/*` test files)
works around that by injecting a fake module into `sys.modules`
**before** importing anything that transitively imports
`ruuvitag_sensor`:

```python
import sys, types

if "ruuvitag_sensor" not in sys.modules:
    fake_pkg = types.ModuleType("ruuvitag_sensor")
    fake_ruuvi_mod = types.ModuleType("ruuvitag_sensor.ruuvi")

    class _FakeRuuviTagSensor:
        @staticmethod
        async def get_data_for_sensors_async(macs, timeout):
            return {}

    fake_ruuvi_mod.RuuviTagSensor = _FakeRuuviTagSensor
    sys.modules["ruuvitag_sensor"] = fake_pkg
    sys.modules["ruuvitag_sensor.ruuvi"] = fake_ruuvi_mod

import main  # now safe to import, even without a real BLE stack installed
```

Copy this pattern (see `tests/test_main.py` for the canonical version)
whenever you need to run/import `main.py` without a Bluetooth adapter
or without `ruuvitag-sensor`/`bleak` installed at all.

### Testing on Linux via Docker (optional)

On Windows 11, use Docker Desktop's Linux engine for Linux-only behavior
and [native Windows tests](README-windows.md#agent-validation-on-windows-11)
for Windows behavior. Run these checks in PowerShell before starting a
container:

```powershell
docker context show
docker version --format '{{.Client.Version}} / {{.Server.Version}} ({{.Server.Os}}/{{.Server.Arch}})'
```

Expect a responding Linux server (normally `desktop-linux`). A running
Docker Desktop process or a client version alone is not enough. If the
server returns HTTP 500 or is unreachable, check Docker Desktop's status
and `wsl --status` / `wsl -l -v`. Ask before restarting Docker Desktop,
shutting down WSL, or rebooting a shared machine.

From the repository root, test a committed snapshot in a disposable
Linux/amd64 container using the same Python minor version as CI. Mount
only the Git archive read-only so the container doesn't see the Windows
venv, ignored settings and databases, or other local files:

```powershell
$archive = Join-Path ([System.IO.Path]::GetTempPath()) (
    'ruuvihub-' + [guid]::NewGuid().ToString('N') + '.tar'
)
try {
    git archive --format=tar --output=$archive HEAD
    if ($LASTEXITCODE -ne 0) { throw 'git archive failed' }

    docker run --rm --platform linux/amd64 `
        --mount "type=bind,source=$archive,target=/source.tar,readonly" `
        python:3.11-slim sh -ec 'mkdir /app; tar -xf /source.tar -C /app; cd /app; python -m pip install --require-hashes --only-binary=:all: -r tests/requirements.txt; python -m pytest tests/ -q --ignore=tests/test_connection.py'
    if ($LASTEXITCODE -ne 0) { throw 'Docker validation failed' }
} finally {
    Remove-Item -LiteralPath $archive -ErrorAction SilentlyContinue
}
```

`git archive HEAD` excludes uncommitted changes. To test those in Docker,
copy the changed test inputs into a clean snapshot first; don't mount your
whole worktree or report a `HEAD` run as validation of local edits. No
compiler or extra OS packages are needed for the locked wheel-only suite.

For Pi wheel and venv preparation, replace the `docker run` invocation
in the `try` block with an interactive 64-bit Debian container:

```powershell
docker run --rm -it --platform linux/arm64 `
    --mount "type=bind,source=$archive,target=/source.tar,readonly" debian:trixie-slim sh
```

In the container:

```sh
set -e
test "$(uname -m)" = aarch64
apt-get update && apt-get install -y python3 python3-venv
mkdir /app
tar -xf /source.tar -C /app
cd /app
install -d -o nobody -g nogroup /tmp/ruuvihub-venvs
first=$(runuser -u nobody -- /usr/bin/python3 scripts/prepare_pi_venv.py /tmp/ruuvihub-venvs requirements.txt)
second=$(runuser -u nobody -- /usr/bin/python3 scripts/prepare_pi_venv.py /tmp/ruuvihub-venvs requirements.txt)
test "$first" = "$second"
printf 'Reused locked environment: %s\n' "$second"
exit
```

These checks do not validate Raspberry Pi hardware, BLE, or systemd
activation; see [README-pi.md](README-pi.md) for deployment.

### Inspecting the SQLite database

```bash
sqlite3 ruuvi_data.db "SELECT mac, timestamp, data FROM readings ORDER BY id DESC LIMIT 10;"
```

See [README-windows.md](README-windows.md#6-inspecting-stored-data-sqlite)
or [README-pi.md](README-pi.md#7-inspecting-stored-data-sqlite) for more
query examples and how to install the `sqlite3` CLI.

### Release process (CI/CD)

GitHub Actions workflows (`.github/workflows/`) automate testing,
versioning, packaging, and code scanning (see
[README-pi.md](README-pi.md) for the install/update side):

| Workflow | Trigger | What it does |
|---|---|---|
| `ci.yml` | Main pushes, pull requests to `main`, or manual dispatch | Checks the dependency lock and generated pip exports, then runs the hardware-free tests on Ubuntu and Windows with Python 3.11. Doesn't tag or publish anything. |
| `autotag.yml` | Push to `main`, when `AUTO_RELEASE_ENABLED` is `true` | Re-runs tests, selects the next stable patch tag with `scripts/next_release_tag.py`, pushes it, and directly invokes `release.yml`. The minimum version is `v1.1.0`; normal patch bumps follow it. A concurrency group serializes runs; commits that are no longer the tip of `main` or already have a stable release tag are skipped. |
| `release.yml` | Push of a `v*` tag, or invoked by `autotag.yml` | Re-runs tests and persisted-data compatibility, builds the Pi archive and Windows installer, signs both artifact hashes, and publishes them with release metadata and the Pi bootstrap. Version input must be a stable `vX.Y.Z` tag. The Pi archive includes source, scripts, bootstrap config, runtime requirements, `README-pi.md`, a generated `VERSION`, the hardware check as `scripts/test_connection.py`, and third-party license notices. Root `LICENSE` and `SECURITY.md` are required inputs. Local runtime state and bytecode are excluded; private files nested inside packaged folders fail the build. |
| `codeql.yml` | Push/PR to `main`, weekly, or manual | Scans Python and JavaScript once the repository is public. Skips while private on the current plan. |

For a bigger bump than the automatic patch increment, push a `vX.Y.0`
(minor) or `vX.0.0` (major) tag yourself — `autotag.yml` always reads the
highest existing tag as its baseline, so the next auto patch-bump picks
up from there.

Build and inspect the exact release artifact locally without publishing:

```bash
python scripts/next_release_tag.py --minimum-version v1.1.0
python scripts/build_release.py v1.1.0 --output-dir dist
tar -tzf dist/ruuvihub-v1.1.0.tar.gz
```

Run this before tagging. Creating the feature branch or building locally
does not publish a release. Automatic main releases remain off until the
repository Actions variable `AUTO_RELEASE_ENABLED` is set to `true`.
For a fresh repository, finish security settings and CI, manually tag the
reviewed initial commit as `v1.1.0`, then enable automatic patch releases.
Publishing also requires a protected signing environment. The workflow signs
and verifies the release metadata and publishes it alongside the archive. See
[release signing](docs/releases.md#release-signing) for setup.

The managed Pi workflow will use `scripts/prepare_pi_venv.py` to prepare
dependencies separately from activation. Run it as the service user with
system Python, passing the environments directory and the release's runtime
requirements file. It prints the ready environment's absolute path on stdout.
It reuses environments only for matching lock and interpreter identities, and
installs hash-verified wheels from the configured package index otherwise.
It does not change release links or prune existing environments.

`scripts/pi_release.py` is the managed Pi updater's staging helper. It checks
the latest stable GitHub release against the caller's trusted Ed25519 public
key, downloads and verifies the selected archive, and extracts only regular
files into a fresh staging directory. It does not activate the release or
modify persistent data.

`scripts/pi_activation.py` is the Linux-only selection helper. The caller
must hold the updater lock and prepare a durable release before calling it.
The helper records the switch, stops the service, runs the update backup
callback, and atomically replaces `current`. It confirms startup via the
caller's health check and attempts to restore the prior selection on failure.
It never restores an older database or settings backup.

`scripts/pi_update.py` wires staging, preparation and activation into
`status`, `update` and offline `revert` commands for the managed layout.
It expects root-controlled management files, an installed public key, and
the managed systemd unit. `pi_update_data.py` runs backup and loopback
health probes as the service user. The legacy installer does not install
these commands; `scripts/pi_bootstrap.py` installs them from the published
`ruuvihub-pi-bootstrap.pyz` bundle.
For an existing installation, the managed layout can pin its original
virtualenv through `shared/legacy-venv`. The service keeps using the original
settings path; a link under the managed `shared/` directory lets the backup
and health helpers read that same file without changing where the app saves it.
`scripts/pi_handoff.py` provides the systemd part of that transition: it
writes an override for the prepared layout and removes it if the managed
service cannot start and report the existing version.
Bootstrap snapshots the deployed app as the legacy service user, then
extracts only validated regular files into the root-controlled layout. The
build script `scripts/build_pi_bootstrap.py` embeds the release public key,
not the signing key.
For a new Pi, the same bundle's `--fresh` mode installs the signed release
directly. It puts mutable data under the service-owned `shared/data/` and
keeps release selection and systemd configuration root-controlled.
After a healthy switch, the updater validates both retained releases before
pruning unused managed releases and environments. Environment cleanup runs
as the service user; it does not touch backups or the original legacy tree.

Release CI runs `scripts/check_persisted_upgrade.py` against the previous
published stable tag before signing. It runs both versions' startup paths
with synthetic data and separate dependencies, then checks that both
versions can read and write settings and SQLite after the upgrade and revert.

#### Shared terminal management menu

`scripts/manage.py` implements the numbered menu for Windows CMD/PowerShell
and Pi terminals. Startup discovers installed/previous versions locally and
checks signed release metadata for updates. Network/signature failures leave
offline actions available. Uninstall defaults to preservation and requires
an exact phrase for purge. The menu returns action codes to thin platform
supervisors rather than holding a Python process across release switches.

Windows installs `ruuvihub-manage.cmd` and persistent `management/` modules.
`windows_manage.ps1` validates the per-user task, launches the shared menu
with the selected bundled console interpreter, runs existing update/revert
logic, then rediscovers the runtime. For uninstall, it waits for Python to
exit, validates the current user's registered Inno uninstaller, and delegates
removal with an explicit data choice. An installer registry capability gates
purging independently of the selected app version.
The CMD entry point transfers execution to a temporary batch copy before
starting the supervisor; the installed entry point can then be removed
without CMD trying to resume a deleted file. Windows stops its task before
purging data and unregisters it only after cleanup succeeds.
Missing or invalid task registrations block removal before any data cleanup.
The registered uninstaller runs the persistent management setup helper with
an available bundled runtime, preserving current cleanup safeguards even
when the selected or first retained release predates them.

Pi installs `ruuvihub-manage` beside `tools/`. The shell launcher runs the
menu unprivileged using system Python and elevates only individual backend
actions. `pi_management.py` installs a complete set of trusted management
inputs under the updater lock, replacing individual files atomically so
running scripts are never overwritten in place. Successful signed updates
refresh tools from the verified release while preserving the installed key;
revert leaves the management baseline intact. Bootstrap `--refresh-tools`
adds the menu to existing managed installations or repairs an interrupted
refresh. It checks the managed service and matching key without changing
release selection or persistent data. This explicit transition is needed
because older installed updaters cannot install newly introduced tools.

#### Windows release payload

On Windows x64, run the payload builder with an x64 build Python from the
same major/minor series as the official embeddable Python ZIP:

```powershell
python scripts\build_windows_payload.py v1.2.0 --python-zip C:\downloads\python-embed-amd64.zip --python-sha256 <trusted-sha256>
```

Obtain the archive and verify its provenance using the upstream Python
release's signature or attestation before supplying its SHA-256. The builder
installs the locked wheel dependencies into the bundled interpreter and
writes `dist\ruuvihub-v1.2.0-windows-x64`. The directory contains the app
and runtime together; it is an installer input, not an installed app.
The bundled `run.py` takes an absolute `--data-dir`, creates the bootstrap
config there only once, and starts the app only with Python from the same
release. Settings, SQLite, logs, and TLS files live outside the payload.
`scripts/windows_release.py` can verify a local installer or stage the
latest signed installer without executing it. It shares the approved-source
download and signature verification code with Pi, not the activation logic.
`scripts/windows_task.py` selects a release with a single per-user Task
Scheduler action. `scripts/windows_activation.py` records the switch,
checks the selected version on loopback, and restores the previous task
action on failure without restoring older persistent data.
The installed launcher uses Windows-only pystray and Pillow dependencies
for a notification-area icon that opens the local dashboard. The bundled
GUI interpreter occupies `runtime/python.exe` so the task action stays
compatible with `v2.0.0`; setup and the updater use `python-console.exe`
when present and fall back to `python.exe` on older releases.
`scripts/build_windows_installer.py` packages that payload with Inno Setup
and embeds `RELEASE_SIGNING_PUBLIC_KEY`. The installer verifies its own
signed metadata and file digest before calling `scripts/windows_setup.py`
to publish the versioned payload and activate its task.
The installed `ruuvihub-update.cmd` dispatches to the selected release's
`update.py`. Setup rejects an update if another operation has already
changed the selection, and takes a settings/SQLite backup with the app
stopped. Revert does not contact GitHub.
On Windows 11, validation used the real per-user Task Scheduler and the
bundled app: start, update, offline revert, simulated health-check failure
and recovery, and uninstall-data preservation passed in a disposable
installation. Live BLE scanning also stored readings from the packaged
task. See [Windows 11 validation](README-windows.md#windows-11-validation)
for the published-installer check and remaining lifecycle coverage.

```powershell
python scripts\build_windows_installer.py v1.2.0 dist\ruuvihub-v1.2.0-windows-x64 --iscc C:\path\to\ISCC.exe
```

**One-time repo setup:** `autotag.yml` needs to push tags and
`release.yml` needs to publish releases, both using the built-in
`GITHUB_TOKEN`. Keep repo **Settings → Actions → General → Workflow
permissions** at read-only, with Actions approval of pull requests disabled.
Only the tagging and publishing jobs request `contents: write`; test jobs
remain read-only. The reusable release workflow receives no inherited
repository secrets; the signing secret is scoped to the publishing job's
environment. External Actions are pinned to commit hashes.

`.github/dependabot.yml` schedules weekly Python and Actions updates.
Python dependency updates are grouped together, and GitHub Actions updates
are grouped together in a separate PR. Enable Dependabot
alerts/security updates in repository settings. After making
the repository public, enable secret scanning, push protection, and GitHub
private vulnerability reporting (the route chosen in [SECURITY.md](SECURITY.md)).
Protect `main`: require pull requests and both `Tests (ubuntu-latest)` and
`Tests (windows-latest)`, and block force pushes and deletion. These settings
are separate from the checked-in workflows. See [release maintenance](docs/releases.md)
for the initial setup and ongoing release procedure.

### Resetting the web UI without touching your readings

Stop the service, delete `settings.local.json`, start it again — this
regenerates it from `config.json` with a fresh session secret and the
default admin account, without touching `ruuvi_data.db`.

### Adding a new web UI page

Follow the pattern in `src/web/dashboard.py`/`sensor.py`/`config.py`:

1. Create `src/web/<name>.py` with `router = APIRouter()`.
2. Decide whether each route is public read-only or admin-only. Protect
   admin-only HTML pages with `Depends(require_login_page)` and JSON
   endpoints with `Depends(require_login_api)` (both from `web.auth`),
   and read shared state via `request.app.state.storage` /
   `.settings_store` / `.uploader` / `.templates`.
3. Add a template under `src/web/templates/` extending `base.html`.
4. Register it in `src/web/app.py`: one `from web.<name> import router
   as <name>_router` import and one `app.include_router(<name>_router)`
   call, alongside the existing ones.
5. Add `tests/test_<name>.py` following the existing test files'
   pattern: build a throwaway `Storage`/`SettingsStore` pointed at
   `tmp_path`, `create_app(storage, settings_store)`, wrap in FastAPI's
   `TestClient`; log in via `client.post("/login", data={"username":
   DEFAULT_UI_USERNAME, "password": DEFAULT_UI_PASSWORD})` for
   admin-only routes, and test public routes without a session (cookies
   persist automatically across requests on the same `TestClient`).
