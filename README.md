# Minarch

An install script for a small Arch Linux desktop. It uses stock Xorg, i3,
i3bar, i3status and Picom. All packages come from the official Arch
repositories. Bash and Alacritty use their normal startup files.
The installer includes Fastfetch and Gammastep. Run `fastfetch` for system
information or start `gammastep` with your preferred location settings.

## Install

Start with an Arch installation, an internet connection and a regular user
with sudo access. Run from the checkout as that user.

```sh
./install.sh
```

Review the pacman transaction. The script upgrades the system, installs the
packages listed in `packages` and enables greetd, NetworkManager, Bluetooth
and power-profiles-daemon alongside PipeWire audio. Use NetworkManager as your network manager. A different
enabled display manager must be disabled before installing. Reboot and sign
in through tuigreet. You can also use `startx` from a local console.

The installer configures the stock greetd template. It preserves other
existing configurations by default. Read any notices about skipped files,
especially greetd and `~/.xinitrc`. Use `--replace-config` to back up
and replace differing target files. Backups sit beside the originals.
Use `--config-only` to copy user files without installing packages or
changing system services. The i3 and i3status files go under `$XDG_CONFIG_HOME` when it is an absolute
path and under `~/.config` otherwise. The installer stops if a target file
is a directory. Neither mode removes files from previous desktops.

## Desktop

`~/.xinitrc` starts Picom once per X session with GLX and VSync to reduce
screen tearing. It passes `--config /dev/null` to skip existing Picom
profiles and effects. Restarting i3 leaves the compositor running.

JetBrainsMono Nerd Font is the default for i3, the bar, dmenu, clipboard
history, GTK 3 and GTK 4. Per-user Fontconfig rules also select it for
generic sans-serif, serif and monospace text, including Alacritty and Dunst.
Applications with explicit font choices may override these defaults.
To update existing i3 and GTK files, use `./install.sh --replace-config`.
The installer preserves other GTK settings. Reload i3 and reopen applications
to pick up font changes.

New windows split the focused tile along its longer dimension using
`autotiling-rs` from Arch extra. Existing windows keep their positions.

Mod is **Alt**. Edit `i3/config` in your configuration directory and press Alt+Shift+R to restart i3.

| Keys | Action |
| --- | --- |
| Alt+Enter, Space, B, F | Terminal, launcher, browser, files |
| Alt+S | Settings |
| Alt+Shift+Space | Session menu |
| Alt+L | Lock |
| Alt+Q / Alt+Shift+Q | Close window / log out immediately to the TTY |
| Alt+arrows / add Shift | Focus / move a window |
| Alt+Ctrl+arrows / add Shift | Focus an output / move a window there |
| Alt+1–9 / add Shift | Switch workspace / send a window |
| Alt+Tab | Previous workspace |
| Alt+H / Alt+J | Split horizontally / vertically |
| Alt+P / Alt+Shift+F | Float / fullscreen |
| Alt+T | Toggle bar visibility mode |
| Alt+V | Clipboard history |
| Print / Alt+Print / Alt+Shift+S | Copy screen / window / region |

The bar shows workspaces, wired network, volume, battery and time. Use hardware
keys for brightness and audio. Settings opens the installed display, sound,
network, Bluetooth and appearance tools. Save an ARandR layout as
`~/.screenlayout/default.sh` and make it executable to apply it at login.
Use Settings to select a wallpaper. USB mice use natural scrolling by default.
Use the Power profile menu to switch between the modes supported by your hardware.
Touchpad tapping and natural scrolling stay enabled and idle blanking stays off.
The session uses xss-lock with i3lock for explicit locks and suspend.
Closing the lid while undocked or tapping the power button suspends the laptop.
On wake, type your password and press Enter on the blue lock screen.
After undocking, the internal panel returns to its preferred resolution.
If Intel display restoration fails on wake, the session tries to cycle panel
power when only the internal screen is connected.

## Maintenance

Run `sudo pacman -Syu` for package updates. Files copied from this repository
are local configuration, including the Settings launcher. Review changes
before reinstalling them. No alias or helper is needed.

For a local smoke test, install `shellcheck` and `xorg-server-xvfb` and run
`tests/check.sh`. It uses a temporary home and virtual display. After login,
test Alt+L and unlocking, suspend and resume, external displays, audio and
brightness on the actual hardware.
