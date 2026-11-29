#!/usr/bin/env bash
# The menu stays unprivileged; only backend actions invoke sudo.
set -euo pipefail
BASE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ $# -gt 0 ]]; then
    if [[ $# -ne 2 || "$1" != "--base-dir" ]]; then
        echo "Usage: $0 [--base-dir DIR]" >&2
        exit 1
    fi
    BASE_DIR="$2"
fi
while true; do
    result=0
    /usr/bin/python3 -Es "$BASE_DIR/tools/manage.py" --platform pi --base-dir "$BASE_DIR" || result=$?
    case "$result" in
        0) exit 0 ;;
        10) action=update ;;
        11) action=revert ;;
        20|21)
            data_option=--keep-data
            if [[ "$result" -eq 21 ]]; then data_option=--purge-data; fi
            if sudo /usr/bin/python3 -Es "$BASE_DIR/tools/pi_update.py" --base-dir "$BASE_DIR" uninstall "$data_option"; then
                exit 0
            fi
            echo "Uninstall failed. Review the message above."
            if [[ ! -f "$BASE_DIR/tools/manage.py" ]]; then exit 1; fi
            continue ;;
        *) exit "$result" ;;
    esac
    if ! sudo /usr/bin/python3 -Es "$BASE_DIR/tools/pi_update.py" --base-dir "$BASE_DIR" "$action"; then
        echo "Action failed. Checking the selected installation again."
    fi
done
