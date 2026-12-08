#!/usr/bin/env bash
# Install Mic Control for the current user (no root needed).
# Usage: ./install.sh            — install or update
#        ./install.sh --uninstall — remove the app and the processing service
# Direct control of the Revelator (hardware mute, gain) also needs a udev rule, installed
# once with sudo; the script only prints that command, it never runs sudo itself.
set -euo pipefail

APP_ID="local.mic_control.MicControl"
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/.local/share/mic-control"
BIN="$HOME/.local/bin/mic-control"
DESKTOP="$HOME/.local/share/applications/$APP_ID.desktop"
AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/$APP_ID.desktop"
UNIT="mic-control-chain.service"
RULE_NAME="70-revelator-dynamic.rules"
RULE_SYS="/etc/udev/rules.d/$RULE_NAME"
RULE_PKG="/usr/lib/udev/rules.d/$RULE_NAME"     # installed by the .deb package
EXT_UUID="mic-control-osd@mic-control.local"   # the level popup's GNOME Shell extension (see below)
EXT_DEST="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/$EXT_UUID"
EXT_FILES=(metadata.json extension.js stylesheet.css)

# A running copy (maybe just the icon in the panel) is asked to quit through its "quit" action.
quit_running_app() {
    gdbus call --session --dest "$APP_ID" --object-path "/${APP_ID//./\/}" \
        --method org.gtk.Actions.Activate quit "[]" "{}" >/dev/null 2>&1
}

if [[ "${1:-}" == "--uninstall" ]]; then
    quit_running_app || true
    systemctl --user disable --now "$UNIT" 2>/dev/null || true
    rm -f "$HOME/.config/systemd/user/$UNIT"
    systemctl --user daemon-reload
    rm -rf "$DEST" "$BIN" "$DESKTOP" "$AUTOSTART" "$EXT_DEST"
    echo "Удалено. Настройки остались в ~/.config/mic-control (удалите вручную, если не нужны)."
    if [[ -e "$RULE_SYS" ]]; then
        echo "Правило доступа к микрофону удаляется отдельно (спросит пароль):"
        echo "  sudo rm $RULE_SYS && sudo udevadm control --reload-rules"
    fi
    exit 0
fi

for cmd in pw-dump pw-cli pw-loopback wpctl pipewire; do
    command -v "$cmd" >/dev/null || { echo "Нет команды $cmd — нужен PipeWire с WirePlumber." >&2; exit 1; }
done
python3 - <<'EOF' || { echo "Нужны пакеты: python3-gi gir1.2-adw-1 gir1.2-gst-plugins-base-1.0 gstreamer1.0-pipewire" >&2; exit 1; }
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1"); gi.require_version("Gst", "1.0")
from gi.repository import Gst
Gst.init(None)
assert Gst.ElementFactory.find("pipewiresrc") and Gst.ElementFactory.find("level")
EOF
for plugin in sc4m_1916 gate_1410 hard_limiter_1413; do
    [[ -e "/usr/lib/ladspa/$plugin.so" ]] || { echo "Нет LADSPA-плагина $plugin — установите swh-plugins." >&2; exit 1; }
done

mkdir -p "$DEST" "$(dirname "$BIN")" "$(dirname "$DESKTOP")"
rm -rf "$DEST/mic_control" "$DEST/udev"
cp -r "$SRC/mic_control" "$SRC/udev" "$DEST/"
cp "$SRC/mic-control" "$DEST/"
find "$DEST" -name __pycache__ -type d -prune -exec rm -rf {} +
ln -sf "$DEST/mic-control" "$BIN"

# The voice shifter for the girl and brute voices (plugins/voice_shift.c): a small LADSPA plugin
# around the Rubber Band library. Without it those voices use swh's plainer pitch shifter.
# Built to a temporary name and moved into place: the running service may have the old one loaded.
mkdir -p "$DEST/plugins"
voice_so="$DEST/plugins/mic_control_voice.so"
simpler="голоса «Девушка» и «Брутальный» будут звучать проще (как мультяшные)"
if ! command -v cc >/dev/null; then
    rm -f "$voice_so"
    echo "Нет компилятора C (пакет gcc): $simpler. Установите gcc и запустите ./install.sh ещё раз."
elif ! python3 -c 'import ctypes; ctypes.CDLL("librubberband.so.3")' 2>/dev/null; then
    rm -f "$voice_so"
    echo "Нет библиотеки Rubber Band (пакет librubberband3): $simpler."
elif cc -O2 -fPIC -shared -o "$voice_so.tmp" "$SRC/plugins/voice_shift.c" -lm; then
    mv -f "$voice_so.tmp" "$voice_so"
else
    rm -f "$voice_so" "$voice_so.tmp"
    echo "Не удалось собрать модуль изменения голоса: $simpler."
fi

# The app keeps this entry's name in its own language (X-Mic-Control marks the entry as the app's).
cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=Microphone
Name[ru]=Микрофон
GenericName=Microphone Settings
GenericName[ru]=Настройки микрофона
Comment=Volume, monitoring and sound processing for your microphone
Comment[ru]=Громкость, прослушивание и обработка звука микрофона
Exec=$DEST/mic-control
Icon=audio-input-microphone
Terminal=false
Categories=AudioVideo;Audio;
Keywords=microphone;mic;pipewire;revelator;микрофон;
StartupNotify=true
X-Mic-Control=true
EOF
update-desktop-database "$(dirname "$DESKTOP")" 2>/dev/null || true

# The level popup under the panel icon (turning the mic's knob) is drawn by GNOME Shell through a small
# extension. GNOME finds a new or changed extension only at login; the app then turns it on by itself.
ext_changed=0
if command -v gnome-shell >/dev/null 2>&1; then
    for f in "${EXT_FILES[@]}"; do
        cmp -s "$SRC/gnome-shell-extension/$f" "$EXT_DEST/$f" || ext_changed=1
    done
    if (( ext_changed )); then
        mkdir -p "$EXT_DEST"
        for f in "${EXT_FILES[@]}"; do
            install -m 644 "$SRC/gnome-shell-extension/$f" "$EXT_DEST/$f"
        done
    fi
fi

# Restart the processing service so it picks up updated code paths.
if systemctl --user is-active --quiet "$UNIT"; then
    systemctl --user restart "$UNIT"
fi
echo "Готово: «Микрофон» есть в меню приложений (или команда mic-control)."
if gdbus call --session --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus \
        --method org.freedesktop.DBus.NameHasOwner "$APP_ID" 2>/dev/null | grep -q true; then
    echo "Приложение сейчас запущено в старой версии: закройте его (меню → «Выйти») и откройте снова."
fi
if (( ext_changed )); then
    echo "Уровень на экране при повороте ручки (расширение GNOME «Mic Control OSD») заработает после нового входа в систему."
fi

# The udev rule lets the desktop user reach the mic's control interface (mute with the red
# lamp, gain). Without it the app still works, but mutes only inside the computer.
if ! cmp -s "$DEST/udev/$RULE_NAME" "$RULE_SYS" && ! cmp -s "$DEST/udev/$RULE_NAME" "$RULE_PKG"; then
    [[ -e "$RULE_SYS" ]] && what="обновить" || what="один раз выполнить"
    echo
    echo "Чтобы приложение управляло самим микрофоном (кнопка с лампочкой, чувствительность, пресеты, наушники),"
    echo "нужно $what в терминале (спросит пароль):"
    echo "  sudo install -m 644 '$DEST/udev/$RULE_NAME' /etc/udev/rules.d/ && sudo udevadm control --reload-rules && sudo udevadm trigger --action=change --subsystem-match=usb --attr-match=idVendor=194f"
fi
