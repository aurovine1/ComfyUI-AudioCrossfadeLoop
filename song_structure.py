import json
import torch


class SongStructureMap:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "bpm": ("FLOAT", {"default": 124.0, "min": 40.0, "max": 240.0, "step": 0.5}),
                "beats_per_bar": ("INT", {"default": 4, "min": 2, "max": 12, "step": 1}),
                "structure": ("STRING", {
                    "default": "Intro:8, Verse:16, Chorus:16, Verse:16, Chorus:16, Bridge:8, Chorus:16, Outro:8",
                    "multiline": True,
                }),
            }
        }

    RETURN_TYPES = ("STRING", "FLOAT", "INT")
    RETURN_NAMES = ("structure_json", "target_seconds", "total_bars")
    FUNCTION = "build_map"
    CATEGORY = "audio"

    def build_map(self, bpm, beats_per_bar, structure):
        bar_seconds = (60.0 / float(bpm)) * float(beats_per_bar)
        sections = []
        current_bar = 0

        for raw_token in structure.replace("\n", ",").split(","):
            token = raw_token.strip()
            if not token or ":" not in token:
                continue
            name, bars_str = token.rsplit(":", 1)
            name = name.strip()
            try:
                bars = max(1, int(bars_str.strip()))
            except ValueError:
                continue

            start_sec = current_bar * bar_seconds
            end_sec = (current_bar + bars) * bar_seconds
            sections.append({
                "name": name,
                "start_bar": current_bar,
                "bars": bars,
                "start_sec": round(start_sec, 6),
                "end_sec": round(end_sec, 6),
            })
            current_bar += bars

        if not sections:
            sections = [{
                "name": "Main",
                "start_bar": 0,
                "bars": 16,
                "start_sec": 0.0,
                "end_sec": round(16 * bar_seconds, 6),
            }]
            current_bar = 16

        total_seconds = current_bar * bar_seconds
        payload = {
            "bpm": float(bpm),
            "beats_per_bar": int(beats_per_bar),
            "bar_seconds": bar_seconds,
            "total_bars": current_bar,
            "total_seconds": total_seconds,
            "sections": sections,
        }

        print(f"[SongStructureMap] {len(sections)} sections | {current_bar} bars | {total_seconds:.2f}s @ {bpm} BPM")
        return (json.dumps(payload), float(total_seconds), int(current_bar))


class AudioSectionPlacer:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "audio": ("AUDIO",),
                "structure_json": ("STRING", {"forceInput": True}),
                "target_sections": ("STRING", {
                    "default": "Chorus",
                    "multiline": False,
                    "placeholder": "e.g. Chorus, Bridge (case-insensitive)",
                }),
                "placement_mode": (["fit_or_loop", "one_shot_start", "riser_before"], {"default": "fit_or_loop"}),
                "fade_in_ms": ("FLOAT", {"default": 50.0, "min": 0.0, "max": 5000.0, "step": 10.0}),
                "fade_out_ms": ("FLOAT", {"default": 100.0, "min": 0.0, "max": 5000.0, "step": 10.0}),
                "gain_db": ("FLOAT", {"default": 0.0, "min": -36.0, "max": 12.0, "step": 0.5}),
            },
            "optional": {
                "trim_leading_silence": ("BOOLEAN", {"default": False}),
                "silence_threshold_db": ("FLOAT", {"default": -40.0, "min": -80.0, "max": -10.0, "step": 1.0}),
                "clip_to_section": ("BOOLEAN", {"default": True}),
            },
        }

    RETURN_TYPES = ("AUDIO",)
    FUNCTION = "place_audio"
    CATEGORY = "audio"

    @staticmethod
    def _apply_fades(clip, sr, fade_in_ms, fade_out_ms):
        out = clip.clone()
        length = out.shape[-1]
        fi = min(int(round((fade_in_ms / 1000.0) * sr)), length)
        fo = min(int(round((fade_out_ms / 1000.0) * sr)), length)

        if fi > 1:
            ramp = torch.linspace(0.0, 1.0, fi, device=out.device, dtype=out.dtype)
            out[..., :fi] *= ramp
        if fo > 1:
            ramp = torch.linspace(1.0, 0.0, fo, device=out.device, dtype=out.dtype)
            out[..., -fo:] *= ramp
        return out

    def place_audio(
        self,
        audio,
        structure_json,
        target_sections,
        placement_mode,
        fade_in_ms,
        fade_out_ms,
        gain_db,
        trim_leading_silence=False,
        silence_threshold_db=-40.0,
        clip_to_section=True,
    ):
        data = json.loads(structure_json)
        total_seconds = float(data["total_seconds"])
        sections = data["sections"]

        waveform = audio["waveform"]  # [B, C, S]
        sr = int(audio["sample_rate"])
        if trim_leading_silence and waveform.shape[-1] > 0:
            thresh = 10.0 ** (float(silence_threshold_db) / 20.0)
            # Peak amplitude across batch and channels at each sample
            amp = waveform.abs().amax(dim=(0, 1)) if waveform.ndim == 3 else waveform.abs().amax(dim=0)
            above = torch.nonzero(amp > thresh, as_tuple=False)
            if above.numel() > 0:
                first_idx = int(above[0].item())
                # Keep a 10ms pre-roll so initial breaths/consonants aren't clipped
                pre_roll = int(0.01 * sr)
                trim_idx = max(0, first_idx - pre_roll)
                if trim_idx > 0:
                    waveform = waveform[..., trim_idx:]
                    print(f"[AudioSectionPlacer] Trimmed {trim_idx / sr:.2f}s of leading silence.")
        batch, channels, clip_len = waveform.shape
        total_samples = int(round(total_seconds * sr))

        canvas = torch.zeros((batch, channels, total_samples), device=waveform.device, dtype=waveform.dtype)

        targets = {t.strip().lower() for t in target_sections.split(",") if t.strip()}
        matched = [s for s in sections if s["name"].lower() in targets]

        if not matched:
            print(f"[AudioSectionPlacer] Warning: no sections matched '{target_sections}'. Returning silence.")
            return ({"waveform": canvas, "sample_rate": sr},)

        gain_linear = 10.0 ** (float(gain_db) / 20.0)
        scaled_clip = waveform * gain_linear

        for sec in matched:
            start_sample = int(round(sec["start_sec"] * sr))
            end_sample = int(round(sec["end_sec"] * sr))
            sec_len = max(1, end_sample - start_sample)

            if placement_mode == "fit_or_loop":
                if clip_len < sec_len:
                    reps = (sec_len // clip_len) + 1
                    segment = scaled_clip.repeat(1, 1, reps)[..., :sec_len]
                else:
                    segment = scaled_clip[..., :sec_len]
                segment = self._apply_fades(segment, sr, fade_in_ms, fade_out_ms)

                write_end = min(start_sample + segment.shape[-1], total_samples)
                canvas[..., start_sample:write_end] += segment[..., : write_end - start_sample]

            elif placement_mode == "one_shot_start":
                segment = scaled_clip[..., :sec_len] if (clip_to_section and scaled_clip.shape[-1] > sec_len) else scaled_clip
                segment = self._apply_fades(segment, sr, fade_in_ms, fade_out_ms)

                write_len = min(segment.shape[-1], total_samples - start_sample)
                if write_len > 0:
                    canvas[..., start_sample:start_sample + write_len] += segment[..., :write_len]

        return ({"waveform": canvas, "sample_rate": sr},)

def build_active_bar_set(structure_json, active_sections):
    """Return a set of 0-based active bar indices, or None if section filtering is off."""
    if not structure_json or not str(structure_json).strip():
        return None
    if not active_sections or not str(active_sections).strip():
        return None

    try:
        data = json.loads(structure_json)
    except Exception as exc:
        print(f"[SongStructure] Warning: could not parse structure_json ({exc}).")
        return None

    targets = {t.strip().lower() for t in active_sections.split(",") if t.strip()}
    if not targets or "all" in targets:
        return None

    active_bars = set()
    for sec in data.get("sections", []):
        if sec.get("name", "").strip().lower() in targets:
            start_bar = int(sec.get("start_bar", 0))
            bars = int(sec.get("bars", 0))
            active_bars.update(range(start_bar, start_bar + bars))

    if not active_bars:
        print(f"[SongStructure] Warning: no sections matched '{active_sections}'.")
    return active_bars