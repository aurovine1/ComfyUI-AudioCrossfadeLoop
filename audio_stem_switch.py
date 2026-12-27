try:
    from comfy_execution.graph import ExecutionBlocker
except ImportError:
    ExecutionBlocker = None


class AudioStemSwitch:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "mode": (["mix_only", "stems_only", "both"], {"default": "mix_only"}),
                "mix_audio": ("AUDIO",),
            },
            "optional": {
                "stem_1": ("AUDIO",),
                "stem_2": ("AUDIO",),
                "stem_3": ("AUDIO",),
                "stem_4": ("AUDIO",),
                "stem_5": ("AUDIO",),
                "stem_6": ("AUDIO",),
            },
        }

    RETURN_TYPES = ("AUDIO", "AUDIO", "AUDIO", "AUDIO", "AUDIO", "AUDIO", "AUDIO")
    RETURN_NAMES = (
        "mix_out",
        "stem_1_out",
        "stem_2_out",
        "stem_3_out",
        "stem_4_out",
        "stem_5_out",
        "stem_6_out",
    )
    FUNCTION = "route_audio"
    CATEGORY = "audio"

    def route_audio(
        self,
        mode,
        mix_audio,
        stem_1=None,
        stem_2=None,
        stem_3=None,
        stem_4=None,
        stem_5=None,
        stem_6=None,
    ):
        block = ExecutionBlocker(None) if ExecutionBlocker is not None else None

        out_mix = mix_audio if mode in ("mix_only", "both") else block
        if mode in ("stems_only", "both"):
            out_stems = [
                s if s is not None else block
                for s in (stem_1, stem_2, stem_3, stem_4, stem_5, stem_6)
            ]
        else:
            out_stems = [block] * 6

        return (out_mix, *out_stems)