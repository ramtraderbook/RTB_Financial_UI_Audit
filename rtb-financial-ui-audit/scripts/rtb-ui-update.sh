#!/usr/bin/env bash
set -e
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
if command -v python >/dev/null 2>&1; then
  exec python "$script_dir/rtb_ui_update.py" "$@"
elif command -v python3 >/dev/null 2>&1; then
  exec python3 "$script_dir/rtb_ui_update.py" "$@"
elif command -v py >/dev/null 2>&1; then
  exec py -3 "$script_dir/rtb_ui_update.py" "$@"
fi
printf '%s\n' 'Python 3 is required' >&2
exit 1
