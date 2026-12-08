"""Direct control of a PreSonus Revelator Dynamic through its vendor "CTRL" USB interface.

Protocol from github.com/Arno500/revelator-dynamic-app (MIT), verified there on hardware
and here on our mic: interface 5 alt 1, bulk OUT 0x01 / IN 0x81, frames
`u16 len, 0x01, dir, uid, 0,0,0, payload` with reversed-ASCII FourCC tags.
Plain Linux usbfs ioctls, no extra packages. Only interface 5 is ever touched —
never the firmware-update (DFU) interface 6.
"""

import ctypes
import errno
import fcntl
import glob
import math
import os
import struct
import threading
import time
from dataclasses import dataclass

from .i18n import _

VID = 0x194F
NORMAL_PIDS = (0x0D0A, 0x0D04)        # Revelator Dynamic in normal mode
SERVICE_PIDS = (0x0D06, 0x0D0B)       # "unsupported" service modes: leave alone
IFACE, ALT = 5, 1
EP_OUT, EP_IN = 0x01, 0x81

GAIN_MIN, GAIN_MAX = 0.0, 60.0        # preamp gain, dB (the knob in gain mode)
PRESETS = 4                           # preset slots of the preset button
# What the mic comes up with after losing power: it keeps none of these itself
# (read 2026-12-07 after a replug: gain 40.0 dB, preset 1, phones 100 %, blend in the middle).
POWER_ON = {"gain": 40.0, "preset": 0, "hp_volume": 1.0, "blend": 0.0}
# `SetP Appl 0 [Para|Pari, 0x14, y=0, x, value]` selectors (UC names), each one checked on our mic
_X_HP_VOLUME = 1                      # "phonesVolume", Para f32 0..1 (knob position)
_X_GAIN = 3                           # "preampgain", Para f32 dB
_X_HP_MUTE = 6                        # "phonesMute", Pari 0/1
_X_MUTE = 7                           # "hardwareMute", Pari 0/1
_X_BLEND = 10                         # "monitorBlend", Para f32 -1 (only the mic) .. +1 (only the PC)
_X_PRESET = 16                        # "activePresetSlotIndex", Pari 0..3
_SLOT_PRESET, _SLOT_FLAGS, _SLOT_HP_VOLUME, _SLOT_BLEND, _SLOT_GAIN = 42, 44, 45, 47, 48
_FLAG_HP_MUTE = 1 << 2
_FLAG_MUTE = 1 << 3
_STATE_SIZE = 0xDC                    # one-packet state reply (slots 0..52)

_USBDEVFS_CONTROL = 0xC0185500
_USBDEVFS_BULK = 0xC0185502
_USBDEVFS_SETINTERFACE = 0x80085504
_USBDEVFS_CLAIMINTERFACE = 0x8004550F
_USBDEVFS_RELEASEINTERFACE = 0x80045510
_USBDEVFS_CLEAR_HALT = 0x80045515

_GONE = {errno.ENODEV, errno.ESHUTDOWN, errno.EPROTO, errno.EIO, errno.EPIPE, errno.ENOENT}

class _Ctrl(ctypes.Structure):
    _fields_ = [("bRequestType", ctypes.c_uint8), ("bRequest", ctypes.c_uint8),
                ("wValue", ctypes.c_uint16), ("wIndex", ctypes.c_uint16),
                ("wLength", ctypes.c_uint16), ("timeout", ctypes.c_uint32),
                ("data", ctypes.c_void_p)]


class _Bulk(ctypes.Structure):
    _fields_ = [("ep", ctypes.c_uint), ("len", ctypes.c_uint),
                ("timeout", ctypes.c_uint), ("data", ctypes.c_void_p)]


class _SetIf(ctypes.Structure):
    _fields_ = [("interface", ctypes.c_uint), ("altsetting", ctypes.c_uint)]


class LinkError(Exception):
    """kind: absent | access | busy | unsupported | error"""

    def __init__(self, kind, message=""):
        super().__init__(message or kind)
        self.kind = kind


@dataclass(frozen=True)
class State:
    muted: bool
    gain_db: float
    preset: int                       # 0..3
    hp_volume: float                  # 0..1
    hp_muted: bool
    blend: float                      # -1 only the mic .. +1 only the computer
    flags: int


def _tag(name):
    return name.encode()[::-1]


def _u32(v):
    return struct.pack("<I", v & 0xFFFFFFFF)


def find_device():
    """Return (devnode, sysfs name, pid) of the first Revelator Dynamic, or None."""
    for d in sorted(glob.glob("/sys/bus/usb/devices/*")):
        try:
            with open(d + "/idVendor") as f:
                vid = int(f.read(), 16)
            with open(d + "/idProduct") as f:
                pid = int(f.read(), 16)
            if vid != VID or pid not in NORMAL_PIDS + SERVICE_PIDS:
                continue
            with open(d + "/busnum") as f:
                bus = int(f.read())
            with open(d + "/devnum") as f:
                dev = int(f.read())
        except (OSError, ValueError):
            continue
        return f"/dev/bus/usb/{bus:03d}/{dev:03d}", os.path.basename(d), pid
    return None


class Revelator:
    """One open session on the CTRL interface. Not thread-safe: use from one thread."""

    def __init__(self):
        found = find_device()
        if not found:
            raise LinkError("absent", _("Revelator Dynamic не найден"))
        path, sysname, pid = found
        if pid in SERVICE_PIDS:
            raise LinkError("unsupported", _("микрофон в служебном режиме — переподключите его"))
        if os.path.exists(f"/sys/bus/usb/devices/{sysname}:1.{IFACE}/driver"):
            raise LinkError("busy", _("интерфейс управления занят драйвером системы"))
        try:
            self.fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        except PermissionError:
            raise LinkError("access", _("нет доступа к USB-устройству")) from None
        except FileNotFoundError:
            raise LinkError("absent", _("Revelator Dynamic не найден")) from None
        except OSError as e:
            raise LinkError("error", _("не удалось открыть: {error}").format(error=e.strerror)) from None
        self.uid = 0
        self.pending = b""
        try:
            try:
                fcntl.ioctl(self.fd, _USBDEVFS_CLAIMINTERFACE, ctypes.c_uint(IFACE))
            except OSError as e:
                if e.errno == errno.EBUSY:
                    raise LinkError("busy", _("микрофоном управляет другая программа")) from None
                raise
            fcntl.ioctl(self.fd, _USBDEVFS_SETINTERFACE, _SetIf(IFACE, ALT))
            for ep in (EP_OUT, EP_IN):
                fcntl.ioctl(self.fd, _USBDEVFS_CLEAR_HALT, ctypes.c_uint(ep))
            self._handshake()
        except LinkError:
            self.close()
            raise
        except OSError as e:
            self.close()
            raise LinkError("error", _("не удалось открыть: {error}").format(error=e.strerror)) from None

    def close(self):
        if getattr(self, "fd", None) is None:
            return
        try:
            fcntl.ioctl(self.fd, _USBDEVFS_RELEASEINTERFACE, ctypes.c_uint(IFACE))
        except OSError:
            pass
        os.close(self.fd)
        self.fd = None

    # -- transport -------------------------------------------------------
    def _vendor_in(self, request, value, length):
        buf = ctypes.create_string_buffer(length)
        ct = _Ctrl(0xC1, request, value, IFACE, length, 2000, ctypes.cast(buf, ctypes.c_void_p))
        n = fcntl.ioctl(self.fd, _USBDEVFS_CONTROL, ct)
        return buf.raw[:n]

    def _bulk(self, ep, data, length, timeout_ms):
        buf = ctypes.create_string_buffer(data, length) if data else ctypes.create_string_buffer(length)
        bt = _Bulk(ep, length, max(1, timeout_ms), ctypes.cast(buf, ctypes.c_void_p))
        n = fcntl.ioctl(self.fd, _USBDEVFS_BULK, bt)
        return buf.raw[:n]

    def _write(self, frame):
        self._bulk(EP_OUT, frame, len(frame), 1000)

    def _read_frame(self, timeout_ms):
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            if len(self.pending) >= 2:
                n = struct.unpack_from("<H", self.pending)[0]
                bad = len(self.pending) >= 4 and (self.pending[2] != 1 or self.pending[3] not in (1, 0x81))
                if n < 8 or bad:
                    self.pending = b""             # resync on garbage
                elif len(self.pending) >= n:
                    frame, self.pending = self.pending[:n], self.pending[n:]
                    return frame
            left = int((deadline - time.monotonic()) * 1000)
            if left <= 0:
                raise TimeoutError
            try:
                self.pending += self._bulk(EP_IN, None, 512, left)
            except OSError as e:
                self.pending = b""
                if e.errno == errno.ETIMEDOUT:
                    raise TimeoutError from None
                raise

    def _frame(self, payload):
        self.uid = 1 if self.uid >= 255 else self.uid + 1
        return struct.pack("<H", len(payload) + 8) + bytes([1, 1, self.uid, 0, 0, 0]) + payload

    # -- protocol --------------------------------------------------------
    def _handshake(self):
        ver = struct.unpack("<H", self._vendor_in(0x00, 0, 2))[0]
        max_cmd = struct.unpack("<I", self._vendor_in(0x01, 0, 4))[0]
        max_rsp = struct.unpack("<I", self._vendor_in(0x01, 1, 4))[0]
        if ver != 1 or max_cmd < 0x30 or max_rsp < 0xF0:
            raise LinkError("unsupported", _("неизвестная версия протокола ({version})").format(version=f"{ver}, {max_cmd}, {max_rsp}"))

    def read_state(self):
        f = self._frame(_tag("GetP") + _tag("Appl") + _u32(0) + _tag("JaSt") + _u32(_STATE_SIZE)
                        + _u32(0) + _u32(0))
        uid = f[4]
        self._write(f)
        for _ in range(16):
            r = self._read_frame(1000)
            if len(r) >= 28 + 4 * (_SLOT_GAIN + 1) and r[4] == uid and r[8:12] == _tag("Rply"):
                def slot_bits(i):
                    return struct.unpack_from("<I", r, 28 + 4 * i)[0]

                def slot_float(i, lo, hi, digits):
                    v = struct.unpack_from("<f", r, 28 + 4 * i)[0]
                    return round(min(hi, max(lo, v)), digits) if math.isfinite(v) else lo

                flags = slot_bits(_SLOT_FLAGS)
                return State(
                    muted=bool(flags & _FLAG_MUTE),
                    gain_db=slot_float(_SLOT_GAIN, GAIN_MIN, GAIN_MAX, 2),
                    preset=slot_bits(_SLOT_PRESET),
                    hp_volume=slot_float(_SLOT_HP_VOLUME, 0.0, 1.0, 3),
                    hp_muted=bool(flags & _FLAG_HP_MUTE),
                    blend=slot_float(_SLOT_BLEND, -1.0, 1.0, 3),
                    flags=flags,
                )
        raise TimeoutError

    def _set(self, x, blob_tag, value_bytes):
        f = self._frame(_tag("SetP") + _tag("Appl") + _u32(0) + _tag(blob_tag) + _u32(0x14)
                        + _u32(0) + _u32(x) + value_bytes)
        uid = f[4]
        self._write(f)
        try:                                   # the mic acks every SetP with a bare 8-byte frame
            ack = self._read_frame(300)
            if ack[4] != uid:
                self.pending = ack + self.pending
        except TimeoutError:
            pass

    def _set_int(self, x, value):
        self._set(x, "Pari", struct.pack("<i", int(value)))

    def _set_float(self, x, value, lo, hi):
        if not math.isfinite(value):
            return
        self._set(x, "Para", struct.pack("<f", min(hi, max(lo, float(value)))))

    def set_mute(self, on):
        self._set_int(_X_MUTE, 1 if on else 0)

    def set_gain(self, db):
        self._set_float(_X_GAIN, db, GAIN_MIN, GAIN_MAX)

    def set_preset(self, index):
        if 0 <= int(index) < PRESETS:
            self._set_int(_X_PRESET, int(index))

    def set_hp_volume(self, position):
        self._set_float(_X_HP_VOLUME, position, 0.0, 1.0)

    def set_hp_mute(self, on):
        self._set_int(_X_HP_MUTE, 1 if on else 0)

    def set_blend(self, blend):
        self._set_float(_X_BLEND, blend, -1.0, 1.0)


class HardwareLink(threading.Thread):
    """Owns the CTRL interface in a background thread: polls the mic's state and sends
    queued commands. Callbacks are called from this thread — marshal them to the UI."""

    POLL = 0.2
    RETRY = 2.0
    SETTERS = {
        "mute": Revelator.set_mute,
        "gain": Revelator.set_gain,
        "preset": Revelator.set_preset,
        "hp_volume": Revelator.set_hp_volume,
        "hp_mute": Revelator.set_hp_mute,
        "blend": Revelator.set_blend,
    }

    def __init__(self, on_state, on_status):
        super().__init__(daemon=True, name="revelator-link")
        self.on_state = on_state
        self.on_status = on_status
        self._wake_ev = threading.Event()
        self._halt_ev = threading.Event()
        self._cmd_lock = threading.Lock()
        self._pending = {}                 # setting -> latest wanted value
        self._last_status = None

    # called from the UI thread
    def request(self, what, value):
        if what not in self.SETTERS:
            raise KeyError(what)
        with self._cmd_lock:
            self._pending[what] = value
        self._wake_ev.set()

    def stop(self):
        self._halt_ev.set()
        self._wake_ev.set()

    # thread body
    def _report(self, kind, message=""):
        if (kind, message) != self._last_status:
            self._last_status = (kind, message)
            self.on_status(kind, message)

    def run(self):
        dev = None
        last = None
        misses = 0
        while not self._halt_ev.is_set():
            if dev is None:
                try:
                    dev = Revelator()
                    last, misses = None, 0
                    self._report("ok")
                except LinkError as e:
                    self._report(e.kind, str(e))
                    self._wake_ev.wait(self.RETRY)
                    self._wake_ev.clear()
                    continue
            try:
                with self._cmd_lock:
                    pending, self._pending = self._pending, {}
                for what, value in pending.items():
                    self.SETTERS[what](dev, value)
                if pending:
                    time.sleep(0.12)           # the mic needs a moment before the next read
                state = dev.read_state()
                misses = 0
                if state != last:
                    last = state
                    self.on_state(state)
            except TimeoutError:
                misses += 1
                if misses >= 5:
                    dev.close()
                    dev = None
                    self._report("error", _("микрофон не отвечает, переподключаюсь"))
            except OSError as e:
                dev.close()
                dev = None
                if e.errno in _GONE:
                    self._report("absent", _("Revelator Dynamic отключён"))
                else:
                    self._report("error", e.strerror or str(e))
            self._wake_ev.wait(self.POLL)
            self._wake_ev.clear()
        if dev is not None:
            dev.close()
