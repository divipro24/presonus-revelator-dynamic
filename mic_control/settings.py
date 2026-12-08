"""Settings and presets stored in ~/.config/mic-control/settings.json."""

import copy
import json
import os

from . import i18n
from .chain import CONFIG_DIR, ECHO_DEFAULT, REVERB_DEFAULT, VOICE_DEFAULT

SETTINGS_PATH = os.path.join(CONFIG_DIR, "settings.json")

DEFAULT_PROCESSING = {
    # Which input channel carries the voice. A property of the mic, not of a preset: presets
    # never change it. Revelator Dynamic sends the voice on the left channel only (right = zeros),
    # and "both" averages the two, so it would cost 6 dB there.
    "channel": "left",
    "ns": False,
    "highpass": {"on": True, "freq": 80},
    "gate": {"on": True, "threshold": -50, "range": -40},
    "comp": {"on": True, "threshold": -18, "ratio": 3.0, "makeup": 4},
    "eq": {"on": True, "low": 0, "mid": 2, "high": 1},
    "voice": dict(VOICE_DEFAULT),
    "echo": dict(ECHO_DEFAULT),
    "reverb": dict(REVERB_DEFAULT),
    "gain": 0,
    "limiter": True,
}

# Preset names are keys in settings.json, so they stay Russian; the window shows them translated.
CUSTOM = "Свои настройки"            # the processing differs from every preset
BUILTIN_PRESETS = {
    "Голос": DEFAULT_PROCESSING,
    "Стрим": {
        **DEFAULT_PROCESSING,
        "ns": True,
        "highpass": {"on": True, "freq": 100},
        "gate": {"on": True, "threshold": -45, "range": -60},
        "comp": {"on": True, "threshold": -22, "ratio": 4.0, "makeup": 7},
        "eq": {"on": True, "low": 2, "mid": 3, "high": 2},
    },
    "Тихое помещение": {
        **DEFAULT_PROCESSING,
        "gate": {"on": False, "threshold": -60, "range": -20},
        "comp": {"on": True, "threshold": -15, "ratio": 2.0, "makeup": 2},
        "eq": {"on": True, "low": 0, "mid": 1, "high": 1},
    },
    "Шумное помещение": {
        **DEFAULT_PROCESSING,
        "ns": True,
        "highpass": {"on": True, "freq": 120},
        "gate": {"on": True, "threshold": -38, "range": -70},
        "comp": {"on": True, "threshold": -20, "ratio": 4.0, "makeup": 6},
        "eq": {"on": True, "low": -2, "mid": 3, "high": 0},
    },
    "Без обработки": {
        **DEFAULT_PROCESSING,
        "highpass": {"on": False, "freq": 80},
        "gate": {"on": False, "threshold": -50, "range": -40},
        "comp": {"on": False, "threshold": -18, "ratio": 3.0, "makeup": 4},
        "eq": {"on": False, "low": 0, "mid": 0, "high": 0},
        "limiter": False,
    },
}

DEFAULTS = {
    "mic_volume": 1.0,
    "processing_enabled": True,
    "make_default": True,
    "monitor": {"enabled": False, "volume": 0.5, "source": "processed"},
    "processing": DEFAULT_PROCESSING,
    "preset": "Голос",
    "user_presets": {},
    "tab": "mic",
    "language": None,           # "ru" or "en"; None: chosen on the first start (see load)
    "tray": True,               # icon in the top bar; with it, closing the window keeps the app running
    "tray_hint": False,         # the "still running in the panel" notice was shown once
    "osd": True,                # a level changed with the mic's knob pops up under the panel icon (osd.py)
    "osd_auto_enabled": False,  # the app has turned that popup's GNOME extension on once by itself
    # The Revelator's own settings, remembered to bring them back after it loses power.
    "mic_hw": {"restore": True, "gain": None, "preset": None, "hp_volume": None, "hp_mute": None, "blend": None},
}


def _merge(base, data):
    out = copy.deepcopy(base)
    if not isinstance(data, dict):
        return out
    for k, v in data.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict) and k != "user_presets":
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def normalize_processing(p):
    return _merge(DEFAULT_PROCESSING, p)


# Not changed by presets: the channel is a property of the mic, and the voice, echo and reverb belong
# to the second virtual mic, "Микрофон (с эффектами)", not to the processing a preset describes.
NOT_IN_PRESETS = ("channel", "voice", "echo", "reverb")


def from_preset(preset, current):
    """Processing settings after choosing `preset`: its values, but the current NOT_IN_PRESETS."""
    new = normalize_processing(preset)
    for k in NOT_IN_PRESETS:
        new[k] = copy.deepcopy(current[k])
    return new


def same_as_preset(preset, current):
    return from_preset(preset, current) == current


def load():
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        data = {}
    s = _merge(DEFAULTS, data)
    s["user_presets"] = {k: normalize_processing(v) for k, v in s.get("user_presets", {}).items()}
    if s["language"] not in i18n.CODES:
        # Settings from before the choice existed belong to the Russian-only app: keep it Russian.
        # A first start speaks the desktop's language.
        s["language"] = "ru" if data else i18n.system_language()
    return s


def save(s):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = SETTINGS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SETTINGS_PATH)


def all_presets(s):
    presets = {k: copy.deepcopy(v) for k, v in BUILTIN_PRESETS.items()}
    presets.update(copy.deepcopy(s.get("user_presets", {})))
    return presets
