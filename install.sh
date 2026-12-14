#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
replace=false
config_only=false
for arg in "$@"; do
    case $arg in
        --config-only) config_only=true ;;
        --replace-config) replace=true ;;
        *) echo 'Usage: ./install.sh [--config-only] [--replace-config]' >&2; exit 2 ;;
    esac
done
(( EUID != 0 )) || { echo 'Run as your desktop user.' >&2; exit 1; }
config_home=${XDG_CONFIG_HOME:-$HOME/.config}
[[ $config_home == /* ]] || config_home=$HOME/.config
backup=$(date +%Y%m%d-%H%M%S)-$$
put() {
    local src=$1 dest=$2 mode=$3 overwrite=${4:-$replace}
    local -a run=()
    if [[ ${5:-} == system ]]; then run=(sudo); fi
    if [[ -d $dest ]]; then
        echo "Expected a file, found a directory: $dest" >&2
        return 1
    fi
    if [[ -e $dest || -L $dest ]]; then
        if cmp -s "$src" "$dest" && [[ $mode != 755 || -x $dest ]]; then return; fi
        if ! "$overwrite"; then
            echo "Keeping $dest. Use --replace-config to back up and replace."
            return
        fi
        "${run[@]}" cp -a -- "$dest" "$dest.backup-$backup"
    fi
    "${run[@]}" install -DTm"$mode" -- "$src" "$dest"
}

if ! "$config_only"; then
    if [[ -L /etc/systemd/system/display-manager.service &&
          $(readlink -f /etc/systemd/system/display-manager.service) != */greetd.service ]]; then
        echo 'Another display manager is enabled.' >&2
        exit 1
    fi
    mapfile -t packages < <(grep -Ev '^(#|$)' packages)
    # Explicitly select the repository X server even over a newer local build.
    sudo pacman -Syu --needed "${packages[@]}"
    put config/30-touchpad.conf /etc/X11/xorg.conf.d/30-touchpad.conf 644 "$replace" system
    put config/90-usb-mouse.conf /etc/X11/xorg.conf.d/90-usb-mouse.conf 644 "$replace" system
    put config/60-power-key.conf /etc/systemd/logind.conf.d/60-power-key.conf 644 "$replace" system
    overwrite=$replace
    if grep -Fq '/etc/greetd/config.toml [unmodified]' <<< "$(LC_ALL=C pacman -Qii greetd)"; then
        overwrite=true
    fi
    put config/greetd.toml /etc/greetd/config.toml 644 "$overwrite" system
    sudo systemctl enable greetd NetworkManager bluetooth power-profiles-daemon
    systemctl --user enable pipewire.socket pipewire-pulse.socket wireplumber.service
fi
put config/52-minarch-fonts.conf "$config_home/fontconfig/conf.d/52-minarch-fonts.conf" 644
# Merge just the GTK font so theme and cursor preferences survive replacement.
gtk_tmp=$(mktemp)
trap 'rm -f -- "$gtk_tmp"' EXIT
font='gtk-font-name=JetBrainsMono Nerd Font 11'
for version in 3 4; do
    settings="$config_home/gtk-$version.0/settings.ini"
    if [[ -f $settings ]]; then
        if grep -Eq '^[[:space:]]*gtk-font-name[[:space:]]*=' "$settings"; then
            sed -E "s/^[[:space:]]*gtk-font-name[[:space:]]*=.*/$font/" "$settings" > "$gtk_tmp"
        elif grep -qxF '[Settings]' "$settings"; then
            sed "/^\\[Settings\\]$/a $font" "$settings" > "$gtk_tmp"
        else
            cat "$settings" > "$gtk_tmp"
            printf '\n[Settings]\n%s\n' "$font" >> "$gtk_tmp"
        fi
    else
        printf '[Settings]\n%s\n' "$font" > "$gtk_tmp"
    fi
    put "$gtk_tmp" "$settings" 644
done
put config/i3/config "$config_home/i3/config" 644
put config/i3status/config "$config_home/i3status/config" 644
put bin/settings "$HOME/.local/bin/settings" 755
put bin/session-menu "$HOME/.local/bin/session-menu" 755
put bin/restore-panel "$HOME/.local/bin/restore-panel" 755
if command -v i3 >/dev/null; then i3 -C -c "$config_home/i3/config"; fi
put config/xinitrc "$HOME/.xinitrc" 755
