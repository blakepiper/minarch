#!/usr/bin/env bash
# Run with the desktop packages, shellcheck and xorg-server-xvfb installed.
set -euo pipefail
cd "$(dirname "$0")/.."
shellcheck install.sh config/xinitrc tests/check.sh
mapfile -t packages < <(grep -Ev '^(#|$)' packages)
pacman -Si "${packages[@]}" >/dev/null
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export HOME="$work" XDG_CONFIG_HOME="$work/.config"
./install.sh --config-only
echo '# test' >> "$HOME/.xinitrc"
./install.sh --config-only
grep -q '^# test' "$HOME/.xinitrc"
./install.sh --config-only --replace-config
cmp config/xinitrc "$HOME/.xinitrc"
grep -q '^# test' "$HOME"/.xinitrc.backup-*
timeout 3 i3status -c config/i3status/config >"$work/status" || [[ $? == 124 ]]
grep -q '"tztime"' "$work/status"
timeout 15 xvfb-run -a dbus-run-session -- bash -ec '
    i3 -c "$HOME/.config/i3/config" &
    wm=$!
    until i3-msg -t get_bar_config 2>/dev/null | grep "bar-0"; do sleep 0.1; done
    xdotool key alt+s
    xdotool search --sync --onlyvisible --name "^Settings$" getwindowname
    xdotool key Escape
    i3-msg exit
    wait "$wm"
'
