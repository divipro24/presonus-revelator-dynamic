#!/usr/bin/env bash
# Build a .deb package of Mic Control:
#   ./build-deb.sh                  -> dist/mic-control_<version>_<arch>.deb
#   sudo apt install ./dist/mic-control_<version>_<arch>.deb
# The package is for the architecture it is built on (it contains the compiled voice plugin): build it
# on an arm64 machine for arm64. Needs dpkg-deb, a C compiler (gcc) and binutils.
# MAINTAINER="Name <mail>" ./build-deb.sh puts your name into the package instead of a placeholder.
set -euo pipefail
umask 022

SRC="$(cd "$(dirname "$0")" && pwd)"
PKG=mic-control
VERSION="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import mic_control; print(mic_control.VERSION)' "$SRC")"
ARCH="$(dpkg --print-architecture)"
MAINTAINER="${MAINTAINER:-Mic Control <mic-control@localhost>}"
OUT="$SRC/dist"
DEB="$OUT/${PKG}_${VERSION}_${ARCH}.deb"

for cmd in dpkg-deb cc strip objdump; do
    command -v "$cmd" >/dev/null || { echo "Нет команды $cmd — нужны пакеты dpkg, gcc и binutils." >&2; exit 1; }
done

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
share="$STAGE/usr/share/$PKG"
lib="$STAGE/usr/lib/$PKG"
doc="$STAGE/usr/share/doc/$PKG"
install -d "$share/udev" "$lib" "$doc" "$STAGE/usr/bin" "$STAGE/usr/lib/udev/rules.d" \
    "$STAGE/usr/share/applications" "$STAGE/DEBIAN"

# The app: the same files as ./install.sh copies, under /usr/share. The launcher finds the package
# next to itself through the /usr/bin link; it runs with the system Python.
cp -r "$SRC/mic_control" "$share/"
find "$share" -name __pycache__ -type d -prune -exec rm -rf {} +
sed '1s|^#!.*|#!/usr/bin/python3|' "$SRC/mic-control" > "$share/mic-control"
ln -s "../share/$PKG/mic-control" "$STAGE/usr/bin/mic-control"

# The level popup's GNOME Shell extension (gnome-shell-extension/): GNOME finds it at the next login,
# the app turns it on by itself.
EXT_UUID="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["uuid"])' \
    "$SRC/gnome-shell-extension/metadata.json")"
install -d "$STAGE/usr/share/gnome-shell/extensions/$EXT_UUID"
install -m 644 "$SRC/gnome-shell-extension/"{metadata.json,extension.js,stylesheet.css} \
    "$STAGE/usr/share/gnome-shell/extensions/$EXT_UUID/"

# Access to the mic's control interface for the person at the computer: no separate sudo step.
# A copy stays next to the app for the command its banner offers.
install -m 644 "$SRC/udev/70-revelator-dynamic.rules" "$STAGE/usr/lib/udev/rules.d/"
install -m 644 "$SRC/udev/70-revelator-dynamic.rules" "$share/udev/"

# The voice shifter (plugins/voice_shift.c), with Debian's usual hardening flags when dpkg-dev is there.
if command -v dpkg-buildflags >/dev/null; then
    CFLAGS="$(dpkg-buildflags --get CFLAGS 2>/dev/null) $(dpkg-buildflags --get CPPFLAGS 2>/dev/null)"
    LDFLAGS="$(dpkg-buildflags --get LDFLAGS 2>/dev/null)"
else
    CFLAGS="-O2 -fstack-protector-strong -D_FORTIFY_SOURCE=2"
    LDFLAGS="-Wl,-z,relro"
fi
# shellcheck disable=SC2086  # the flags are lists
cc $CFLAGS -fPIC -shared -Wall -Wextra $LDFLAGS -Wl,-z,now \
    -o "$lib/mic_control_voice.so" "$SRC/plugins/voice_shift.c" -lm
strip --strip-unneeded "$lib/mic_control_voice.so"
glibc="$(objdump -T "$lib/mic_control_voice.so" | grep -o 'GLIBC_[0-9.]*' | sed 's/GLIBC_//' | sort -V | tail -1)"

cat > "$STAGE/usr/share/applications/local.mic_control.MicControl.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Microphone
Name[ru]=Микрофон
GenericName=Microphone Settings
GenericName[ru]=Настройки микрофона
Comment=Volume, monitoring and sound processing for your microphone
Comment[ru]=Громкость, прослушивание и обработка звука микрофона
Exec=mic-control
Icon=audio-input-microphone
Terminal=false
Categories=AudioVideo;Audio;
Keywords=microphone;mic;pipewire;revelator;микрофон;
StartupNotify=true
EOF

install -m 644 "$SRC/README.md" "$doc/README.md"
cat > "$doc/copyright" <<'EOF'
Mic Control — приложение «Микрофон» для PreSonus Revelator Dynamic.
https://github.com/divipro24/presonus-revelator-dynamic

Лицензия: GNU GPL версии 3 (GPL-3.0), полный текст — в /usr/share/common-licenses/GPL-3.

Протокол управления микрофоном (интерфейс CTRL) разобран в проекте revelator-dynamic-app,
https://github.com/Arno500/revelator-dynamic-app, лицензия MIT.

Изменение голоса работает на библиотеке Rubber Band (пакет librubberband3, лицензия GPL-2.0
или новее), она подключается при работе и в пакет не входит.
EOF
cat > "$STAGE/changelog" <<EOF
$PKG ($VERSION) unstable; urgency=medium

  * Сборка $VERSION.

 -- $MAINTAINER  $(LC_ALL=C date -R)
EOF
gzip -9n -c "$STAGE/changelog" > "$doc/changelog.gz"
rm "$STAGE/changelog"

# The mic is reached by everyone at the computer once the rule is applied: do it for a mic that is
# already plugged in. In a container without udev these commands just fail quietly.
cat > "$STAGE/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "configure" ] && command -v udevadm >/dev/null 2>&1; then
    udevadm control --reload-rules 2>/dev/null || true
    udevadm trigger --action=change --subsystem-match=usb --attr-match=idVendor=194f 2>/dev/null || true
fi
exit 0
EOF
cat > "$STAGE/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if { [ "$1" = "remove" ] || [ "$1" = "purge" ]; } && command -v udevadm >/dev/null 2>&1; then
    udevadm control --reload-rules 2>/dev/null || true
fi
exit 0
EOF

# Permissions as Debian expects them, then checksums.
find "$STAGE" -type d -exec chmod 755 {} +
find "$STAGE" -type f -exec chmod 644 {} +
chmod 755 "$share/mic-control" "$STAGE/DEBIAN/postinst" "$STAGE/DEBIAN/postrm"
(cd "$STAGE" && find . -path ./DEBIAN -prune -o -type f -printf '%P\0' | LC_ALL=C sort -z | xargs -0 md5sum) \
    > "$STAGE/DEBIAN/md5sums"
chmod 644 "$STAGE/DEBIAN/md5sums"

# Depends: libadwaita 1.7 (Adw.ToggleGroup) and WirePlumber 0.5 (node.dont-fallback) are the newest
# parts the app needs: Debian 13, Ubuntu 25.04 and later. librubberband3 (Rubber Band 4) gives the
# girl and brute voices their real sound; without it they work through a plainer shifter.
# GNOME shows the panel icon only with the AppIndicator extension; it would pull in gnome-shell elsewhere
# (KDE and Xfce show such icons on their own), so it is only suggested.
cat > "$STAGE/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Architecture: $ARCH
Maintainer: $MAINTAINER
Installed-Size: $(du -sk --exclude=DEBIAN "$STAGE" | cut -f1)
Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.7), gir1.2-gstreamer-1.0, gstreamer1.0-pipewire, gstreamer1.0-plugins-good, pipewire (>= 1.2), pipewire-bin, libpipewire-0.3-modules, libspa-0.2-modules, wireplumber (>= 0.5), swh-plugins, libc6 (>= $glibc)
Recommends: librubberband3
Suggests: gnome-shell-extension-appindicator
Section: sound
Priority: optional
Homepage: https://github.com/divipro24/presonus-revelator-dynamic
Description: настройка USB-микрофона PreSonus Revelator Dynamic
 Окно «Микрофон» управляет самим Revelator Dynamic: выключение с красной
 лампочкой, чувствительность, пресеты и наушники. Через PipeWire приложение
 даёт два виртуальных микрофона: с обработкой голоса (гейт, компрессор,
 эквалайзер, шумоподавление) и с эффектами (изменение голоса, эхо,
 реверберация). С другими USB-микрофонами работает обработка, без управления
 самим микрофоном.
 .
 Значок в верхней панели показывает, включён ли микрофон, и остаётся после
 закрытия окна. Под ним на 3 секунды появляется уровень, когда вы крутите
 ручку на микрофоне (в GNOME, через расширение «Mic Control OSD» из пакета).
 Интерфейс на русском и английском, есть запуск при входе в систему.
EOF

mkdir -p "$OUT"
dpkg-deb --root-owner-group -Zxz --build "$STAGE" "$DEB" >/dev/null
echo "Готово: $DEB"
echo "Установка: sudo apt install '$DEB'"
