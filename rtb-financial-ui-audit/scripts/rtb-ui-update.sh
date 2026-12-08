#!/usr/bin/env bash
set -e
script_path="${BASH_SOURCE[0]}"
while [ -L "$script_path" ]; do
  script_dir="$(cd -- "$(dirname -- "$script_path")" && pwd -P)"
  target="$(readlink -- "$script_path")"
  case "$target" in
    /*|[A-Za-z]:[\\/]*) script_path="$target" ;;
    *) script_path="$script_dir/$target" ;;
  esac
done
script_dir="$(cd -- "$(dirname -- "$script_path")" && pwd -P)"
if command -v python >/dev/null 2>&1; then
  exec python "$script_dir/rtb_ui_update.py" "$@"
elif command -v python3 >/dev/null 2>&1; then
  exec python3 "$script_dir/rtb_ui_update.py" "$@"
elif command -v py >/dev/null 2>&1; then
  exec py -3 "$script_dir/rtb_ui_update.py" "$@"
fi
printf '%s\n' 'Python 3 is required' >&2
exit 1
