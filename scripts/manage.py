"""Shared terminal menu for signed, managed Windows and Raspberry Pi installs."""

import argparse
import http.client
import os
from pathlib import Path
import subprocess
import sys

# Both launchers use isolated Python. Only installed management modules are added.
sys.path.insert(0, str(Path(__file__).resolve().parent))

UPDATE, REVERT, KEEP_DATA, PURGE_DATA = 10, 11, 20, 21
PURGE_CONFIRMATION = "PURGE RUUVIHUB DATA"


class Backend:
    def __init__(self, platform: str, base: Path, data: Path | None):
        self.platform, self.base, self.data = platform, base, data

    def versions(self) -> tuple[str, str | None]:
        if self.platform == "windows":
            from windows_activation import Activation
            from windows_task import UserTask

            current, previous = Activation(UserTask(self.base, self.data)).versions()
            if current is None:
                raise ValueError("no managed installation is selected; repair/reinstall RuuviHub")
            return current, previous

        from pi_activation import PiActivation
        from pi_update import _require_trusted_path, _service_user

        if self.base != self.base.resolve(strict=True):
            raise ValueError("use the canonical managed installation path")
        for path in (self.base / "releases", self.base / "shared", self.base / "tools"):
            _require_trusted_path(path)
        _service_user(self.base)
        return PiActivation(self.base, stop=None, start=None, healthy=None).versions()

    def latest(self) -> str:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(
            (Path(__file__).resolve().parent / "release-public.hex").read_text(encoding="ascii"),
        ))
        if self.platform == "windows":
            from windows_release import windows_installer

            return windows_installer(key).version
        from pi_release import latest_pi_artifact

        return latest_pi_artifact(key).version

    def execute(self, action: str) -> None:
        if self.platform == "windows":
            from windows_update import manage

            manage(self.base, self.data, action)
        else:
            # Elevate only this backend process, never the menu or user prompts.
            subprocess.run([
                "sudo", "/usr/bin/python3", "-Es", str(self.base / "tools/pi_update.py"),
                "--base-dir", str(self.base), action,
                *(["--keep-data"] if action == "uninstall" else []),
            ], check=True)


def uninstall_menu(read=input, write=print) -> int | None:
    write("\nUninstall RuuviHub")
    write("Local data includes the database, settings, logs, certificates and backups.")
    write("Network-share archives and other uploaded files are always kept.")
    write("1. Remove application; keep local data [default]")
    write("2. Remove application and purge local data")
    write("0. Cancel")
    while True:
        choice = read("Choose [1]: ").strip()
        if choice in ("", "1"):
            return KEEP_DATA
        if choice == "0":
            return None
        if choice == "2":
            write("Permanently delete local readings, settings, logs, certificates and backups,")
            write("including specifically configured database/log/TLS files outside local data.")
            write("External archives, upload folders, mounts and junctions are preserved.")
            if read(f"Type {PURGE_CONFIRMATION} to continue: ") == PURGE_CONFIRMATION:
                return PURGE_DATA
            write("Purge cancelled.")
            return None
        write("Choose 1, 2 or 0.")


def menu(backend, read=input, write=print) -> int:
    current, previous = backend.versions()
    write("\nRuuviHub management")
    write(f"Installed: {current}\nPrevious:  {previous or 'none'}")
    write("Checking for a signed update...")
    latest = None
    newer = False
    try:
        latest = backend.latest()
        newer = tuple(map(int, latest[1:].split("."))) > tuple(map(int, current[1:].split(".")))
        write(f"Latest:    {latest} - " + ("update available" if newer else "Up to date."))
    except (OSError, ValueError, RuntimeError, http.client.HTTPException, subprocess.SubprocessError) as error:
        latest = None
        write(f"Update check unavailable: {error}")
        write("Offline revert and uninstall remain available.")

    while True:
        write("\n1. Install latest signed update\n2. Revert to previous version\n3. Uninstall\n0. Exit")
        try:
            choice = read("Choose [0]: ").strip()
            if choice in ("", "0"):
                return 0
            if choice == "1":
                if latest is not None and not newer:
                    write("No newer verified release is available.")
                    continue
                if latest is not None and latest == previous:
                    write(f"Latest signed release {latest} is already retained locally.")
                    if read(f"Select {latest}, keeping current data? [y/N]: ").strip().lower() == "y":
                        return REVERT
                    continue
                target = latest or "the latest verified release (requires internet)"
                if read(f"Install {target}? [y/N]: ").strip().lower() == "y":
                    return UPDATE
            elif choice == "2":
                if previous is None:
                    write("There is no previous release to select.")
                elif read(f"Revert to {previous}, keeping current data? [y/N]: ").strip().lower() == "y":
                    return REVERT
            elif choice == "3":
                action = uninstall_menu(read, write)
                if action is not None:
                    return action
            else:
                write("Choose 1, 2, 3 or 0.")
        except KeyboardInterrupt:
            write("\nAction cancelled.")
        except EOFError:
            return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=("windows", "pi"), required=True)
    parser.add_argument("--base-dir", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--action", choices=("menu", "update", "revert"), default="menu")
    args = parser.parse_args()
    if args.platform == "pi" and os.geteuid() == 0:
        parser.error("start the menu without sudo; only backend actions need elevation")
    if args.platform == "windows" and args.data_dir is None:
        parser.error("Windows requires --data-dir")
    backend = Backend(args.platform, args.base_dir.absolute(), args.data_dir)
    try:
        if args.action != "menu":
            backend.execute(args.action)
            return 0
        return menu(backend)
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled.")
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"RuuviHub management: {error}", file=sys.stderr)
        print("Legacy/custom installations must use the documented signed-install handoff or repair workflow.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
