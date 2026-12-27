# Continuum Music Suite for ComfyUI

**by laisve**

A local, modular music-production and songwriting suite for **ComfyUI** combining headless **VST3 instruments & effects**, **AI-assisted arrangement (Ollama)**, **YuE2 vocal & texture generation**, **Mel-Band RoFormer stem separation**, and **6-stem lossless FLAC export**.

---

## Included Workflows

| Workflow | Description | Video Walkthrough |
| :--- | :--- | :--- |
| **ContinuumFX** | Headless VST3 audio effects processing, chaining, and BPM-synced LFO modulation inside ComfyUI. | [Watch Walkthrough](https://youtu.be/W0ebvB5DjUs) |
| **ContinuumPoly** | Polyphonic VST3 instrument synthesis, chord sequencing, and layered ambient/electronic textures. | [Watch Walkthrough](https://youtu.be/uUxfeO-F3ss) |
| **ContinuumSeq** | Full 6-channel sequenced songwriting studio (`SongStructureMap` + `AISongArranger` + 4× `VST3StepSequencer` + `YuE2` Vocals/Bridge + `Mel-Band RoFormer` + `AudioMixer6` & 6-stem FLAC export). | [Watch Walkthrough](https://youtu.be/lUKLufhd7cU) |
| **VST3 Setup Guide** | Companion guide covering VST3 plugin paths, `.bin` preset capture, and parameter overrides. | [Watch Setup Guide](https://youtu.be/Vb72EhgeryA) |

> **Note:** All workflows ship with VST3 plugin and preset slots set to `None` so they load cleanly on any machine without missing-plugin errors.

---

## Custom Nodes (`ComfyUI-AudioCrossfadeLoop`)

The Continuum suite is powered by a set of custom audio and arrangement nodes:

* **`SongStructureMap`** — Defines global BPM, time signature, and section layout (e.g., `Intro:8, Verse:8, Chorus:8, Bridge:8, Outro:8, Tail:4`) and outputs a synchronized `structure_json` timeline.
* **`AISongArranger`** — Connects to local **Ollama** (default: `qwen2.5:14b`) to generate coordinated drum, bass, pad, and lead step-sequencer patterns plus ABC notation for YuE2 vocals and bridge textures. Includes a **`strict_ollama`** toggle and built-in **offline fallback** logic if Ollama is unreachable.
* **`VST3StepSequencer`** — Renders 64-bit VST3 instruments headlessly from section-aware step patterns, with support for accents (`!`), ties (`~`), chords (`+`), swing, gate ratio, and optional MIDI export.
* **`VST3EffectProcessor`** — Processes audio through any 64-bit VST3 effect plugin with `.bin` preset recall, `wet_dry_mix`, `param_overrides`, console parameter dumping, and BPM-synced LFO modulation (`lfo_param`).
* **`AudioSectionPlacer`** — Places and aligns generated vocal or instrumental clips onto specific song sections (`one_shot_start` or `fit_or_loop`) with automatic leading-silence trimming and crossfades.
* **`AudioMixer6` & `AudioStemSwitch`** — 6-channel stereo mixer with peak normalization and fade-out, paired with a switchable router for exporting the master mix, individual stems, or both.

---

## Requirements & Models

### 1. Required Models
Place these in your standard ComfyUI model directories:
* **YuE2:** `yue2_3b_bf16.safetensors` (`ComfyUI/models/checkpoints/`)
* **Mel-Band RoFormer:** `MelBandRoformer_fp32.safetensors` (for clean vocal/instrumental separation)

### 2. Local LLM (for `AISongArranger`)
* Install [Ollama](https://ollama.com/) and pull the recommended model:
  ```bash
  ollama pull qwen2.5:14b
  ```
* Make sure Ollama is running (`ollama serve` or the Ollama desktop app) at `http://localhost:11434` before queueing **ContinuumSeq**.
* *Offline Fallback:* If Ollama is not running and `strict_ollama` is set to `False`, `AISongArranger` will gracefully fall back to built-in arrangement patterns so the workflow can still complete.

### 3. Python Dependencies
Install the custom node requirements into your ComfyUI Python environment:
```bash
cd ComfyUI/custom_nodes/ComfyUI-AudioCrossfadeLoop
pip install -r requirements.txt
```
*(For Windows ComfyUI Portable, use `..\..\..\python_embeded\python.exe -m pip install -r requirements.txt`.)*

---

## VST3 Paths & Preset Capture Setup

All workflows in this repository ship with VST3 instrument and effect slots set to `None` so they load cleanly on any machine without missing-plugin errors.

### 1. Plugin Discovery & Custom Paths
* **Automatic Scanning:** On startup, the Continuum VST3 nodes scan your standard system VST3 directory (Windows: `C:\Program Files\Common Files\VST3`). Any 64-bit `.vst3` plugin found there appears automatically in the `vst3_plugin` dropdown.
* **Custom Folders:** If you keep plugins on another drive or in a custom directory, paste the full path to the `.vst3` file into the optional `vst3_path` field to override the dropdown.
* **Quick Dry Testing:** You don't need to populate every effect slot to run a workflow. Select any `VST3EffectProcessor` node and press **`Ctrl+B`** to bypass it.

### 2. Capturing `.bin` Presets
Because ComfyUI renders audio headlessly, loading a synth with `preset_file` set to `None` will render its default init patch. To load a specific sound, capture the plugin's exact state as a `.bin` file:

* **Windows (Recommended — One-Click Launcher):**  
  Double-click **`launch_preset_capture.bat`** inside `ComfyUI/custom_nodes/ComfyUI-AudioCrossfadeLoop/`. It automatically detects ComfyUI Portable (`python_embeded`), a standard `venv`, or system Python.
* **Manual Command (macOS / Linux / Custom Python):**  
  ```bash
  cd ComfyUI/custom_nodes/ComfyUI-AudioCrossfadeLoop
  python capture_preset_gui.py
  ```

1. Open your `.vst3` plugin in the capture tool and dial in your patch.
2. Save the state with a clear filename (e.g., `MODOBASS_Peter_Hook_Bass.bin`, `VALDELAY_4_bar_looper.bin`).
3. Drop the `.bin` file into your Continuum presets folder, refresh ComfyUI, and select it in the `preset_file` dropdown.

### 3. Live Tweaks & BPM-Synced LFOs
To adjust or animate a captured preset without re-capturing the `.bin` file, set `print_params_to_console` to **`True`** on any `VST3EffectProcessor` node and run a quick pass. Copy any printed parameter name into `param_overrides` to lock a value, or into `lfo_param` to modulate it in sync with your global BPM.

---

## Quick Start (`ContinuumSeq`)

1. Start **Ollama** (`qwen2.5:14b`).
2. Load `ContinuumSeq_Music_Studio_v1.json` into ComfyUI.
3. Select your own VST3 instruments and `.bin` presets in **Channels 1–4** (Drums, Bass, Pad, Lead), and optionally select effects in the `VST3EffectProcessor` slots (or press **`Ctrl+B`** to bypass any effect node).
4. Adjust **Global BPM**, **SongStructureMap**, and the **AISongArranger** prompt/key as desired.
5. Queue the prompt.

### Output Files
By default, **ContinuumSeq** exports lossless FLAC files to your ComfyUI `output/audio/` directory:
* `audio/continuumseq_master_mix.flac` — Full normalized stereo mix
* `audio/continuumseq_stems/01_drums.flac`
* `audio/continuumseq_stems/02_bass.flac`
* `audio/continuumseq_stems/03_pad.flac`
* `audio/continuumseq_stems/04_lead.flac`
* `audio/continuumseq_stems/05_vocal.flac`
* `audio/continuumseq_stems/06_bridge.flac`

---

## License

Released free for the community as part of the **Continuum Music Suite**. See `LICENSE` for details.