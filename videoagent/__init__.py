"""
videoagent — Local, self-hosted AI video editing agent.

Phase 1 MVP pipeline:
    ingest  ->  analyze (transcribe + scene detect + VLM)  ->  plan (EDL)  ->  render

Designed to run entirely on your own machine with Ollama (Qwen vision/text
models), FFmpeg, faster-whisper and PySceneDetect. Heavy dependencies are
imported lazily so the package loads even on a bare Python install.
"""

__version__ = "0.1.0"
