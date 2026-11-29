"""Install management files from the trusted bootstrap or a verified release."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

MODULES = (
    "pi_activation.py", "pi_release.py", "pi_update.py", "pi_update_data.py",
    "prepare_pi_venv.py", "release_fetch.py", "release_metadata.py", "uninstall_data.py",
    "manage.py", "pi_management.py", "ruuvihub-manage.sh",
)
FILES = (*MODULES, "release-public.hex")


def _replace(path: Path, content: bytes, mode: int = 0o644) -> None:
    with NamedTemporaryFile(dir=path.parent, prefix=".management-", delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(content)
            file.flush()
            os.fchmod(file.fileno(), mode)
            os.fsync(file.fileno())
            file.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def write_tools(tools: Path, payload: dict[str, bytes]) -> None:
    # Validate the complete input before replacing any installed file. Callers
    # hold the install lock; atomic rename also avoids overwriting running code.
    contents = {name: payload[name] for name in FILES}
    tools.mkdir(parents=True, exist_ok=True)
    for name, content in contents.items():
        _replace(tools / name, content)
    _replace(tools.parent / "ruuvihub-manage", contents["ruuvihub-manage.sh"], 0o755)
    for directory in (tools, tools.parent):
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def refresh_from_release(base: Path, release: Path, key: bytes) -> None:
    source = release / "scripts"
    # Older signed archives can lack the menu. Do not erase newer management
    # capabilities on revert (and do not refresh at all on that path).
    if not (source / "pi_management.py").is_file():
        return
    payload = {name: (source / name).read_bytes() for name in MODULES}
    payload["release-public.hex"] = key
    write_tools(base / "tools", payload)
