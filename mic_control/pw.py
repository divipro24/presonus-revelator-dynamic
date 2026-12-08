"""Thin helpers around the PipeWire / WirePlumber command line tools."""

import json
import re
import subprocess

MIC_HINT = "Revelator"


def _run(args, timeout=5):
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    return res.stdout


def dump():
    out = _run(["pw-dump"], timeout=10)
    if not out:
        return []
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return []


def _nodes(objs=None):
    for o in objs if objs is not None else dump():
        if o.get("type") == "PipeWire:Interface:Node":
            yield o["id"], o.get("info", {}).get("props", {})


def find_node(name, objs=None):
    """Return the id of the node with the given node.name, or None."""
    for nid, props in _nodes(objs):
        if props.get("node.name") == name:
            return nid
    return None


def node_props(name, objs=None):
    """Return the properties of the node with the given node.name, or None."""
    for _nid, props in _nodes(objs):
        if props.get("node.name") == name:
            return props
    return None


def find_mic(objs=None):
    """Return (id, node.name, description) of the hardware microphone source."""
    candidates = []
    for nid, props in _nodes(objs):
        if props.get("media.class") != "Audio/Source":
            continue
        name = props.get("node.name", "")
        if not name.startswith("alsa_input."):
            continue
        desc = props.get("node.description", name)
        candidates.append((nid, name, desc))
    for c in candidates:
        if MIC_HINT.lower() in (c[1] + c[2]).lower():
            return c
    return candidates[0] if candidates else None


def get_volume(node_id):
    """Return (volume, muted) for a node, or (None, None)."""
    out = _run(["wpctl", "get-volume", str(node_id)])
    if not out:
        return None, None
    m = re.search(r"Volume:\s*([\d.]+)", out)
    return (float(m.group(1)) if m else None), ("[MUTED]" in out)


def set_volume(node_id, value):
    _run(["wpctl", "set-volume", str(node_id), f"{max(0.0, value):.3f}"])


def set_mute(node_id, muted):
    _run(["wpctl", "set-mute", str(node_id), "1" if muted else "0"])


def set_default(node_id):
    _run(["wpctl", "set-default", str(node_id)])


def default_source_name():
    out = _run(["wpctl", "inspect", "@DEFAULT_AUDIO_SOURCE@"])
    if not out:
        return None
    m = re.search(r'node\.name = "([^"]+)"', out)
    return m.group(1) if m else None


def _spa_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    return f"{float(v):.6f}"


def set_params(node_id, params):
    """Set filter-chain control values live: {"comp:Ratio (1:n)": 3.0, ...}."""
    if not params:
        return
    items = " ".join(f'"{k}" {_spa_value(v)}' for k, v in params.items())
    _run(["pw-cli", "set-param", str(node_id), "Props", f"{{ params = [ {items} ] }}"])
