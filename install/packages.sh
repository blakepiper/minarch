#!/usr/bin/env bash
# Retry only transactions that pacman reports failed before installing packages.
# Pacman prints the summary on stdout and the prompt on stderr. Line-buffer
# stdout and send both through one pipe so sudo cannot reorder them. Keep
# stdin attached to the caller for interactive prompts.
install_official_packages() (
  local attempt status transcript slow=false
  local -a options=()
  transcript=$(mktemp) || return 1
  trap 'rm -f -- "$transcript"' EXIT
  for attempt in 1 2 3; do
    if (( attempt == 3 )) && "$slow"; then
      log 'Final download retry: disabling pacman low-speed timeout (Ctrl+C to cancel if stalled)'
      options=(--disable-download-timeout)
    fi
    if sudo env LC_ALL=C stdbuf -oL pacman -Syu --needed --color never "${options[@]}" -- "$@" 2>&1 | tee "$transcript"; then
      return 0
    else
      status=${PIPESTATUS[0]}
    fi
    (( status != 0 )) || return 0
    if (( status != 1 )) || ! grep -Eq 'failed to (commit transaction|synchronize all databases) \(failed to retrieve some files\)' "$transcript"; then
      printf 'Pacman stopped (exit %s). Check the output above for errors or an unconfirmed transaction.\n' "$status" >&2
      return "$status"
    fi
    if grep -Fq 'Operation too slow' "$transcript"; then
      slow=true
    fi
    if (( attempt == 3 )); then
      printf 'ERROR: Pacman downloads failed after three attempts. Check networking and /etc/pacman.d/mirrorlist, then rerun install.sh.\n' >&2
      return "$status"
    fi
    log "Pacman download failure (attempt $attempt/3); retrying in 5 seconds using the existing package cache"
    sleep 5
  done
)

install_packages() {
  local package installed manifest hardware
  local -A present=()
  local -a missing=()
  manifest=$(read_manifest "$ROOT/install/packages") || die 'Cannot read official package manifest'
  hardware=$(hardware_packages) || die 'Could not detect hardware packages'
  installed=$(pacman -Qq) || die 'Could not list installed packages'
  while IFS= read -r package; do
    [[ -z $package ]] || present[$package]=1
  done <<< "$installed"

  # -Syu upgrades installed packages, including local Xorg when Arch overtakes
  # it. Target only missing packages to keep prompts visible on reruns.
  while IFS= read -r package; do
    [[ -n $package && ! ${present[$package]+yes} ]] || continue
    missing+=("$package")
    present[$package]=1
  done <<< "$manifest"$'\n'"$hardware"
  log 'Official packages: full system upgrade'
  if (( ${#missing[@]} )); then
    printf 'Missing packages: %s\n' "${missing[*]}"
  fi
  printf 'Review the Pacman transaction and confirm at the [Y/n] prompt to continue.\n'
  install_official_packages "${missing[@]}"
}

# Cache build identity plus the installed version, so interrupted builds retry
# and a later removed/replaced package is not accidentally skipped.
build_package() (
  set -euo pipefail
  local name=$1 recipe=$2 upstream=${3:--} identity stamp work installed
  local ble_contrib_rev=d2109203480a7dfe1dead5f5f8f9f15a9146c90d
  local oxwm_zig_version=0.16.0
  local oxwm_zig_sha256=70e49664a74374b48b51e6f3fdfbf437f6395d42509050588bd49abe52ba3d00
  stamp="$STATE/builds/$name"
  mkdir -p "$STATE/builds"
  # Invalidate stamps written when --needed could skip changed same-version builds.
  identity="reinstall-v2:$recipe:$upstream"
  if [[ $name == oxwm-git ]]; then
    identity+=":zig-$oxwm_zig_version:$oxwm_zig_sha256"
    identity+=":$(sha256sum "$ROOT"/config/oxwm-patches/*.patch | sha256sum | cut -d ' ' -f1)"
  elif [[ $name == blesh-git ]]; then
    identity+=":$ble_contrib_rev"
  fi
  installed=$(pacman -Q "$name" 2>/dev/null || true)
  if [[ -n $installed && -f $stamp ]] && [[ $(cat "$stamp") == "$identity $installed" ]]; then
    printf 'Unchanged package build: %s\n' "$name"
    return
  fi
  work=$(mktemp -d)
  trap 'rm -rf -- "$work"' EXIT
  if [[ $name == xorg-server ]]; then
    cp -a "$ROOT/config/$name/." "$work/"
  else
    git clone --quiet "https://aur.archlinux.org/$name.git" "$work/aur"
    git -C "$work/aur" checkout --quiet --detach "$recipe"
    cp -a "$work/aur/." "$work/"
    rm -rf "$work/aur" "$work/.git"
    if [[ $name == oxwm-git ]]; then
      # Pin the VCS source while retaining the reviewed AUR build recipe.
      sed -i "s|https://github.com/tonybanters/oxwm.git\"|https://github.com/tonybanters/oxwm.git#commit=$upstream\"|" "$work/PKGBUILD"
      grep -Fq "#commit=$upstream" "$work/PKGBUILD" || die 'OXWM source pin failed'
      # The pinned source uses Zig 0.16 features removed in Zig 0.17.
      sed -i "/^makedepends=/s/'zig' //" "$work/PKGBUILD"
      cat >> "$work/PKGBUILD" <<TOOLCHAIN

source+=("https://ziglang.org/download/$oxwm_zig_version/zig-x86_64-linux-$oxwm_zig_version.tar.xz")
sha256sums+=("$oxwm_zig_sha256")

zig() {
    "\$srcdir/zig-x86_64-linux-$oxwm_zig_version/zig" "\$@"
}
TOOLCHAIN
      mkdir "$work/minarch-patches"
      cp "$ROOT"/config/oxwm-patches/*.patch "$work/minarch-patches/"
      cat >> "$work/PKGBUILD" <<'PREPARE'
depends+=('libxrandr')

prepare() {
    local patch_file
    for patch_file in "$startdir"/minarch-patches/*.patch; do
        patch -d "$srcdir/oxwm" -p1 < "$patch_file" || return
    done
}
PREPARE
    elif [[ $name == blesh-git ]]; then
      # Pin both VCS sources. The contrib revision is the submodule recorded by
      # the reviewed ble.sh source commit.
      cat >> "$work/PKGBUILD" <<SOURCES
source[0]="git+https://github.com/akinomyoga/ble.sh#commit=$upstream"
source[1]="git+https://github.com/akinomyoga/blesh-contrib#commit=$ble_contrib_rev"
SOURCES
    fi
  fi
  cd "$work"
  makepkg --syncdeps --cleanbuild --clean
  local package_list archive
  local -a archives=()
  package_list=$(makepkg --packagelist) || die "Could not list packages for $name"
  while IFS= read -r archive; do
    [[ -n $archive ]] || continue
    # makepkg can list a debug archive even when it found no debug symbols to package.
    if [[ ${archive##*/} == "$name-debug-"* && ! -e $archive ]]; then
      continue
    fi
    [[ -f $archive && -r $archive ]] || die "Missing or unreadable package: $archive"
    archives+=("$archive")
  done <<< "$package_list"
  ((${#archives[@]})) || die "No package produced for $name"
  # The identity check above already skips unchanged builds. Reinstall changed
  # artifacts even when their pkgver/pkgrel is identical to the installed one.
  sudo pacman -U -- "${archives[@]}"
  installed=$(pacman -Q "$name")
  printf '%s %s\n' "$identity" "$installed" > "$stamp"
)

install_xorg_tearfree() {
  local repo_version installed identity
  local stock_version=21.1.26-1 patched_version=21.1.26-1.2
  # Only rebuild the Arch release this backport was tested against.
  repo_version=$(pacman -Spdd --print-format '%v' -- xorg-server)
  if [[ $repo_version != "$stock_version" ]]; then
    printf 'Arch Xorg is %s. The TearFree backport targets %s.\n' "$repo_version" "$stock_version"
    return
  fi
  installed=$(pacman -Q xorg-server)
  if (( $(vercmp "${installed#* }" "$stock_version") < 0 ||
        $(vercmp "${installed#* }" "$patched_version") > 0 )); then
    printf 'Keeping installed %s.\n' "$installed"
    return
  fi
  identity=$(sha256sum "$ROOT"/config/xorg-server/* | sha256sum | cut -d ' ' -f1)
  log 'Local Xorg build with modesetting TearFree'
  build_package xorg-server "$identity"
}

install_local_packages() {
  local name recipe upstream manifest entry
  local -a entries
  # Finish reading the manifest before builds run; prompts retain caller stdin.
  manifest=$(read_manifest "$ROOT/install/packages-aur") || die 'Cannot read AUR package manifest'
  mapfile -t entries <<< "$manifest"
  for entry in "${entries[@]}"; do
    [[ -n $entry ]] || continue
    read -r name recipe upstream <<< "$entry"
    log "Reviewed AUR build: $name"
    build_package "$name" "$recipe" "$upstream"
  done
}
