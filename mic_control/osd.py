"""The level popup under the app's top bar icon, shown when the knob on the mic is turned.

GNOME draws it: the shell extension in gnome-shell-extension/ ("Mic Control OSD", installed with the app)
exports Show() on the shell's bus name. Under Wayland an app has no way to put a window over all others
at a place of its choosing; a shell extension can. Without the extension the calls fail quietly and
`state` tells the preferences what is missing. The extension finds the icon by the caller's bus name, so
the calls go over the same connection as the icon (tray.py).
"""

from gi.repository import Gio, GLib

UUID = "mic-control-osd@mic-control.local"
SHELL = "org.gnome.Shell"
OSD_PATH = "/local/mic_control/Osd"
OSD_IFACE = "local.mic_control.Osd"
EXT_PATH = "/org/gnome/Shell"
EXT_IFACE = "org.gnome.Shell.Extensions"

# What the preferences say about the extension
READY = "ready"         # running
OFF = "off"             # installed, turned off (in the Extensions app, or never turned on)
BROKEN = "broken"       # failed to start, or made for another GNOME version
MISSING = "missing"     # the shell doesn't know it: not installed, or installed after this login
NO_GNOME = "no-gnome"   # another desktop: no GNOME Shell on the bus

# GNOME Shell's ExtensionState (js/misc/extensionUtils.js)
_ACTIVE, _ERROR, _OUT_OF_DATE, _DOWNLOADING, _UNINSTALLED = 1, 3, 4, 5, 99


def _state_from_info(info):
    state = info.get("state")
    if not isinstance(state, (int, float)) or state in (_DOWNLOADING, _UNINSTALLED):
        return MISSING
    if state == _ACTIVE:
        return READY
    if state in (_ERROR, _OUT_OF_DATE):
        return BROKEN
    return OFF


class Osd:
    def __init__(self, connection, on_state=None):
        self.conn = connection
        self.on_state = on_state
        self.state = MISSING
        self.sub = connection.signal_subscribe(
            SHELL, EXT_IFACE, "ExtensionStateChanged", EXT_PATH, UUID, Gio.DBusSignalFlags.NONE,
            self._on_state_changed)
        self.refresh()

    def show(self, icon, title, value, level):
        """Show or update the popup: an icon name, a title, the value as text and a 0..1 bar."""
        self.conn.call(SHELL, OSD_PATH, OSD_IFACE, "Show",
                       GLib.Variant("(sssd)", (icon, title, value, min(max(float(level), 0.0), 1.0))),
                       None, Gio.DBusCallFlags.NO_AUTO_START, 1000, None, self._ignore)

    def refresh(self):
        self.conn.call(SHELL, EXT_PATH, EXT_IFACE, "GetExtensionInfo", GLib.Variant("(s)", (UUID,)),
                       GLib.VariantType("(a{sv})"), Gio.DBusCallFlags.NO_AUTO_START, 3000, None, self._got_info)

    def enable(self):
        """Turn the extension on, as the Extensions app does (it starts right away if the shell knows it)."""
        def done(conn, result):
            self._ignore(conn, result)
            self.refresh()
        self.conn.call(SHELL, EXT_PATH, EXT_IFACE, "EnableExtension", GLib.Variant("(s)", (UUID,)),
                       None, Gio.DBusCallFlags.NO_AUTO_START, 3000, None, done)

    def close(self):
        if self.sub:
            self.conn.signal_unsubscribe(self.sub)
            self.sub = 0

    def _got_info(self, conn, result):
        try:
            info = conn.call_finish(result).unpack()[0]
        except GLib.Error as e:
            unknown = e.matches(Gio.dbus_error_quark(), Gio.DBusError.SERVICE_UNKNOWN) or \
                e.matches(Gio.dbus_error_quark(), Gio.DBusError.NAME_HAS_NO_OWNER)
            self._set(NO_GNOME if unknown else MISSING)
            return
        self._set(_state_from_info(info))

    def _on_state_changed(self, _conn, _sender, _path, _iface, _signal, params):
        _uuid, info = params.unpack()
        self._set(_state_from_info(info))

    def _set(self, state):
        if state != self.state:
            self.state = state
            if self.on_state:
                self.on_state(state)

    @staticmethod
    def _ignore(conn, result):
        try:
            conn.call_finish(result)
        except GLib.Error:
            pass
