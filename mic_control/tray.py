"""Icon in the top bar: shows whether the mic is on; its menu switches the mic and opens the window.

It is a StatusNotifierItem with a com.canonical.dbusmenu menu, served over D-Bus with Gio, so no extra
library is needed. Ubuntu's GNOME shows such icons through the AppIndicator extension (on by default),
KDE Plasma and Xfce show them on their own. Where no panel shows them, `available` stays False and
the app knows that a hidden window would leave nothing on screen.
"""

from gi.repository import Gio, GLib

WATCHER = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
ITEM_IFACE = "org.kde.StatusNotifierItem"
ITEM_PATH = "/StatusNotifierItem"
MENU_IFACE = "com.canonical.dbusmenu"
MENU_PATH = "/MenuBar"

# No Activate method on purpose: GNOME's extension then opens the menu on the first click instead of
# waiting to see whether a double click follows. A middle click (SecondaryActivate) switches the mic.
ITEM_XML = """<node><interface name="org.kde.StatusNotifierItem">
  <property name="Category" type="s" access="read"/>
  <property name="Id" type="s" access="read"/>
  <property name="Title" type="s" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="WindowId" type="i" access="read"/>
  <property name="IconThemePath" type="s" access="read"/>
  <property name="IconName" type="s" access="read"/>
  <property name="IconPixmap" type="a(iiay)" access="read"/>
  <property name="OverlayIconName" type="s" access="read"/>
  <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
  <property name="AttentionIconName" type="s" access="read"/>
  <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
  <property name="AttentionMovieName" type="s" access="read"/>
  <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
  <property name="ItemIsMenu" type="b" access="read"/>
  <property name="Menu" type="o" access="read"/>
  <method name="ContextMenu"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
  <method name="SecondaryActivate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
  <method name="Scroll"><arg name="delta" type="i" direction="in"/><arg name="orientation" type="s" direction="in"/></method>
  <signal name="NewTitle"/>
  <signal name="NewIcon"/>
  <signal name="NewAttentionIcon"/>
  <signal name="NewOverlayIcon"/>
  <signal name="NewToolTip"/>
  <signal name="NewStatus"><arg name="status" type="s"/></signal>
  <signal name="NewIconThemePath"><arg name="icon_theme_path" type="s"/></signal>
  <signal name="NewMenu"/>
</interface></node>"""

MENU_XML = """<node><interface name="com.canonical.dbusmenu">
  <property name="Version" type="u" access="read"/>
  <property name="TextDirection" type="s" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="IconThemePath" type="as" access="read"/>
  <method name="GetLayout">
    <arg name="parentId" type="i" direction="in"/>
    <arg name="recursionDepth" type="i" direction="in"/>
    <arg name="propertyNames" type="as" direction="in"/>
    <arg name="revision" type="u" direction="out"/>
    <arg name="layout" type="(ia{sv}av)" direction="out"/>
  </method>
  <method name="GetGroupProperties">
    <arg name="ids" type="ai" direction="in"/>
    <arg name="propertyNames" type="as" direction="in"/>
    <arg name="properties" type="a(ia{sv})" direction="out"/>
  </method>
  <method name="GetProperty">
    <arg name="id" type="i" direction="in"/>
    <arg name="name" type="s" direction="in"/>
    <arg name="value" type="v" direction="out"/>
  </method>
  <method name="Event">
    <arg name="id" type="i" direction="in"/>
    <arg name="eventId" type="s" direction="in"/>
    <arg name="data" type="v" direction="in"/>
    <arg name="timestamp" type="u" direction="in"/>
  </method>
  <method name="EventGroup">
    <arg name="events" type="a(isvu)" direction="in"/>
    <arg name="idErrors" type="ai" direction="out"/>
  </method>
  <method name="AboutToShow">
    <arg name="id" type="i" direction="in"/>
    <arg name="needUpdate" type="b" direction="out"/>
  </method>
  <method name="AboutToShowGroup">
    <arg name="ids" type="ai" direction="in"/>
    <arg name="updatesNeeded" type="ai" direction="out"/>
    <arg name="idErrors" type="ai" direction="out"/>
  </method>
  <signal name="ItemsPropertiesUpdated">
    <arg name="updatedProps" type="a(ia{sv})"/>
    <arg name="removedProps" type="a(ias)"/>
  </signal>
  <signal name="LayoutUpdated">
    <arg name="revision" type="u"/>
    <arg name="parent" type="i"/>
  </signal>
  <signal name="ItemActivationRequested">
    <arg name="id" type="i"/>
    <arg name="timestamp" type="u"/>
  </signal>
</interface></node>"""

# Menu items: a line with the state, the switch, the window, quit.
ROOT, STATE, SEP1, TOGGLE, SHOW, SEP2, QUIT = range(7)
ITEMS = (STATE, SEP1, TOGGLE, SHOW, SEP2, QUIT)


def _s(value):
    return GLib.Variant("s", value)


class Tray:
    """The icon and its menu. `set_state` changes what they show; the callbacks act on the app."""

    def __init__(self, connection, icon_dir, title, on_toggle, on_show, on_quit, on_available=None, shown=True):
        self.conn = connection
        self.icon_dir = icon_dir
        self.title = title
        self.on_toggle, self.on_show, self.on_quit = on_toggle, on_show, on_quit
        self.on_available = on_available
        self.shown = shown              # Status Active / Passive: the setting "icon in the panel"
        self.available = False          # a panel that shows the icon is there
        self.revision = 1
        self.icon = "mic-control-tray-on-symbolic"
        self.tooltip = ""
        self.labels = {STATE: "", TOGGLE: "", SHOW: "", QUIT: ""}
        self.toggle_icon = ""
        self.toggle_enabled = False
        self.state_icon = ""
        item_info = Gio.DBusNodeInfo.new_for_xml(ITEM_XML).interfaces[0]
        menu_info = Gio.DBusNodeInfo.new_for_xml(MENU_XML).interfaces[0]
        self.reg_ids = [
            connection.register_object(ITEM_PATH, item_info, self._item_call, self._item_get, None),
            connection.register_object(MENU_PATH, menu_info, self._menu_call, self._menu_get, None),
        ]
        self.watch_id = Gio.bus_watch_name_on_connection(
            connection, WATCHER, Gio.BusNameWatcherFlags.NONE, self._watcher_up, self._watcher_down)

    # ----- what it shows ------------------------------------------------------------------------

    def set_state(self, icon, tooltip, state, state_icon, toggle, toggle_icon, toggle_enabled, show, quit_label):
        """Icon name (from icon_dir), a one-line state, and the menu's labels."""
        labels = {STATE: state, TOGGLE: toggle, SHOW: show, QUIT: quit_label}
        menu = (labels, state_icon, toggle_icon, toggle_enabled)
        if menu != (self.labels, self.state_icon, self.toggle_icon, self.toggle_enabled):
            self.labels, self.state_icon, self.toggle_icon, self.toggle_enabled = menu
            self.revision += 1
            self._emit(MENU_PATH, MENU_IFACE, "LayoutUpdated", GLib.Variant("(ui)", (self.revision, ROOT)))
        if icon != self.icon:
            self.icon = icon
            self._emit(ITEM_PATH, ITEM_IFACE, "NewIcon")
        if tooltip != self.tooltip:
            self.tooltip = tooltip
            self._emit(ITEM_PATH, ITEM_IFACE, "NewToolTip")

    def set_title(self, title):
        if title != self.title:
            self.title = title
            self._emit(ITEM_PATH, ITEM_IFACE, "NewTitle")

    def set_shown(self, shown):
        """Show or hide the icon. Hidden, it stays registered with the status Passive."""
        if shown != self.shown:
            self.shown = shown
            self._emit(ITEM_PATH, ITEM_IFACE, "NewStatus", GLib.Variant("(s)", (self._status(),)))

    def close(self):
        Gio.bus_unwatch_name(self.watch_id)
        for reg in self.reg_ids:
            self.conn.unregister_object(reg)
        self.reg_ids = []

    # ----- registration -------------------------------------------------------------------------

    def _status(self):
        return "Active" if self.shown else "Passive"

    def _set_available(self, available):
        if available != self.available:
            self.available = available
            if self.on_available:
                self.on_available(available)

    def _watcher_up(self, conn, _name, _owner):
        def registered(c, result):
            try:
                c.call_finish(result)
            except GLib.Error:
                self._set_available(False)
                return
            # The watcher may run without a panel to show the icons (rare, but then nothing is seen).
            c.call(WATCHER, WATCHER_PATH, "org.freedesktop.DBus.Properties", "Get",
                   GLib.Variant("(ss)", (WATCHER, "IsStatusNotifierHostRegistered")),
                   GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE, 2000, None, host_known)

        def host_known(c, result):
            try:
                self._set_available(bool(c.call_finish(result).unpack()[0]))
            except GLib.Error:
                self._set_available(True)       # can't ask: the watcher alone usually means a panel

        conn.call(WATCHER, WATCHER_PATH, WATCHER, "RegisterStatusNotifierItem",
                  GLib.Variant("(s)", (ITEM_PATH,)), None, Gio.DBusCallFlags.NONE, 5000, None, registered)

    def _watcher_down(self, _conn, _name):
        self._set_available(False)

    def _emit(self, path, iface, signal, params=None):
        if self.reg_ids:
            try:
                self.conn.emit_signal(None, path, iface, signal, params)
            except GLib.Error:
                pass

    # ----- org.kde.StatusNotifierItem -----------------------------------------------------------

    def _item_get(self, _conn, _sender, _path, _iface, prop):
        empty = GLib.Variant("a(iiay)", [])
        values = {
            "Category": _s("Hardware"),
            "Id": _s("mic-control"),
            "Title": _s(self.title),
            "Status": _s(self._status()),
            "WindowId": GLib.Variant("i", 0),
            "IconThemePath": _s(self.icon_dir),
            "IconName": _s(self.icon),
            "IconPixmap": empty,
            "OverlayIconName": _s(""),
            "OverlayIconPixmap": empty,
            "AttentionIconName": _s(""),
            "AttentionIconPixmap": empty,
            "AttentionMovieName": _s(""),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", (self.icon, [], self.title, self.tooltip)),
            "ItemIsMenu": GLib.Variant("b", True),
            "Menu": GLib.Variant("o", MENU_PATH),
        }
        return values.get(prop)

    def _item_call(self, _conn, _sender, _path, _iface, method, _params, invocation):
        if method == "SecondaryActivate":
            GLib.idle_add(self._call, self.on_toggle)
        invocation.return_value(None)

    @staticmethod
    def _call(callback):
        callback()
        return False

    # ----- com.canonical.dbusmenu ---------------------------------------------------------------

    def _menu_get(self, _conn, _sender, _path, _iface, prop):
        return {
            "Version": GLib.Variant("u", 3),
            "TextDirection": _s("ltr"),
            "Status": _s("normal"),
            "IconThemePath": GLib.Variant("as", []),
        }.get(prop)

    def _props(self, item_id, names=()):
        if item_id == ROOT:
            props = {"children-display": _s("submenu")}
        elif item_id in (SEP1, SEP2):
            props = {"type": _s("separator")}
        else:
            props = {"label": _s(self.labels[item_id])}
            if item_id == STATE:
                props["enabled"] = GLib.Variant("b", False)
                if self.state_icon:
                    props["icon-name"] = _s(self.state_icon)
            elif item_id == TOGGLE:
                props["enabled"] = GLib.Variant("b", self.toggle_enabled)
                if self.toggle_icon:
                    props["icon-name"] = _s(self.toggle_icon)
        if names:
            props = {k: v for k, v in props.items() if k in names}
        return props

    def _layout(self, item_id, depth, names):
        children = []
        if item_id == ROOT and depth != 0:
            children = [GLib.Variant("(ia{sv}av)", self._layout(i, depth - 1, names)) for i in ITEMS]
        return (item_id, self._props(item_id, names), children)

    def _menu_call(self, _conn, _sender, _path, _iface, method, params, invocation):
        args = params.unpack()
        if method == "GetLayout":
            parent, depth, names = args
            if parent != ROOT and parent not in ITEMS:
                invocation.return_dbus_error("com.canonical.dbusmenu.Error", f"No item {parent}")
                return
            layout = self._layout(parent, depth, set(names))
            invocation.return_value(GLib.Variant("(u(ia{sv}av))", (self.revision, layout)))
        elif method == "GetGroupProperties":
            ids, names = args
            found = [(i, self._props(i, set(names))) for i in ids if i == ROOT or i in ITEMS]
            invocation.return_value(GLib.Variant("(a(ia{sv}))", (found,)))
        elif method == "GetProperty":
            item_id, name = args
            value = self._props(item_id).get(name) if item_id == ROOT or item_id in ITEMS else None
            if value is None:
                invocation.return_dbus_error("com.canonical.dbusmenu.Error", f"No property {name}")
            else:
                invocation.return_value(GLib.Variant("(v)", (value,)))
        elif method == "Event":
            item_id, event, _data, _time = args
            self._event(item_id, event)
            invocation.return_value(None)
        elif method == "EventGroup":
            errors = []
            for item_id, event, _data, _time in args[0]:
                if item_id == ROOT or item_id in ITEMS:
                    self._event(item_id, event)
                else:
                    errors.append(item_id)
            invocation.return_value(GLib.Variant("(ai)", (errors,)))
        elif method == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (False,)))
        elif method == "AboutToShowGroup":
            invocation.return_value(GLib.Variant("(aiai)", ([], [])))
        else:
            invocation.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", method)

    def _event(self, item_id, event):
        if event != "clicked":
            return
        callback = {TOGGLE: self.on_toggle if self.toggle_enabled else None,
                    SHOW: self.on_show, QUIT: self.on_quit}.get(item_id)
        if callback:
            GLib.idle_add(self._call, callback)
