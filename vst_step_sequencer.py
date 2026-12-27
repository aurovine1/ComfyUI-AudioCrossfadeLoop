import json
import os
import re
import numpy as np
import torch
from .vst_cache import load_cached_plugin
from .preset_utils import (
    list_preset_files,
    apply_preset,
    list_vst3_plugins,
    resolve_vst3_path,
    export_midi_file,
)

STEP_DIVISIONS = {
    "1/4 (Quarter)":          1.0,
    "1/8 (Eighth)":           0.5,
    "1/8T (Eighth Triplet)":  1.0 / 3.0,
    "1/16 (Sixteenth)":       0.25,
    "1/16T (Sixteenth Trip)": 1.0 / 6.0,
}

NOTE_NAME_MAP = {
    "C": 0, "C#": 1, "DB": 1,
    "D": 2, "D#": 3, "EB": 3,
    "E": 4,
    "F": 5, "F#": 6, "GB": 6,
    "G": 7, "G#": 8, "AB": 8,
    "A": 9, "A#": 10, "BB": 10,
    "B": 11,
}

NOTE_REGEX = re.compile(r"^([A-Ga-g][#bB]?)(-?\d+)$")


class VST3StepSequencer:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "vst3_plugin": (list_vst3_plugins(), {"default": "None"}),
                "preset_file": (list_preset_files(), {"default": "None"}),
                "bpm": ("FLOAT", {"default": 124.0, "min": 40.0, "max": 240.0, "step": 0.5}),
                "target_seconds": ("FLOAT", {"default": 120.0, "min": 4.0, "max": 600.0, "step": 1.0}),
                "step_division": (list(STEP_DIVISIONS.keys()), {"default": "1/16 (Sixteenth)"}),
                "section_patterns": ("STRING", {
                    "default": (
                        "Verse:  D2 . D2 . F2 . . . G2 . . . F2 . C2 .\n"
                        "Chorus: D2! . D3 . F2 . A2 . Bb2! . A2 . G2 . F2 ."
                    ),
                    "multiline": True,
                }),
            },
            "optional": {
                "structure_json": ("STRING", {"forceInput": True}),
                "default_note": ("STRING", {"default": "D2", "multiline": False}),
                "gate_ratio": ("FLOAT", {"default": 0.80, "min": 0.10, "max": 1.0, "step": 0.05}),
                "swing": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 0.50, "step": 0.02}),
                "velocity": ("INT", {"default": 95, "min": 1, "max": 127, "step": 1}),
                "accent_velocity": ("INT", {"default": 122, "min": 1, "max": 127, "step": 1}),
                "octave_shift": ("INT", {"default": 0, "min": -3, "max": 3, "step": 1}),
                "sample_rate": ("INT", {"default": 44100, "min": 22050, "max": 96000, "step": 100}),
                "vst3_path": ("STRING", {"default": "", "multiline": False}),
                "preset_path": ("STRING", {"default": "", "multiline": False}),
                "export_midi": ("BOOLEAN", {"default": False}),
                "midi_filename": ("STRING", {"default": "step_seq", "multiline": False}),
            },
        }

    RETURN_TYPES = ("AUDIO",)
    FUNCTION = "generate_steps"
    CATEGORY = "audio"

    @staticmethod
    def _parse_single_note(token, default_midi, octave_shift):
        t = token.strip()
        if t.lower() == "x":
            return max(0, min(127, default_midi + octave_shift * 12))
        if t.isdigit():
            return max(0, min(127, int(t) + octave_shift * 12))
        m = NOTE_REGEX.match(t)
        if m:
            pitch, oct_str = m.group(1).upper(), int(m.group(2))
            if pitch in NOTE_NAME_MAP:
                midi_num = (oct_str + 1) * 12 + NOTE_NAME_MAP[pitch] + (octave_shift * 12)
                return max(0, min(127, midi_num))
        return None

    def _parse_step_token(self, token, default_midi, octave_shift, velocity, accent_velocity):
        t = token.strip()
        if t in (".", "-", "_"):
            return ("rest", [], 0)
        if t == "~":
            return ("tie", [], 0)

        accented = t.endswith("!") or (t == "X")
        clean = t[:-1] if t.endswith("!") else t
        vel = accent_velocity if accented else velocity

        notes = []
        for part in clean.split("+"):
            n = self._parse_single_note(part, default_midi, octave_shift)
            if n is not None:
                notes.append(n)

        if not notes:
            return ("rest", [], 0)
        return ("note", notes, vel)

    def _parse_section_patterns(self, text, default_midi, octave_shift, velocity, accent_velocity):
        patterns = {}
        first_pattern = None

        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue

            if ":" in line:
                sec_name, pat_str = line.split(":", 1)
                sec_key = sec_name.strip().lower()
            else:
                sec_key = "default"
                pat_str = line

            tokens = [
                self._parse_step_token(tok, default_midi, octave_shift, velocity, accent_velocity)
                for tok in pat_str.replace("|", " ").split()
            ]
            if tokens:
                patterns[sec_key] = tokens
                if first_pattern is None:
                    first_pattern = tokens

        return patterns, first_pattern

    @staticmethod
    def _build_bar_section_lookup(structure_json):
        if not structure_json or not str(structure_json).strip():
            return None
        try:
            data = json.loads(structure_json)
        except Exception as exc:
            print(f"[VST3StepSequencer] Warning: could not parse structure_json ({exc}).")
            return None

        lookup = {}
        for sec in data.get("sections", []):
            name = sec.get("name", "").strip().lower()
            start_bar = int(sec.get("start_bar", 0))
            bars = int(sec.get("bars", 0))
            for b in range(start_bar, start_bar + bars):
                lookup[b] = (name, b - start_bar)
        return lookup

    def generate_steps(
        self,
        vst3_plugin,
        preset_file,
        bpm,
        target_seconds,
        step_division,
        section_patterns,
        structure_json=None,
        default_note="D2",
        gate_ratio=0.80,
        swing=0.0,
        velocity=95,
        accent_velocity=122,
        octave_shift=0,
        sample_rate=44100,
        vst3_path="",
        preset_path="",
        export_midi=False,
        midi_filename="step_seq",
    ):
        vst_clean = resolve_vst3_path(vst3_plugin=vst3_plugin, vst3_path=vst3_path)
        plugin = load_cached_plugin(vst_clean)
        apply_preset(plugin, preset_file=preset_file, preset_path=preset_path)

        default_midi = self._parse_single_note(default_note, 38, 0)
        if default_midi is None:
            default_midi = 38  # D2 fallback

        patterns, first_pattern = self._parse_section_patterns(
            section_patterns, default_midi, octave_shift, velocity, accent_velocity
        )
        bar_lookup = self._build_bar_section_lookup(structure_json)

        beats_per_bar = 4.0
        if structure_json and str(structure_json).strip():
            try:
                struct_data = json.loads(structure_json)
                bpm = float(struct_data.get("bpm", bpm))
                target_seconds = float(struct_data.get("total_seconds", target_seconds))
                beats_per_bar = float(struct_data.get("beats_per_bar", 4.0))
            except Exception:
                pass

        beat_sec = 60.0 / float(bpm)
        bar_sec = beat_sec * beats_per_bar
        step_sec = beat_sec * STEP_DIVISIONS[step_division]
        steps_per_bar = max(1, int(round(bar_sec / step_sec)))

        # Build step timeline with tie (~) support
        midi_events = []
        active_notes = []  # list of (midi_note, start_t, end_t, vel)

        total_steps = int(target_seconds / step_sec) + 1
        for step_idx in range(total_steps):
            base_t = step_idx * step_sec
            if base_t >= target_seconds:
                break

            # Swing shifts odd-numbered steps slightly later
            swing_offset = (step_sec * float(swing) * 0.5) if (step_idx % 2 == 1) else 0.0
            start_t = base_t + swing_offset
            if start_t >= target_seconds - 0.01:
                break

            current_bar = int(base_t // bar_sec)
            step_in_bar = step_idx % steps_per_bar

            if bar_lookup is not None:
                sec_info = bar_lookup.get(current_bar)
                if sec_info is None:
                    pat = None
                else:
                    sec_name, bar_in_sec = sec_info
                    pat = patterns.get(sec_name, patterns.get("default"))
                    pat_step_idx = (bar_in_sec * steps_per_bar) + step_in_bar
            else:
                pat = patterns.get("default", first_pattern)
                pat_step_idx = step_idx

            if not pat:
                continue

            kind, notes, vel = pat[pat_step_idx % len(pat)]

            if kind == "tie":
                # Extend the end time of the most recent held notes
                if active_notes:
                    new_end = min(start_t + step_sec * float(gate_ratio), target_seconds - 0.01)
                    active_notes = [(n, st, max(et, new_end), v) for (n, st, et, v) in active_notes]
                continue

            # Flush previously held notes before starting new ones
            for n, st, et, v in active_notes:
                if et > st:
                    midi_events.append((bytes([0x90, n, v]), st))
                    midi_events.append((bytes([0x80, n, 0]), et))
            active_notes = []

            if kind == "note":
                end_t = min(start_t + step_sec * float(gate_ratio), target_seconds - 0.01)
                for n in notes:
                    active_notes.append((n, start_t, end_t, vel))

        # Flush any trailing notes
        for n, st, et, v in active_notes:
            if et > st:
                midi_events.append((bytes([0x90, n, v]), st))
                midi_events.append((bytes([0x80, n, 0]), et))

        if export_midi:
            export_midi_file(midi_events, bpm=bpm, filename=midi_filename)

        rendered = plugin(
            midi_events,
            duration=float(target_seconds),
            sample_rate=float(sample_rate),
            num_channels=2,
            reset=True,
        )

        waveform = torch.from_numpy(np.ascontiguousarray(rendered, dtype=np.float32)).unsqueeze(0)
        return ({"waveform": waveform, "sample_rate": int(sample_rate)},)