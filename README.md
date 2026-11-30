# Video Editing Agent — Local, Self-Hosted

An AI video editing agent that runs entirely on your own computer (no cloud
subscription, no per-minute fees). It ingests raw videos from **YouTube,
Dropbox, direct links or local files**, analyzes them step by step, lets you
choose between a **full edited long-form video** or **short trending clips**,
and delivers finished, downloadable videos on your local machine.

Built on Ollama (Qwen vision + text models), FFmpeg, faster-whisper and
PySceneDetect. Designed as the Phase 1 core of a pipeline that will later add
trend research, color grading, AI b-roll and explainer layers (see
`docs/research/local-video-editing-agent-research.md`).

## What it does today

**Phase 1** (core pipeline) + **Phase 2** (trend research + reference
style) + **Phase 3** (color grading, music, narration) + **Phase 4**
(generative b-roll + explainers).

```
ingest  ->  analyze (transcribe + scenes + VLM)  ->  plan (EDL)  ->  render
                      |                          | (context: trend + references)
            trend research + ref style         render: grade + music + captions
            broll plan (ComfyUI)               + b-roll layers + explainers (Manim)
```

- **Ingest** — downloads URLs with yt-dlp (YouTube/Dropbox/Drive/direct) or
  copies local files into the workspace.
- **Analyze** — faster-whisper transcription (word-level timestamps),
  PySceneDetect scene boundaries, Qwen3-VL vision analysis of sampled frames
  (topics, scene descriptions, hooks, engagement notes), and an audio energy
  curve for finding high-energy moments.
- **Trend research** (`trend`) — searches YouTube (yt-dlp, no API key) and
  the official trending chart (free YouTube Data API, optional
  `YOUTUBE_API_KEY`), then the local Qwen model produces a structured **trend
  profile**: dominant topics, hook formulas, caption styles, recommended clip
  length. Cached in `workspace/trends/`.
- **Reference library** (`ref`) — saved reference videos are fingerprinted
  (visual style stats: brightness/contrast/saturation; transcript embeddings
  via Ollama) into a local SQLite store. Retrieval is semantic (embed the
  query, cosine similarity over chunks) with a keyword fallback, so the
  planner imitates your own successful style.
- **Plan** — builds an Edit Decision List, informed by the trend + reference
  context:
  - `shorts`: scores candidate 15–60 s windows (hook strength + trend-formula
    boost, energy, scene stability, filler penalty) and ranks the top clips.
  - `full`: removes dead air and filler-only segments, merges the kept
    segments into a timeline.
  - The EDL carries `grade` hints and `caption_style` from your references
    for the Phase 3 grading/caption pipeline.
- **Render** — FFmpeg cutting, face-tracked 9:16 reframing (OpenCV Haar
  cascade + ffmpeg crop expressions), kinetic captions burned in (ASS/libass),
  shorts compilation or full long-form assembly with loudness normalisation.
- **Color grading** (`grade`) — the agent measures the footage's
  brightness/contrast/saturation and bakes a deterministic 33³ `.cube` 3D
  LUT (via FFmpeg `lut3d`) that matches your reference style or a look preset
  (neutral/cinematic/warm/cool/vivid). The same LUT loads in DaVinci/Premiere.
- **Background music** (`music`) — locally generated with MusicGen/ACE-Step
  (or a file you provide), mixed under narration with sidechain ducking so
  music never drowns the voice.
- **TTS narration** (`tts`) — local voiceover with Kokoro-82M via kokoro-onnx
  (onnxruntime, CPU-friendly), edge-tts or
  Piper; drop the narration audio in for full-mode edits.
- **AI b-roll** (`broll`) — the agent plans insert shots during low-energy
  segments, generates them via a local **ComfyUI** instance (Wan 2.2 / LTX /
  HunyuanVideo), and layers them onto the edit with FFmpeg overlays.
- **Explainer videos** (`explainer`) — agent-generated motion-graphics
  explainers with **Manim Community Edition**: topic + key points ->
  rendered animation -> TTS narration -> captions, muxed into a finished video.

## Requirements

- **FFmpeg** (with ffprobe) — install from [ffmpeg.org](https://ffmpeg.org) /
  `winget install Gyan.FFmpeg` on Windows
- **Ollama** — [ollama.com](https://ollama.com)
  - `ollama pull qwen3-vl` (vision model) and `ollama pull qwen3` (text model)
- **Python 3.8+** with:
  - `pip install -r requirements.txt`
  - (recommended) `pip install faster-whisper scenedetect opencv-python yt-dlp`

## Quick start

```bash
# 1. Check your environment
python -m videoagent doctor

# 2. Run the full pipeline on a video (shorts mode by default)
python -m videoagent run "https://www.youtube.com/watch?v=..." --mode shorts

# 3. Or interactively: it will ask full vs shorts after analysis
python -m videoagent run /path/to/video.mp4 --interactive

# Or step by step
python -m videoagent ingest "https://youtu.be/xyz"
python -m videoagent analyze workspace/inbox/xyz.mp4
python -m videoagent plan workspace/inbox/xyz.mp4 --mode shorts
python -m videoagent render workspace/inbox/xyz.mp4 --mode shorts

# Phase 2 — trend research and reference style
python -m videoagent trend shorts_2026 --build --queries "shorts trends,ai tools,viral clips" --region KE
python -m videoagent ref add /path/to/my_best_video.mp4 --name best_ever
python -m videoagent ref list
python -m videoagent run "https://youtu.be/xyz" --trend shorts_2026 --refs

# Phase 3 — grade + music + narration (full mode)
python -m videoagent run /path/to/video.mp4 --mode full --refs --music my_track.mp3 --narration voiceover.mp3

# Phase 4 — generative layers
python -m videoagent broll /path/to/video.mp4                 # plan + generate + layer b-roll (ComfyUI)
python -m videoagent explainer "How AI video editing works" --points "transcribe,plan,render" --narration "Step one|Step two|Step three"
python -m videoagent run /path/to/video.mp4 --broll            # b-roll inside the pipeline
```

Outputs land in:
- `workspace/outputs/shorts/` — individual clips + `compilation_*.mp4`
- `workspace/outputs/full/` — `full_edit_*.mp4`

## Web UI (local host)

```bash
pip install fastapi uvicorn
python -m videoagent web --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`, paste a URL or local path, pick the mode, and
download results.

## Configuration

Edit `config/config.yaml` (model names, clip count/length, reframer, caption
styles, render quality). Environment overrides: `VIDEOAGENT_WORKSPACE`,
`VIDEOAGENT_OLLAMA_URL`, `VIDEOAGENT_VISION_MODEL`, `VIDEOAGENT_LLM_MODEL`.

## Project layout

```
videoagent/
  config.py        configuration loading (yaml + env)
  ingest.py        URL/file -> local workspace
  transcribe.py    faster-whisper (word-level timestamps)
  scene_detect.py  PySceneDetect (ffmpeg fallback)
  vlm.py           Qwen3-VL vision analysis via Ollama
  analyze.py       analysis orchestration + audio energy curve
  plan.py          EDL building, scoring, hook/filler heuristics  (unit-tested)
  render.py        FFmpeg cutting, reframe, captions, assembly
  agent.py         CLI orchestrator (ingest->analyze->plan->render)
  webapp.py        FastAPI dashboard
scripts/
  capability_check.py   hardware/drive capability check for your laptop
docs/research/          full feasibility research report
tests/                  unit tests for the planning logic
```

## Roadmap

- ✅ **Phase 1** — core pipeline (ingest, analyze, plan, render, web UI)
- ✅ **Phase 2** — trend research (yt-dlp search + YouTube Data API) and
  reference-video style profiles (RAG over your saved videos)
- ✅ **Phase 3** — agent-driven color grading (.cube LUTs), background music
  (MusicGen/ACE-Step) with sidechain ducking, TTS narration (Kokoro/edge-tts/Piper)
- ✅ **Phase 4** — generative layers: ComfyUI b-roll inserts (Wan 2.2 / LTX /
  HunyuanVideo) and Manim explainer animations with TTS + captions
- **Next** — web UI polish, batch pipelines, export presets per platform.

## Hardware notes

The external hard drive is the media/model library — use an **SSD** (not a
spinning HDD) for it. The computer's GPU is the real engine: 16 GB VRAM is
the comfortable minimum for the full stack, 8 GB runs the lean build,
CPU-only is only viable for analysis. Run `scripts/capability_check.py` on
your machine to confirm your tier.
