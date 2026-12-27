import os
import random
import torch
from .song_structure import build_active_bar_set
from .vst_cache import load_cached_plugin
from .preset_utils import (
    list_preset_files,
    apply_preset,
    list_vst3_plugins,
    resolve_vst3_path,
    build_section_dropout_map,
    export_midi_file,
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

STEP_DIVISIONS = {
    "2 Bars":                 8.0,
    "1 Bar":                  4.0,
    "1/2 (Half)":             2.0,
    "1/4 (Quarter)":          1.0,
    "1/8 (Eighth)":           0.5,
    "1/8T (Eighth Triplet)":  1.0 / 3.0,
    "1/16 (Sixteenth)":       0.25,
    "1/16T (Sixteenth Trip)": 1.0 / 6.0,
    "1/32 (Thirty-second)":   0.125,
}


class VST3PolyrhythmSequencer:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "vst3_plugin": (list_vst3_plugins(), {"default": "None"}),
                "preset_file": (list_preset_files(), {"default": "None"}),
                "target_seconds": ("FLOAT", {"default": 300.0, "min": 2.0, "max": 3600.0, "step": 1.0}),
                "bpm": ("FLOAT", {"default": 124.0, "min": 40.0, "max": 240.0, "step": 0.5}),
                "step_division": (list(STEP_DIVISIONS.keys()), {"default": "1/16 (Sixteenth)"}),
                "pattern_steps": ("INT", {"default": 7, "min": 1, "max": 64, "step": 1}),
                "root_note": (list(ROOT_NOTES.keys()), {"default": "D"}),
                "scale": (list(SCALES.keys()), {"default": "natural_minor"}),
                "octave_min": ("INT", {"default": 2, "min": 1, "max": 7}),
                "octave_max": ("INT", {"default": 4, "min": 1, "max": 7}),
                "rest_probability": ("FLOAT", {"default": 0.25, "min": 0.0, "max": 0.95, "step": 0.05}),
                "accent_probability": ("FLOAT", {"default": 0.25, "min": 0.0, "max": 1.0, "step": 0.05}),
                "velocity_min": ("INT", {"default": 55, "min": 1, "max": 127}),
                "velocity_max": ("INT", {"default": 85, "min": 1, "max": 127}),
                "accent_velocity": ("INT", {"default": 120, "min": 1, "max": 127}),
                "gate_ratio": ("FLOAT", {"default": 0.65, "min": 0.05, "max": 1.0, "step": 0.05}),
                "swing": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 0.5, "step": 0.02}),
                "seed": ("INT", {"default": 50505, "min": 0, "max": 0xffffffffffffffff}),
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
                    "placeholder": "Optional: one per line, e.g.\nfilter_cutoff=0.45\nresonance=0.3",
                }),
                "print_params_to_console": ("BOOLEAN", {"default": False}),
                "mutate_every_bars": ("INT", {"default": 8, "min": 0, "max": 64, "step": 1}),
                "mutation_rate": ("FLOAT", {"default": 0.15, "min": 0.0, "max": 1.0, "step": 0.05}),
                "section_bars": ("INT", {"default": 8, "min": 1, "max": 64, "step": 1}),
                "dropout_chance": ("FLOAT", {"default": 0.20, "min": 0.0, "max": 0.90, "step": 0.05}),
                "dropout_seed": ("INT", {"default": 777, "min": 0, "max": 0xffffffffffffffff}),
                "export_midi": ("BOOLEAN", {"default": False}),
                "midi_filename": ("STRING", {"default": "polyrhythm_seq", "multiline": False}),
                "progression_semitones": ("STRING", {
                    "default": "",
                    "multiline": False,
                    "placeholder": "e.g. 0, 0, -4, -2 (blank = off)",
                }),
                "progression_bars": ("INT", {"default": 8, "min": 1, "max": 64, "step": 1}),
                "progression_quantize_to_scale": ("BOOLEAN", {"default": True}),
                "structure_json": ("STRING", {"forceInput": True}),
                "active_sections": ("STRING", {
                    "default": "",
                    "multiline": False,
                    "placeholder": "e.g. Verse, Chorus (blank = all)",
                }),
            },
        }

    RETURN_TYPES = ("AUDIO",)
    FUNCTION = "generate_polyrhythm"
    CATEGORY = "audio"

    @staticmethod
    def _parse_progression(progression_semitones):
        if not progression_semitones or not progression_semitones.strip():
            return [0]
        offsets = []
        for token in progression_semitones.replace(";", ",").split(","):
            token = token.strip()
            if not token:
                continue
            try:
                offsets.append(int(token))
            except ValueError:
                pass
        return offsets if offsets else [0]

    @staticmethod
    def _quantize_to_scale(midi_note, allowed_pcs):
        if (midi_note % 12) in allowed_pcs:
            return midi_note
        # Search outward (+1 before -1 so shifted minor thirds resolve to diatonic major thirds)
        for dist in range(1, 7):
            up = midi_note + dist
            if up <= 127 and (up % 12) in allowed_pcs:
                return up
            down = midi_note - dist
            if down >= 0 and (down % 12) in allowed_pcs:
                return down
        return midi_note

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

    def _random_note(self, note_pool, accent_probability, velocity_min, velocity_max, accent_velocity, rng):
        low_vel = min(velocity_min, velocity_max)
        high_vel = max(velocity_min, velocity_max)
        note = rng.choice(note_pool)
        vel = accent_velocity if rng.random() < accent_probability else rng.randint(low_vel, high_vel)
        return (note, vel)

    def _build_step_pattern(
        self,
        pattern_steps,
        note_pool,
        rest_probability,
        accent_probability,
        velocity_min,
        velocity_max,
        accent_velocity,
        rng,
    ):
        pattern = []
        for _ in range(pattern_steps):
            if rng.random() < rest_probability:
                pattern.append(None)
            else:
                pattern.append(
                    self._random_note(
                        note_pool, accent_probability, velocity_min, velocity_max, accent_velocity, rng
                    )
                )

        if all(step is None for step in pattern):
            pattern[0] = (rng.choice(note_pool), accent_velocity)

        return pattern

    def _mutate_pattern(
        self,
        pattern,
        mutation_rate,
        note_pool,
        rest_probability,
        accent_probability,
        velocity_min,
        velocity_max,
        accent_velocity,
        rng,
    ):
        if mutation_rate <= 0.0:
            return pattern

        mutated = list(pattern)
        for i in range(len(mutated)):
            if rng.random() < mutation_rate:
                if mutated[i] is None:
                    # Flip rest into a new note
                    mutated[i] = self._random_note(
                        note_pool, accent_probability, velocity_min, velocity_max, accent_velocity, rng
                    )
                else:
                    # Either flip to a rest or pick a new scale note/velocity
                    if rng.random() < rest_probability:
                        mutated[i] = None
                    else:
                        mutated[i] = self._random_note(
                            note_pool, accent_probability, velocity_min, velocity_max, accent_velocity, rng
                        )

        if all(step is None for step in mutated):
            mutated[0] = (rng.choice(note_pool), accent_velocity)

        return mutated

    def _tile_midi_events(
        self,
        pattern,
        target_seconds,
        bpm,
        step_division,
        gate_ratio,
        swing,
        note_pool,
        rest_probability,
        accent_probability,
        velocity_min,
        velocity_max,
        accent_velocity,
        mutate_every_bars,
        mutation_rate,
        section_bars,
        dropout_chance,
        dropout_seed,
        progression_semitones,
        progression_bars,
        root_note,
        scale,
        progression_quantize_to_scale,
        rng,
        active_bars=None,
    ):
        beat_seconds = 60.0 / float(bpm)
        bar_seconds = beat_seconds * 4.0
        step_seconds = beat_seconds * STEP_DIVISIONS[step_division]
        note_dur = max(0.02, step_seconds * gate_ratio)
        pattern_len = len(pattern)

        current_pattern = list(pattern)
        last_mutation_block = 0
        last_section_idx = 0
        section_muted = False  # Always start active on bar 1
        total_bars = int(target_seconds // bar_seconds) + 2
        dropout_map = build_section_dropout_map(total_bars, section_bars, dropout_chance, dropout_seed)
        progression = self._parse_progression(progression_semitones)
        allowed_pcs = {(ROOT_NOTES[root_note] + interval) % 12 for interval in SCALES[scale]}
        events = []
        step_idx = 0
        while True:
            base_t = step_idx * step_seconds
            swing_offset = (swing * step_seconds * 0.5) if (step_idx % 2 == 1) else 0.0
            start_t = base_t + swing_offset

            if start_t >= target_seconds - 0.05:
                break

            current_bar = int(start_t // bar_seconds)

            # Turing-Machine mutation every N bars
            if mutate_every_bars > 0 and mutation_rate > 0.0:
                mutation_block = current_bar // mutate_every_bars
                if mutation_block > last_mutation_block:
                    last_mutation_block = mutation_block
                    current_pattern = self._mutate_pattern(
                        current_pattern,
                        mutation_rate,
                        note_pool,
                        rest_probability,
                        accent_probability,
                        velocity_min,
                        velocity_max,
                        accent_velocity,
                        rng,
                    )

            # Section-based arrangement dropouts (synced via dropout_seed)
            section_muted = dropout_map[current_bar // section_bars] if section_bars > 0 else False
            if active_bars is not None:
                section_muted = (current_bar not in active_bars)

            if not section_muted:
             step_data = current_pattern[step_idx % pattern_len]
             if step_data is not None:
                 note, velocity = step_data
                 prog_idx = (current_bar // progression_bars) % len(progression) if progression_bars > 0 else 0
                 offset = progression[prog_idx]
                 shifted_note = max(0, min(127, note + offset))
                 if progression_quantize_to_scale and offset != 0:
                     shifted_note = self._quantize_to_scale(shifted_note, allowed_pcs)
                 end_t = min(start_t + note_dur, target_seconds - 0.01)
                 if end_t > start_t:
                     events.append((bytes([0x90, shifted_note, velocity]), start_t))  # Note On (Ch 1)
                     events.append((bytes([0x80, shifted_note, 0]), end_t))           # Note Off (Ch 1)

            step_idx += 1

        events.sort(key=lambda item: item[1])
        return events

    def generate_polyrhythm(
        self,
        vst3_plugin,
        preset_file,
        target_seconds,
        bpm,
        step_division,
        pattern_steps,
        root_note,
        scale,
        octave_min,
        octave_max,
        rest_probability,
        accent_probability,
        velocity_min,
        velocity_max,
        accent_velocity,
        gate_ratio,
        swing,
        seed,
        sample_rate,
        vst3_path="",
        preset_path="",
        param_overrides="",
        print_params_to_console=False,
        mutate_every_bars=8,
        mutation_rate=0.15,
        section_bars=8,
        dropout_chance=0.20,
        dropout_seed=777,
        export_midi=False,
        midi_filename="polyrhythm_seq",
        progression_semitones="",
        progression_bars=8,
        progression_quantize_to_scale=True,
        structure_json=None,
        active_sections="",
    ):
        vst_clean = resolve_vst3_path(vst3_plugin=vst3_plugin, vst3_path=vst3_path)
        plugin = load_cached_plugin(vst_clean)
        apply_preset(plugin, preset_file=preset_file, preset_path=preset_path)

        if print_params_to_console:
            print(f"\n[VST3PolyrhythmSequencer] Parameters for {os.path.basename(vst_clean)}:")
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

        rng = random.Random(seed)
        note_pool = self._build_scale_pool(root_note, scale, octave_min, octave_max)
        pattern = self._build_step_pattern(
            pattern_steps=pattern_steps,
            note_pool=note_pool,
            rest_probability=rest_probability,
            accent_probability=accent_probability,
            velocity_min=velocity_min,
            velocity_max=velocity_max,
            accent_velocity=accent_velocity,
            rng=rng,
        )
        active_bars = build_active_bar_set(structure_json, active_sections)
        midi_events = self._tile_midi_events(
            pattern=pattern,
            target_seconds=target_seconds,
            bpm=bpm,
            step_division=step_division,
            gate_ratio=gate_ratio,
            swing=swing,
            note_pool=note_pool,
            rest_probability=rest_probability,
            accent_probability=accent_probability,
            velocity_min=velocity_min,
            velocity_max=velocity_max,
            accent_velocity=accent_velocity,
            mutate_every_bars=mutate_every_bars,
            mutation_rate=mutation_rate,
            section_bars=section_bars,
            dropout_seed=dropout_seed,
            dropout_chance=dropout_chance,
            progression_semitones=progression_semitones,
            progression_bars=progression_bars,
            root_note=root_note,
            scale=scale,
            progression_quantize_to_scale=progression_quantize_to_scale,
            active_bars=active_bars,
            rng=rng,
        )

        if export_midi:
            export_midi_file(midi_events, bpm=bpm, filename=midi_filename)

        rendered = plugin(
            midi_events,
            duration=target_seconds,
            sample_rate=float(sample_rate),
            num_channels=2,
            reset=True,
        )

        waveform = torch.from_numpy(rendered).float().unsqueeze(0)  # [1, channels, samples]

        target_samples = int(target_seconds * sample_rate)
        if waveform.shape[-1] > target_samples:
            waveform = waveform[..., :target_samples]
        elif waveform.shape[-1] < target_samples:
            pad_len = target_samples - waveform.shape[-1]
            waveform = torch.nn.functional.pad(waveform, (0, pad_len))

        return ({"waveform": waveform, "sample_rate": int(sample_rate)},)