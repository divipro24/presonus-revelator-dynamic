"""Mic Control — GTK4/libadwaita app to control a USB microphone through PipeWire."""

import copy
import os
import re
import subprocess
import sys
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gst", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gst, Gtk, Pango  # noqa: E402

from . import chain, desktop, i18n, osd, pw, revelator, settings, tray  # noqa: E402
from .i18n import _  # noqa: E402

APP_ID = desktop.APP_ID
HERE = os.path.dirname(os.path.realpath(__file__))
MONITOR_IN = "mic_control_monitor_in"
MONITOR_OUT = "mic_control_monitor_out"
METER_FLOOR = -60.0
METER_FALL = 24.0          # dB per second the bar falls back after a peak
DIGITAL_ZERO = -200.0      # muted Revelator sends exact zeros (level reports -350 dB); a live mic never does
HW_MUTE_DELAY = 0.4        # seconds of digital silence before we call it a mute
POLL_MS = 1500             # devices and the system mute, with the window open
POLL_BACKGROUND_MS = 5000  # the same with the window closed and the app in the panel (no meters then)
HIDDEN_START_WAIT_S = 5    # started without the window: how long a panel has to take the icon
HW_ECHO_GUARD = 1.0        # ignore the mic's reports this long after the user moved a control
HW_RESTORE_GRACE = 1.5     # after restoring, don't take the mic's reports for the user's choice yet
HW_KEEP = ("gain", "preset", "hp_volume", "hp_mute", "blend")      # the mic's settings we remember
HW_TOLERANCE = {"gain": 0.35, "hp_volume": 0.006, "blend": 0.006}
POWER_ON_TOLERANCE = {"gain": 0.05, "hp_volume": 0.002, "blend": 0.002}
UDEV_RULE_NAME = "70-revelator-dynamic.rules"
UDEV_RULE = os.path.join(os.path.dirname(HERE), "udev", UDEV_RULE_NAME)
UDEV_RELOAD = ("sudo udevadm control --reload-rules"
               " && sudo udevadm trigger --action=change --subsystem-match=usb --attr-match=idVendor=194f")
# Texts in these tables are translated where they are shown: the language is set after import.
TABS = (
    ("mic", "Микрофон", "audio-input-microphone-symbolic"),
    ("phones", "Наушники", "audio-headphones-symbolic"),
    ("processing", "Обработка", "mic-control-effects-symbolic"),
)
# "Что слышать" through the computer: setting value and label. Three long labels don't fit side by side
# in a narrow window, so it is a drop-down.
MON_SOURCES = (("raw", "Без обработки"), ("processed", "С обработкой"), ("fx", "С эффектами"))
MON_NAMES = [name for name, _label in MON_SOURCES]
VOICES = (("girl", "Девушка"), ("robot", "Робот"), ("brute", "Брутальный"))
VOICE_NAMES = [name for name, _label in VOICES]
NO_LINK = "Нет связи с самим микрофоном"
PHONES_TEXT = "Подключённые к разъёму на микрофоне: себя в них слышно без задержки"
# The "level on screen" row: what it does, or what its GNOME extension is missing (osd.py)
OSD_TEXTS = {
    osd.READY: "Изменения ручкой на микрофоне на 3 секунды видны под значком в панели",
    osd.OFF: "Расширение GNOME «Mic Control OSD» выключено. Включите его в приложении «Расширения»",
    osd.BROKEN: "Расширение GNOME «Mic Control OSD» не запустилось в этой версии GNOME",
    osd.MISSING: "Нужно расширение GNOME «Mic Control OSD». Оно ставится вместе с приложением "
                 "и заработает после нового входа в систему",
    osd.NO_GNOME: "Работает только в GNOME",
}

CSS = """
levelbar.meter trough { min-height: 8px; }
levelbar.meter.ok block.filled { background-color: #2ec27e; }
levelbar.meter.warn block.filled { background-color: #e5a50a; }
levelbar.meter.hot block.filled { background-color: #e01b24; }
.meter-value { font-feature-settings: "tnum"; min-width: 5.5em; }
.meter-value.muted { color: #e01b24; opacity: 1; font-weight: bold; }
button.mute-button { min-width: 64px; min-height: 64px; padding: 0; }
button.mute-button.muted { background-color: var(--destructive-bg-color); color: var(--destructive-fg-color); }
button.mute-button.muted:hover { background-color: color-mix(in srgb, var(--destructive-bg-color) 88%, white); }
button.mute-button.muted:active { background-color: color-mix(in srgb, var(--destructive-bg-color) 80%, black); }
.status-panel { padding: 6px 0 14px 0; }
"""


def db_to_fraction(db):
    if db is None or db <= METER_FLOOR:
        return 0.0
    return min(1.0, (db - METER_FLOOR) / -METER_FLOOR)


def set_class(widget, name, on):
    if on:
        widget.add_css_class(name)
    else:
        widget.remove_css_class(name)


def hw_values(state):
    return {"gain": state.gain_db, "preset": state.preset, "hp_volume": state.hp_volume,
            "hp_mute": state.hp_muted, "blend": state.blend}


def same(key, a, b, tolerance=HW_TOLERANCE):
    if a is None or b is None:
        return a is None and b is None
    tol = tolerance.get(key)
    return abs(a - b) <= tol if tol is not None else a == b


def is_power_on(values):
    """The mic keeps none of these settings itself: after losing power it always starts like this."""
    return all(same(k, values[k], v, POWER_ON_TOLERANCE) for k, v in revelator.POWER_ON.items())


class Meter:
    """Audio level meter for one PipeWire source, via GStreamer."""

    def __init__(self, on_level):
        self.on_level = on_level
        self.pipeline = None
        self.target = None
        self.peak = None
        self.peak_time = 0.0

    def set_target(self, target):
        if target == self.target and self.pipeline is not None:
            return
        self.stop()
        self.target = target
        if not target:
            self.on_level(None, None, None)
            return
        client = _("Mic Control (индикатор)")
        desc = (
            f'pipewiresrc target-object="{target}" on-disconnect=error client-name="{client}" '
            'stream-properties="props,channelmix.mix-lfe=false" '
            "! audio/x-raw,format=F32LE,channels=2 ! audioconvert ! level interval=50000000 post-messages=true ! fakesink sync=false"
        )
        try:
            self.pipeline = Gst.parse_launch(desc)
        except GLib.Error:
            self.pipeline = None
            return
        bus = self.pipeline.get_bus()
        bus.add_signal_watch()
        bus.connect("message::element", self._on_message)
        bus.connect("message::error", self._on_error)
        self.pipeline.set_state(Gst.State.PLAYING)

    def stop(self):
        if self.pipeline is not None:
            self.pipeline.get_bus().remove_signal_watch()
            self.pipeline.set_state(Gst.State.NULL)
            self.pipeline = None

    def _on_error(self, _bus, _msg):
        target = self.target
        self.stop()
        self.target = None
        GLib.timeout_add_seconds(2, lambda: (self.set_target(target), False)[1])

    def _on_message(self, _bus, msg):
        s = msg.get_structure()
        if not s or s.get_name() != "level":
            return
        peaks = list(s.get_value("peak") or [])[:2]
        rmss = list(s.get_value("rms") or [])[:2]
        if not peaks:
            return
        peak = max(peaks)
        rms = max(rmss) if rmss else peak
        now = time.monotonic()
        if self.peak is None or peak >= self.peak or now - self.peak_time > 1.5:
            self.peak, self.peak_time = peak, now
        self.on_level(rms, self.peak, peak)


class MeterView:
    """One line of the level panel: name, bar and value."""

    def __init__(self, grid, row, title):
        self.title = Gtk.Label(label=title, xalign=0.0)
        self.bar = Gtk.LevelBar(min_value=0.0, max_value=1.0, hexpand=True, valign=Gtk.Align.CENTER)
        self.bar.add_css_class("meter")
        for name in ("low", "high", "full"):
            self.bar.remove_offset_value(name)
        self.bar.update_property([Gtk.AccessibleProperty.LABEL], [_("Уровень: {name}").format(name=title)])
        self.value = Gtk.Label(label="—", xalign=1.0, css_classes=["meter-value", "dim-label"])
        grid.attach(self.title, 0, row, 1, 1)
        grid.attach(self.bar, 1, row, 1, 1)
        grid.attach(self.value, 2, row, 1, 1)
        self.state = None
        self.level = None
        self.level_time = 0.0

    def set_visible(self, visible):
        for w in (self.title, self.bar, self.value):
            w.set_visible(visible)

    def update(self, rms, peak, instant=None, muted=False):
        if muted or rms is None:
            self.level = None
            self.bar.set_value(0.0)
            self.value.set_label(_("выключен") if muted else "—")
            set_class(self.value, "muted", muted)
            return
        self.value.remove_css_class("muted")
        level = instant if instant is not None else rms
        now = time.monotonic()
        if self.level is not None:
            level = max(level, self.level - METER_FALL * (now - self.level_time))
        self.level, self.level_time = level, now
        self.bar.set_value(db_to_fraction(level))
        shown = peak if peak is not None else rms
        state = "hot" if shown > -1.0 else "warn" if shown > -9.0 else "ok"
        if state != self.state:
            if self.state:
                self.bar.remove_css_class(self.state)
            self.bar.add_css_class(state)
            self.state = state
        self.value.set_label(_("тишина") if shown <= METER_FLOOR else unit(shown, "дБ"))


def udev_command():
    """The command that lets the person at the computer reach the mic. The .deb installs the rule itself:
    then it only has to be applied again (reload the rules, re-check the plugged-in mic)."""
    for d in ("/etc/udev/rules.d", "/usr/lib/udev/rules.d", "/lib/udev/rules.d"):
        if os.path.exists(os.path.join(d, UDEV_RULE_NAME)):
            return UDEV_RELOAD
    return f"sudo install -m 644 '{UDEV_RULE}' /etc/udev/rules.d/ && " + UDEV_RELOAD


def ignore_wheel(scale):
    """The mouse wheel scrolls the page past the slider instead of moving it: too easy to change a value by accident.
    Dragging, clicks and the arrow keys still work."""
    for ctrl in list(scale.observe_controllers()):
        if isinstance(ctrl, Gtk.EventControllerScroll):
            scale.remove_controller(ctrl)


def scale_row(title, lo, hi, step, fmt, subtitle=None, digits=0):
    row = Adw.ActionRow(title=title)
    if subtitle:
        row.set_subtitle(subtitle)
    scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
    scale.set_hexpand(True)
    scale.set_size_request(180, -1)
    scale.set_valign(Gtk.Align.CENTER)
    scale.set_draw_value(True)
    scale.set_value_pos(Gtk.PositionType.RIGHT)
    scale.set_digits(digits)
    scale.set_format_value_func(lambda _s, v: fmt(v))
    scale.update_property([Gtk.AccessibleProperty.LABEL], [title])
    ignore_wheel(scale)
    row.add_suffix(scale)
    return row, scale


def unit(v, name, digits=0):
    """A value and its unit, the way the language writes them: 1,5 с or 1.5 s."""
    return f"{i18n.num(v, digits)} {_(name)}"


def percent(v):
    return f"{v:.0f} %" if i18n.language() == "ru" else f"{v:.0f}%"


def fmt_db(v):
    return f"{v:+.0f} {_('дБ')}" if abs(v) >= 0.5 else f"0 {_('дБ')}"


def ratio(v):
    return f"{i18n.num(v, 1)} : 1"


def blend_text(b):
    """Monitor blend -1..1 in words: -1 only yourself, +1 only the computer (UC's curve)."""
    me = 100 if b <= 0 else round((1 - b) * 100)
    pc = 100 if b >= 0 else round((1 + b) * 100)
    return _("Себя {me} %, компьютер {pc} %").format(me=me, pc=pc)


def preset_label(name):
    """Built-in presets are stored under their Russian names and shown in the app's language."""
    return _(name) if name in settings.BUILTIN_PRESETS or name == settings.CUSTOM else name


class MicWindow(Adw.ApplicationWindow):
    def __init__(self, app, background=False):
        super().__init__(application=app, title=_("Микрофон"))
        self.set_default_size(620, 720)
        self.set_size_request(360, 440)
        self.s = settings.load()
        self.mic = None                     # (id, node.name, description)
        self.monitor_proc = None
        self.updating = False               # true while widgets are set from code
        self.last_user_volume = 0.0
        self.live_source = 0
        self.save_source = 0
        self.save_conf = False
        self.structure = None
        self.zero_since = None
        self.hw_muted = False
        self.sw_muted = False
        self.meter_in_id = None
        self.meter_out_id = None
        self.hw_status = None               # link to the mic's own controls: ok/access/busy/...
        self.hw_message = ""
        self.hw_state = None                # last revelator.State
        self.last_user_hw = {}              # setting -> when the user last changed it
        self.hw_restore_until = 0.0
        self.background = background        # window closed, the app lives on as the panel icon
        self.closed = False
        self.poll_source = 0
        self.pref_rows = None               # rows of the open preferences dialog

        # Content: three tabs. The status panel above them stays in view on every tab.
        self.stack = Adw.ViewStack(vexpand=True)
        pages = {
            "mic": self._build_mic_page(),
            "phones": self._build_phones_page(),
            "processing": self._build_processing_page(),
        }
        for name, title, icon in TABS:
            self.stack.add_titled_with_icon(pages[name], name, _(title), icon)

        # Wide window: tabs in the header. Narrow: the title in the header, tabs at the bottom.
        self.title_stack = Gtk.Stack(hhomogeneous=False)
        self.title_stack.add_named(Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE), "tabs")
        self.title_stack.add_named(Adw.WindowTitle(title=_("Микрофон")), "title")
        header = Adw.HeaderBar(title_widget=self.title_stack)
        menu = Gio.Menu()
        menu.append(_("Настройки"), "app.preferences")
        menu.append(_("Выйти"), "app.quit")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, primary=True,
                                       tooltip_text=_("Главное меню")))
        self.banner = Adw.Banner()
        self.banner.connect("button-clicked", self._on_copy_udev)
        self.switcher_bar = Adw.ViewSwitcherBar(stack=self.stack)

        view = Adw.ToolbarView(top_bar_style=Adw.ToolbarStyle.RAISED)
        view.add_top_bar(header)
        view.add_top_bar(self.banner)
        view.add_top_bar(self._build_status_panel())
        view.set_content(self.stack)
        view.add_bottom_bar(self.switcher_bar)
        self.toasts = Adw.ToastOverlay(child=view)
        self.set_content(self.toasts)

        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 520sp"))
        narrow.add_setter(self.switcher_bar, "reveal", True)
        narrow.add_setter(self.title_stack, "visible-child-name", "title")
        # The balance row's end labels take the room its title needs; the subtitle says the same in words.
        for label in self.blend_ends:
            narrow.add_setter(label, "visible", False)
        narrow.add_setter(self.blend, "width-request", 100)
        self.add_breakpoint(narrow)

        if self.s.get("tab") in pages:
            self.stack.set_visible_child_name(self.s["tab"])
        self.stack.connect("notify::visible-child-name", self._on_tab_changed)
        self._add_shortcuts()

        self.meter_in = Meter(self._on_in_level)
        self.meter_out = Meter(lambda r, p, raw: self.meter_out_view.update(r, p, raw))

        self._load_widgets()
        self.refresh_devices()
        self.hw = revelator.HardwareLink(
            on_state=lambda st: GLib.idle_add(self._on_hw_state, st),
            on_status=lambda kind, msg: GLib.idle_add(self._on_hw_status, kind, msg),
        )
        self.hw.start()
        self._set_poll(POLL_BACKGROUND_MS if background else POLL_MS)
        self.connect("close-request", self._on_close)

    # ----- building -------------------------------------------------------

    def _build_status_panel(self):
        self.mute_btn = Gtk.ToggleButton(halign=Gtk.Align.CENTER, css_classes=["circular", "mute-button"])
        self.mute_icon = Gtk.Image(icon_name="audio-input-microphone-symbolic", pixel_size=28)
        self.mute_btn.set_child(self.mute_icon)
        self.mute_btn.update_property([Gtk.AccessibleProperty.LABEL], [_("Выключить микрофон")])
        self.mute_btn.connect("toggled", self._on_mute)
        self.mute_caption = Gtk.Label(css_classes=["caption-heading"])
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER)
        left.append(self.mute_btn)
        left.append(self.mute_caption)

        self.device_label = Gtk.Label(xalign=0.0, ellipsize=Pango.EllipsizeMode.END, css_classes=["heading"])
        grid = Gtk.Grid(column_spacing=12, row_spacing=6)
        self.meter_in_view = MeterView(grid, 0, _("Вход"))
        self.meter_out_view = MeterView(grid, 1, _("После обработки"))
        self.hint = Gtk.Label(xalign=0.0, wrap=True, visible=False, css_classes=["caption", "dim-label"])
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, hexpand=True, valign=Gtk.Align.CENTER)
        right.append(self.device_label)
        right.append(grid)
        right.append(self.hint)

        box = Gtk.Box(spacing=18, margin_start=12, margin_end=12)
        box.append(left)
        box.append(right)
        return Adw.Clamp(maximum_size=600, child=box, css_classes=["status-panel"])

    def _build_mic_page(self):
        page = Adw.PreferencesPage()
        self.hw_group = g = Adw.PreferencesGroup(title=_("На микрофоне"))
        self.gain_row, self.hw_gain = scale_row(
            _("Чувствительность"), revelator.GAIN_MIN, revelator.GAIN_MAX, 1, lambda v: unit(v, "дБ"),
            subtitle=_("Двигается вместе с регулятором на микрофоне"),
        )
        self.hw_gain.connect("value-changed", self._on_hw_gain)
        g.add(self.gain_row)

        self.hw_preset_row = Adw.ActionRow(title=_("Пресет микрофона"),
                                           subtitle=_("Встроенная обработка самого микрофона"))
        self.hw_preset = Adw.ToggleGroup(valign=Gtk.Align.CENTER, homogeneous=True)
        for i in range(revelator.PRESETS):
            self.hw_preset.add(Adw.Toggle(name=str(i), label=str(i + 1), tooltip=_("Пресет {n}").format(n=i + 1)))
        self.hw_preset.update_property([Gtk.AccessibleProperty.LABEL], [_("Пресет микрофона")])
        self.hw_preset.connect("notify::active", self._on_hw_preset)
        self.hw_preset_row.add_suffix(self.hw_preset)
        g.add(self.hw_preset_row)

        self.restore_row = Adw.SwitchRow(
            title=_("Возвращать настройки после сброса"),
            subtitle=_("Без питания микрофон забывает чувствительность, пресет и наушники"),
        )
        self.restore_row.connect("notify::active", self._on_restore_toggle)
        g.add(self.restore_row)
        for row in (self.gain_row, self.hw_preset_row):
            row.set_sensitive(False)
        page.add(g)

        g = Adw.PreferencesGroup(title=_("В компьютере"))
        row, self.vol_scale = scale_row(
            _("Усиление"), 0, 150, 1, percent,
            subtitle=_("Если чувствительности не хватает. 100 % — без изменений"),
        )
        self.vol_scale.add_mark(100, Gtk.PositionType.BOTTOM, None)
        self.vol_scale.connect("value-changed", self._on_mic_volume)
        g.add(row)
        page.add(g)
        return page

    def _build_phones_page(self):
        page = Adw.PreferencesPage()
        self.phones_group = g = Adw.PreferencesGroup(title=_("Наушники в микрофоне"), description=_(PHONES_TEXT))
        self.hp_vol_row, self.hp_vol = scale_row(_("Громкость"), 0, 100, 1, percent)
        self.hp_vol.connect("value-changed", self._on_hp_volume)
        g.add(self.hp_vol_row)
        self.hp_mute_row = Adw.SwitchRow(title=_("Выключить наушники"))
        self.hp_mute_row.connect("notify::active", self._on_hp_mute)
        g.add(self.hp_mute_row)
        # Blend -1..1 as -100..100: left only yourself, right only the computer's sound.
        self.blend_row = Adw.ActionRow(title=_("Баланс"), subtitle=blend_text(0))
        self.blend = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -100, 100, 1)
        self.blend.set_draw_value(False)
        self.blend.set_hexpand(True)
        self.blend.set_size_request(160, -1)
        self.blend.add_mark(0, Gtk.PositionType.BOTTOM, None)
        self.blend.set_has_origin(False)
        ignore_wheel(self.blend)
        self.blend.update_property([Gtk.AccessibleProperty.LABEL], [_("Баланс: себя или звук компьютера")])
        self.blend.connect("value-changed", self._on_blend)
        ends = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        self.blend_ends = (Gtk.Label(label=_("Себя"), css_classes=["dim-label"]),
                           Gtk.Label(label=_("Компьютер"), css_classes=["dim-label"]))
        ends.append(self.blend_ends[0])
        ends.append(self.blend)
        ends.append(self.blend_ends[1])
        self.blend_row.add_suffix(ends)
        g.add(self.blend_row)
        for row in (self.hp_vol_row, self.hp_mute_row, self.blend_row):
            row.set_sensitive(False)
        page.add(g)

        g = Adw.PreferencesGroup(
            title=_("Через компьютер"),
            description=_("В любых наушниках, подключённых к компьютеру. Есть задержка, в Bluetooth — заметная"),
        )
        self.mon_row = Adw.SwitchRow(title=_("Слышать себя"))
        self.mon_row.connect("notify::active", self._on_monitor_toggle)
        g.add(self.mon_row)
        self.mon_src_row = Adw.ComboRow(title=_("Что слышать"),
                                        model=Gtk.StringList.new([_(label) for _name, label in MON_SOURCES]))
        self.mon_src_row.connect("notify::selected", self._on_monitor_source)
        g.add(self.mon_src_row)
        self.mon_vol_row, self.mon_vol = scale_row(_("Громкость"), 0, 100, 1, percent)
        self.mon_vol.connect("value-changed", self._on_monitor_volume)
        g.add(self.mon_vol_row)
        page.add(g)
        return page

    def _build_processing_page(self):
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(
            title=_("Микрофон с обработкой"),
            description=_("Программы видят его как «Микрофон (обработка)» — выберите его в Zoom, OBS, Discord. "
                          "Работает и при закрытом окне"),
        )
        self.proc_row = Adw.SwitchRow(title=_("Обработка звука"))
        self.proc_row.connect("notify::active", self._on_processing_toggle)
        g.add(self.proc_row)
        self.default_row = Adw.SwitchRow(title=_("Микрофон по умолчанию"),
                                         subtitle=_("Программы сами возьмут обработанный звук"))
        self.default_row.connect("notify::active", self._on_default_toggle)
        g.add(self.default_row)

        self.preset_model = Gtk.StringList()
        self.preset_row = Adw.ComboRow(title=_("Пресет обработки"), model=self.preset_model)
        self.preset_row.connect("notify::selected", self._on_preset_selected)
        save_btn = Gtk.Button(icon_name="document-save-symbolic", valign=Gtk.Align.CENTER,
                              tooltip_text=_("Сохранить настройки как пресет"))
        save_btn.add_css_class("flat")
        save_btn.connect("clicked", self._on_save_preset)
        self.del_btn = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER,
                                  tooltip_text=_("Удалить пресет"))
        self.del_btn.add_css_class("flat")
        self.del_btn.connect("clicked", self._on_delete_preset)
        self.preset_row.add_suffix(save_btn)
        self.preset_row.add_suffix(self.del_btn)
        g.add(self.preset_row)
        page.add(g)

        self.effects_group = self._build_effects_group()
        page.add(self.effects_group)
        self.fx_group = self._build_fx_group()
        page.add(self.fx_group)

        # The explanation goes above the row: as its subtitle it left no room for the choice itself.
        self.extra_group = g = Adw.PreferencesGroup(
            title=_("Дополнительно"),
            description=_("У Revelator голос только в левом канале. Пресеты этот выбор не меняют"))
        self.channel_row = Adw.ComboRow(
            title=_("Каналы микрофона"),
            model=Gtk.StringList.new([_("Оба (левый + правый)"), _("Только левый"), _("Только правый")]),
        )
        self.channel_row.connect("notify::selected", self._on_param_changed)
        g.add(self.channel_row)
        page.add(g)
        return page

    def _expander(self, group, title, subtitle):
        row = Adw.ExpanderRow(title=title, subtitle=subtitle, show_enable_switch=True)
        row.connect("notify::enable-expansion", self._on_param_changed)
        group.add(row)
        return row

    def _add_scale(self, expander, *args, **kwargs):
        row, scale = scale_row(*args, **kwargs)
        scale.connect("value-changed", self._on_param_changed)
        expander.add_row(row)
        return scale

    def _build_fx_group(self):
        """Voice changer, echo and reverb: only in the second virtual mic, so each program gets what it needs."""
        g = Adw.PreferencesGroup(
            title=_("Эффекты"),
            description=_("Только во втором микрофоне — «Микрофон (с эффектами)». Выберите его в той программе, "
                          "где нужны эффекты; обычный «Микрофон (обработка)» остаётся без них"),
        )
        self.voice_row = self._expander(g, _("Изменение голоса"), _("Девушка, робот или брутальный голос"))
        self.voice_kind = Adw.ComboRow(title=_("Голос"),
                                       model=Gtk.StringList.new([_(label) for _name, label in VOICES]))
        self.voice_kind.connect("notify::selected", self._on_param_changed)
        self.voice_row.add_row(self.voice_kind)
        self.voice_strength = self._add_scale(self.voice_row, _("Сила эффекта"), 0, 100, 1, percent)

        self.echo_row = self._expander(g, _("Эхо"), _("Повторяет голос с задержкой"))
        self.echo_delay = self._add_scale(self.echo_row, _("Задержка"), 100, 1000, 10, lambda v: unit(v, "мс"))
        self.echo_feedback = self._add_scale(self.echo_row, _("Повторы"), 0, 80, 1, percent,
                                             subtitle=_("Чем больше, тем дольше звучит эхо"))
        self.echo_level = self._add_scale(self.echo_row, _("Громкость эха"), -30, 0, 1, lambda v: unit(v, "дБ"))

        self.rev_row = self._expander(g, _("Реверберация"), _("Объём, как будто вы говорите в зале"))
        self.rev_time = self._add_scale(self.rev_row, _("Длительность"), 0.8, 4.0, 0.1, lambda v: unit(v, "с", 1),
                                        subtitle=_("Комната — до 1\u00a0с, зал — 2\u00a0с, собор — 4\u00a0с"), digits=1)
        self.rev_level = self._add_scale(self.rev_row, _("Громкость отзвука"), -30, 0, 1, lambda v: unit(v, "дБ"))

        listen = Adw.ActionRow(
            title=_("Послушать"),
            subtitle=_("В наушниках самого микрофона эффектов нет — они слышны только через компьютер, с задержкой"),
        )
        btn = Gtk.Button(label=_("Слышать себя"), valign=Gtk.Align.CENTER)
        btn.connect("clicked", self._on_listen_fx)
        listen.add_suffix(btn)
        g.add(listen)
        return g

    def _build_effects_group(self):
        g = Adw.PreferencesGroup(title=_("Обработка голоса"))
        self.ns_row = Adw.SwitchRow(
            title=_("Шумоподавление"),
            subtitle=_("Убирает фон и звук из колонок (WebRTC). Вместе с «Слышать себя» может глушить голос"),
        )
        self.ns_row.connect("notify::active", self._on_param_changed)
        g.add(self.ns_row)

        self.hp_row = self._expander(g, _("Срез низких частот"), _("Убирает гул, стук и дыхание в микрофон"))
        self.hp_freq = self._add_scale(self.hp_row, _("Частота среза"), 40, 200, 5, lambda v: unit(v, "Гц"))

        self.gate_row = self._expander(g, _("Шумовой гейт"), _("Глушит тихий фон в паузах между словами"))
        self.gate_thr = self._add_scale(self.gate_row, _("Порог"), -70, -20, 1, lambda v: unit(v, "дБ"),
                                        subtitle=_("Тише порога — считается фоном"))
        self.gate_range = self._add_scale(self.gate_row, _("Подавление фона"), -90, 0, 1, lambda v: unit(v, "дБ"))

        self.comp_row = self._expander(g, _("Компрессор"), _("Выравнивает громкость тихой и громкой речи"))
        self.comp_thr = self._add_scale(self.comp_row, _("Порог"), -30, 0, 1, lambda v: unit(v, "дБ"))
        self.comp_ratio = self._add_scale(self.comp_row, _("Степень сжатия"), 1, 10, 0.5, ratio, digits=1)
        self.comp_makeup = self._add_scale(self.comp_row, _("Усиление после сжатия"), 0, 18, 1, fmt_db)

        self.eq_row = self._expander(g, _("Эквалайзер"), _("Тембр голоса"))
        self.eq_low = self._add_scale(self.eq_row, _("Низкие (150 Гц)"), -12, 12, 1, fmt_db)
        self.eq_mid = self._add_scale(self.eq_row, _("Разборчивость (3 кГц)"), -12, 12, 1, fmt_db)
        self.eq_high = self._add_scale(self.eq_row, _("Воздух (8 кГц)"), -12, 12, 1, fmt_db)
        for sc in (self.eq_low, self.eq_mid, self.eq_high):
            sc.add_mark(0, Gtk.PositionType.BOTTOM, None)
            sc.set_has_origin(False)

        row, self.gain_scale = scale_row(_("Громкость на выходе"), -12, 12, 1, fmt_db)
        self.gain_scale.add_mark(0, Gtk.PositionType.BOTTOM, None)
        self.gain_scale.set_has_origin(False)
        self.gain_scale.connect("value-changed", self._on_param_changed)
        g.add(row)
        self.lim_row = Adw.SwitchRow(title=_("Ограничитель"), subtitle=_("Не даёт звуку перегружаться и хрипеть"))
        self.lim_row.connect("notify::active", self._on_param_changed)
        g.add(self.lim_row)
        return g

    def _add_shortcuts(self):
        mute = Gio.SimpleAction.new("toggle-mute", None)
        mute.connect("activate", self._on_toggle_mute_action)
        self.add_action(mute)
        # Alt+1..3 open the tabs, like in a browser.
        ctrl = Gtk.ShortcutController(scope=Gtk.ShortcutScope.GLOBAL)
        for i, (name, _title, _icon) in enumerate(TABS):
            action = Gtk.CallbackAction.new(lambda *_a, n=name: self.stack.set_visible_child_name(n) or True)
            ctrl.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string(f"<Alt>{i + 1}"), action=action))
        self.add_controller(ctrl)

    # ----- settings <-> widgets ------------------------------------------

    def _load_widgets(self):
        self.updating = True
        s = self.s
        self.proc_row.set_active(s["processing_enabled"])
        self.default_row.set_active(s["make_default"])
        self.mon_row.set_active(False)
        src = s["monitor"]["source"]
        self.mon_src_row.set_selected(MON_NAMES.index(src) if src in MON_NAMES else 0)
        self.mon_vol.set_value(s["monitor"]["volume"] * 100)
        self.restore_row.set_active(bool(s["mic_hw"].get("restore", True)))
        self._set_processing_widgets(s["processing"])
        self._fill_presets()
        self.updating = False
        self._sync_sensitivity()
        self._update_mute_look()

    def _set_processing_widgets(self, p):
        was = self.updating
        self.updating = True
        self.channel_row.set_selected({"both": 0, "left": 1, "right": 2}.get(p["channel"], 0))
        self.ns_row.set_active(p["ns"])
        self.hp_row.set_enable_expansion(p["highpass"]["on"])
        self.hp_freq.set_value(p["highpass"]["freq"])
        self.gate_row.set_enable_expansion(p["gate"]["on"])
        self.gate_thr.set_value(p["gate"]["threshold"])
        self.gate_range.set_value(p["gate"]["range"])
        self.comp_row.set_enable_expansion(p["comp"]["on"])
        self.comp_thr.set_value(p["comp"]["threshold"])
        self.comp_ratio.set_value(p["comp"]["ratio"])
        self.comp_makeup.set_value(p["comp"]["makeup"])
        self.eq_row.set_enable_expansion(p["eq"]["on"])
        self.eq_low.set_value(p["eq"]["low"])
        self.eq_mid.set_value(p["eq"]["mid"])
        self.eq_high.set_value(p["eq"]["high"])
        voice = p["voice"]
        self.voice_row.set_enable_expansion(voice["on"])
        self.voice_kind.set_selected(VOICE_NAMES.index(voice["kind"]) if voice["kind"] in VOICE_NAMES else 0)
        self.voice_strength.set_value(voice["strength"])
        self.echo_row.set_enable_expansion(p["echo"]["on"])
        self.echo_delay.set_value(p["echo"]["delay"])
        self.echo_feedback.set_value(p["echo"]["feedback"])
        self.echo_level.set_value(p["echo"]["level"])
        self.rev_row.set_enable_expansion(p["reverb"]["on"])
        self.rev_time.set_value(p["reverb"]["time"])
        self.rev_level.set_value(p["reverb"]["level"])
        self.gain_scale.set_value(p["gain"])
        self.lim_row.set_active(p["limiter"])
        for r in (self.hp_row, self.gate_row, self.comp_row, self.eq_row, self.voice_row, self.echo_row, self.rev_row):
            r.set_expanded(False)
        self.updating = was

    def _read_processing(self):
        kind = self.voice_kind.get_selected()
        return {
            "channel": ("both", "left", "right")[self.channel_row.get_selected()],
            "ns": self.ns_row.get_active(),
            "highpass": {"on": self.hp_row.get_enable_expansion(), "freq": round(self.hp_freq.get_value())},
            "gate": {"on": self.gate_row.get_enable_expansion(),
                     "threshold": round(self.gate_thr.get_value()), "range": round(self.gate_range.get_value())},
            "comp": {"on": self.comp_row.get_enable_expansion(), "threshold": round(self.comp_thr.get_value()),
                     "ratio": round(self.comp_ratio.get_value() * 2) / 2, "makeup": round(self.comp_makeup.get_value())},
            "eq": {"on": self.eq_row.get_enable_expansion(), "low": round(self.eq_low.get_value()),
                   "mid": round(self.eq_mid.get_value()), "high": round(self.eq_high.get_value())},
            "voice": {"on": self.voice_row.get_enable_expansion(),
                      "kind": VOICE_NAMES[kind] if kind < len(VOICE_NAMES) else VOICE_NAMES[0],
                      "strength": round(self.voice_strength.get_value())},
            "echo": {"on": self.echo_row.get_enable_expansion(), "delay": round(self.echo_delay.get_value() / 10) * 10,
                     "feedback": round(self.echo_feedback.get_value()), "level": round(self.echo_level.get_value())},
            "reverb": {"on": self.rev_row.get_enable_expansion(), "time": round(self.rev_time.get_value(), 1),
                       "level": round(self.rev_level.get_value())},
            "gain": round(self.gain_scale.get_value()),
            "limiter": self.lim_row.get_active(),
        }

    def _fill_presets(self):
        was = self.updating
        self.updating = True
        names = list(settings.all_presets(self.s).keys())
        current = self.s.get("preset")
        if current not in names:
            names.append(current or settings.CUSTOM)
        self.preset_names = names
        self.preset_model.splice(0, self.preset_model.get_n_items(), [preset_label(n) for n in names])
        self.preset_row.set_selected(names.index(current) if current in names else len(names) - 1)
        self.del_btn.set_sensitive(current in self.s["user_presets"])
        self.updating = was

    def _sync_sensitivity(self):
        on = self.proc_row.get_active()
        for w in (self.default_row, self.preset_row, self.effects_group, self.fx_group, self.extra_group,
                  self.mon_src_row):
            w.set_sensitive(on)
        self.mon_vol_row.set_sensitive(self.mon_row.get_active())
        self.meter_out_view.set_visible(on)

    # ----- devices / polling ---------------------------------------------

    def refresh_devices(self):
        objs = pw.dump()
        mic = pw.find_mic(objs)
        changed = (mic or (None, None))[1] != (self.mic or (None, None))[1]
        self.mic = mic
        self.device_label.set_label(re.sub(r"\s+Analog.*$", "", mic[2]) if mic else _("Микрофон не подключён"))
        if mic and time.monotonic() - self.last_user_volume > 2.0:
            vol, muted = pw.get_volume(mic[0])
            if vol is not None:
                self.updating = True
                self.vol_scale.set_value(round(vol * 100))
                self.sw_muted = bool(muted)
                if not self._hw_ok():
                    self.mute_btn.set_active(self.sw_muted)
                self.updating = False
        self._sync_hw_sensitivity()
        self._sync_banner()
        self._sync_hw_widgets()
        self._update_mute_look()
        if changed:
            self._ensure_chain()
        self._update_meters(objs)

    def _update_meters(self, objs=None):
        if self.background:
            # Nobody looks at them, and a recording meter would keep the mic "in use" for the desktop.
            for meter in (self.meter_in, self.meter_out):
                if meter.pipeline is not None or meter.target is not None:
                    meter.set_target(None)
            self.meter_in_id = self.meter_out_id = None
            return
        # Restart a meter when its source node was re-created (new id).
        in_id = self.mic[0] if self.mic else None
        if in_id != self.meter_in_id:
            self.meter_in.set_target(None)
            self.meter_in_id = in_id
        self.meter_in.set_target(self.mic[1] if self.mic else None)
        out_id = pw.find_node(chain.CHAIN_OUT, objs) if self.s["processing_enabled"] else None
        if out_id != self.meter_out_id:
            self.meter_out.set_target(None)
            self.meter_out_id = out_id
        self.meter_out.set_target(chain.CHAIN_OUT if out_id is not None else None)

    def _poll(self):
        self.refresh_devices()
        return True

    def _set_poll(self, ms):
        if self.poll_source:
            GLib.source_remove(self.poll_source)
        self.poll_source = GLib.timeout_add(ms, self._poll)

    def _sync_banner(self):
        title, button = "", None
        kind = self.hw_status
        if self.mic is None:
            title = _("Микрофон не найден. Подключите его — окно подхватит сам")
        elif kind == "access":
            title = _("Нет доступа к управлению микрофоном по USB. Выполните команду в терминале один раз")
            button = _("Скопировать команду")
        elif kind == "busy":
            title = _("Управление микрофоном занято другой программой — закройте её")
        elif kind == "unsupported":
            title = _("Микрофон в служебном режиме — переподключите его")
        elif kind == "error":
            title = _("Нет связи с микрофоном: {error}").format(error=self.hw_message)
        if title != self.banner.get_title():
            self.banner.set_title(title)
        self.banner.set_button_label(button)
        self.banner.set_revealed(bool(title))

    # ----- processing chain ----------------------------------------------

    def _ensure_chain(self):
        """Bring the service in line with settings. Restart only when needed."""
        if not self.mic:
            return
        p = self.s["processing"]
        mic_name = self.mic[1]
        if not self.s["processing_enabled"]:
            self.structure = None
            self._run_bg(self._bg_stop)
            return
        chain.write_conf(p, mic_name)
        key = chain.structure_key(p, mic_name)
        if not chain.is_active():
            self._run_bg(self._bg_start, False)
        elif chain.running_ns() != p["ns"] or chain.running_graph() != chain.graph_id() \
                or (self.structure and self.structure != key):
            self._run_bg(self._bg_start, True)
        else:
            self._schedule_live()
            self._apply_default()
        self.structure = key

    def _run_bg(self, fn, *args):
        def worker():
            fn(*args)
        threading.Thread(target=worker, daemon=True).start()

    def _bg_start(self, restart):
        chain.start(restart=restart)
        for _ in range(40):
            if pw.find_node(chain.CHAIN_OUT) is not None:
                break
            time.sleep(0.1)
        GLib.idle_add(self._after_start)

    def _after_start(self):
        chain.apply_live(self.s["processing"])
        self._apply_default()
        self._update_meters()
        if self.mon_row.get_active():
            self._start_monitor()
        return False

    def _bg_stop(self):
        chain.stop()
        GLib.idle_add(self._after_stop)

    def _after_stop(self):
        self._apply_default()
        self._update_meters()
        if self.mon_row.get_active():
            self._start_monitor()
        return False

    def _apply_default(self):
        out_id = pw.find_node(chain.CHAIN_OUT)
        current = pw.default_source_name()
        if self.s["processing_enabled"] and self.s["make_default"] and out_id is not None:
            if current != chain.CHAIN_OUT:
                pw.set_default(out_id)
        elif self.mic and current in (chain.CHAIN_OUT, None):
            pw.set_default(self.mic[0])

    def _schedule_live(self):
        if self.live_source:
            return

        def apply():
            self.live_source = 0
            chain.apply_live(self.s["processing"])
            return False
        self.live_source = GLib.timeout_add(60, apply)

    def _schedule_save(self, conf=True):
        """Save settings soon; conf=True also rewrites the chain config (processing changed)."""
        self.save_conf = self.save_conf or conf
        if self.save_source:
            GLib.source_remove(self.save_source)

        def save():
            self.save_source = 0
            settings.save(self.s)
            if self.save_conf and self.mic and self.s["processing_enabled"]:
                chain.write_conf(self.s["processing"], self.mic[1])
            self.save_conf = False
            return False
        self.save_source = GLib.timeout_add(500, save)

    # ----- the mic's own controls (CTRL interface) ------------------------

    def _hw_ok(self):
        return self.hw_status == "ok" and self.hw_state is not None

    def _on_hw_status(self, kind, message):
        self.hw_status, self.hw_message = kind, message
        if kind != "ok":
            self.hw_state = None
            self.updating = True
            self.mute_btn.set_active(self.sw_muted)
            self.updating = False
        self._sync_hw_sensitivity()
        self._sync_banner()
        self._update_mute_look()
        return False

    def _on_hw_state(self, state):
        if self.hw_status != "ok":
            return False
        prev, self.hw_state = self.hw_state, state
        if prev is None:
            self._sync_hw_sensitivity()
        if not self._maybe_restore(prev, state):
            self._remember_hw(state)
            self._show_knob_level(prev, state)
        self._sync_hw_widgets()
        return False

    def _show_knob_level(self, prev, state):
        """A level changed on the mic itself (its knob) pops up under the panel icon for 3 seconds.
        Changes made in this window, and the ones restoring settings, are left out (_hw_quiet)."""
        app = self.get_application()
        if prev is None or not self.s["osd"] or app is None or app.osd is None:
            return
        now = time.monotonic()
        if abs(state.gain_db - prev.gain_db) > 0.05 and self._hw_quiet("gain", now):
            app.osd.show("audio-input-microphone-symbolic", _("Чувствительность"), unit(state.gain_db, "дБ"),
                         (state.gain_db - revelator.GAIN_MIN) / (revelator.GAIN_MAX - revelator.GAIN_MIN))
        elif abs(state.hp_volume - prev.hp_volume) > 0.002 and self._hw_quiet("hp_volume", now):
            app.osd.show("audio-headphones-symbolic", _("Наушники"), percent(state.hp_volume * 100),
                         state.hp_volume)
        elif abs(state.blend - prev.blend) > 0.002 and self._hw_quiet("blend", now):
            app.osd.show("audio-headphones-symbolic", _("Баланс"), blend_text(state.blend), (state.blend + 1) / 2)

    def _sync_hw_sensitivity(self):
        ok = self._hw_ok()
        # The groups about the mic's own controls make sense only for a Revelator.
        revelator_mic = self.mic is None or pw.MIC_HINT.lower() in (self.mic[1] + self.mic[2]).lower()
        self.hw_group.set_visible(revelator_mic)
        self.phones_group.set_visible(revelator_mic)
        for row in (self.gain_row, self.hw_preset_row, self.hp_vol_row, self.hp_mute_row, self.blend_row):
            row.set_sensitive(ok)
        self.hw_group.set_description(None if ok else _(NO_LINK))
        self.phones_group.set_description(_(PHONES_TEXT) if ok else _(NO_LINK))

    def _hw_touch(self, what):
        self.last_user_hw[what] = time.monotonic()

    def _hw_quiet(self, what, now):
        """True once the user has left this control alone long enough to trust the mic's report."""
        return now - self.last_user_hw.get(what, 0.0) > HW_ECHO_GUARD

    def _sync_hw_widgets(self):
        if not self._hw_ok():
            return
        now = time.monotonic()
        st = self.hw_state
        self.updating = True
        if self._hw_quiet("gain", now) and abs(self.hw_gain.get_value() - st.gain_db) > 0.05:
            self.hw_gain.set_value(st.gain_db)
        want = st.muted or self.sw_muted
        if self._hw_quiet("mute", now) and self.mute_btn.get_active() != want:
            self.mute_btn.set_active(want)
        if self._hw_quiet("preset", now) and 0 <= st.preset < revelator.PRESETS \
                and self.hw_preset.get_active() != st.preset:
            self.hw_preset.set_active(st.preset)
        if self._hw_quiet("hp_volume", now) and abs(self.hp_vol.get_value() - st.hp_volume * 100) > 0.5:
            self.hp_vol.set_value(st.hp_volume * 100)
        if self._hw_quiet("hp_mute", now) and self.hp_mute_row.get_active() != st.hp_muted:
            self.hp_mute_row.set_active(st.hp_muted)
        if self._hw_quiet("blend", now) and abs(self.blend.get_value() - st.blend * 100) > 0.5:
            self.blend.set_value(st.blend * 100)
        self.updating = False
        self._update_mute_look()

    def _show_hw_values(self, values):
        """Put values on the widgets right away, before the mic confirms them."""
        self.updating = True
        if "gain" in values:
            self.hw_gain.set_value(values["gain"])
        if "preset" in values:
            self.hw_preset.set_active(values["preset"])
        if "hp_volume" in values:
            self.hp_vol.set_value(values["hp_volume"] * 100)
        if "hp_mute" in values:
            self.hp_mute_row.set_active(values["hp_mute"])
        if "blend" in values:
            self.blend.set_value(values["blend"] * 100)
        self.updating = False

    def _request_hw(self, values):
        for what, value in values.items():
            self._hw_touch(what)
            self.hw.request(what, value)
        self._show_hw_values(values)

    # Restoring: the mic forgets gain, preset and headphone settings when it loses power
    # (replug, reboot, sometimes suspend) and comes back with the same power-on values.

    def _saved_hw(self):
        saved = self.s["mic_hw"]
        out = {}
        for k in HW_KEEP:
            v = saved.get(k)
            if k == "hp_mute":
                good = isinstance(v, bool)
            elif k == "preset":
                good = isinstance(v, int) and not isinstance(v, bool) and 0 <= v < revelator.PRESETS
            else:
                good = isinstance(v, (int, float)) and not isinstance(v, bool)
            if good:
                out[k] = v
        return out

    def _maybe_restore(self, prev, state):
        """After a power loss, bring back the user's settings. Returns True if it did."""
        if not self.s["mic_hw"].get("restore", True):
            return False
        current = hw_values(state)
        if not is_power_on(current):
            return False
        now = time.monotonic()
        if prev is not None:
            # Same connection: a power loss drops several settings in one go, while the knob
            # and this window change one at a time.
            if any(now - when < 2.0 for when in self.last_user_hw.values()):
                return False
            before = hw_values(prev)
            if sum(not same(k, before[k], current[k]) for k in HW_KEEP) < 2:
                return False
        wanted = {k: v for k, v in self._saved_hw().items() if not same(k, v, current[k])}
        if not wanted:
            return False
        undo = {k: current[k] for k in wanted}
        self._request_hw(wanted)
        self.hw_restore_until = now + HW_RESTORE_GRACE
        if self.background:
            # Nobody sees the window: say it with a desktop notification (without the undo button).
            note = Gio.Notification.new(_("Настройки микрофона восстановлены"))
            self.get_application().send_notification("restored", note)
            return True
        toast = Adw.Toast(title=_("Настройки микрофона восстановлены"), button_label=_("Отменить"), timeout=10)
        toast.connect("button-clicked", lambda _t: self._undo_restore(undo))
        self.toasts.add_toast(toast)
        return True

    def _undo_restore(self, values):
        if self._hw_ok():
            self.hw_restore_until = 0.0
            self._request_hw(values)

    def _remember_hw(self, state):
        if time.monotonic() < self.hw_restore_until:
            return
        saved = self.s["mic_hw"]
        changed = False
        for k, v in hw_values(state).items():
            if not same(k, saved.get(k), v):
                saved[k] = round(v, 2) if isinstance(v, float) else v
                changed = True
        if changed:
            self._schedule_save(conf=False)

    def _on_restore_toggle(self, row, _pspec):
        if self.updating:
            return
        self.s["mic_hw"]["restore"] = row.get_active()
        self._schedule_save(conf=False)

    def _on_copy_udev(self, *_args):
        provider = Gdk.ContentProvider.new_for_bytes(
            "text/plain;charset=utf-8", GLib.Bytes.new(udev_command().encode()))
        self.get_clipboard().set_content(provider)
        self.toasts.add_toast(Adw.Toast(title=_("Команда скопирована — вставьте её в терминал, она спросит пароль")))

    def _on_hw_gain(self, scale):
        if self.updating or not self._hw_ok():
            return
        self._hw_touch("gain")
        self.hw.request("gain", scale.get_value())

    def _on_hw_preset(self, group, _pspec):
        index = group.get_active()
        if self.updating or not self._hw_ok() or index >= revelator.PRESETS:
            return
        self._hw_touch("preset")
        self.hw.request("preset", index)

    def _on_hp_volume(self, scale):
        if self.updating or not self._hw_ok():
            return
        self._hw_touch("hp_volume")
        self.hw.request("hp_volume", scale.get_value() / 100)

    def _on_hp_mute(self, row, _pspec):
        if self.updating or not self._hw_ok():
            return
        self._hw_touch("hp_mute")
        self.hw.request("hp_mute", row.get_active())

    def _on_blend(self, scale):
        self.blend_row.set_subtitle(blend_text(scale.get_value() / 100))
        if self.updating or not self._hw_ok():
            return
        self._hw_touch("blend")
        self.hw.request("blend", scale.get_value() / 100)

    # ----- mute -------------------------------------------------------------
    # Without the link we still notice the mute button: a muted Revelator sends exact
    # digital zeros, while a live mic never does.

    def _on_in_level(self, rms, peak, raw_peak=None):
        now = time.monotonic()
        if raw_peak is not None and raw_peak < DIGITAL_ZERO:
            if self.zero_since is None:
                self.zero_since = now
        else:
            self.zero_since = None
        if self._hw_ok():
            hw = self.hw_state.muted
        else:
            hw = (not self.sw_muted and self.zero_since is not None
                  and now - self.zero_since >= HW_MUTE_DELAY)
        if hw != self.hw_muted:
            self.hw_muted = hw
            self._update_mute_look()
        self.meter_in_view.update(rms, peak, raw_peak, muted=hw or self.sw_muted)

    def _update_mute_look(self):
        have_mic = self.mic is not None
        ok = self._hw_ok()
        by_button = have_mic and not ok and self.hw_muted    # only the mic's own button can switch it back
        muted = have_mic and (self.mute_btn.get_active() or by_button)
        self.mute_btn.set_sensitive(have_mic and not by_button)
        if not have_mic:
            icon, caption = "microphone-disabled-symbolic", _("Нет микрофона")
        elif muted:
            icon, caption = "microphone-sensitivity-muted-symbolic", _("Выключен")
        else:
            icon, caption = "audio-input-microphone-symbolic", _("Включён")
        self.mute_icon.set_from_icon_name(icon)
        self.mute_caption.set_label(caption)
        set_class(self.mute_btn, "muted", muted)
        set_class(self.mute_caption, "error", muted)
        set_class(self.mute_caption, "dim-label", not muted)
        if ok:
            tip = _("Включить микрофон") if muted else _("Выключить микрофон")
        else:
            tip = _("Включить звук") if muted else _("Выключить звук в системе")
        self.mute_btn.set_tooltip_text(f"{tip} (Ctrl+M)")
        if by_button:
            hint = _("Выключен кнопкой на самом микрофоне — включите его там же")
        elif ok and self.sw_muted and not self.hw_state.muted:
            hint = _("Звук выключен в системе, а не на самом микрофоне. Нажмите кнопку, чтобы включить")
        else:
            hint = ""
        self.hint.set_label(hint)
        self.hint.set_visible(bool(hint))
        self._sync_tray(have_mic, muted, by_button)

    def _sync_tray(self, have_mic, muted, by_button):
        app = self.get_application()
        icon = app.tray if app is not None else None
        if icon is None:
            return
        if not have_mic:
            name, state = "mic-control-tray-none-symbolic", _("Микрофон не подключён")
        elif muted:
            name = "mic-control-tray-off"
            state = _("Выключен кнопкой на микрофоне") if by_button else _("Микрофон выключен")
        else:
            name, state = "mic-control-tray-on-symbolic", _("Микрофон включён")
        icon.set_state(
            icon=name, tooltip=state, state=state, state_icon="",
            toggle=_("Включить микрофон") if muted else _("Выключить микрофон"),
            toggle_icon="audio-input-microphone-symbolic" if muted else "microphone-sensitivity-muted-symbolic",
            toggle_enabled=self.mute_btn.get_sensitive(),
            show=_("Открыть окно"), quit_label=_("Выйти"),
        )

    def _on_toggle_mute_action(self, *_args):
        if self.mute_btn.get_sensitive():
            self.mute_btn.set_active(not self.mute_btn.get_active())

    def _on_mic_volume(self, scale):
        if self.updating or not self.mic:
            return
        self.last_user_volume = time.monotonic()
        pw.set_volume(self.mic[0], scale.get_value() / 100.0)

    def _on_mute(self, btn):
        self._update_mute_look()
        if self.updating:
            return
        on = btn.get_active()
        if self._hw_ok():
            self._hw_touch("mute")
            self.hw.request("mute", on)
            if not on and self.sw_muted and self.mic:
                # "switch on" means audible: lift a system-level mute as well
                self.last_user_volume = time.monotonic()
                pw.set_mute(self.mic[0], False)
                self.sw_muted = False
            self._update_mute_look()
            return
        if not self.mic:
            return
        self.last_user_volume = time.monotonic()
        self.sw_muted = on
        pw.set_mute(self.mic[0], on)
        self._update_mute_look()

    # ----- processing -------------------------------------------------------

    def _on_tab_changed(self, stack, _pspec):
        name = stack.get_visible_child_name()
        if name and name != self.s.get("tab"):
            self.s["tab"] = name
            self._schedule_save(conf=False)

    def _on_processing_toggle(self, row, _pspec):
        self._sync_sensitivity()
        if self.updating:
            return
        self.s["processing_enabled"] = row.get_active()
        self._schedule_save()
        self._ensure_chain()

    def _on_default_toggle(self, row, _pspec):
        if self.updating:
            return
        self.s["make_default"] = row.get_active()
        self._schedule_save(conf=False)
        self._apply_default()

    def _on_param_changed(self, *_args):
        if self.updating:
            return
        new = self._read_processing()
        old = self.s["processing"]
        self.s["processing"] = new
        preset = settings.all_presets(self.s).get(self.s.get("preset"))
        if preset is not None and not settings.same_as_preset(preset, new):
            self.s["preset"] = settings.CUSTOM
            self._fill_presets()
        self._schedule_save()
        if new["ns"] != old["ns"]:
            self._ensure_chain()
        else:
            self._schedule_live()

    def _on_preset_selected(self, row, _pspec):
        if self.updating:
            return
        idx = row.get_selected()
        if idx >= len(self.preset_names):
            return
        name = self.preset_names[idx]
        preset = settings.all_presets(self.s).get(name)
        if preset is None:
            return
        old_ns = self.s["processing"]["ns"]
        self.s["preset"] = name
        self.s["processing"] = settings.from_preset(preset, self.s["processing"])
        self._set_processing_widgets(self.s["processing"])
        self._fill_presets()
        self._schedule_save()
        if self.s["processing"]["ns"] != old_ns:
            self._ensure_chain()
        else:
            self._schedule_live()

    def _on_save_preset(self, _btn):
        dialog = Adw.AlertDialog(heading=_("Сохранить пресет"),
                                 body=_("Текущие настройки обработки сохранятся под этим именем."))
        entry = Gtk.Entry(placeholder_text=_("Например, «Подкаст»"), activates_default=True)
        current = self.s.get("preset")
        if current in self.s["user_presets"]:
            entry.set_text(current)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", _("Отмена"))
        dialog.add_response("save", _("Сохранить"))
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")

        def on_response(_d, response):
            if response != "save":
                return
            name = entry.get_text().strip()
            if not name:
                self.toasts.add_toast(Adw.Toast(title=_("Имя пресета не задано")))
                return
            reserved = [*settings.BUILTIN_PRESETS, settings.CUSTOM]
            if name in reserved or name in [preset_label(n) for n in reserved]:
                self.toasts.add_toast(Adw.Toast(title=_("Это имя занято встроенным пресетом")))
                return
            self.s["user_presets"][name] = copy.deepcopy(self.s["processing"])
            self.s["preset"] = name
            self._fill_presets()
            self._schedule_save(conf=False)
            self.toasts.add_toast(Adw.Toast(title=_("Пресет «{name}» сохранён").format(name=name)))
        dialog.connect("response", on_response)
        dialog.present(self)

    def _on_delete_preset(self, _btn):
        name = self.s.get("preset")
        if name not in self.s["user_presets"]:
            return
        del self.s["user_presets"][name]
        self.s["preset"] = settings.CUSTOM
        self._fill_presets()
        self._schedule_save(conf=False)
        self.toasts.add_toast(Adw.Toast(title=_("Пресет «{name}» удалён").format(name=name)))

    # ----- monitoring -----------------------------------------------------

    def _on_listen_fx(self, _btn):
        """From the effects group: hear yourself through the computer, from the effects mic."""
        if self.mon_src_row.get_selected() != MON_NAMES.index("fx"):
            self.mon_src_row.set_selected(MON_NAMES.index("fx"))
        if not self.mon_row.get_active():
            self.mon_row.set_active(True)
        self.toasts.add_toast(Adw.Toast(title=_("Включено «Слышать себя» с эффектами. Выключить — на вкладке «Наушники»")))

    def _on_monitor_toggle(self, row, _pspec):
        self._sync_sensitivity()
        if row.get_active():
            self._start_monitor()
        else:
            self._stop_monitor()

    def _on_monitor_source(self, row, _pspec):
        idx = row.get_selected()
        if self.updating or idx >= len(MON_NAMES):
            return
        name = MON_NAMES[idx]
        self.s["monitor"]["source"] = name
        self._schedule_save(conf=False)
        if self.mon_row.get_active():
            self._start_monitor()

    def _on_monitor_volume(self, scale):
        if self.updating:
            return
        self.s["monitor"]["volume"] = scale.get_value() / 100.0
        self._schedule_save(conf=False)
        nid = pw.find_node(MONITOR_OUT)
        if nid is not None:
            pw.set_volume(nid, self.s["monitor"]["volume"])

    def _monitor_target(self):
        src = self.s["monitor"]["source"]
        if src in ("processed", "fx") and self.s["processing_enabled"]:
            objs = pw.dump()
            for name in ((chain.FX_OUT, chain.CHAIN_OUT) if src == "fx" else (chain.CHAIN_OUT,)):
                if pw.find_node(name, objs) is not None:
                    return name
        return self.mic[1] if self.mic else None

    def _start_monitor(self):
        self._stop_monitor()
        target = self._monitor_target()
        if not target:
            return
        desc = _("Mic Control: прослушивание")
        cmd = [
            "pw-loopback", "-n", "mic-control-monitor", "-c", "2", "-m", "[ FL FR ]", "-l", "20",
            "-C", target,
            "-i", f"node.name={MONITOR_IN} node.dont-reconnect=true channelmix.mix-lfe=false",
            "-o", f'node.name={MONITOR_OUT} node.description="{desc}"',
        ]
        try:
            self.monitor_proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            self.toasts.add_toast(Adw.Toast(title=_("Не удалось запустить pw-loopback")))
            return
        volume = self.s["monitor"]["volume"]

        def set_volume(tries=[0]):
            nid = pw.find_node(MONITOR_OUT)
            if nid is not None:
                pw.set_volume(nid, volume)
                return False
            tries[0] += 1
            return tries[0] < 30
        GLib.timeout_add(100, set_volume)

    def _stop_monitor(self):
        if self.monitor_proc is not None:
            self.monitor_proc.terminate()
            try:
                self.monitor_proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.monitor_proc.kill()
            self.monitor_proc = None

    # ----- window closed: the app in the panel -------------------------------------------------

    def _save_now(self):
        if self.save_source:
            GLib.source_remove(self.save_source)
            self.save_source = 0
        if self.live_source:
            GLib.source_remove(self.live_source)
            self.live_source = 0
            chain.apply_live(self.s["processing"])
        settings.save(self.s)
        if self.save_conf and self.mic and self.s["processing_enabled"]:
            chain.write_conf(self.s["processing"], self.mic[1])
        self.save_conf = False

    def _on_close(self, *_args):
        app = self.get_application()
        if app is not None and app.can_hide():
            self.go_background()
            return True
        self.shutdown()
        return False

    def go_background(self):
        """Hide the window; the link to the mic, the restoring and the panel icon go on."""
        self._save_now()
        if self.mon_row.get_active():
            self.mon_row.set_active(False)          # hearing yourself belongs to the open window
        self.background = True
        self._update_meters()
        self._set_poll(POLL_BACKGROUND_MS)
        self.set_visible(False)
        if not self.s["tray_hint"]:
            self.s["tray_hint"] = True
            settings.save(self.s)
            note = Gio.Notification.new(_("Микрофон работает в фоне"))
            note.set_body(_("Значок в верхней панели показывает, включён ли микрофон. "
                            "Его меню открывает окно и завершает приложение"))
            self.get_application().send_notification("background", note)

    def show_from_background(self):
        if self.background:
            self.background = False
            self._set_poll(POLL_MS)
            self.refresh_devices()                  # meters back on
        self.present()

    def shutdown(self):
        """Before the app quits (or restarts in another language)."""
        if self.closed:
            return
        self.closed = True
        if self.poll_source:
            GLib.source_remove(self.poll_source)
            self.poll_source = 0
        self._save_now()
        self._stop_monitor()
        self.meter_in.stop()
        self.meter_out.stop()
        self.hw.stop()
        self.hw.join(1.5)

    # ----- preferences: language, panel icon, start at login -----------------------------------

    def show_preferences(self):
        dialog = Adw.PreferencesDialog(title=_("Настройки"))
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(title=_("Язык"))
        lang = Adw.ComboRow(title=_("Язык интерфейса"),
                            subtitle=_("Окно откроется заново на выбранном языке. "
                                       "Названия виртуальных микрофонов тоже сменятся"),
                            model=Gtk.StringList.new([name for _code, name in i18n.LANGUAGES]))
        lang.set_selected(i18n.CODES.index(i18n.language()))
        lang.connect("notify::selected", self._on_language)
        g.add(lang)
        page.add(g)

        g = Adw.PreferencesGroup(title=_("Запуск и значок"))
        tray_row = Adw.SwitchRow(title=_("Значок в верхней панели"), active=self.s["tray"])
        tray_row.connect("notify::active", self._on_tray_toggle)
        g.add(tray_row)
        osd_row = Adw.SwitchRow(title=_("Уровень на экране"), active=self.s["osd"])
        osd_row.connect("notify::active", self._on_osd_toggle)
        g.add(osd_row)
        auto_row = Adw.SwitchRow(title=_("Запускать при входе в систему"), active=desktop.autostart_enabled())
        auto_row.connect("notify::active", self._on_autostart_toggle)
        g.add(auto_row)
        page.add(g)
        dialog.add(page)
        self.pref_rows = (tray_row, osd_row, auto_row)
        dialog.connect("closed", lambda _d: setattr(self, "pref_rows", None))
        self.sync_preferences()
        dialog.present(self)

    def sync_preferences(self):
        """Subtitles that depend on the icon setting, on whether the panel shows icons at all and on the
        level popup's GNOME extension."""
        if self.pref_rows is None:
            return
        tray_row, osd_row, auto_row = self.pref_rows
        app = self.get_application()
        icon_seen = app is not None and app.can_hide()
        osd_state = app.osd.state if app is not None and app.osd is not None else osd.NO_GNOME
        osd_row.set_subtitle(_(OSD_TEXTS[osd_state if self.s["osd"] else osd.READY]))
        tray_row.set_subtitle(
            _("Панель не показывает значки приложений: в GNOME для этого нужно расширение AppIndicator. "
              "Пока его нет, закрытие окна завершает приложение") if self.s["tray"] and not icon_seen
            else _("Показывает, включён ли микрофон. Закрытое окно остаётся значком, выйти можно из его меню"))
        # Started without the window, the app shows it anyway when no panel shows the icon (MicApp.do_activate).
        auto_row.set_subtitle(_("Без окна — сразу значком в панели") if icon_seen else _("Окно откроется само"))

    def _on_language(self, row, _pspec):
        index = row.get_selected()
        if index >= len(i18n.CODES) or i18n.CODES[index] == self.s["language"]:
            return
        self.s["language"] = i18n.CODES[index]
        self._save_now()
        # Every text is set when the window is built: the simplest sure way to a new language is a new start.
        GLib.timeout_add(150, self.get_application().restart)

    def _on_tray_toggle(self, row, _pspec):
        self.s["tray"] = row.get_active()
        self._schedule_save(conf=False)
        app = self.get_application()
        if app.tray is not None:
            app.tray.set_shown(self.s["tray"])
        self._update_autostart(desktop.refresh_autostart, background=self.s["tray"])
        self.sync_preferences()

    def _on_osd_toggle(self, row, _pspec):
        self.s["osd"] = row.get_active()
        self._schedule_save(conf=False)
        app = self.get_application()
        # Turned on here while the extension is off (in the Extensions app): turn it on as well.
        if self.s["osd"] and app is not None and app.osd is not None and app.osd.state == osd.OFF:
            app.osd.enable()
        self.sync_preferences()

    def _on_autostart_toggle(self, row, _pspec):
        if row.get_active() != desktop.autostart_enabled():
            self._update_autostart(desktop.set_autostart, row.get_active(), background=self.s["tray"])

    def _update_autostart(self, fn, *args, **kwargs):
        try:
            fn(*args, **kwargs)
        except OSError as e:
            self.toasts.add_toast(Adw.Toast(title=_("Не удалось изменить автозапуск: {error}").format(
                error=e.strerror or e)))


class MicApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.win = None
        self.tray = None
        self.osd = None
        self.start_hidden = False
        self.add_main_option("background", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             _("Запуститься без окна, значком в панели"), None)

    def do_handle_local_options(self, options):
        if options.contains("background"):
            # Start at login: if the app already runs, leave its window as it is.
            try:
                self.register(None)
            except GLib.Error:
                return 1
            if self.get_is_remote():
                return 0
            self.start_hidden = True
        return -1

    def do_startup(self):
        Adw.Application.do_startup(self)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.DEFAULT)
        display = Gdk.Display.get_default()
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        Gtk.IconTheme.get_for_display(display).add_search_path(os.path.join(HERE, "icons"))
        for name, callback in (("quit", self.quit_app), ("preferences", self.show_preferences),
                               ("show", self.show_window)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda *_a, cb=callback: cb())
            self.add_action(action)
        self.set_accels_for_action("app.quit", ["<Control>q"])
        self.set_accels_for_action("app.preferences", ["<Control>comma"])
        self.set_accels_for_action("window.close", ["<Control>w"])
        self.set_accels_for_action("win.toggle-mute", ["<Control>m"])

    def do_activate(self):
        if self.win is not None:
            self.show_window()
            return
        hidden = self.start_hidden and settings.load()["tray"]
        self.win = MicWindow(self, background=hidden)
        self._start_tray()
        desktop.sync_launcher()
        try:
            desktop.refresh_autostart(background=self.win.s["tray"])
        except OSError:
            pass
        if hidden:
            GLib.timeout_add_seconds(HIDDEN_START_WAIT_S, self._check_hidden_start)
        else:
            self.win.present()

    def _check_hidden_start(self):
        """Started without the window, but no panel shows the icon: without the window the app can't be reached."""
        if self.win is not None and self.win.background and not self.can_hide():
            self.show_window()
        return False

    def _start_tray(self):
        conn = self.get_dbus_connection()
        if conn is None:
            return
        # The level popup is asked for over the icon's connection: the shell finds the icon by it.
        self.osd = osd.Osd(conn, on_state=self._on_osd_state)
        try:
            self.tray = tray.Tray(conn, os.path.join(HERE, "icons", "tray"), _("Микрофон"),
                                  on_toggle=self.win._on_toggle_mute_action, on_show=self.show_window,
                                  on_quit=self.quit_app, on_available=self._on_tray_available,
                                  shown=self.win.s["tray"])
        except GLib.Error:
            self.tray = None
            return
        self.win._update_mute_look()

    def _on_tray_available(self, _available):
        if self.win is not None:
            self.win.sync_preferences()

    def _on_osd_state(self, state):
        """The popup's GNOME extension is installed turned off (GNOME's rule for new extensions): the app
        turns it on once. Turning it off later in the Extensions app is the user's choice and stays."""
        if self.win is None:
            return
        s = self.win.s
        if state == osd.OFF and s["osd"] and not s["osd_auto_enabled"]:
            s["osd_auto_enabled"] = True
            self.win._schedule_save(conf=False)
            self.osd.enable()
        self.win.sync_preferences()

    def can_hide(self):
        """Closing the window leaves the app running only where its icon is seen."""
        return bool(self.win and self.win.s["tray"] and self.tray and self.tray.available)

    def show_window(self):
        if self.win is not None:
            self.win.show_from_background()

    def show_preferences(self):
        if self.win is not None:
            self.win.show_from_background()
            self.win.show_preferences()

    def quit_app(self):
        if self.win is not None:
            self.win.shutdown()
        self.quit()

    def restart(self):
        """Start again in place of this process (after the language changed)."""
        if self.win is not None:
            self.win.shutdown()
        args = [a for a in sys.argv if a != "--background"]
        os.execv(sys.executable, [sys.executable, *args])


def main():
    i18n.set_language(settings.load()["language"])
    Gst.init(None)
    return MicApp().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
