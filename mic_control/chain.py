"""Processing chain: PipeWire filter-chain (+ optional WebRTC noise suppression)
running as a systemd user service, so the virtual microphones keep working
after the window is closed.

Two filter-chains in one service: the main one makes "Микрофон (обработка)" from the mic;
the effects one takes that and adds the voice changer, echo and reverb as "Микрофон (с эффектами)",
so the effects reach only the programs where that mic is chosen. The names other programs see follow
the app's language."""

import ctypes
import functools
import json
import math
import os
import subprocess

from . import i18n, pw
from .i18n import _

APP_DIR = os.path.dirname(os.path.abspath(__file__))      # this package
_ROOT = os.path.dirname(APP_DIR)                            # ~/.local/share/mic-control or /usr/share/mic-control
CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".config", "mic-control")
CONF_PATH = os.path.join(CONFIG_DIR, "chain.conf")
UNIT_NAME = "mic-control-chain.service"
UNIT_PATH = os.path.join(os.path.expanduser("~"), ".config", "systemd", "user", UNIT_NAME)

CHAIN_IN = "mic_control_in"          # filter-chain capture stream (holds the controls)
CHAIN_OUT = "mic_control_source"     # the virtual microphone apps record from
FX_IN = "mic_control_fx_in"          # effects chain capture stream (holds the echo/reverb controls)
FX_OUT = "mic_control_fx_source"     # "Микрофон (с эффектами)"
AEC_SOURCE = "mic_control_aec"       # WebRTC noise suppression output

GATE_SELECT = "gate:Output select (-1 = key listen, 0 = gate, 1 = bypass)"

# Bump when nodes, links or the service's own settings change: a service still running another
# graph gets restarted. 6: denormals flushed to zero. The graph id also carries the language (the
# names of the virtual mics), so a new language restarts the service once.
GRAPH_VERSION = 6
VOICE_DEFAULT = {"on": False, "kind": "girl", "strength": 60}
ECHO_DEFAULT = {"on": False, "delay": 300, "feedback": 35, "level": -6}
REVERB_DEFAULT = {"on": False, "time": 1.5, "level": -8}

# The voice shifter (plugins/voice_shift.c): moves the pitch and the formants apart. ./install.sh builds it
# next to the package, the .deb puts it in /usr/lib/mic-control (compiled code doesn't go to /usr/share).
# Without it the girl and the brute use swh's plain pitch shifter, where the formants move along with
# the pitch: a cartoon voice rather than another person's.
VOICE_PLUGIN = next(
    (p for p in (os.path.join(_ROOT, "plugins", "mic_control_voice.so"),
                 os.path.join(os.path.dirname(os.path.dirname(_ROOT)), "lib", "mic-control", "mic_control_voice.so"))
     if os.path.isfile(p)),
    os.path.join(_ROOT, "plugins", "mic_control_voice.so"))
ROBOT_HZ = 100.0                     # the robot's monotone pitch: the vocoder's saw carrier

# GVerb's own "Reverb time" is not the decay you hear (its early reflections and the 200 Hz send
# filter change it), so the slider shows the measured decay, RT60, and this table maps it back:
# (heard seconds, GVerb setting). Measured on an impulse with the settings below, 2026-12-07.
REVERB_CAL = ((0.78, 0.7), (0.92, 1.0), (1.10, 1.3), (1.30, 1.6), (1.60, 2.0), (2.00, 2.5),
              (2.40, 3.0), (2.77, 3.5), (3.15, 4.0), (3.51, 4.5), (3.98, 5.0), (4.39, 5.5))

# ConditionPathExists: once the app is removed (apt remove), the service no longer starts.
UNIT_TEXT = f"""[Unit]
Description=Mic Control: microphone processing (PipeWire filter-chain)
After=pipewire.service wireplumber.service
BindsTo=pipewire.service
ConditionPathExists={APP_DIR}

[Service]
ExecStart=/usr/bin/pipewire -c {CONF_PATH}
Restart=on-failure
RestartSec=2

[Install]
WantedBy=pipewire.service
"""


def db_to_lin(db):
    return math.pow(10.0, db / 20.0)


@functools.lru_cache(maxsize=1)
def rubberband_live():
    """Whether Rubber Band has the live shifter the voice plugin is built on: version 4 (librubberband.so.3).
    Debian 13 and Ubuntu 25.x have version 3 without it; there the plugin would pass the voice unchanged."""
    try:
        return hasattr(ctypes.CDLL("librubberband.so.3"), "rubberband_live_new")
    except OSError:
        return False


def voice_plugin():
    """Path of the voice shifter if it can work here, or None (then swh's plainer shifter is used)."""
    return VOICE_PLUGIN if os.path.isfile(VOICE_PLUGIN) and rubberband_live() else None


def graph_id():
    """What a running service is checked against: the graph version, whether it has the shifter, the
    language of the names."""
    return f"{GRAPH_VERSION}{'' if voice_plugin() else '-basic'}-{i18n.language()}"


def reverb_shape(seconds):
    """GVerb (reverb time, room size in m) for a decay heard as `seconds`.
    Longer reverbs get bigger rooms: a small room with a long tail rings, a big one with a short tail sounds hollow."""
    cal = REVERB_CAL
    s = min(max(float(seconds), cal[0][0]), cal[-1][0])
    t = cal[-1][1]
    for (h0, t0), (h1, t1) in zip(cal, cal[1:]):
        if s <= h1:
            t = t0 + (t1 - t0) * (s - h0) / (h1 - h0)
            break
    return t, min(80.0, max(15.0, 12.0 + 13.0 * t))


def controls(p):
    """Main chain (the processing every program gets): settings -> filter-chain control values."""
    hp, gate, comp, eq = p["highpass"], p["gate"], p["comp"], p["eq"]
    ch = p.get("channel", "both")
    gains = {"both": (0.5, 0.5), "left": (1.0, 0.0), "right": (0.0, 1.0)}.get(ch, (0.5, 0.5))
    eq_on = eq["on"]
    return {
        "mix:Gain 1": gains[0],
        "mix:Gain 2": gains[1],
        "hp:Freq": float(hp["freq"]) if hp["on"] else 5.0,
        "hp:Q": 0.707,
        "gate:Threshold (dB)": float(gate["threshold"]),
        "gate:Range (dB)": float(gate["range"]),
        "gate:Attack (ms)": 5.0,
        "gate:Hold (ms)": 200.0,
        "gate:Decay (ms)": 300.0,
        GATE_SELECT: 0 if gate["on"] else 1,
        "comp:RMS/peak": 0.5,
        "comp:Attack time (ms)": 10.0,
        "comp:Release time (ms)": 150.0,
        "comp:Knee radius (dB)": 4.0,
        "comp:Threshold level (dB)": float(comp["threshold"]) if comp["on"] else 0.0,
        "comp:Ratio (1:n)": float(comp["ratio"]) if comp["on"] else 1.0,
        "comp:Makeup gain (dB)": float(comp["makeup"]) if comp["on"] else 0.0,
        "low:Freq": 150.0,
        "low:Q": 0.707,
        "low:Gain": float(eq["low"]) if eq_on else 0.0,
        "mid:Freq": 3000.0,
        "mid:Q": 1.0,
        "mid:Gain": float(eq["mid"]) if eq_on else 0.0,
        "high:Freq": 8000.0,
        "high:Q": 0.707,
        "high:Gain": float(eq["high"]) if eq_on else 0.0,
        "out:Mult": db_to_lin(float(p["gain"])),
        "lim:dB limit": -1.0 if p["limiter"] else 0.0,
    }


def voice_controls(p):
    """The voice changer, first in the effects chain. Three paths meet in the mixer vmix: the voice as
    it is, the shifted voice (girl, brute) and the vocoder (robot); the settings choose what is heard.
    The paths not heard keep running (they cost next to nothing), except the shifter: at 0/0 it rests."""
    v = {**VOICE_DEFAULT, **p.get("voice", {})}
    s = min(max(float(v["strength"]), 0.0), 100.0) / 100.0
    kind = v["kind"] if v["on"] else None
    pitch = formant = 0.0
    hp = 20.0
    pre, grit = 1.0, 0.0
    dry, shifted, robot = 1.0, 0.0, 0.0
    if kind == "girl":
        # The pitch goes up a lot, the formants (how big the voice sounds) a little: a woman, not a chipmunk.
        pitch, formant, hp = 4.0 + 6.0 * s, 1.5 + 2.5 * s, 120.0
        dry, shifted = 0.0, 1.0
    elif kind == "brute":
        # Lower and bigger, and rough: a soft overdrive mixed in, harder and more of it with the strength.
        pitch, formant = -(2.0 + 5.0 * s), -(1.0 + 3.0 * s)
        pre, grit = 2.0 * 6.0 ** s, 0.3 + 0.4 * s
        dry, shifted = 0.0, 1.0 + 0.25 * s     # loud speech loses up to 3 dB in the overdrive (measured)
    elif kind == "robot":
        # The words of the voice on a monotone buzz; at low strength some of the voice itself stays.
        # The vocoder is 2-4 dB quieter than the voice (measured on speech and a vowel): x1.4.
        r = 0.6 + 0.4 * s
        k = 1.0 / math.hypot(1.0 - r, r)        # the two don't add up in phase: keep the level
        dry, robot = k * (1.0 - r), 1.4 * k * r
    if voice_plugin():
        shift = {"vshift:Pitch (semitones)": pitch, "vshift:Formant (semitones)": formant}
    else:
        shift = {"vshift:Pitch co-efficient": 2.0 ** (pitch / 12.0)}
        shifted *= 5.0                          # pitchScaleHQ comes out about 14 dB quieter (measured)
    return {
        **shift,
        "vhp:Freq": hp,
        "vhp:Q": 0.707,
        "vpre:Mult": pre,
        "vpre:Add": 0.0,
        "vod:Drive level": 1.0,
        # The overdrive is louder than the clean voice by about 1 / (0.7 / pre + 0.07) at normal speech
        # (measured): bring it back to the same level.
        "vgrit:Gain 1": 1.0 - grit,
        "vgrit:Gain 2": grit * (0.7 / pre + 0.07),
        "vosc:Waveform (1=sin, 2=tri, 3=squ, 4=saw)": 4.0,
        "vosc:Frequency (Hz)": ROBOT_HZ,
        "vosc:Warmth": 0.0,
        "vosc:Instability": 0.0,
        "voc:Number of bands": 16.0,
        "voc:Left/Right": 0.0,
        **{f"voc:Band {i} Level": 1.0 for i in range(1, 17)},
        "vmix:Gain 1": dry,
        "vmix:Gain 2": shifted,
        "vmix:Gain 3": robot,
    }


def fx_controls(p):
    """Effects chain (voice, echo and reverb on top of the processed mic): settings -> control values."""
    echo = {**ECHO_DEFAULT, **p.get("echo", {})}
    fb = float(echo["feedback"])
    rev = {**REVERB_DEFAULT, **p.get("reverb", {})}
    rev_time, rev_room = reverb_shape(rev["time"])
    # GVerb is mono in, stereo out; the virtual mic is mono, so both sides are averaged.
    rev_wet = 0.5 * db_to_lin(float(rev["level"])) if rev["on"] else 0.0
    return {
        **voice_controls(p),
        # Echo: fadDelay gives only the repeats (with feedback); a mixer adds them to the voice.
        "echo:Delay (seconds)": max(0.1, float(echo["delay"]) / 1000.0),
        "echo:Feedback (dB)": max(-70.0, 20.0 * math.log10(fb / 100.0)) if fb > 0 else -70.0,
        "echolp:Freq": 5000.0,          # repeats a little duller than the voice, like a real echo
        "echolp:Q": 0.707,
        "echomix:Gain 1": 1.0,
        "echomix:Gain 2": db_to_lin(float(echo["level"])) if echo["on"] else 0.0,
        # Reverb: after the echo, so the repeats sound in the same hall. GVerb gives only the reverb
        # (dry at its minimum), a mixer adds it to the voice. No lows into it: they make the tail boom.
        "revhp:Freq": 200.0,
        "revhp:Q": 0.707,
        "rev:Roomsize (m)": rev_room,
        "rev:Reverb time (s)": rev_time,
        "rev:Damping": 0.5,
        "rev:Input bandwidth": 0.75,
        "rev:Dry signal level (dB)": -70.0,
        "rev:Early reflection level (dB)": -6.0,   # at 0 dB its early reflections outweigh the tail
        "rev:Tail level (dB)": 0.0,
        "revmix:Gain 1": 1.0,
        "revmix:Gain 2": rev_wet,
        "revmix:Gain 3": rev_wet,
        # The effects add level on top of an already limited voice.
        "fxlim:dB limit": -1.0 if p["limiter"] else 0.0,
    }


def _fmt(v):
    if isinstance(v, int) and not isinstance(v, bool):
        return str(v)
    return f"{float(v):.4f}"


def _control_block(ctl, prefix):
    items = [f'"{k.split(":", 1)[1]}" = {_fmt(v)}' for k, v in ctl.items() if k.startswith(prefix + ":")]
    return "{ " + " ".join(items) + " }"


def generate_conf(p, mic_name):
    ctl = {**controls(p), **fx_controls(p)}    # node names don't repeat between the two chains
    # What other programs show: the two virtual mics, and the service's own nodes in mixers.
    names = {
        "aec": _("Mic Control: шумоподавление (служебный)"),
        "chain": _("Mic Control: обработка"),
        "out": _("Микрофон (обработка)"),
        "fx": _("Mic Control: эффекты"),
        "fx_out": _("Микрофон (с эффектами)"),
    }
    ns = p.get("ns", False)
    chain_target = AEC_SOURCE if ns else mic_name

    aec = ""
    if ns:
        aec = f"""
  {{ name = libpipewire-module-echo-cancel
    args = {{
      library.name = aec/libspa-aec-webrtc
      monitor.mode = true
      audio.channels = 2
      audio.position = [ FL FR ]
      aec.args = {{
        webrtc.noise_suppression = true
        webrtc.high_pass_filter = false
        webrtc.gain_control = false
      }}
      capture.props = {{
        node.name = "mic_control_aec_capture"
        target.object = "{mic_name}"
        channelmix.mix-lfe = false
        node.passive = true
        node.dont-reconnect = false
      }}
      source.props = {{
        node.name = "{AEC_SOURCE}"
        node.description = "{names['aec']}"
        node.passive = true
        priority.session = 0
      }}
    }}
  }}"""

    def node(kind, name, label, plugin=None):
        plug = f" plugin = {plugin}" if plugin else ""
        block = _control_block(ctl, name)
        control = f" control = {block}" if block != "{  }" else ""
        return f"          {{ type = {kind} name = {name}{plug} label = {label}{control} }}"

    nodes = "\n".join([
        node("builtin", "mix", "mixer"),
        node("builtin", "hp", "bq_highpass"),
        node("ladspa", "gate", "gate", "gate_1410"),
        node("ladspa", "comp", "sc4m", "sc4m_1916"),
        node("builtin", "low", "bq_lowshelf"),
        node("builtin", "mid", "bq_peaking"),
        node("builtin", "high", "bq_highshelf"),
        node("builtin", "out", "linear"),
        node("ladspa", "lim", "hardLimiter", "hard_limiter_1413"),
    ])
    vplug = voice_plugin()
    fx_nodes = "\n".join([
        node("builtin", "fxin", "copy"),
        node("ladspa", "vshift", "micControlVoice", json.dumps(vplug, ensure_ascii=False)) if vplug
        else node("ladspa", "vshift", "pitchScaleHQ", "pitch_scale_1194"),
        node("builtin", "vhp", "bq_highpass"),
        node("builtin", "vpre", "linear"),
        node("ladspa", "vod", "foverdrive", "foverdrive_1196"),
        node("builtin", "vgrit", "mixer"),
        node("ladspa", "vosc", "analogueOsc", "analogue_osc_1416"),
        node("ladspa", "voc", "vocoder", "vocoder_1337"),
        node("builtin", "vmix", "mixer"),
        node("ladspa", "echo", "fadDelay", "fad_delay_1192"),
        node("builtin", "echolp", "bq_lowpass"),
        node("builtin", "echomix", "mixer"),
        node("builtin", "revhp", "bq_highpass"),
        node("ladspa", "rev", "gverb", "gverb_1216"),
        node("builtin", "revmix", "mixer"),
        node("ladspa", "fxlim", "hardLimiter", "hard_limiter_1413"),
    ])

    return f"""# Generated by Mic Control — edit settings in the app, not here.
# Flush denormals to zero: on a silent mic the vocoder and the reverb decay into them and get
# up to 30 times slower (measured).
context.properties = {{ log.level = 0 cpu.zero.denormals = true }}
context.spa-libs = {{
    audio.convert.* = audioconvert/libspa-audioconvert
    support.*       = support/libspa-support
}}
context.modules = [
  {{ name = libpipewire-module-rt args = {{ }} flags = [ ifexists nofail ] }}
  {{ name = libpipewire-module-protocol-native }}
  {{ name = libpipewire-module-client-node }}
  {{ name = libpipewire-module-adapter }}{aec}
  {{ name = libpipewire-module-filter-chain
    args = {{
      node.description = "{names['chain']}"
      media.name = "Mic Control"
      filter.graph = {{
        nodes = [
{nodes}
        ]
        links = [
          {{ output = "mix:Out" input = "hp:In" }}
          {{ output = "hp:Out" input = "gate:Input" }}
          {{ output = "gate:Output" input = "comp:Input" }}
          {{ output = "comp:Output" input = "low:In" }}
          {{ output = "low:Out" input = "mid:In" }}
          {{ output = "mid:Out" input = "high:In" }}
          {{ output = "high:Out" input = "out:In" }}
          {{ output = "out:Out" input = "lim:Input" }}
        ]
        inputs = [ "mix:In 1" "mix:In 2" ]
        outputs = [ "lim:Output" ]
      }}
      capture.props = {{
        node.name = "{CHAIN_IN}"
        mic-control.graph = "{graph_id()}"
        audio.channels = 2
        audio.position = [ FL FR ]
        target.object = "{chain_target}"
        channelmix.mix-lfe = false
        node.passive = true
        node.dont-reconnect = false
      }}
      playback.props = {{
        node.name = "{CHAIN_OUT}"
        node.description = "{names['out']}"
        media.class = Audio/Source
        audio.channels = 1
        audio.position = [ MONO ]
      }}
    }}
  }}
  {{ name = libpipewire-module-filter-chain
    args = {{
      node.description = "{names['fx']}"
      media.name = "{names['fx']}"
      filter.graph = {{
        nodes = [
{fx_nodes}
        ]
        links = [
          {{ output = "fxin:Out" input = "vmix:In 1" }}
          {{ output = "fxin:Out" input = "vshift:Input" }}
          {{ output = "vshift:Output" input = "vhp:In" }}
          {{ output = "vhp:Out" input = "vgrit:In 1" }}
          {{ output = "vhp:Out" input = "vpre:In" }}
          {{ output = "vpre:Out" input = "vod:Input" }}
          {{ output = "vod:Output" input = "vgrit:In 2" }}
          {{ output = "vgrit:Out" input = "vmix:In 2" }}
          {{ output = "vosc:Output" input = "voc:Carrier-in" }}
          {{ output = "fxin:Out" input = "voc:Formant-in" }}
          {{ output = "voc:Output-out" input = "vmix:In 3" }}
          {{ output = "vmix:Out" input = "echomix:In 1" }}
          {{ output = "vmix:Out" input = "echo:Input" }}
          {{ output = "echo:Output" input = "echolp:In" }}
          {{ output = "echolp:Out" input = "echomix:In 2" }}
          {{ output = "echomix:Out" input = "revmix:In 1" }}
          {{ output = "echomix:Out" input = "revhp:In" }}
          {{ output = "revhp:Out" input = "rev:Input" }}
          {{ output = "rev:Left output" input = "revmix:In 2" }}
          {{ output = "rev:Right output" input = "revmix:In 3" }}
          {{ output = "revmix:Out" input = "fxlim:Input" }}
        ]
        inputs = [ "fxin:In" ]
        outputs = [ "fxlim:Output" ]
      }}
      # Only from the processed mic, never anything else: falling back to the default source
      # could make this chain record its own output.
      capture.props = {{
        node.name = "{FX_IN}"
        audio.channels = 1
        audio.position = [ MONO ]
        target.object = "{CHAIN_OUT}"
        node.passive = true
        node.dont-fallback = true
        node.dont-reconnect = true
      }}
      playback.props = {{
        node.name = "{FX_OUT}"
        node.description = "{names['fx_out']}"
        media.class = Audio/Source
        audio.channels = 1
        audio.position = [ MONO ]
      }}
    }}
  }}
]
"""


def write_conf(p, mic_name):
    """Write the config; return True if its content changed."""
    os.makedirs(CONFIG_DIR, exist_ok=True)
    text = generate_conf(p, mic_name)
    try:
        with open(CONF_PATH, encoding="utf-8") as f:
            if f.read() == text:
                return False
    except OSError:
        pass
    tmp = CONF_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, CONF_PATH)
    return True


def structure_key(p, mic_name):
    """Things that need a service restart when they change (not live controls)."""
    return (bool(p.get("ns")), mic_name)


def _systemctl(*args):
    try:
        return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None


def ensure_unit():
    os.makedirs(os.path.dirname(UNIT_PATH), exist_ok=True)
    try:
        with open(UNIT_PATH, encoding="utf-8") as f:
            if f.read() == UNIT_TEXT:
                return
    except OSError:
        pass
    with open(UNIT_PATH, "w", encoding="utf-8") as f:
        f.write(UNIT_TEXT)
    _systemctl("daemon-reload")


def is_active():
    r = _systemctl("is-active", UNIT_NAME)
    return bool(r) and r.stdout.strip() == "active"


def start(restart=False):
    ensure_unit()
    _systemctl("enable", UNIT_NAME)
    _systemctl("restart" if restart else "start", UNIT_NAME)


def stop():
    _systemctl("disable", "--now", UNIT_NAME)


def running_ns():
    return pw.find_node(AEC_SOURCE) is not None


def running_graph():
    """Graph version of the running service, or None (not running, or older than versioning)."""
    props = pw.node_props(CHAIN_IN)
    value = props.get("mic-control.graph") if props else None
    return str(value) if value is not None else None


def apply_live(p):
    objs = pw.dump()
    nid = pw.find_node(CHAIN_IN, objs)
    if nid is not None:
        pw.set_params(nid, controls(p))
    fid = pw.find_node(FX_IN, objs)
    if fid is not None:
        pw.set_params(fid, fx_controls(p))
    return nid is not None
