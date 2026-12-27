import math
import torch
import torch.nn.functional as F


class AudioMixer6:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "master_gain_db": ("FLOAT", {"default": 0.0, "min": -36.0, "max": 12.0, "step": 0.5}),
                "normalize_peak": ("BOOLEAN", {"default": True}),
                "target_peak_db": ("FLOAT", {"default": -1.0, "min": -24.0, "max": 0.0, "step": 0.5}),
            },
            "optional": {
                "audio_1": ("AUDIO",),
                "gain_1_db": ("FLOAT", {"default": 0.0, "min": -60.0, "max": 12.0, "step": 0.5}),
                "audio_2": ("AUDIO",),
                "gain_2_db": ("FLOAT", {"default": 0.0, "min": -60.0, "max": 12.0, "step": 0.5}),
                "audio_3": ("AUDIO",),
                "gain_3_db": ("FLOAT", {"default": 0.0, "min": -60.0, "max": 12.0, "step": 0.5}),
                "audio_4": ("AUDIO",),
                "gain_4_db": ("FLOAT", {"default": 0.0, "min": -60.0, "max": 12.0, "step": 0.5}),
                "audio_5": ("AUDIO",),
                "gain_5_db": ("FLOAT", {"default": 0.0, "min": -60.0, "max": 12.0, "step": 0.5}),
                "audio_6": ("AUDIO",),
                "gain_6_db": ("FLOAT", {"default": 0.0, "min": -60.0, "max": 12.0, "step": 0.5}),
                "fade_out_ms": ("FLOAT", {"default": 3000.0, "min": 0.0, "max": 30000.0, "step": 100.0}),
            },
        }

    RETURN_TYPES = ("AUDIO",)
    FUNCTION = "mix_audio"
    CATEGORY = "audio"

    def mix_audio(
        self,
        master_gain_db=0.0,
        normalize_peak=True,
        target_peak_db=-1.0,
        audio_1=None,
        gain_1_db=0.0,
        audio_2=None,
        gain_2_db=0.0,
        audio_3=None,
        gain_3_db=0.0,
        audio_4=None,
        gain_4_db=0.0,
        audio_5=None,
        gain_5_db=0.0,
        audio_6=None,
        gain_6_db=0.0,
        fade_out_ms=3000.0,
    ):
        inputs = [
            (audio_1, gain_1_db),
            (audio_2, gain_2_db),
            (audio_3, gain_3_db),
            (audio_4, gain_4_db),
            (audio_5, gain_5_db),
            (audio_6, gain_6_db),
        ]
        connected = [(aud, g) for aud, g in inputs if aud is not None]

        if not connected:
            raise ValueError("[AudioMixer6] Connect at least one audio input.")

        target_sr = int(connected[0][0]["sample_rate"])
        prepared = []
        max_batch = 1
        max_samples = 0

        for idx, (aud, gain_db) in enumerate(connected, start=1):
            wf = aud["waveform"].detach().cpu().float()
            sr = int(aud["sample_rate"])

            if wf.ndim == 2:
                wf = wf.unsqueeze(0)

            # Match sample rate if a stem differs (e.g., 44100 vs 48000)
            if sr != target_sr and wf.shape[-1] > 1:
                new_len = max(1, int(round(wf.shape[-1] * (float(target_sr) / float(sr)))))
                wf = F.interpolate(wf, size=new_len, mode="linear", align_corners=False)
                print(f"[AudioMixer6] Resampled input {idx} from {sr} Hz to {target_sr} Hz.")

            # Force stereo [B, 2, S]
            if wf.shape[1] == 1:
                wf = wf.repeat(1, 2, 1)
            elif wf.shape[1] > 2:
                wf = wf[:, :2, :]

            max_batch = max(max_batch, wf.shape[0])
            max_samples = max(max_samples, wf.shape[-1])
            prepared.append((wf, float(gain_db)))

        mix = torch.zeros((max_batch, 2, max_samples), dtype=torch.float32)

        for wf, gain_db in prepared:
            if gain_db <= -60.0:
                continue  # Treat -60 dB as full mute

            if wf.shape[0] < max_batch:
                wf = wf.repeat(max_batch // wf.shape[0] + 1, 1, 1)[:max_batch]

            if wf.shape[-1] < max_samples:
                wf = F.pad(wf, (0, max_samples - wf.shape[-1]))

            gain_lin = 10.0 ** (gain_db / 20.0)
            mix += wf * gain_lin

        if master_gain_db != 0.0:
            mix *= 10.0 ** (float(master_gain_db) / 20.0)

        if normalize_peak:
            target_amp = 10.0 ** (float(target_peak_db) / 20.0)
            peak = mix.abs().amax(dim=(-2, -1), keepdim=True)
            safe_scale = target_amp / peak.clamp(min=1e-8)
            mix = torch.where(peak > 1e-8, mix * safe_scale, mix)
       
        if fade_out_ms > 0.0 and mix.shape[-1] > 0:
            fade_samples = min(int((fade_out_ms / 1000.0) * sr), mix.shape[-1])
            if fade_samples > 0:
                t = torch.linspace(0.0, 1.0, fade_samples, device=mix.device, dtype=mix.dtype)
                # Raised-cosine S-curve: unity at start, zero derivative at both ends
                env = 0.5 * (1.0 + torch.cos(t * math.pi))
                mix[..., -fade_samples:] *= env

        return ({"waveform": mix, "sample_rate": target_sr},)