"""Desktop entries: start at login (~/.config/autostart) and the name in the app menu.

The autostart entry is the setting itself: the switch is on while the file is there. It runs the
launcher next to the package (~/.local/share/mic-control or /usr/share/mic-control), and TryExec makes
the desktop skip it once the app is removed.
"""

import os

from .i18n import _

APP_ID = "local.mic_control.MicControl"
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAUNCHER = os.path.join(_ROOT, "mic-control")
_CONFIG = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
_DATA = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
AUTOSTART_PATH = os.path.join(_CONFIG, "autostart", APP_ID + ".desktop")
USER_LAUNCHER = os.path.join(_DATA, "applications", APP_ID + ".desktop")
NAMED_KEYS = ("Name", "GenericName", "Comment")


def names():
    """Name, generic name and comment in the app's language."""
    return {
        "Name": _("Микрофон"),
        "GenericName": _("Настройки микрофона"),
        "Comment": _("Громкость, прослушивание и обработка звука микрофона"),
    }


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _value(text, key):
    for line in text.splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip()
    return None


def autostart_enabled():
    text = _read(AUTOSTART_PATH)
    if text is None:
        return False
    return (_value(text, "Hidden") or "").lower() != "true" \
        and (_value(text, "X-GNOME-Autostart-enabled") or "").lower() != "false"


def _exec_arg(path):
    """A path as an Exec argument: quoted by the Desktop Entry rules when it has to be."""
    if all(c.isalnum() or c in "/._-+~" for c in path):
        return path
    for ch in ("\\", '"', "`", "$"):
        path = path.replace(ch, "\\" + ch)
    return '"' + path.replace("\\", "\\\\") + '"'


def autostart_text(background):
    exe = _exec_arg(LAUNCHER)
    n = names()
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={n['Name']}\n"
        f"Comment={n['Comment']}\n"
        f"Exec={exe}{' --background' if background else ''}\n"
        f"TryExec={LAUNCHER}\n"
        "Icon=audio-input-microphone\n"
        "Terminal=false\n"
        "NoDisplay=true\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


def set_autostart(on, background=True):
    if on:
        _write(AUTOSTART_PATH, autostart_text(background))
    else:
        try:
            os.remove(AUTOSTART_PATH)
        except FileNotFoundError:
            pass


def refresh_autostart(background=True):
    """Keep an enabled entry in line with this copy of the app, its language and the icon setting."""
    if autostart_enabled() and _read(AUTOSTART_PATH) != autostart_text(background):
        set_autostart(True, background)


def sync_launcher():
    """The menu entry ./install.sh puts in ~/.local/share/applications follows the app's language.
    (The .deb's entry in /usr/share is translated the usual way: it follows the system's language.)"""
    text = _read(USER_LAUNCHER)
    if text is None or "X-Mic-Control=true" not in text:
        return
    n = names()
    out = []
    for line in text.splitlines():
        key = line.split("=", 1)[0].split("[", 1)[0]
        if "=" in line and key in NAMED_KEYS:
            if "[" not in line.split("=", 1)[0]:
                out.append(f"{key}={n[key]}")
            continue                        # translations are dropped: the app's language wins
        out.append(line)
    new = "\n".join(out) + "\n"
    if new != text:
        _write(USER_LAUNCHER, new)
