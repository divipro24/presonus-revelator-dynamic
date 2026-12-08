// Mic Control OSD: the level popup of the Mic Control app ("Микрофон").
//
// When the gain or the headphone volume is changed with the knob on the PreSonus Revelator Dynamic,
// the app calls Show() on this object. The popup appears under the app's icon in the top bar, above
// all windows, and fades out 3 seconds after the last change. The app can't do this by itself: under
// Wayland a window has no way to choose its place on the screen or to stay above the others.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';

import * as BarLevel from 'resource:///org/gnome/shell/ui/barLevel.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const APP_BUS_NAME = 'local.mic_control.MicControl';     // only the app itself may show the popup
const OBJECT_PATH = '/local/mic_control/Osd';
const OSD_IFACE = `
<node>
  <interface name="local.mic_control.Osd">
    <method name="Show">
      <arg type="s" name="icon" direction="in"/>
      <arg type="s" name="title" direction="in"/>
      <arg type="s" name="value" direction="in"/>
      <arg type="d" name="level" direction="in"/>
    </method>
  </interface>
</node>`;

const HIDE_TIMEOUT = 3000;          // ms after the last change
const FADE_TIME = 100;              // as GNOME's own volume popup
const LEVEL_ANIMATION_TIME = 100;
const GAP = 6;                      // px under the top bar and from the screen edges
const MAX_TEXT = 48;

function clip(text) {
    return text.length > MAX_TEXT ? `${text.slice(0, MAX_TEXT - 1)}…` : text;
}

class LevelPopup {
    constructor() {
        // .osd-window gives the colours of the theme's own volume popup; stylesheet.css makes it smaller.
        this._box = new St.BoxLayout({
            style_class: 'osd-window mic-control-osd',
            visible: false,
        });
        this._icon = new St.Icon({y_align: Clutter.ActorAlign.CENTER});
        this._box.add_child(this._icon);

        const column = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
        });
        const line = new St.BoxLayout();
        this._title = new St.Label({style_class: 'mic-control-osd-title', x_expand: true});
        this._value = new St.Label({style_class: 'mic-control-osd-value'});
        line.add_child(this._title);
        line.add_child(this._value);
        column.add_child(line);
        this._level = new BarLevel.BarLevel({style_class: 'level', value: 0});
        column.add_child(this._level);
        this._box.add_child(column);

        this._hideId = 0;
        Main.uiGroup.add_child(this._box);
    }

    show(anchor, icon, title, value, level) {
        this._icon.icon_name = icon;
        this._title.text = title;
        this._value.text = value;
        if (this._box.visible) {
            this._level.ease_property('value', level, {
                mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                duration: LEVEL_ANIMATION_TIME,
            });
        } else {
            this._level.value = level;
            global.compositor.disable_unredirect();     // seen over a fullscreen game too
            this._box.opacity = 0;
            this._box.show();
        }
        this._place(anchor);
        Main.uiGroup.set_child_above_sibling(this._box, null);
        // This also takes over from a fade-out in progress, whose onComplete then never runs.
        this._box.ease({
            opacity: 255,
            duration: FADE_TIME,
            mode: Clutter.AnimationMode.EASE_OUT_QUAD,
        });

        if (this._hideId)
            GLib.source_remove(this._hideId);
        this._hideId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, HIDE_TIMEOUT, () => {
            this._hideId = 0;
            this._box.ease({
                opacity: 0,
                duration: FADE_TIME,
                mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                onComplete: () => {
                    this._box.hide();
                    global.compositor.enable_unredirect();
                },
            });
            return GLib.SOURCE_REMOVE;
        });
    }

    // Under the app's icon; without one (the icon is turned off), at the right end of the top bar.
    _place(anchor) {
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return;
        const [, width] = this._box.get_preferred_width(-1);
        let x = monitor.x + monitor.width - width;
        if (anchor) {
            const [anchorX] = anchor.get_transformed_position();
            const [anchorWidth] = anchor.get_transformed_size();
            x = anchorX + (anchorWidth - width) / 2;
        }
        x = Math.min(Math.max(x, monitor.x + GAP), monitor.x + monitor.width - width - GAP);
        // Over a fullscreen window the top bar is hidden: then right at the top of the screen.
        const panelBox = Main.layoutManager.panelBox;
        const y = monitor.y + (panelBox.visible ? panelBox.height : 0) + GAP;
        this._box.set_position(Math.round(x), Math.round(y));
    }

    destroy() {
        if (this._hideId)
            GLib.source_remove(this._hideId);
        this._hideId = 0;
        if (this._box.visible)
            global.compositor.enable_unredirect();
        this._box.destroy();
    }
}

export default class MicControlOsdExtension extends Extension {
    enable() {
        this._popup = new LevelPopup();
        this._dbus = Gio.DBusExportedObject.wrapJSObject(OSD_IFACE, this);
        this._dbus.export(Gio.DBus.session, OBJECT_PATH);
    }

    disable() {
        this._dbus.unexport();
        this._dbus = null;
        this._popup.destroy();
        this._popup = null;
    }

    // D-Bus Show(icon, title, value, level 0..1)
    ShowAsync([icon, title, value, level], invocation) {
        const sender = invocation.get_sender();
        Gio.DBus.session.call('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
            'GetNameOwner', new GLib.Variant('(s)', [APP_BUS_NAME]), new GLib.VariantType('(s)'),
            Gio.DBusCallFlags.NONE, -1, null, (connection, result) => {
                let owner = null;
                try {
                    [owner] = connection.call_finish(result).deepUnpack();
                } catch {
                    // the app isn't running: nobody may show the popup
                }
                if (owner !== sender) {
                    invocation.return_dbus_error('org.freedesktop.DBus.Error.AccessDenied',
                        'Only Mic Control shows this popup');
                    return;
                }
                this._popup?.show(this._findIcon(sender), icon, clip(title), clip(value),
                    Number.isFinite(level) ? Math.min(Math.max(level, 0), 1) : 0);
                invocation.return_value(null);
            });
    }

    // The AppIndicator extension keeps each app icon in Main.panel.statusArea under
    // `appindicator-<bus name>@<object path>`; the app's icon comes from the same connection as the call.
    _findIcon(sender) {
        const prefix = `appindicator-${sender}@`;
        for (const [key, button] of Object.entries(Main.panel.statusArea)) {
            if (key.startsWith(prefix) && button?.visible)
                return button;
        }
        return null;
    }
}
