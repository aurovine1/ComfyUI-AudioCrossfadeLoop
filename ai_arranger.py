import json
import re
import urllib.error
import urllib.request


class AISongArranger:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "structure_json": ("STRING", {"forceInput": True}),
                "prompt": ("STRING", {
                    "default": "Melancholic 1983 Manchester synth-pop, driving high-register bass, sparse mechanical drums, wistful melodica bridge",
                    "multiline": True,
                }),
                "key": ("STRING", {"default": "Em", "multiline": False}),
                "model": ("STRING", {"default": "qwen2.5:7b", "multiline": False}),
                "ollama_url": ("STRING", {"default": "http://localhost:11434/api/generate", "multiline": False}),
                "temperature": ("FLOAT", {"default": 0.5, "min": 0.0, "max": 1.5, "step": 0.05}),
                "variation": ("INT", {"default": 42, "min": 0, "max": 0xFFFFFFFF}),
            },
            "optional": {
                "strict_ollama": ("BOOLEAN", {"default": False}),
            },
        }

    RETURN_TYPES = ("STRING", "STRING", "STRING", "STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = (
        "drums_pattern",
        "bass_pattern",
        "pad_pattern",
        "lead_pattern",
        "verse_abc",
        "chorus_abc",
        "bridge_abc",
    )
    FUNCTION = "arrange"
    CATEGORY = "audio"

    @staticmethod
    def _extract_sections(structure_json):
        default_sections = ["Intro", "Verse", "Chorus", "Bridge", "Outro"]
        if not structure_json:
            return default_sections
        try:
            data = json.loads(structure_json)
            seen = []
            for sec in data.get("sections", []):
                name = str(sec.get("name", "")).strip()
                if name and name.lower() != "tail" and name not in seen:
                    seen.append(name)
            return seen if seen else default_sections
        except Exception:
            return default_sections

    @staticmethod
    def _format_pattern(value):
        if isinstance(value, dict):
            text = "\n".join(f"{k}: {v}" for k, v in value.items())
        elif isinstance(value, list):
            text = "\n".join(str(line) for line in value)
        else:
            text = str(value)
        text = re.sub(r"\s*\|\s*([A-Za-z][A-Za-z0-9 _-]*:)", r"\n\1", text)
        return text.strip()

    @staticmethod
    def _ensure_all_sections(pattern_text, sections):
        lines = {}
        for raw in pattern_text.splitlines():
            if ":" in raw:
                name, body = raw.split(":", 1)
                name, body = name.strip(), body.strip()
                if name and body:
                    lines[name.lower()] = (name, body)

        if not lines:
            return pattern_text

        fallback_body = lines.get("verse", next(iter(lines.values())))[1]
        out = []
        for sec in sections:
            key = sec.lower()
            body = lines[key][1] if key in lines else fallback_body
            out.append(f"{sec}: {body}")
        return "\n".join(out)

    @staticmethod
    def _normalize_step_counts(pattern_text, steps_per_bar, pad_token="~", is_drums=False):
        if not pattern_text or not pattern_text.strip():
            return pattern_text

        out_lines = []
        for raw in pattern_text.splitlines():
            raw = raw.strip()
            if not raw:
                continue

            if ":" in raw:
                prefix, body = raw.split(":", 1)
                prefix = f"{prefix.strip()}: "
            else:
                prefix, body = "", raw

            fixed_bars = []
            for bar in body.split("|"):
                tokens = bar.strip().split()
                if not tokens:
                    continue

                # If the LLM wrote half-time (e.g. 8 drum steps or 4 bass steps), spread evenly
                if len(tokens) * 2 == steps_per_bar:
                    expanded = []
                    for tok in tokens:
                        expanded.append(tok)
                        expanded.append("." if is_drums else pad_token)
                    tokens = expanded

                if len(tokens) > steps_per_bar:
                    tokens = tokens[:steps_per_bar]
                elif len(tokens) < steps_per_bar:
                    missing = steps_per_bar - len(tokens)
                    if is_drums:
                        for _ in range(missing):
                            tokens.append("42" if (len(tokens) % 2 == 0) else ".")
                    else:
                        tokens.extend([pad_token] * missing)

                fixed_bars.append(" ".join(tokens))

            if fixed_bars:
                out_lines.append(f"{prefix}{' | '.join(fixed_bars)}")

        return "\n".join(out_lines)

    @staticmethod
    def _ensure_abc_header(abc_text, title, bpm, key):
        text = str(abc_text).strip()
        if not text:
            return ""
        # Strip accidental markdown fences if the model included them
        if text.startswith("```"):
            lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
            text = "\n".join(lines).strip()
        if "X:" in text and "K:" in text:
            return text
        header = f"X:1\nT:{title}\nM:4/4\nL:1/8\nQ:1/4={bpm}\nK:{key}\n"
        return header + text

    @classmethod
    def _build_fallback_arrangement(cls, sections, bpm):
        """Built-in E minor fallback arrangement used when Ollama is offline."""
        raw_drums = (
            "Intro:  36 . 42 . | . . 42 . | 36 . 42 . | . . 42 .\n"
            "Verse:  36+42 . 42 . | 38+42 . 42 . | 36+42 . 42 . | 38+42 . 42 .\n"
            "Chorus: 36+42! . 42 42 | 38+42! . 42 . | 36+42! . 42 36 | 38+42! . 46 .\n"
            "Bridge: 36 . . . | . . 42 . | 38 . . . | . . 42 .\n"
            "Outro:  36+42 . . . | 38+42 . . . | 36+42 . . . | 38+42 . 42 ."
        )
        raw_bass = (
            "Intro:  E3! ~ . E3 G3 . B3 . | D3! ~ . D3 F#3 . A3 . | C3! ~ . C3 E3 . G3 . | C3! ~ . C3 G3 . E3 .\n"
            "Verse:  E3! E3 . E4 B3 . G3 . | D3! D3 . D4 A3 . F#3 . | C3! C3 . C4 G3 . E3 . | C3! C3 . G3 E3 . D3 .\n"
            "Chorus: C3! C3 . C4 G3 . E3 . | D3! D3 . D4 A3 . F#3 . | E3! E3 . E4 B3 . G3 . | G3! G3 . D4 B3 . G3 .\n"
            "Bridge: A3! ~ . A3 C4 . E4 . | E3! ~ . E3 G3 . B3 . | C3! ~ . C3 E3 . G3 . | D3! ~ . D3 F#3 . A3 .\n"
            "Outro:  E3! ~ . . B3 . . . | D3! ~ . . A3 . . . | C3! ~ . . G3 . . . | E3! ~ ~ ~ . . . ."
        )
        raw_pad = (
            "Intro:  E3+G3+B3 ~ ~ ~ | D3+F#3+A3 ~ ~ ~ | C3+E3+G3 ~ ~ ~ | C3+E3+G3+B3 ~ ~ ~\n"
            "Verse:  E3+G3+B3 ~ ~ ~ | D3+F#3+A3 ~ ~ ~ | C3+E3+G3 ~ ~ ~ | C3+E3+G3 ~ ~ ~\n"
            "Chorus: C3+E3+G3 ~ ~ ~ | D3+F#3+A3 ~ ~ ~ | E3+G3+B3 ~ ~ ~ | G3+B3+D4 ~ ~ ~\n"
            "Bridge: A3+C4+E4 ~ ~ ~ | E3+G3+B3 ~ ~ ~ | C3+E3+G3 ~ ~ ~ | D3+F#3+A3 ~ ~ ~\n"
            "Outro:  E3+G3+B3 ~ ~ ~ | D3+F#3+A3 ~ ~ ~ | C3+E3+G3 ~ ~ ~ | E3+G3+B3 ~ ~ ~"
        )
        raw_lead = (
            "Intro:  . . B4 . G4 . E4 . | . . A4 . F#4 . D4 . | . . G4 . E4 . C4 . | . . G4 ~ ~ . . .\n"
            "Chorus: G4! ~ . . E4 . G4 . | F#4! ~ . . D4 . . . | B4! ~ . . G4 . E4 . | D4! ~ ~ . . . . .\n"
            "Outro:  B4! ~ . G4 E4 . . . | A4! ~ . F#4 D4 . . . | G4! ~ . E4 C4 . . . | E4! ~ ~ ~ . . . ."
        )

        drums = cls._normalize_step_counts(
            cls._ensure_all_sections(raw_drums, sections), 16, pad_token=".", is_drums=True
        )
        bass = cls._normalize_step_counts(
            cls._ensure_all_sections(raw_bass, sections), 8, pad_token="~"
        )
        pad = cls._normalize_step_counts(
            cls._ensure_all_sections(raw_pad, sections), 4, pad_token="~"
        )
        lead = cls._normalize_step_counts(raw_lead, 8, pad_token="~")

        verse_abc = (
            f"X:1\nT:Fallback Verse (Em)\nM:4/4\nL:1/8\nQ:1/4={bpm}\nK:Em\n"
            '"Em" B2 G2 E2 G2 | "D" A4 F2 z2 | "C" G2 E2 G2 B2 | "C" G6 z2 |\n'
            '"Em" B2 G2 E2 B2 | "D" A2 F2 D2 A2 | "C" G4 E4 | "Em" E6 z2 |]'
        )
        chorus_abc = (
            f"X:1\nT:Fallback Chorus (Em)\nM:4/4\nL:1/8\nQ:1/4={bpm}\nK:Em\n"
            '"C" G2 E2 G2 B2 | "D" A4 F2 A2 | "Em" G4 E4 | "G" D6 z2 |]'
        )
        bridge_abc = (
            f"X:1\nT:Fallback Bridge (Em)\nM:4/4\nL:1/8\nQ:1/4={bpm}\nK:Em\n"
            '"Am" c4 B2 A2 | "Em" B4 G2 E2 | "C" G4 E2 G2 | "D" F6 z2 |\n'
            '"Am" c4 d2 c2 | "Em" B4 G2 B2 | "C" e4 d2 c2 | "D" B4 A4 |]'
        )
        return (drums, bass, pad, lead, verse_abc, chorus_abc, bridge_abc)

    def arrange(
        self,
        structure_json,
        prompt,
        key,
        model,
        ollama_url,
        temperature,
        variation,
        strict_ollama=False,
    ):
        bpm = 118
        try:
            bpm = int(round(float(json.loads(structure_json).get("bpm", 118))))
        except Exception:
            pass
        if not str(ollama_url).strip().startswith("http"):
            ollama_url = "http://localhost:11434/api/generate"
        sections = self._extract_sections(structure_json)
        sections_str = ", ".join(sections)

        system_prompt = (
            "You are a precision music arranger. Output ONLY a single valid JSON object with exactly 8 string keys in this exact order:\n"
            "chord_plan, pad_pattern, bass_pattern, lead_pattern, drums_pattern, verse_abc, chorus_abc, bridge_abc.\n\n"
            "STRICT RULES:\n"
            f"1. Compose ALL harmony, pad, bass, lead, and ABC notes strictly in the natural diatonic scale of {key} (avoid bizarre enharmonics like B# or E#).\n"
            "2. chord_plan: Design a 2-bar or 4-bar chord progression for EVERY requested section.\n"
            "   - Every section MUST change chords across its bars.\n"
            "   - Verse, Chorus, and Bridge MUST use DIFFERENT chord progressions.\n"
            "3. Use ONLY the exact section names requested by the user. Put each section on its own newline ('\\n'), NEVER separated by '|'.\n"
            "4. Include EVERY requested section in pad_pattern, bass_pattern, and drums_pattern.\n"
            "5. Format each VST3 pattern as: 'SectionName: bar1 | bar2' (or 4 bars matching chord_plan).\n"
            "6. Tokens are space-separated. Use '|' ONLY between bars, '.' for rest, '~' for sustain/tie, '!' for accent, '+' for simultaneous notes.\n"
            "7. SECTION CONTRAST IS MANDATORY — NEVER copy-paste identical lines between Verse, Chorus, and Bridge:\n"
            "   - pad_pattern (EXACTLY 4 tokens/bar, octaves 3-4): MUST stack simultaneous chord notes with '+' (e.g. 'F#3+A3+C#4 ~ ~ ~ | D3+F#3+A3 ~ ~ ~').\n"
            "   - bass_pattern (EXACTLY 8 tokens/bar, octaves 2-3): Pitch names with octave ONLY (e.g. 'F#2! . A2 . C#3 . F#3 .'). NEVER use MIDI numbers like 36 or 38.\n"
            "   - lead_pattern (EXACTLY 8 tokens/bar, octaves 4-5): Pitch names with octave ONLY. Sparse melody with rests — NEVER duplicate the bass line.\n"
            "   - drums_pattern (EXACTLY 16 tokens/bar; GM MIDI numbers ONLY: 36=kick, 38=snare, 42=closed hat, 46=open hat):\n"
            "     * Intro: sparse. Verse: steady backbeat. Chorus: busier with open hat 46. Bridge: stripped-back/half-time. Outro: thinning out.\n"
            "8. ABC scores (verse_abc, chorus_abc, bridge_abc) MUST start with:\n"
            f"   X:1\\nT:Title\\nM:4/4\\nL:1/8\\nQ:1/4={bpm}\\nK:{key}\\n"
            "   Include quoted chord symbols matching chord_plan. verse_abc=8 bars, chorus_abc=4 bars, bridge_abc=8 bars."
        )

        user_prompt = (
            f"Create a dynamic, multi-section arrangement in key {key} at {bpm} BPM.\n"
            f"Exact section names to use: {sections_str}\n"
            f"Style/Mood: {prompt}\n"
            "Requirements:\n"
            f"- Include a distinct line for EVERY section in: {sections_str}.\n"
            "- Verse, Chorus, and Bridge MUST have different chord progressions, different drum patterns, and different bass grooves.\n"
            "- Follow chord_plan strictly across bass_pattern, pad_pattern, lead_pattern, and the three ABC scores.\n"
            "Return ONLY the JSON object."
        )

        payload = {
            "model": model,
            "system": system_prompt,
            "prompt": user_prompt,
            "format": "json",
            "stream": False,
            "keep_alive": 0,  # Unload from VRAM immediately after generating
            "options": {
                "seed": int(variation),
                "temperature": float(temperature),
            },
        }

        req = urllib.request.Request(
            ollama_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if strict_ollama:
                raise RuntimeError(
                    f"[AISongArranger] Could not reach Ollama at {ollama_url}. "
                    f"Make sure Ollama is running and model '{model}' is pulled. Details: {e}"
                )
            print(
                f"\n[AISongArranger] WARNING: Could not reach Ollama at {ollama_url} ({e}).\n"
                f"[AISongArranger] Falling back to built-in E minor default arrangement so the workflow can finish.\n"
                f"[AISongArranger] Start Ollama (and pull '{model}') or enable 'strict_ollama' to require live AI output.\n"
            )
            return self._build_fallback_arrangement(sections, bpm)

        raw_text = body.get("response", "{}")
        try:
            result = json.loads(raw_text)
        except json.JSONDecodeError as e:
            if strict_ollama:
                raise RuntimeError(f"[AISongArranger] Model returned invalid JSON: {e}\nRaw output:\n{raw_text}")
            print(
                f"\n[AISongArranger] WARNING: Model '{model}' returned invalid JSON ({e}). "
                "Falling back to built-in E minor default arrangement."
            )
            return self._build_fallback_arrangement(sections, bpm)

        drums = self._normalize_step_counts(
            self._ensure_all_sections(self._format_pattern(result.get("drums_pattern", "")), sections),
            16,
            pad_token=".",
            is_drums=True,
        )
        bass = self._normalize_step_counts(
            self._ensure_all_sections(self._format_pattern(result.get("bass_pattern", "")), sections),
            8,
            pad_token="~",
        )
        pad = self._normalize_step_counts(
            self._ensure_all_sections(self._format_pattern(result.get("pad_pattern", "")), sections),
            4,
            pad_token="~",
        )
        lead = self._normalize_step_counts(
            self._format_pattern(result.get("lead_pattern", "")),
            8,
            pad_token="~",
        )

        verse_abc = self._ensure_abc_header(result.get("verse_abc", ""), "Verse", bpm, key)
        chorus_abc = self._ensure_abc_header(result.get("chorus_abc", ""), "Chorus", bpm, key)
        bridge_abc = self._ensure_abc_header(result.get("bridge_abc", ""), "Bridge", bpm, key)

        print(f"\n[AISongArranger] {key} @ {bpm} BPM ({model}):")
        print(f"--- CHORD PLAN ---\n{result.get('chord_plan', '(none)')}")
        print(f"--- DRUMS ---\n{drums}\n--- BASS ---\n{bass}\n--- PAD ---\n{pad}\n--- LEAD ---\n{lead}\n")
        return (drums, bass, pad, lead, verse_abc, chorus_abc, bridge_abc)


NODE_CLASS_MAPPINGS = {
    "AISongArranger": AISongArranger,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "AISongArranger": "AI Song Arranger (Ollama)",
}
