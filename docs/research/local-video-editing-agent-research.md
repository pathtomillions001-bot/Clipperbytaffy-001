# Deep Research: Local "Unrestricted" Video Editing Agent (Ollama + Qwen, Self-Hosted)

Date: 2026-11-30
Goal: Determine whether it is feasible to build a local, self-hosted agent (running on the user's own computer + external hard drive, Ollama + Qwen) that behaves like InVideo / WayinVideo / Opus Clip, but with no restrictions — ingest raw video links (YouTube, Dropbox, files), analyze step-by-step, let the user choose **full edited video** vs **short trending clips**, do trend research against reference videos, and deliver downloadable results locally.

---

## 1. Verdict

**Feasible. Applicable. This is not a science-fiction build.**

Everything the target products (InVideo, Opus Clip, Vizard, Klap, WayinVideo) do can be reproduced locally today with open-source components, and **several projects already exist that are near-exact open-source clones of Opus Clip** — including one that explicitly supports local Ollama and an MCP server for agent control. The main honest caveats are:

1. **Local models are behind frontier cloud models in "creative judgment"** — clip scoring, hook writing, trend intuition. You can mitigate with reference-video profiles, heuristics, and bigger local models, but the output quality ceiling is lower than InVideo's cloud AI.
2. **Generative assets (b-roll, explainers, AI b-roll) are the slowest, most GPU-hungry part** — expect minutes per clip on consumer GPUs.
3. **"Trend research" requires data** — it cannot be done fully offline. You need internet access to YouTube/search data (via yt-dlp, the free YouTube Data API, or a search API). This is a data dependency, not a compute one.
4. **The external hard drive is storage, not compute.** Models and the agent must run off the computer's GPU/SSD; the external drive is for raw footage, reference videos, model files, and outputs. Running inference directly off a spinning HDD will be painfully slow.

---

## 2. The Reference Repo — What It Actually Is

`Jakeschincariol/youtube-agent-skill` (MIT, ~4.3k stars, maintained) is **not a video editor**. It is a set of 11 **prompt-skills + 6 dependency-free Python heuristic scripts** for running a YouTube channel: hook scoring (21 formulas), title/thumbnail linting, transcript → **edit decision list**, retention analysis, chapter generation, a **Shorts finder**, and a **virality ranker** that scores videos by how far they beat their own channel's median.

**Relevance to us: high, but it's the "brain," not the "hands."**
- Its `/yt-edit` (transcript → edit decision list with dead air/filler/timecodes) is exactly the **planning stage** of our pipeline — we can port these heuristics directly.
- Its `/yt-viral` and `/yt-shorts` logic (find the Shorts hiding inside a long video, rank by channel-relative lift) map directly to our **short-clip strategy**.
- Its `hookscore.py` gives us a local, offline **hook quality scorer** — no model needed.
- The limitation: it's built for Claude/ChatGPT skills and text-only signals. It does **no pixels, no audio, no rendering**. We use its methodology, not its code, as the seed for our agent's "style/trend brain."

## 3. How InVideo / Opus Clip Actually Work (The Template to Replicate)

Research on Opus Clip's architecture shows the industry-standard pipeline ([1](https://nextolive.com/portfolio/ai-video-editing-software-developed-by-next-olive-technologies/), [2](https://www.aimiracle.ai/ai-tool-review/opus-clip-review/)):

1. **Demux / ingest** — split raw file into audio + video streams.
2. **Transcribe** — speech-to-text with word-level timestamps.
3. **Audio analysis** — volume/tone/pauses, sentiment peaks, laughter/applause detection.
4. **Visual analysis** — scene-change detection (camera cuts, slide changes, lighting shifts).
5. **AI scoring** — merge transcript semantics + visual map; pick self-contained "talking points" with hooks; score each segment (Virality Score).
6. **Extract** — cut segments precisely.
7. **Reframe** — GPU face tracking → dynamic vertical crop (9:16) keeping the speaker centered.
8. **Package** — burn kinetic subtitles, mix audio, export per-platform specs.
9. **(Newer, Agent Opus)** — full idea-to-video: research topic → pull assets → write script → storyboard → add motion + voice → edit + captions. This is exactly the "explainer video generation" layer the user wants.

Every one of these stages has a local open-source equivalent. Confirmed by research below.

## 4. Recommended Architecture (Pipeline Agent Model)

### Stage 0 — Ingest
- **yt-dlp** for YouTube/Dropbox/Google Drive/direct links → download to local raw-footage folder on the external drive.
- Local file upload via a local web UI (the agent exposes a local localhost dashboard).
- Validate, probe metadata (ffprobe), transcode to a working format (ProRes/h264) on the fast internal SSD if needed.

### Stage 1 — Understand (the "analysis" the user wants, step by step)
- **Transcribe:** faster-whisper (CTranslate2) — word-level timestamps, ~4 GB VRAM (int8 ~2–3 GB), or Whisper large-v3-turbo via whisper.cpp. Parakeet v3 if NVIDIA GPU for much faster long-form.
- **Scene detection:** PySceneDetect (OpenCV content detector) + FFmpeg `select/scdet`.
- **Visual understanding:** Qwen2.5-VL / **Qwen3-VL** (the newer line) fed sampled frames → structured JSON: scenes, on-screen text, emotional beats, action, speaker count, hook candidates, timestamped event localization. Qwen3-VL handles native video up to ~2 hours with second-level event localization ([3](https://binaryverseai.com/qwen3-vl-benchmarks-local-installation-guide-use/), [4](https://forum.gnoppix.org/t/qwen3-vl-can-scan-two-hour-videos-and-pinpoint-nearly-every-detail/3006)).
- **Audio understanding:** sentiment/energy from the transcript + audio features.
- **Reference-video library:** reference videos saved in the drive are fingerprinted (transcript + frame features + style metrics) into a local vector store (e.g., SQLite + nomic-embed-text via Ollama) so the agent can retrieve "how my past viral videos look/sound."

### Stage 2 — Research (what's capable of trending)
- **Data sources (this needs internet, not compute):**
  - yt-dlp search scraping (`ytsearchN:`) for niche keywords — no API key, structured metadata (views, duration, upload date) ([5](https://lobehub.com/skills/mathews-tom-armory-youtube-search)).
  - Free **YouTube Data API v3** for trending lists (top 50 per country/category) with a free Google Cloud key ([6](https://github.com/darshandharu/youtube-trend-analyzer)).
  - Optional: a general web search API for topic research.
- **Analysis:** local Qwen (via Ollama) summarizes topics, hooks, pacing, caption styles, duration patterns of trending videos; stores a **trend profile** (per niche/topic) that feeds Stage 3. A CrewAI + Ollama pattern already exists for exactly this ([7](https://github.com/Joshiathaaa09/youtube-trend-analysis)).

### Stage 3 — Plan (Edit Decision List)
- The agent (LangGraph/CrewAI agent loop on Ollama) produces a structured **Edit Decision List (EDL)**: in/out timecodes, cut list, hook lines, caption copy, b-roll placements, music cues, grade look, pacing — informed by the trend profile + the user's reference profile + the youtube-agent-skill heuristics (hookscore, dead-air removal, self-contained moments).
- **User choice branch:** full long-form edit vs short clips (15–60 s). The plan differs per branch (long-form: coherence, chapters, pacing; shorts: hook-first, self-contained, ranked by score).

### Stage 4 — Execute (the "hands")
- **Cutting:** FFmpeg frame-accurate cuts; smart-cut techniques (only re-encode non-keyframe boundaries) for speed.
- **Reframing:** MediaPipe Face Landmarker + Silero VAD active-speaker fusion → 9:16 crop that follows the speaker; two-speaker stacked layout; YOLOv8 fallback. Fully CPU-capable, proven in open-source ([8](https://github.com/Ra-Helios/IncuBrix_PS05_REPO), [9](https://github.com/mutonby/openshorts)).
- **Captions:** faster-whisper word timestamps → styled ASS subtitles (kinetic/highlight styles) burned in via FFmpeg (libass). Caption style library driven by trend research + user references.
- **Color grading:** deterministic, no generative model needed. The agent analyzes frames, fits correction by measurement, and bakes **.cube 3D LUTs** applied via FFmpeg `lut3d`; supports log→Rec.709, film looks, reference matching. This is a proven local agent pattern ([10](https://github.com/isaacrowntree/color-grade-ai/blob/main/SKILL.md), [11](https://github.com/scenario-labs/skills/blob/main/skills/scenario-video-color-grade/SKILL.md)).
- **B-roll generation:** **Wan 2.2 TI2V-5B** (Apache 2.0, ~8–24 GB VRAM, 720p) or **LTX-Video 2.3** (fast, ~8 GB) or **HunyuanVideo 1.5** (best quality, ~14 GB with offload) run in **ComfyUI**; agent writes prompts, ComfyUI renders clips ([12](https://viralmint.net/blog/run-ai-video-generation-locally/), [13](https://localaimaster.com/blog/wan-video-generation-guide)).
- **Explainer videos:** **Manim Community Edition** for programmatic 3Blue1Brown-style animations — the agent writes the scene code from a script + TTS timing, renders frames, muxes with FFmpeg. No generative video needed, fully offline, deterministic ([14](https://www.bahulam.ai/video), [15](https://ihatereading.in/blogs/how-to-understand-llm-output-faster-four-formats-controlled-text-to-explainer-videos)).
- **Narration (TTS):** **Kokoro-82M** (Apache 2.0, CPU-capable, 54 voices) for fast narration; **Chatterbox** (MIT, voice cloning) or **XTTS v2** if cloning the user's voice (note: XTTS is non-commercial license); **Piper** for the lightest footprint ([16](https://localaimaster.com/blog/best-local-tts-models), [17](https://localaimaster.com/blog/kokoro-tts-local-setup)).
- **Music/SFX:** **MusicGen / AudioCraft** (Meta, open source) or **ACE-Step** for local background music; or licensed SFX libraries + free music. Audio ducking to keep speech clear ([18](https://maddafakka.org/guide/), [19](https://towardsai.com/p/l/generate-music-locally-using-ace-step-one-click-text-to-music-model)).
- **Assembly:** FFmpeg `filter_complex` timeline (trim → grade → zoompan → xfade/acrossfade → concat → subtitles → audio mix → encode). Loudness normalization via ebur128/LUFS.

### Stage 5 — Deliver
- Final MP4s written to the external drive; local dashboard shows download links; optionally per-platform exports (9:16, 1:1, 16:9) with correct codecs/`+faststart`.

## 5. Component-by-Component Findings & Recommendations

| Layer | Recommended local stack | Why / notes |
|---|---|---|
| **VLM (video understanding)** | **Qwen3-VL** (2B/8B/30B-A3B) or Qwen2.5-VL-7B, via Ollama | Handles native video up to ~2 hrs, timestamped event localization. 7B Q4 needs ~8–10 GB VRAM; 8B on 8–10 GB card. This is the core "analyze the video" engine ([20](https://arxiv.org/html/2502.13923), [3](https://binaryverseai.com/qwen3-vl-benchmarks-local-installation-guide-use/)). |
| **LLM (agent brain)** | **Qwen3** (8B/14B/32B) or Qwen2.5 via Ollama, with **LangGraph or CrewAI** | LangGraph for explicit pipeline control + state; CrewAI for rapid multi-agent prototyping. Both wire to Ollama with zero OpenAI keys. Use 8B+ for reliable tool calling ([21](https://botmonster.com/ai/self-hosted-ai-agent-frameworks-2026/), [22](https://baeseokjae.github.io/posts/local-ai-agents-guide-2026/)). |
| **Transcription** | faster-whisper (word timestamps) or Whisper large-v3-turbo; Parakeet v3 on NVIDIA | ~2–4 GB VRAM int8; local, private, fast. |
| **Scene detection** | PySceneDetect + FFmpeg scene filter | Free, API-friendly, proven. |
| **Active speaker + reframe** | MediaPipe Face Landmarker + Silero VAD; YOLOv8 fallback | CPU-capable; the exact Opus Clip technique, available locally ([8](https://github.com/Ra-Helios/IncuBrix_PS05_REPO)). |
| **Captions** | faster-whisper + ASS/libass via FFmpeg | Kinetic styles, word highlighting, multiple languages. |
| **Color grade** | Frame-analysis → .cube LUT via FFmpeg `lut3d` | Deterministic, agent-driven, no API. Match reference looks exactly ([10](https://github.com/isaacrowntree/color-grade-ai/blob/main/SKILL.md)). |
| **B-roll** | Wan 2.2 TI2V-5B / LTX 2.3 / HunyuanVideo 1.5 via ComfyUI | Apache-2.0 licenses; 8–24 GB VRAM; 2–15 min per 5 s clip ([12](https://viralmint.net/blog/run-ai-video-generation-locally/), [13](https://localaimaster.com/blog/wan-video-generation-guide)). |
| **Explainer/motion graphics** | Manim CE (agent writes scenes) | Fully offline, deterministic, best for concept/technical explainers ([14](https://www.bahulam.ai/video)). |
| **TTS** | Kokoro-82M (narration), Chatterbox (cloning) | CPU-capable, permissive licenses ([16](https://localaimaster.com/blog/best-local-tts-models)). |
| **Music** | MusicGen / ACE-Step | Open-source, offline ([18](https://maddafakka.org/guide/)). |
| **Editing engine** | FFmpeg (+ optional auto-editor / OpenShot / Shotcut for GUI) | The universal local render engine. |
| **Agent orchestration** | LangGraph (recommended) or CrewAI | Graph = deterministic pipeline + user-choice branch + tool calls ([21](https://botmonster.com/ai/self-hosted-ai-agent-frameworks-2026/)). |
| **Reference library** | Local vector store (SQLite + nomic-embed-text via Ollama) | RAG over past videos' transcripts/styles for "learn from my references." |

## 6. What Must Be Added Beyond the Original Plan

The user's idea is complete, but the following integrations are **required** to make it "run freely":

1. **A local orchestration framework (LangGraph/CrewAI).** The agent is not one prompt — it's a state machine with tool calls. This is the "pipeline agent model" they want.
2. **Transcription engine (faster-whisper).** Speech is 50%+ of engagement signal; without word-level transcripts you cannot find clips or write captions.
3. **Scene + active-speaker detection.** Required for smart cutting and 9:16 reframing.
4. **Caption engine (ASS + FFmpeg burn-in)** with a style library informed by trend research.
5. **Color grading engine (LUT pipeline).** Not optional if the user wants "colour grading" to be agent-driven.
6. **ComfyUI (or equivalent) as the generative runtime** for b-roll — this is the heavy addition for GPU.
7. **Manim runtime** for explainer layers.
8. **TTS engine** for narration/explainers and dubbing.
9. **A trend-research data layer** (yt-dlp search + optional YouTube Data API) with a local cache so repeated runs are offline-ish.
10. **A local web dashboard** (FastAPI + simple UI) for upload, step-by-step review, and download — this is the "user selects full vs shorts" interface.
11. **A project/state store** so multi-hour renders survive crashes and the user can resume/approve steps.

## 7. Hardware & External-Drive Reality Check

- **GPU is the bottleneck, not the drive.** Minimum practical: 16 GB VRAM (RTX 4080/4090-class) for a comfortable all-in-one build (7–8B VLM + whisper + ComfyUI b-roll). 8 GB can run a lean build (7B Q4 VLM, no b-roll, CPU reframe). 24 GB makes b-roll generation comfortable ([23](https://www.myaihardware.com/ollama-hardware-guide)).
- **RAM:** 32 GB minimum, 64 GB recommended (long video processing + model offloading).
- **External hard drive role:** raw footage, reference library, model files, outputs. **Use an SSD (NVMe/USB3.2+), not a spinning HDD**, for anything the pipeline reads/writes repeatedly — model loading off an HDD is a 5-minute cold start vs seconds on NVMe ([24](https://specpicks.com/reviews/ollama-install-guide-2026)).
- **Model storage budget:** VLM ~5–8 GB, LLM ~5–25 GB, whisper ~2–4 GB, TTS <1 GB, ComfyUI + b-roll model 10–30 GB. Plan 100+ GB on the external drive for a full stack plus footage.
- **The "external drive" constraint is fine** as long as the agent's working files sit on the fast internal SSD and the external drive is the archive/library.

## 8. Honest Limitations (What "No Restrictions" Does Not Mean)

- **Local creative judgment ≠ cloud creative judgment.** Clip ranking, hook writing, and pacing intuition of InVideo/Opus Clip come from training on millions of successful videos. Local Qwen at 8–32B is close but not equal. Mitigate: reference-video profiles, trend-profile RAG, heuristic scorers (hookscore-style), and allowing the user to review/rerank.
- **B-roll quality:** Wan/LTX/Hunyuan generate good short b-roll, not cinematic hero shots. Use for "layering" (overlays, inserts) rather than main footage — which matches the user's stated use ("add as layerings").
- **Render times:** a full long-form edit is CPU/GPU-bound; expect tens of minutes to hours. Shorts are fast.
- **Trend data requires internet.** "No restrictions" applies to compute/cost, not to data availability. Offline, the agent can only use your reference library + cached trend data.
- **Face-tracking reframe works best on talking-head content.** Gameplay/screen-recordings need the screencast layout (detected scene type), which OpenShorts already demonstrates ([9](https://github.com/mutonby/openshorts)).

## 9. Near-Existing Projects Worth Reusing (Do Not Rebuild From Zero)

- **OpenShorts** (MIT, Docker-self-hostable, MCP server, **works with Ollama**): ingest (yt-dlp) → faster-whisper → PySceneDetect → AI moment ranking → FFmpeg cut → MediaPipe reframe → captions. This is the clip-generation half of the system already built. Verify license/UI needs before adopting as the base ([9](https://github.com/mutonby/openshorts)).
- **youtube-agent-skill** (the reference repo): the trend/hook/EDL heuristics layer ([25](https://github.com/Jakeschincariol/youtube-agent-skill)).
- **auto-editor / PySceneDetect / LosslessCut**: cutting and scene machinery.
- **color-grade-ai / Scenario color-grade skills**: agent-driven LUT grading patterns ([10](https://github.com/isaacrowntree/color-grade-ai/blob/main/SKILL.md)).
- **Script_to_video_generator** (Ollama + Manim + faster-whisper + Piper): a working explainer-video pipeline template ([26](https://github.com/khushi741/Script_to_video_generator)).

## 10. Recommended Phased Build

1. **Phase 1 — Core analysis + shorts MVP:** ingest (yt-dlp) → faster-whisper → PySceneDetect → Qwen3-VL analysis → EDL → FFmpeg cut → MediaPipe reframe → captions → download. (No b-roll, no grading.)
2. **Phase 2 — Trend + reference brain:** yt-dlp/YouTube-API trend research, reference-video RAG, hookscore-style scoring, user choice (full vs shorts) in the dashboard.
3. **Phase 3 — Full-edit + polish:** long-form assembly, LUT color grading, music + TTS, audio ducking, chapters.
4. **Phase 4 — Generative layers:** ComfyUI b-roll inserts + Manim explainer layers.

## 11. Key Risks & Mitigations

- **Model quality on the agent loop** → use 8B+ for tool calling; keep prompts deterministic with JSON output; add retry/validation.
- **GPU contention (VLM + ComfyUI + whisper simultaneously)** → schedule stages sequentially; use `OLLAMA_MAX_LOADED_MODELS` and `ollama stop` between stages.
- **Long-video VRAM blowups** → sample frames for VLM; offload whisper to CPU int8; use proxies for analysis.
- **Licensing** → stick to Apache-2.0/MIT components (Wan, Kokoro, Manim, faster-whisper, yt-dlp); avoid XTTS for commercial use; check HunyuanVideo community license.
- **Data dependency** → cache trend data; make research optional and gracefully degrade offline.

## 12. Bottom Line

**The build is applicable, well-supported by existing open-source, and the user's vision maps cleanly onto a proven pipeline.** The additions required are: a local agent orchestrator (LangGraph/CrewAI on Ollama), transcription, scene/speaker detection, caption + LUT grading engines, ComfyUI for b-roll, Manim for explainers, TTS, a trend-data layer, and a local dashboard. The external hard drive is ideal as the media/model library; the computer's GPU is the real engine. Start with Phase 1 (shorts MVP) and validate before adding generative layers.
