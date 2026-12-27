import os
import random
import torch
from .vst_cache import load_cached_plugin
from .preset_utils import (
    list_preset_files,
    apply_preset,
    list_vst3_plugins,
    resolve_vst3_path,
)

SCALES = {
    "minor_pentatonic": [0, 3, 5, 7, 10],
    "major_pentatonic": [0, 2, 4, 7, 9],
    "natural_minor":    [0, 2, 3, 5, 7, 8, 10],
    "dorian":           [0, 2, 3, 5, 7, 9, 10],
    "lydian":           [0, 2, 4, 6, 7, 9, 11],
    "major":            [0, 2, 4, 5, 7, 9, 11],
}

ROOT_NOTES = {
    "C": 0, "C#": 1, "D": 2, "D#": 3, "E": 4, "F": 5,
    "F#": 6, "G": 7, "G#": 8, "A": 9, "A#": 10, "B": 11,
}


class VST3AmbientGenerator:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "vst3_plugin": (list_vst3_plugins(), {"default": "None"}),
                "preset_file": (list_preset_files(), {"default": "None"}),
                "duration_seconds": ("FLOAT", {"default": 44.0, "min": 2.0, "max": 300.0, "step": 1.0}),
                "root_note": (list(ROOT_NOTES.keys()), {"default": "D"}),
                "scale": (list(SCALES.keys()), {"default": "minor_pentatonic"}),
                "octave_min": ("INT", {"default": 3, "min": 1, "max": 7}),
                "octave_max": ("INT", {"default": 5, "min": 1, "max": 7}),
                "notes_per_minute": ("FLOAT", {"default": 12.0, "min": 1.0, "max": 120.0, "step": 1.0}),
                "min_note_seconds": ("FLOAT", {"default": 1.5, "min": 0.1, "max": 20.0, "step": 0.1}),
                "max_note_seconds": ("FLOAT", {"default": 6.0, "min": 0.2, "max": 30.0, "step": 0.1}),
                "velocity_min": ("INT", {"default": 45, "min": 1, "max": 127}),
                "velocity_max": ("INT", {"default": 95, "min": 1, "max": 127}),
                "tail_margin_seconds": ("FLOAT", {"default": 4.0, "min": 0.0, "max": 20.0, "step": 0.5}),
                "seed": ("INT", {"default": 40404, "min": 0, "max": 0xffffffffffffffff}),
                "sample_rate": ("INT", {"default": 44100, "min": 22050, "max": 96000, "step": 100}),
            },
            "optional": {
                "vst3_path": ("STRING", {
                    "default": "",
                    "multiline": False,
                    "placeholder": r"Optional override: full path to .vst3 plugin",
                }),
                "preset_path": ("STRING", {
                    "default": "",
                    "multiline": False,
                    "placeholder": r"Optional override: full path to .bin or .vstpreset",
                }),
                "param_overrides": ("STRING", {
                    "default": "",
                    "multiline": True,
                    "placeholder": "Optional: one per line, e.g.\nfilter_1_cutoff=0.45\nreverb_mix=0.6",
                }),
                "print_params_to_console": ("BOOLEAN", {"default": False}),
            },
        }

    RETURN_TYPES = ("AUDIO",)
    FUNCTION = "generate_vst_audio"
    CATEGORY = "audio"

    def _build_scale_pool(self, root_note, scale, octave_min, octave_max):
        low_oct = min(octave_min, octave_max)
        high_oct = max(octave_min, octave_max)
        root_offset = ROOT_NOTES[root_note]
        intervals = SCALES[scale]

        notes = []
        for octv in range(low_oct, high_oct + 1):
            base = (octv + 1) * 12 + root_offset
            for interval in intervals:
                midi_num = base + interval
                if 0 <= midi_num <= 127:
                    notes.append(midi_num)
        return notes

    def _generate_midi_events(
        self,
        duration_seconds,
        tail_margin_seconds,
        note_pool,
        notes_per_minute,
        min_note_seconds,
        max_note_seconds,
        velocity_min,
        velocity_max,
        seed,
    ):
        rng = random.Random(seed)
        active_window = max(0.5, duration_seconds - tail_margin_seconds)
        total_notes = max(1, int((active_window / 60.0) * notes_per_minute))

        low_dur = min(min_note_seconds, max_note_seconds)
        high_dur = max(min_note_seconds, max_note_seconds)
        low_vel = min(velocity_min, velocity_max)
        high_vel = max(velocity_min, velocity_max)

        events = []
        for _ in range(total_notes):
            note = rng.choice(note_pool)
            velocity = rng.randint(low_vel, high_vel)
            start_t = rng.uniform(0.0, active_window)
            note_dur = rng.uniform(low_dur, high_dur)
            end_t = min(start_t + note_dur, duration_seconds - 0.05)

            if end_t > start_t:
                events.append((bytes([0x90, note, velocity]), start_t))  # Note On (Ch 1)
                events.append((bytes([0x80, note, 0]), end_t))           # Note Off (Ch 1)

        events.sort(key=lambda item: item[1])
        return events

    def generate_vst_audio(
        self,
        vst3_plugin,
        preset_file,
        duration_seconds,
        root_note,
        scale,
        octave_min,
        octave_max,
        notes_per_minute,
        min_note_seconds,
        max_note_seconds,
        velocity_min,
        velocity_max,
        tail_margin_seconds,
        seed,
        sample_rate,
        vst3_path="",
        preset_path="",
        param_overrides="",
        print_params_to_console=False,
    ):
        vst_clean = resolve_vst3_path(vst3_plugin=vst3_plugin, vst3_path=vst3_path)
        plugin = load_cached_plugin(vst_clean)
        apply_preset(plugin, preset_file=preset_file, preset_path=preset_path)

        if print_params_to_console:
            print(f"\n[VST3AmbientGenerator] Parameters for {os.path.basename(vst_clean)}:")
            for name, param in plugin.parameters.items():
                print(f"  {name} = {param.raw_value:.3f} (range: {param.min_value}..{param.max_value})")

        if param_overrides and param_overrides.strip():
            for line in param_overrides.strip().splitlines():
                if "=" not in line or line.strip().startswith("#"):
                    continue
                key, val = [part.strip() for part in line.split("=", 1)]
                if key in plugin.parameters:
                    try:
                        plugin.parameters[key].raw_value = float(val)
                    except ValueError:
                        setattr(plugin, key, val)

        note_pool = self._build_scale_pool(root_note, scale, octave_min, octave_max)
        midi_events = self._generate_midi_events(
            duration_seconds=duration_seconds,
            tail_margin_seconds=tail_margin_seconds,
            note_pool=note_pool,
            notes_per_minute=notes_per_minute,
            min_note_seconds=min_note_seconds,
            max_note_seconds=max_note_seconds,
            velocity_min=velocity_min,
            velocity_max=velocity_max,
            seed=seed,
        )

        rendered = plugin(
            midi_events,
            duration=duration_seconds,
            sample_rate=float(sample_rate),
            num_channels=2,
            reset=True,
        )

        waveform = torch.from_numpy(rendered).float().unsqueeze(0)  # [1, channels, samples]
        return ({"waveform": waveform, "sample_rate": int(sample_rate)},)