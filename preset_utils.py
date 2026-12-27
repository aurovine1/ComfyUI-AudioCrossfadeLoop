import os
import random
import struct

SUPPORTED_PRESET_EXTENSIONS = (".bin", ".vstpreset")
DEFAULT_VST3_DIR = r"C:\Program Files\Common Files\VST3"


def get_presets_dir():
    try:
        import folder_paths
        base_dir = folder_paths.base_path
    except ImportError:
        base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

    presets_dir = os.path.join(base_dir, "presets")
    os.makedirs(presets_dir, exist_ok=True)
    return presets_dir


def list_preset_files():
    presets_dir = get_presets_dir()
    found = []

    for root, _, files in os.walk(presets_dir):
        for filename in files:
            if filename.lower().endswith(SUPPORTED_PRESET_EXTENSIONS):
                rel_path = os.path.relpath(os.path.join(root, filename), presets_dir)
                found.append(rel_path)

    found.sort(key=lambda s: s.lower())
    return ["None"] + found


def apply_preset(plugin, preset_file="None", preset_path=""):
    target_path = None

    if preset_path and preset_path.strip():
        target_path = preset_path.strip().strip('"')
    elif preset_file and preset_file != "None":
        target_path = os.path.join(get_presets_dir(), preset_file)

    if not target_path:
        return

    if not os.path.exists(target_path):
        raise FileNotFoundError(f"Preset file not found at: {target_path}")

    if target_path.lower().endswith(".vstpreset"):
        plugin.load_preset(target_path)
        plugin.raw_state = plugin.raw_state  # Forces some VST3s to commit state headlessly
    else:
        with open(target_path, "rb") as f:
            plugin.raw_state = f.read()


def list_vst3_plugins():
    if not os.path.isdir(DEFAULT_VST3_DIR):
        return ["None"]

    found = []
    for root, dirs, files in os.walk(DEFAULT_VST3_DIR):
        # Capture .vst3 bundle folders and stop os.walk from descending into them
        bundle_dirs = [d for d in dirs if d.lower().endswith(".vst3")]
        for d in bundle_dirs:
            rel_path = os.path.relpath(os.path.join(root, d), DEFAULT_VST3_DIR)
            found.append(rel_path)
            dirs.remove(d)

        # Capture standalone .vst3 files
        for filename in files:
            if filename.lower().endswith(".vst3"):
                rel_path = os.path.relpath(os.path.join(root, filename), DEFAULT_VST3_DIR)
                found.append(rel_path)

    found.sort(key=lambda s: s.lower())
    return ["None"] + found


def resolve_vst3_binary(target):
    """If target is a Windows .vst3 bundle folder, return the inner x86_64-win binary."""
    if os.path.isdir(target):
        win_bin_dir = os.path.join(target, "Contents", "x86_64-win")
        if os.path.isdir(win_bin_dir):
            for filename in os.listdir(win_bin_dir):
                if filename.lower().endswith(".vst3"):
                    candidate = os.path.join(win_bin_dir, filename)
                    if os.path.isfile(candidate):
                        return candidate
    return target


def resolve_vst3_path(vst3_plugin="None", vst3_path=""):
    if vst3_path and vst3_path.strip():
        target = vst3_path.strip().strip('"')
    elif vst3_plugin and vst3_plugin != "None":
        target = os.path.join(DEFAULT_VST3_DIR, vst3_plugin)
    else:
        raise ValueError(
            "No VST3 plugin selected. Choose one from vst3_plugin or provide a manual vst3_path."
        )

    if not os.path.exists(target):
        raise FileNotFoundError(f"VST3 plugin not found at: {target}")

    return resolve_vst3_binary(target)

def build_section_dropout_map(total_bars, section_bars, dropout_chance, dropout_seed):
    """Deterministic section mute map shared across nodes (never mutes bar 1 or two sections in a row)."""
    if section_bars <= 0 or dropout_chance <= 0.0:
        return [False] * (total_bars + 2)

    num_sections = (total_bars // section_bars) + 2
    dropout_rng = random.Random(dropout_seed)
    muted_map = [False]  # Always start active on section 0

    for _ in range(1, num_sections):
        if muted_map[-1]:
            muted_map.append(False)
        else:
            muted_map.append(dropout_rng.random() < dropout_chance)

    return muted_map

def _encode_vlq(value):
    """Encode an integer as a MIDI Variable-Length Quantity."""
    value = max(0, int(value))
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.reverse()
    return bytes(out)


def export_midi_file(midi_events, bpm, filename="sequence", ticks_per_beat=480):
    """Write a Standard MIDI File (Format 0) to ComfyUI/output/midi/."""
    try:
        import folder_paths
        base_dir = folder_paths.get_output_directory()
    except Exception:
        base_dir = os.path.join(os.getcwd(), "output")

    midi_dir = os.path.join(base_dir, "midi")
    os.makedirs(midi_dir, exist_ok=True)

    clean_name = (filename or "sequence").strip()
    if not clean_name.lower().endswith(".mid"):
        clean_name += ".mid"
    out_path = os.path.join(midi_dir, clean_name)

    track_data = bytearray()

    # Track Name Meta Event (tick 0)
    track_name = os.path.splitext(clean_name)[0].encode("ascii", errors="ignore")
    track_data += b"\x00\xFF\x03" + _encode_vlq(len(track_name)) + track_name

    # Tempo Meta Event (tick 0)
    us_per_beat = int(round(60_000_000.0 / float(bpm)))
    track_data += b"\x00\xFF\x51\x03" + us_per_beat.to_bytes(3, "big")

    # Note Events
    ticks_per_sec = (float(bpm) / 60.0) * float(ticks_per_beat)
    last_tick = 0
    for msg_bytes, event_time in sorted(midi_events, key=lambda item: item[1]):
        abs_tick = int(round(event_time * ticks_per_sec))
        delta = max(0, abs_tick - last_tick)
        last_tick = abs_tick
        track_data += _encode_vlq(delta) + msg_bytes

    # End of Track Meta Event
    track_data += b"\x00\xFF\x2F\x00"

    header = b"MThd" + struct.pack(">IHHH", 6, 0, 1, ticks_per_beat)
    track = b"MTrk" + struct.pack(">I", len(track_data)) + bytes(track_data)

    with open(out_path, "wb") as f:
        f.write(header + track)

    print(f"[MIDI Export] Saved: {out_path}")
    return out_path