# shellcheck shell=bash
[[ $- == *i* ]] || return 0
# Preserve the user's prompt, aliases, completion, and other shell settings.
# shellcheck disable=SC1090
[[ ! -r ~/.bashrc ]] || source ~/.bashrc
if ! alias update >/dev/null 2>&1; then
  if command -v yay >/dev/null 2>&1; then
    alias update='yay -Syu --noconfirm'
  else
    alias update='sudo pacman -Syu --noconfirm'
  fi
fi
# The user's startup may already have loaded ble.sh.
if [[ ! ${BLE_VERSION-} && -r /usr/share/blesh/ble.sh ]]; then
  # Keep the first prompt visible while ble.sh loads in this shell.
  # With echo disabled, the tty queues early input for ble.sh to read.
  _minarch_tty_mode=
  if [[ ${TERM-} == alacritty && ! ${BASH_EXECUTION_STRING+x} && -t 0 && -t 2 ]] &&
      _minarch_tty_mode=$(stty -g) && stty -echo; then
    printf '%s' "${PS1@P}" >&2
  else
    _minarch_tty_mode=
  fi
  # shellcheck disable=SC1091,SC1094
  source -- /usr/share/blesh/ble.sh --attach=none
  if [[ $_minarch_tty_mode ]]; then
    stty "$_minarch_tty_mode"
    # Use Alacritty's detected widths so the startup probe cannot clear the prompt.
    [[ ${bleopt_char_width_mode-} != auto ]] || bleopt char_width_mode=west
    [[ ${bleopt_char_width_version-} != auto ]] || bleopt char_width_version=16.0
    # Batch the first redraw before ble.sh detects synchronized update support.
    [[ ${bleopt_term_synchronized_update_mode-} != auto ]] || bleopt term_synchronized_update_mode=on
    if [[ ! ${BLE_VERSION-} ]] || ! ble-attach; then
      printf '\r\033[K\033[?25h' >&2
    fi
  else
    [[ ! ${BLE_VERSION-} ]] || ble-attach
  fi
  unset _minarch_tty_mode
fi
