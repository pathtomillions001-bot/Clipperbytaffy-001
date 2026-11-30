"""
Agent CLI — orchestrates the pipeline step by step.

Usage:
    python -m videoagent doctor
    python -m videoagent ingest <video-or-url>
    python -m videoagent analyze <video>
    python -m videoagent plan <video> --mode shorts|full [--interactive]
    python -m videoagent render <video> --mode shorts|full
    python -m videoagent run <video-or-url> [--mode shorts|full] [--interactive]
    python -m videoagent web [--host 127.0.0.1 --port 8000]

`run` is the full pipeline: ingest -> analyze -> plan -> render, with an
interactive mode choice (full edited video vs short clips) by default.
"""
from __future__ import annotations

import argparse
import sys

from .config import load_config, workspace_paths
from .utils import die, load_json, log, now_stamp, save_json, which


def _check_environment() -> list[str]:
    issues: list[str] = []
    if not which("ffmpeg"):
        issues.append("ffmpeg is MISSING (required — install FFmpeg)")
    else:
        issues.append("ffmpeg: OK")
    if not which("ffprobe"):
        issues.append("ffprobe is MISSING (comes with ffmpeg)")
    if not which("yt-dlp"):
        issues.append("yt-dlp MISSING (needed for URL downloads; pip install yt-dlp)")
    if not which("ollama"):
        issues.append("ollama MISSING (required for the agent brain — ollama.com)")
    try:
        import faster_whisper  # noqa: F401
        issues.append("faster-whisper: OK")
    except ImportError:
        issues.append("faster-whisper MISSING (pip install faster-whisper)")
    try:
        import cv2  # noqa: F401
        issues.append("opencv: OK (reframer ready)")
    except ImportError:
        issues.append("opencv MISSING (pip install opencv-python; reframe will fall back to center crop)")
    try:
        import scenedetect  # noqa: F401
        issues.append("pyscenedetect: OK")
    except ImportError:
        issues.append("pyscenedetect MISSING (pip install scenedetect; will use ffmpeg fallback)")
    return issues


def cmd_doctor(_: argparse.Namespace) -> None:
    log("Environment check:")
    for line in _check_environment():
        print("  " + line)
    print("\nRun `python -m videoagent run <video>` to start a pipeline.")


def cmd_ingest(args: argparse.Namespace) -> None:
    cfg = load_config()
    workspace = workspace_paths(cfg)
    from .ingest import ingest_source
    path = ingest_source(args.source, workspace)
    print(f"INGESTED: {path}")


def cmd_analyze(args: argparse.Namespace) -> None:
    cfg = load_config()
    workspace = workspace_paths(cfg)
    from .analyze import run_analysis
    result = run_analysis(args.video, cfg, workspace)
    print(f"ANALYZED: {len(result['transcript']['segments'])} transcript segments, "
          f"{len(result['scenes'])} scenes, "
          f"VLM available={result['vlm'].get('available')}")


def cmd_plan(args: argparse.Namespace) -> None:
    cfg = load_config()
    workspace = workspace_paths(cfg)
    from .analyze import run_analysis
    from .plan import build_edl

    analysis = run_analysis(args.video, cfg, workspace)
    mode = args.mode
    if args.interactive:
        mode = _ask_mode()
    edl = build_edl(analysis, mode, cfg)
    out = save_json(edl, f"{workspace['analysis']}/{now_stamp()}_edl_{mode}.json")
    print(f"EDL ({mode}) saved -> {out}")
    if mode == "shorts":
        print(f"  {len(edl['clips'])} clips:")
        for c in edl["clips"][:10]:
            print(f"   [{c['index']}] {c['start']:.0f}-{c['end']:.0f}s "
                  f"score={c['score']}  {c['hook'][:60]}")
    else:
        print(f"  {edl['total_kept']} kept segments")


def cmd_render(args: argparse.Namespace) -> None:
    cfg = load_config()
    workspace = workspace_paths(cfg)
    from .analyze import run_analysis
    from .plan import build_edl
    from .render import render_full, render_shorts

    analysis = run_analysis(args.video, cfg, workspace)
    edl = build_edl(analysis, args.mode, cfg)
    if args.mode == "shorts":
        result = render_shorts(edl, analysis, cfg, workspace)
        print(f"SHORTS RENDERED: {len(result['clips'])} clips in {result['out_dir']}")
        if result["compilation"]:
            print(f"  compilation: {result['compilation']}")
    else:
        path = render_full(edl, analysis, cfg, workspace)
        print(f"FULL EDIT: {path}")


def _ask_mode() -> str:
    print("\nWhat should the agent produce?")
    print("  1) Short clips (15-60s, trending style, 9:16)")
    print("  2) Full edited long-form video")
    choice = input("Choose [1/2]: ").strip()
    return "shorts" if choice in ("1", "shorts", "short") else "full"


def cmd_run(args: argparse.Namespace) -> None:
    cfg = load_config()
    workspace = workspace_paths(cfg)

    log("STEP 1/4 INGEST")
    from .ingest import ingest_source
    video = ingest_source(args.source, workspace)

    log("STEP 2/4 ANALYZE (transcribe + scenes + VLM)")
    from .analyze import run_analysis
    analysis = run_analysis(video, cfg, workspace)
    print(f"  transcript: {len(analysis['transcript']['segments'])} segments, "
          f"scenes: {len(analysis['scenes'])}, "
          f"VLM: {analysis['vlm'].get('available')}")

    log("STEP 3/4 PLAN")
    mode = args.mode or (_ask_mode() if args.interactive else "shorts")
    from .plan import build_edl
    edl = build_edl(analysis, mode, cfg)
    save_json(edl, f"{workspace['analysis']}/{now_stamp()}_edl_{mode}.json")
    print(f"  mode={mode}, edl saved")

    log("STEP 4/4 RENDER")
    if mode == "shorts":
        from .render import render_shorts
        result = render_shorts(edl, analysis, cfg, workspace)
        print(f"\nDONE — short clips in: {result['out_dir']}")
        if result["compilation"]:
            print(f"Compilation: {result['compilation']}")
    else:
        from .render import render_full
        path = render_full(edl, analysis, cfg, workspace)
        print(f"\nDONE — full edit: {path}")


def cmd_web(args: argparse.Namespace) -> None:
    try:
        import uvicorn
    except ImportError:
        die("uvicorn not installed. Install with: pip install uvicorn fastapi")
    from .webapp import create_app
    app = create_app(load_config())
    uvicorn.run(app, host=args.host, port=args.port)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="videoagent", description="Local AI video editing agent")
    sub = parser.add_subparsers(dest="command", required=True)

    p_doctor = sub.add_parser("doctor", help="Check the environment")
    p_doctor.set_defaults(func=cmd_doctor)

    p_ingest = sub.add_parser("ingest", help="Download/locate a source video")
    p_ingest.add_argument("source")
    p_ingest.set_defaults(func=cmd_ingest)

    p_analyze = sub.add_parser("analyze", help="Run analysis stage")
    p_analyze.add_argument("video")
    p_analyze.set_defaults(func=cmd_analyze)

    p_plan = sub.add_parser("plan", help="Build the EDL")
    p_plan.add_argument("video")
    p_plan.add_argument("--mode", choices=["shorts", "full"], default="shorts")
    p_plan.add_argument("--interactive", action="store_true")
    p_plan.set_defaults(func=cmd_plan)

    p_render = sub.add_parser("render", help="Render the EDL")
    p_render.add_argument("video")
    p_render.add_argument("--mode", choices=["shorts", "full"], default="shorts")
    p_render.set_defaults(func=cmd_render)

    p_run = sub.add_parser("run", help="Full pipeline: ingest -> analyze -> plan -> render")
    p_run.add_argument("source")
    p_run.add_argument("--mode", choices=["shorts", "full"], default=None)
    p_run.add_argument("--interactive", action="store_true")
    p_run.set_defaults(func=cmd_run)

    p_web = sub.add_parser("web", help="Start the local web UI")
    p_web.add_argument("--host", default="127.0.0.1")
    p_web.add_argument("--port", type=int, default=8000)
    p_web.set_defaults(func=cmd_web)

    args = parser.parse_args(argv)
    try:
        args.func(args)
    except KeyboardInterrupt:
        log("Interrupted.")
        sys.exit(130)
    except Exception as e:
        die(str(e))


if __name__ == "__main__":
    main()
