import importlib
import math
import traceback
import torch


class AudioCrossfadeLoop:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "audio": ("AUDIO",),
                "target_seconds": ("FLOAT", {"default": 300.0, "min": 1.0, "max": 3600.0, "step": 1.0}),
                "crossfade_seconds": ("FLOAT", {"default": 2.5, "min": 0.05, "max": 15.0, "step": 0.05}),
                "trim_edges_seconds": ("FLOAT", {"default": 0.25, "min": 0.0, "max": 5.0, "step": 0.05}),
                "curve": (["equal_power", "linear"], {"default": "equal_power"}),
                "fade_in_seconds": ("FLOAT", {"default": 2.0, "min": 0.0, "max": 60.0, "step": 0.5}),
                "fade_out_seconds": ("FLOAT", {"default": 5.0, "min": 0.0, "max": 60.0, "step": 0.5}),
                "normalize_peak": ("BOOLEAN", {"default": True}),
                "target_peak_db": ("FLOAT", {"default": -3.0, "min": -24.0, "max": 0.0, "step": 0.5}),
                "auto_pan_depth": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 1.0, "step": 0.05}),
                "auto_pan_period_seconds": ("FLOAT", {"default": 23.0, "min": 1.0, "max": 300.0, "step": 1.0}),
                "auto_pan_phase_deg": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 360.0, "step": 15.0}),
            }
        }

    RETURN_TYPES = ("AUDIO",)
    FUNCTION = "loop_audio"
    CATEGORY = "audio"

    def loop_audio(
        self,
        audio,
        target_seconds,
        crossfade_seconds,
        trim_edges_seconds,
        curve,
        fade_in_seconds,
        fade_out_seconds,
        normalize_peak,
        target_peak_db,
        auto_pan_depth,
        auto_pan_period_seconds,
        auto_pan_phase_deg,
    ):
        waveform = audio["waveform"]  # Shape: [batch, channels, samples]
        sr = audio["sample_rate"]

        # 1. Shave off Stable Audio's start/end transients if requested
        trim_samples = int(trim_edges_seconds * sr)
        if trim_samples > 0 and waveform.shape[-1] > (trim_samples * 2 + sr):
            clip = waveform[..., trim_samples:-trim_samples]
        else:
            clip = waveform

        clip_len = clip.shape[-1]
        target_samples = int(target_seconds * sr)

        # 2. Loop with overlapping crossfades (or slice if already long enough)
        if clip_len >= target_samples:
            out = clip[..., :target_samples].clone()
        else:
            fade_samples = min(int(crossfade_seconds * sr), (clip_len // 2) - 1)
            if fade_samples < 1:
                fade_samples = 1

            t = torch.linspace(0.0, 1.0, fade_samples, device=clip.device, dtype=clip.dtype)
            if curve == "equal_power":
                fade_in = torch.sin(t * (math.pi / 2.0))
                fade_out = torch.cos(t * (math.pi / 2.0))
            else:
                fade_in = t
                fade_out = 1.0 - t

            out = clip.clone()
            while out.shape[-1] < target_samples:
                overlap = (out[..., -fade_samples:] * fade_out) + (clip[..., :fade_samples] * fade_in)
                out = torch.cat([out[..., :-fade_samples], overlap, clip[..., fade_samples:]], dim=-1)

            out = out[..., :target_samples]

        # 3. Apply slow equal-power stereo auto-panning
        total_samples = out.shape[-1]
        if auto_pan_depth > 0.0 and total_samples > 0:
            if out.shape[1] == 1:
                out = out.repeat(1, 2, 1)

            if out.shape[1] >= 2:
                times = torch.arange(total_samples, device=out.device, dtype=out.dtype) / float(sr)
                phase_rad = math.radians(auto_pan_phase_deg)
                pan = auto_pan_depth * torch.sin((2.0 * math.pi * times / auto_pan_period_seconds) + phase_rad)

                # Equal-power pan law normalized to unity at center
                angle = (pan + 1.0) * (math.pi / 4.0)
                sqrt2 = math.sqrt(2.0)
                out[:, 0, :] *= torch.cos(angle) * sqrt2
                out[:, 1, :] *= torch.sin(angle) * sqrt2

        # 4. Apply master fade-in and fade-out
        fade_in_samples = min(int(fade_in_seconds * sr), total_samples)
        fade_out_samples = min(int(fade_out_seconds * sr), total_samples)

        if fade_in_samples > 0:
            t_in = torch.linspace(0.0, 1.0, fade_in_samples, device=out.device, dtype=out.dtype)
            env_in = torch.sin(t_in * (math.pi / 2.0)) if curve == "equal_power" else t_in
            out[..., :fade_in_samples] *= env_in

        if fade_out_samples > 0:
            t_out = torch.linspace(0.0, 1.0, fade_out_samples, device=out.device, dtype=out.dtype)
            env_out = torch.cos(t_out * (math.pi / 2.0)) if curve == "equal_power" else (1.0 - t_out)
            out[..., -fade_out_samples:] *= env_out

        # 5. Peak-normalize each item in the batch to target_peak_db
        if normalize_peak:
            target_amp = 10.0 ** (target_peak_db / 20.0)
            peak = out.abs().amax(dim=(-2, -1), keepdim=True)
            safe_scale = target_amp / peak.clamp(min=1e-8)
            out = torch.where(peak > 1e-8, out * safe_scale, out)

        return ({"waveform": out, "sample_rate": sr},)


NODE_CLASS_MAPPINGS = {
    "AudioCrossfadeLoop": AudioCrossfadeLoop,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "AudioCrossfadeLoop": "Audio Crossfade Loop (Seamless)",
}

# (module_name, [(ClassName, DisplayName), ...])
_NODE_REGISTRY = [
    ("vst_instrument", [("VST3AmbientGenerator", "VST3 Ambient MIDI Generator")]),
    ("vst_effect", [("VST3EffectProcessor", "VST3 Effect Processor")]),
    ("vst_polyrhythm", [("VST3PolyrhythmSequencer", "VST3 Polyrhythm Sequencer")]),
    ("vst_drums", [("VST3DrumSequencer", "VST3 Drum Sequencer")]),
    ("audio_stem_switch", [("AudioStemSwitch", "Audio Stem / Mix Switch")]),
    ("song_structure", [
        ("SongStructureMap", "Song Structure Map"),
        ("AudioSectionPlacer", "Audio Section Placer"),
    ]),
    ("vst_step_sequencer", [("VST3StepSequencer", "VST3 Step Sequencer")]),
    ("audio_mixer", [("AudioMixer6", "Audio Mixer (6-Channel)")]),
    ("ai_arranger", [("AISongArranger", "AI Song Arranger")]),
]

for _mod_name, _nodes in _NODE_REGISTRY:
    try:
        _mod = importlib.import_module(f".{_mod_name}", package=__name__)
        for _cls_name, _display_name in _nodes:
            NODE_CLASS_MAPPINGS[_cls_name] = getattr(_mod, _cls_name)
            NODE_DISPLAY_NAME_MAPPINGS[_cls_name] = _display_name
    except Exception as e:
        print(f"[ComfyUI-AudioCrossfadeLoop] WARNING: Failed to load '{_mod_name}.py': {e}")
        traceback.print_exc()

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]