#!/usr/bin/env bash
# Run with the desktop packages, shellcheck and xorg-server-xvfb installed.
set -euo pipefail
cd "$(dirname "$0")/.."
shellcheck bin/session-menu install.sh config/xinitrc tests/check.sh
python3 tests/panel.py
mapfile -t packages < <(grep -Ev '^(#|$)' packages)
pacman -Si "${packages[@]}" >/dev/null
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
unset I3SOCK SWAYSOCK XDG_CONFIG_HOME
export HOME="$work" XDG_RUNTIME_DIR="$work/run"
mkdir -m 700 "$XDG_RUNTIME_DIR"
./install.sh --config-only
cmp config/i3/config "$HOME/.config/i3/config"
mv "$HOME/.xinitrc" "$HOME/default-xinitrc"
mkdir "$HOME/.xinitrc"
if ./install.sh --config-only --replace-config 2>"$work/error"; then
    echo "Installer accepted a directory as a file" >&2
    exit 1
fi
grep -Fq "directory: $HOME/.xinitrc" "$work/error"
rmdir "$HOME/.xinitrc"
mv "$HOME/.config" "$HOME/default-config"
export XDG_CONFIG_HOME="$work/custom"
gtk="$XDG_CONFIG_HOME/gtk-3.0/settings.ini"
mkdir -p "$(dirname "$gtk")"
printf '[Settings]\ngtk-theme-name=Adwaita\n' > "$gtk"
./install.sh --config-only
cmp config/i3/config "$XDG_CONFIG_HOME/i3/config"
cmp config/i3status/config "$XDG_CONFIG_HOME/i3status/config"
for family in sans-serif serif monospace; do
    [[ $(fc-match -f '%{family[0]}' "$family") == 'JetBrainsMono Nerd Font' ]]
done
grep -qx 'gtk-font-name=JetBrainsMono Nerd Font 11' "$XDG_CONFIG_HOME/gtk-4.0/settings.ini"
[[ $(wc -l < "$gtk") == 2 ]]
echo '# test' >> "$HOME/.xinitrc"
./install.sh --config-only
grep -q '^# test' "$HOME/.xinitrc"
./install.sh --config-only --replace-config
grep -qx 'gtk-theme-name=Adwaita' "$gtk"
grep -qx 'gtk-font-name=JetBrainsMono Nerd Font 11' "$gtk"
cmp config/xinitrc "$HOME/.xinitrc"
grep -q '^# test' "$HOME"/.xinitrc.backup-*
timeout 3 i3status -c config/i3status/config >"$work/status" || [[ $? == 124 ]]
grep -q '"tztime"' "$work/status"
# Stop the test helper before i3 closes its IPC connection.
export AUTOTILING_BIN
AUTOTILING_BIN=$(command -v autotiling-rs)
cat > "$HOME/.local/bin/autotiling-rs" <<'EOF'
#!/bin/sh
echo "$$" > "$XDG_RUNTIME_DIR/helper.pid"
exec "$AUTOTILING_BIN"
EOF
chmod +x "$HOME/.local/bin/autotiling-rs"
export PATH="$HOME/.local/bin:$PATH"
timeout 15 xvfb-run -a dbus-run-session -- bash -ec '
    i3 &
    wm=$!
    until i3-msg -t get_bar_config 2>/dev/null | grep "bar-0"; do sleep 0.1; done
    xdotool key alt+s
    xdotool search --sync --onlyvisible --name "^Settings$" getwindowname
    xdotool key Escape
    xdotool key alt+shift+space
    xdotool search --sync --onlyvisible --class "^dmenu$"
    xdotool key Escape
    helper=$(cat "$XDG_RUNTIME_DIR/helper.pid")
    kill "$helper"
    flock -w 3 "$XDG_RUNTIME_DIR/autotiling-$DISPLAY.lock" true
    xdotool key alt+shift+q
    wait "$wm"
'
