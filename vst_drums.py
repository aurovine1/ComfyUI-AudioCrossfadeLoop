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


class VST3DrumSequencer:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "vst3_plugin": (list_vst3_plugins(), {"default": "None"}),
                "preset_file": (list_preset_files(), {"default": "None"}),
                "target_seconds": ("FLOAT", {"default": 300.0, "min": 2.0, "max": 3600.0, "step": 1.0}),
                "bpm": ("FLOAT", {"default": 124.0, "min": 40.0, "max": 240.0, "step": 0.5}),
                "groove_style": (
                    ["four_on_the_floor", "orbital_breakbeat", "minimal_pulse", "half_time"],
                    {"default": "four_on_the_floor"},
                ),
                "hat_density": ("FLOAT", {"default": 0.75, "min": 0.0, "max": 1.0, "step": 0.05}),
                "variation_chance": ("FLOAT", {"default": 0.20, "min": 0.0, "max": 1.0, "step": 0.05}),
                "swing": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 0.5, "step": 0.02}),
                "seed": ("INT", {"default": 60606, "min": 0, "max": 0xffffffffffffffff}),
                "sample_rate": ("INT", {"default": 44100, "min": 22050, "max": 96000, "step": 100}),
            },
            "optional": {
                "vst3_path": ("STRING", {
                    "default": "",
                    "multiline": False,
                    "placeholder": r"Optional override: full path to .vst3 drum plugin",
                }),
                "preset_path": ("STRING", {
                    "default": "",
                    "multiline": False,
                    "placeholder": r"Optional override: full path to .bin or .vstpreset",
                }),
                "param_overrides": ("STRING", {
                    "default": "",
                    "multiline": True,
                    "placeholder": "Optional: one per line, e.g.\nmaster_volume=0.8",
                }),
                "print_params_to_console": ("BOOLEAN", {"default": False}),
                "section_bars": ("INT", {"default": 8, "min": 1, "max": 64, "step": 1}),
                "dropout_chance": ("FLOAT", {"default": 0.20, "min": 0.0, "max": 0.90, "step": 0.05}),
                "dropout_seed": ("INT", {"default": 777, "min": 0, "max": 0xffffffffffffffff}),
                "kick_note": ("INT", {"default": 36, "min": 0, "max": 127}),
                "snare_note": ("INT", {"default": 38, "min": 0, "max": 127}),
                "clap_note": ("INT", {"default": 39, "min": 0, "max": 127}),
                "closed_hat_note": ("INT", {"default": 42, "min": 0, "max": 127}),
                "open_hat_note": ("INT", {"default": 46, "min": 0, "max": 127}),
                "export_midi": ("BOOLEAN", {"default": False}),
                "midi_filename": ("STRING", {"default": "drum_seq", "multiline": False}),
                "structure_json": ("STRING", {"forceInput": True}),
                "active_sections": ("STRING", {
                    "default": "",
                    "multiline": False,
                    "placeholder": "e.g. Verse, Chorus, Bridge (blank = all)",
                }),
            },
        }

    RETURN_TYPES = ("AUDIO",)
    FUNCTION = "generate_drums"
    CATEGORY = "audio"

    def _build_drum_events(
        self,
        target_seconds,
        bpm,
        groove_style,
        hat_density,
        variation_chance,
        swing,
        section_bars,
        dropout_chance,
        dropout_seed,
        kick_note,
        snare_note,
        clap_note,
        closed_hat_note,
        open_hat_note,
        rng,
        active_bars=None,
    ):
        beat_seconds = 60.0 / float(bpm)
        bar_seconds = beat_seconds * 4.0
        step_seconds = beat_seconds * 0.25  # 16th-note grid
        hit_dur = min(0.08, step_seconds * 0.6)

        total_bars = int(target_seconds // bar_seconds) + 2
        dropout_map = build_section_dropout_map(total_bars, section_bars, dropout_chance, dropout_seed)

        events = []
        step_idx = 0

        while True:
            base_t = step_idx * step_seconds
            swing_offset = (swing * step_seconds * 0.5) if (step_idx % 2 == 1) else 0.0
            start_t = base_t + swing_offset

            if start_t >= target_seconds - 0.05:
                break

            current_bar = int(start_t // bar_seconds)
            section_muted = dropout_map[current_bar // section_bars] if section_bars > 0 else False
            if active_bars is not None:
                section_muted = (current_bar not in active_bars)

            if not section_muted:
                s = step_idx % 16
                is_fill_bar = (current_bar % 4 == 3)
                hits = []

                if groove_style == "four_on_the_floor":
                    if s in (0, 4, 8, 12):
                        hits.append((kick_note, rng.randint(105, 122)))
                    elif is_fill_bar and s == 14 and rng.random() < variation_chance:
                        hits.append((kick_note, rng.randint(85, 100)))

                    if s in (4, 12):
                        hits.append((clap_note, rng.randint(88, 105)))

                    if s in (2, 6, 10, 14):
                        if rng.random() < hat_density:
                            if s == 14 and rng.random() < (0.35 + variation_chance * 0.5):
                                hits.append((open_hat_note, rng.randint(75, 95)))
                            else:
                                hits.append((closed_hat_note, rng.randint(65, 88)))
                    elif s % 2 == 1 and rng.random() < (hat_density * 0.55):
                        hits.append((closed_hat_note, rng.randint(35, 58)))

                elif groove_style == "orbital_breakbeat":
                    if s in (0, 10):
                        hits.append((kick_note, rng.randint(108, 124)))
                    elif s == 6 and rng.random() < variation_chance:
                        hits.append((kick_note, rng.randint(80, 96)))

                    if s in (4, 12):
                        hits.append((snare_note, rng.randint(96, 115)))
                    elif s in (7, 15) and rng.random() < (variation_chance * 0.8):
                        hits.append((snare_note, rng.randint(40, 62)))  # Ghost snare

                    if s % 2 == 0 and rng.random() < hat_density:
                        if s == 14 and rng.random() < variation_chance:
                            hits.append((open_hat_note, rng.randint(75, 92)))
                        else:
                            hits.append((closed_hat_note, rng.randint(62, 85)))
                    elif s % 2 == 1 and rng.random() < (hat_density * 0.45):
                        hits.append((closed_hat_note, rng.randint(35, 55)))

                elif groove_style == "minimal_pulse":
                    if s in (0, 4, 8, 12):
                        hits.append((kick_note, rng.randint(92, 108)))
                    if s == 12 and rng.random() < (0.5 + variation_chance * 0.5):
                        hits.append((clap_note, rng.randint(68, 84)))
                    if s in (2, 6, 10, 14) and rng.random() < hat_density:
                        hits.append((closed_hat_note, rng.randint(50, 72)))

                elif groove_style == "half_time":
                    if s in (0, 10):
                        hits.append((kick_note, rng.randint(105, 120)))
                    if s == 8:
                        hits.append((snare_note, rng.randint(95, 112)))
                    if s % 2 == 0 and rng.random() < (hat_density * 0.7):
                        hits.append((closed_hat_note, rng.randint(45, 70)))

                end_t = min(start_t + hit_dur, target_seconds - 0.01)
                for note, vel in hits:
                    events.append((bytes([0x90, note, vel]), start_t))
                    events.append((bytes([0x80, note, 0]), end_t))

            step_idx += 1

        events.sort(key=lambda item: item[1])
        return events

    def generate_drums(
        self,
        vst3_plugin,
        preset_file,
        target_seconds,
        bpm,
        groove_style,
        hat_density,
        variation_chance,
        swing,
        seed,
        sample_rate,
        vst3_path="",
        preset_path="",
        param_overrides="",
        print_params_to_console=False,
        section_bars=8,
        dropout_chance=0.20,
        dropout_seed=777,
        kick_note=36,
        snare_note=38,
        clap_note=39,
        closed_hat_note=42,
        open_hat_note=46,
        export_midi=False,
        midi_filename="drum_seq",
        structure_json=None,
        active_sections="",
    ):
        vst_clean = resolve_vst3_path(vst3_plugin=vst3_plugin, vst3_path=vst3_path)
        plugin = load_cached_plugin(vst_clean)
        apply_preset(plugin, preset_file=preset_file, preset_path=preset_path)

        if print_params_to_console:
            print(f"\n[VST3DrumSequencer] Parameters for {os.path.basename(vst_clean)}:")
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
        active_bars = build_active_bar_set(structure_json, active_sections)
        midi_events = self._build_drum_events(
            target_seconds=target_seconds,
            bpm=bpm,
            groove_style=groove_style,
            hat_density=hat_density,
            variation_chance=variation_chance,
            swing=swing,
            section_bars=section_bars,
            dropout_chance=dropout_chance,
            dropout_seed=dropout_seed,
            kick_note=kick_note,
            snare_note=snare_note,
            clap_note=clap_note,
            closed_hat_note=closed_hat_note,
            open_hat_note=open_hat_note,
            rng=rng,
            active_bars=active_bars,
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

        waveform = torch.from_numpy(rendered).float().unsqueeze(0)

        target_samples = int(target_seconds * sample_rate)
        if waveform.shape[-1] > target_samples:
            waveform = waveform[..., :target_samples]
        elif waveform.shape[-1] < target_samples:
            pad_len = target_samples - waveform.shape[-1]
            waveform = torch.nn.functional.pad(waveform, (0, pad_len))

        return ({"waveform": waveform, "sample_rate": int(sample_rate)},)