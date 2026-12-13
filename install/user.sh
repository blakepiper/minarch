#!/usr/bin/env bash
install_user() {
  local config_home=${XDG_CONFIG_HOME:-"$HOME/.config"} data_home=${XDG_DATA_HOME:-"$HOME/.local/share"} file
  log 'User configuration and helpers'
  # Upgrade stock files from before the desktop defaults changed.
  # Edited copies still follow the normal preservation and backup rules.
  if [[ ${REPLACE_CONFIG:-false} != true ]]; then
    upgrade_shipped_file "$ROOT/config/systemd/user/minarch-session.target" \
      "$config_home/systemd/user/minarch-session.target" \
      1cb23fb49431357db4365d20c9f6f8eea219decc8699c4678300841cf64a90c2
    upgrade_shipped_file "$ROOT/config/oxwm/config.lua" "$config_home/oxwm/config.lua" \
      6d91871191ad6f0ffce40559539d6443f7e81281b7c31f0ea81025af6cbec2df
    upgrade_shipped_file "$ROOT/config/oxwm/config.lua" "$config_home/oxwm/config.lua" \
      071f306199af5de44643327cdb0fb1a80d1594e5c9967a051a913751c57a4fa5
    upgrade_shipped_file "$ROOT/config/oxwm/config.lua" "$config_home/oxwm/config.lua" \
      f937775186863fbfae1bc4187655031e761207c4dfec7d0cdff098ad38127e8f
    upgrade_shipped_file "$ROOT/config/oxwm/config.lua" "$config_home/oxwm/config.lua" \
      c1d1e5c2083f565769e08115137a6d452d975cdf1fb8907fd90df487ece7c5d0
    upgrade_shipped_file "$ROOT/config/oxwm/config.lua" "$config_home/oxwm/config.lua" \
      6c87c6835f4ff6145b1d8b3504fdb611aa0594d01ce992be26b8de02e0137466
    upgrade_shipped_file "$ROOT/config/oxwm/config.lua" "$config_home/oxwm/config.lua" \
      370489ab850e4b5dc813a919b4cd0fc8adad75e6cb7c66235f35ee44bb1a58e2
    upgrade_shipped_file "$ROOT/config/oxwm/config.lua" "$config_home/oxwm/config.lua" \
      e87bb52cb9d1255a935b186252251d5204ecbb170bb2fa44125a045a2eef5674
    upgrade_shipped_file "$ROOT/config/oxwm/config.lua" "$config_home/oxwm/config.lua" \
      04091073c97b17b15546639428c6dd4a649cd8c68c2ccdb0e5bf52e8ddaa7ea7
    upgrade_shipped_file "$ROOT/config/alacritty/alacritty.toml" "$config_home/alacritty/alacritty.toml" \
      1a82c67fe19633c4c2a471ef61468306796b46d57d13d4620b4fa8ee9447a71e
    upgrade_shipped_file "$ROOT/bin/minarch-window-zoom" "$HOME/.local/bin/minarch-window-zoom" \
      15c26144925e81f496049082645816c4d6e11294613a2fbf30f532ce10355617
    upgrade_shipped_file "$ROOT/bin/blix-settings" "$HOME/.local/bin/blix-settings" \
      64eabb9e027fa1006230bb53c9cd7f7cb83012400cd23c5d904dda8a7c882f09
    upgrade_shipped_file "$ROOT/lib/blix-settings/core.py" "$data_home/minarch/blix-settings/core.py" \
      02375a3d5e85ec04e9450af452e1a7794f831794dadba9ebffcba8e6bf8daecc
    upgrade_shipped_file "$ROOT/lib/blix-settings/ui.py" "$data_home/minarch/blix-settings/ui.py" \
      69232b50e1f2c0080547347fb3915826bfed8649e585b4955e8b5f2aa4b1fe1c
    upgrade_shipped_file "$ROOT/lib/blix-settings/radios.py" "$data_home/minarch/blix-settings/radios.py" \
      65005e047384ffe74ca33ecf5c88b1a72e568ba14b4f23e710e46b0a1d3f2fca
    upgrade_shipped_file "$ROOT/lib/blix-settings/demo.py" "$data_home/minarch/blix-settings/demo.py" \
      45a44d135e8588164c6a54e952a160b5a1766a39dbded9cce158cac94d2b7c5e
    upgrade_shipped_file "$ROOT/lib/blix-settings/core.py" "$data_home/minarch/blix-settings/core.py" \
      4674cd177918b0b987db02c86232c8310d36bbb456d6645a362b96ad738823d9
    upgrade_shipped_file "$ROOT/lib/blix-settings/core.py" "$data_home/minarch/blix-settings/core.py" \
      08249da07775ece4975c5bfba6dc780659f29262fd85ad4c978e9795ea79d92b
    upgrade_shipped_file "$ROOT/lib/blix-settings/core.py" "$data_home/minarch/blix-settings/core.py" \
      ee906cfbdb54fed3a1353c9710c395a8a7918b151bab9ae4930638cf91100117
    upgrade_shipped_file "$ROOT/lib/blix-settings/core.py" "$data_home/minarch/blix-settings/core.py" \
      8ac565f9f93b175fe1babeb32aa7942f705d54fedd7cfb781421c9fb4be4d789
    upgrade_shipped_file "$ROOT/lib/blix-settings/core.py" "$data_home/minarch/blix-settings/core.py" \
      fa6579461b974dfeba0882382178c393ceb44e60fa9b048814771bb1d90ce539
    upgrade_shipped_file "$ROOT/lib/blix-settings/core.py" "$data_home/minarch/blix-settings/core.py" \
      221209e6fad810fe9451d3de6a68206eb44d0c5e6d0d41d425ae006a7321f799
    upgrade_shipped_file "$ROOT/lib/blix-settings/style.css" "$data_home/minarch/blix-settings/style.css" \
      b8d2763624d2382027f835ca6e487da010c13bcbe3a0bea00ba1ae19fc6cec33
    upgrade_shipped_file "$ROOT/lib/blix-settings/style.css" "$data_home/minarch/blix-settings/style.css" \
      80dbf603f9f70358ff12fcbcad62c6e8f9d9a6eeb91ca00e52874aa38a0ab68c
    upgrade_shipped_file "$ROOT/lib/blix-settings/style.css" "$data_home/minarch/blix-settings/style.css" \
      15ca1446ac43b6d619608ffc4b6b2bee3857b66675309d575f332189490b4861
    upgrade_shipped_file "$ROOT/lib/blix-settings/ui.py" "$data_home/minarch/blix-settings/ui.py" \
      b160ca8de4350159c35e078973dddf4f086913085e6fbfe13771e1241b9dfb87
    upgrade_shipped_file "$ROOT/lib/blix-settings/ui.py" "$data_home/minarch/blix-settings/ui.py" \
      3c9de9057c78ff832a0506c85239108a15e713861a2bd376bac3f6b6a8aeb7b9
    upgrade_shipped_file "$ROOT/lib/blix-settings/demo.py" "$data_home/minarch/blix-settings/demo.py" \
      0fd2faa46e84bacd1e1bc4def8f0464ed47e48f0787dc80f903e33eaa2e4ae34
    upgrade_shipped_file "$ROOT/bin/minarch-hardware-hotplug" "$HOME/.local/bin/minarch-hardware-hotplug" \
      e8d7cd46dd856cb0f76b04ea15f68f21a9b95ce66aeeb1ddee0b34522198b3fe
    upgrade_shipped_file "$ROOT/bin/minarch-hardware-hotplug" "$HOME/.local/bin/minarch-hardware-hotplug" \
      3fe854e6c88836609f494bcc8d86e44125b79ec398ed19ec444cd5bd641823a5
    upgrade_shipped_file "$ROOT/config/session/xinitrc" "$HOME/.xinitrc" \
      f31097aa6437ba345c468608c78454db5f27bc524b7e2a677a8f1363616f8a3f
    upgrade_shipped_file "$ROOT/config/session/xinitrc" "$HOME/.xinitrc" \
      b7065b3496a77143025bdbe980b03df09345042d0a735cc8e298776ed0308e7c
    upgrade_shipped_file "$ROOT/config/session/xinitrc" "$HOME/.xinitrc" \
      0d84ea0f8ccbe74445565562e9dcc2aaa0570f39b3ef575c6e825db81ecaec62
    upgrade_shipped_file "$ROOT/config/session/xinitrc" "$HOME/.xinitrc" \
      acbd3e312bde96d5f8fcf124f49c602fb3b7c1c092f4fb4ec4b26f42a64e325e
    upgrade_shipped_file "$ROOT/config/bash/bashrc" "$HOME/.bashrc" \
      faf4c79b4d19f1a2625b1610b36efa62965b4e2a1a50add05db55c36c1742583
    upgrade_shipped_file "$ROOT/config/bash/bashrc" "$HOME/.bashrc" \
      3bb5369b324a18c21df31d862ac80007ddefc957adebc364f0ec7de2f7182dea
    upgrade_shipped_file "$ROOT/config/bash/bashrc" "$HOME/.bashrc" \
      0293983ab44df78f047b1849d546a0ebfd67eb32565d755053727cf467e44f39
  fi
  install_config "$ROOT/config/minarch/hardware.conf" "$config_home/minarch/hardware.conf"
  install_config "$ROOT/config/oxwm" "$config_home/oxwm"
  install_config "$ROOT/config/alacritty/alacritty.toml" "$config_home/alacritty/alacritty.toml"
  install_config "$ROOT/config/picom/picom.conf" "$config_home/picom/picom.conf"
  install_config "$ROOT/config/fastfetch/config.jsonc" "$config_home/fastfetch/config.jsonc"
  install_config "$ROOT/config/gtk-3.0/settings.ini" "$config_home/gtk-3.0/settings.ini"
  install_config "$ROOT/config/mimeapps.list" "$config_home/mimeapps.list"
  local cursor_theme=retrosmart-xcursor-win-ish-classic
  install_config "$ROOT/config/icons/$cursor_theme" "$data_home/icons/$cursor_theme"
  install_config "$ROOT/config/icons/default/index.theme" "$data_home/icons/default/index.theme"
  install_config "$ROOT/config/session/Xresources" "$HOME/.Xresources"
  install_config "$ROOT/config/session/xinitrc" "$HOME/.xinitrc"
  install_config "$ROOT/config/bash/bashrc" "$HOME/.bashrc"
  install_config "$ROOT/config/bash/bash_profile" "$HOME/.bash_profile"
  install_config "$ROOT/config/bash/terminal.bashrc" "$data_home/minarch/bashrc"
  install_config "$ROOT/lib/blix-settings" "$data_home/minarch/blix-settings"
  for file in "$ROOT"/bin/*; do
    install_config "$file" "$HOME/.local/bin/$(basename "$file")"
  done
  install_config "$ROOT/lib/clipmenu-text-probe/xsel" "$HOME/.local/lib/clipmenu-text-probe/xsel"
  for file in "$ROOT"/config/systemd/user/*; do
    [[ -f $file ]] || continue
    install_config "$file" "$config_home/systemd/user/$(basename "$file")"
  done
  install_config "$ROOT/config/systemd/user/dunst.service.d/50-minarch-session.conf" \
    "$config_home/systemd/user/dunst.service.d/50-minarch-session.conf"
  mkdir -p "$HOME/Pictures/Screenshots"
  if [[ ${CLEANUP_RETIRED:-false} == true ]]; then
    cleanup_retired
  fi
}
