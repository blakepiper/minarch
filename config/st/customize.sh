
# Appended to the AUR recipe by the Minarch makepkg wrapper.
depends+=(bash blesh-git ttf-jetbrains-mono-nerd)
conflicts+=(st-minarch)
options+=('!debug')

eval "$(declare -f prepare | sed '1s/^prepare /aur_prepare /')"
eval "$(declare -f package | sed '1s/^package /aur_package /')"

prepare() {
    aur_prepare || return
    local source_tree="$srcdir/st-$pkgver"
    patch --batch --forward -d "$source_tree" -p1 < "$MINARCH_ST_CONFIG/0001-scrollback-and-urls.patch" || return
    cp "$MINARCH_ST_CONFIG/config.h" "$source_tree/config.h"
}

package() {
    aur_package || return
    install -Dm755 "$MINARCH_ST_CONFIG/minarch-shell" "$pkgdir/usr/bin/minarch-shell"
    install -Dm644 "$MINARCH_ST_CONFIG/bashrc" "$pkgdir/usr/share/minarch/bashrc"
}
