#!/usr/bin/env bash
set -Eeuo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=install/common.sh
source "$ROOT/install/common.sh"
REPLACE_CONFIG=false
CONFIG_ONLY=false
CLEANUP_RETIRED=false
for arg in "$@"; do
  case $arg in
    --replace-config) REPLACE_CONFIG=true ;;
    --config-only) CONFIG_ONLY=true ;;
    --cleanup-retired) CLEANUP_RETIRED=true ;;
    --help)
      echo 'Usage: ./install.sh [--replace-config] [--config-only] [--cleanup-retired]'
      echo 'Existing differing configs are preserved unless --replace-config is used.'
      echo '--config-only seeds user files only, without packages, sudo, or system changes.'
      echo '--cleanup-retired backs up and retires recognized, unmodified old user files.'
      exit 0 ;;
    *) die "Unknown option: $arg" ;;
  esac
done
(( EUID != 0 )) || die 'Run as a normal sudo-capable user, not root.'
STATE=${XDG_STATE_HOME:-"$HOME/.local/state"}/minarch
mkdir -p "$STATE"
exec 9>"$STATE/install.lock"
flock -n 9 || die 'Another Minarch installation is running.'
trap 'printf "ERROR: %s failed in %s at line %s (exit %s). Review the output above and rerun.\n" "${FUNCNAME[0]:-install}" "${BASH_SOURCE[0]}" "$LINENO" "$?" >&2' ERR
# shellcheck source=install/user.sh
source "$ROOT/install/user.sh"
# shellcheck source=install/migrations.sh
source "$ROOT/install/migrations.sh"
if "$CONFIG_ONLY"; then
  install_user
  exit 0
fi
[[ -f /etc/arch-release ]] || die 'Minarch requires an existing Arch Linux installation.'
[[ $(uname -m) == x86_64 ]] || die 'Minarch v1 supports x86_64.'
command -v sudo >/dev/null || die 'Install sudo and grant this user access first.'
sudo -v || die 'Working sudo access is required.'
command -v git >/dev/null || die 'Install git first.'
log 'Checking HTTPS networking before package installation'
timeout 30s git ls-remote https://github.com/tonybanters/oxwm.git HEAD >/dev/null || die 'HTTPS networking failed; fix networking and retry.'
# shellcheck source=install/hardware.sh
source "$ROOT/install/hardware.sh"
# shellcheck source=install/packages.sh
source "$ROOT/install/packages.sh"
# shellcheck source=install/system.sh
source "$ROOT/install/system.sh"
check_greetd_conflicts
install_packages
install_xorg_tearfree
install_local_packages
install_system
install_user
log 'Enable PipeWire audio for the current user'
if ! systemctl --user enable --now pipewire.socket pipewire-pulse.socket wireplumber.service; then
  printf 'Audio setup could not start the user units. Check systemctl --user status pipewire.socket pipewire-pulse.socket wireplumber.service.\n' >&2
fi
log 'Validation'
oxwm --validate "${XDG_CONFIG_HOME:-$HOME/.config}/oxwm/config.lua"
codex --version
pacman -Q > "$STATE/packages-installed.txt"
install_greetd
printf '\nMinarch installed. Review preserved-file messages above, then reboot if the kernel changed.\n'
printf 'Reboot to sign in at the Minarch login screen.\n'
printf 'Run ~/minarch/tests/smoke.sh after installation.\n'
