import math
import os
import numpy as np
import torch
from .vst_cache import load_cached_plugin
from .preset_utils import (
    list_preset_files,
    apply_preset,
    list_vst3_plugins,
    resolve_vst3_path,
)


class VST3EffectProcessor:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "audio": ("AUDIO",),
                "vst3_plugin": (list_vst3_plugins(), {"default": "None"}),
                "preset_file": (list_preset_files(), {"default": "None"}),
                "wet_dry_mix": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 1.0, "step": 0.05}),
                "bypass": ("BOOLEAN", {"default": False}),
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
                    "placeholder": "Optional: one per line, e.g.\nmix=0.5\nfeedback=0.65",
                }),
                "plugin_name": ("STRING", {
                    "default": "",
                    "multiline": False,
                    "placeholder": "Optional: only needed for multi-plugin .vst3 bundles",
                }),
                "print_params_to_console": ("BOOLEAN", {"default": False}),
                "lfo_param": ("STRING", {
                    "default": "",
                    "multiline": False,
                    "placeholder": "Blank = off | 'builtin_lowpass' or VST3 param name",
                }),
                "lfo_bpm": ("FLOAT", {"default": 124.0, "min": 40.0, "max": 240.0, "step": 0.5}),
                "lfo_cycle_bars": ("FLOAT", {"default": 16.0, "min": 1.0, "max": 128.0, "step": 1.0}),
                "lfo_shape": (["sine", "triangle", "ramp_up", "ramp_down"], {"default": "sine"}),
                "lfo_min": ("FLOAT", {"default": 0.15, "min": 0.0, "max": 1.0, "step": 0.01}),
                "lfo_max": ("FLOAT", {"default": 0.85, "min": 0.0, "max": 1.0, "step": 0.01}),
                "lfo_phase": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 1.0, "step": 0.05}),
            },
        }

    RETURN_TYPES = ("AUDIO",)
    FUNCTION = "process_vst_effect"
    CATEGORY = "audio"

    @staticmethod
    def _lfo_value(phase, shape):
        p = phase % 1.0
        if shape == "sine":
            return 0.5 - 0.5 * math.cos(2.0 * math.pi * p)  # Starts at 0.0, peaks at 0.5
        if shape == "triangle":
            return (2.0 * p) if p < 0.5 else (2.0 * (1.0 - p))
        if shape == "ramp_up":
            return p
        if shape == "ramp_down":
            return 1.0 - p
        return 0.5

    def process_vst_effect(
        self,
        audio,
        vst3_plugin,
        preset_file,
        wet_dry_mix,
        bypass,
        vst3_path="",
        preset_path="",
        param_overrides="",
        plugin_name="",
        print_params_to_console=False,
        lfo_param="",
        lfo_bpm=124.0,
        lfo_cycle_bars=16.0,
        lfo_shape="sine",
        lfo_min=0.15,
        lfo_max=0.85,
        lfo_phase=0.0,
    ):
        if bypass or wet_dry_mix <= 0.0:
            return (audio,)

        try:
            from pedalboard import LadderFilter
        except ImportError as exc:
            raise ImportError(
                "pedalboard is required for VST3EffectProcessor. "
                "Install it with: pip install pedalboard"
            ) from exc

        vst_clean = resolve_vst3_path(vst3_plugin=vst3_plugin, vst3_path=vst3_path)
        plugin = load_cached_plugin(vst_clean, plugin_name=plugin_name)

        if not plugin.is_effect:
            raise ValueError(
                f"{os.path.basename(vst_clean)} is not a VST3 effect plugin. "
                "Use VST3AmbientGenerator for instrument plugins."
            )

        apply_preset(plugin, preset_file=preset_file, preset_path=preset_path)

        if print_params_to_console:
            print(f"\n[VST3EffectProcessor] Parameters for {os.path.basename(vst_clean)}:")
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

        lfo_target = (lfo_param or "").strip()
        use_builtin_filter = (lfo_target.lower() == "builtin_lowpass")
        use_vst_lfo = (lfo_target in plugin.parameters)

        if lfo_target and not use_builtin_filter and not use_vst_lfo:
            print(
                f"[VST3EffectProcessor] Warning: lfo_param '{lfo_target}' not found. "
                "Use 'builtin_lowpass' or enable print_params_to_console to check names."
            )

        waveform = audio["waveform"]  # [batch, channels, samples]
        sr = int(audio["sample_rate"])
        orig_device = waveform.device
        orig_dtype = waveform.dtype

        processed_batch = []
        for idx in range(waveform.shape[0]):
            dry_np = np.ascontiguousarray(waveform[idx].detach().cpu().numpy(), dtype=np.float32)
            orig_len = dry_np.shape[-1]

            if not use_builtin_filter and not use_vst_lfo:
                wet_np = plugin(dry_np, sample_rate=float(sr), reset=True)
            else:
                bar_seconds = (60.0 / float(lfo_bpm)) * 4.0
                cycle_seconds = max(0.1, bar_seconds * float(lfo_cycle_bars))
                block_size = 1024

                ladder = (
                    LadderFilter(mode=LadderFilter.Mode.LPF12, resonance=0.15, drive=1.0)
                    if use_builtin_filter
                    else None
                )
                plugin.reset()

                chunks = []
                for start in range(0, orig_len, block_size):
                    end = min(start + block_size, orig_len)
                    chunk = dry_np[:, start:end]

                    t_sec = start / float(sr)
                    phase = (t_sec / cycle_seconds) + float(lfo_phase)
                    norm = self._lfo_value(phase, lfo_shape)
                    val = max(0.0, min(1.0, float(lfo_min) + norm * (float(lfo_max) - float(lfo_min))))

                    if use_builtin_filter:
                        # Logarithmic mapping: 180 Hz -> 16,000 Hz
                        ladder.cutoff_hz = 180.0 * ((16000.0 / 180.0) ** val)
                        chunk = ladder(chunk, float(sr), reset=False)

                    if use_vst_lfo:
                        plugin.parameters[lfo_target].raw_value = val

                    chunk = plugin(chunk, float(sr), reset=False)
                    chunks.append(chunk)

                wet_np = np.concatenate(chunks, axis=-1)

            if wet_np.shape[-1] < orig_len:
                pad_width = orig_len - wet_np.shape[-1]
                wet_np = np.pad(wet_np, ((0, 0), (0, pad_width)), mode="constant")
            elif wet_np.shape[-1] > orig_len:
                wet_np = wet_np[..., :orig_len]

            if wet_dry_mix < 1.0:
                blended = ((1.0 - wet_dry_mix) * dry_np) + (wet_dry_mix * wet_np)
            else:
                blended = wet_np

            processed_batch.append(torch.from_numpy(blended))

        out_waveform = torch.stack(processed_batch, dim=0).to(device=orig_device, dtype=orig_dtype)
        return ({"waveform": out_waveform, "sample_rate": sr},)