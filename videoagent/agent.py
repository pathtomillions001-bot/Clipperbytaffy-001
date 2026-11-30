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
import json
import sys
from pathlib import Path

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
    context = _build_context(cfg, workspace, args.trend, args.refs)
    edl = build_edl(analysis, mode, cfg, context)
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
    context = _build_context(cfg, workspace, args.trend, args.refs)
    edl = build_edl(analysis, args.mode, cfg, context)
    grade_lut = _prepare_grade(cfg, workspace, edl, args.video)

    if args.mode == "shorts":
        result = render_shorts(edl, analysis, cfg, workspace,
                               grade_lut=grade_lut, music_path=args.music)
        print(f"SHORTS RENDERED: {len(result['clips'])} clips in {result['out_dir']}")
        if result["compilation"]:
            print(f"  compilation: {result['compilation']}")
    else:
        path = render_full(edl, analysis, cfg, workspace,
                           grade_lut=grade_lut, music_path=args.music,
                           narration_path=args.narration)
        print(f"FULL EDIT: {path}")


def _prepare_grade(cfg: dict, workspace: dict, edl: dict, video: str) -> str | None:
    """Build the grading LUT from the EDL's grade hints (reference style)."""
    gcfg = cfg["grade"]
    if not gcfg.get("enabled", True):
        return None
    try:
        from .grade import build_grade_lut
        lut_dir = str(Path(workspace["root"]) / gcfg.get("lut_dir", "luts"))
        return build_grade_lut(video, cfg, lut_dir=lut_dir,
                               target_style=edl.get("grade"),
                               style=gcfg.get("style", "neutral"))
    except Exception as e:
        log(f"Grade preparation failed (continuing without grade): {e}")
        return None


def _build_context(cfg: dict, workspace: dict, trend_name: str | None,
                   use_refs: bool) -> dict:
    """Assemble the trend + reference context for the planner."""
    context: dict = {}
    if trend_name:
        from .trend import load_trend_profile
        trend = load_trend_profile(trend_name, workspace)
        if trend:
            context["trend"] = trend
    if use_refs:
        from .reference import reference_style_profile
        ref_profile = reference_style_profile(workspace)
        if ref_profile:
            context["reference"] = ref_profile
    return context


def cmd_trend(args: argparse.Namespace) -> None:
    cfg = load_config()
    workspace = workspace_paths(cfg)
    from .trend import build_trend_profile, load_trend_profile

    if args.build:
        queries = [q.strip() for q in args.queries.split(",") if q.strip()]
        if not queries:
            die("Provide at least one query, e.g. --build \"ai tools, shorts trends\"")
        profile = build_trend_profile(args.name, queries, cfg, workspace,
                                      region=args.region)
        print(f"TREND PROFILE '{profile['name']}': {profile['videos_analyzed']} videos, "
              f"recommended clip length {profile.get('recommended_clip_length')}")
    else:
        profile = load_trend_profile(args.name, workspace)
        if not profile:
            die(f"No trend profile '{args.name}' — build one first with --build")
        print(json.dumps(profile, indent=2, ensure_ascii=False))


def cmd_ref(args: argparse.Namespace) -> None:
    cfg = load_config()
    workspace = workspace_paths(cfg)
    from .reference import (add_reference, list_references, reference_style_profile,
                            search_references)

    if args.action == "add":
        rec = add_reference(args.video, args.name, cfg, workspace)
        print(f"REFERENCE ADDED: {rec}")
    elif args.action == "list":
        refs = list_references(workspace)
        if not refs:
            print("No references stored yet. Add one: ref add <video> --name <name>")
        for r in refs:
            print(f"  [{r['id']}] {r['name']}  ({r['path']})")
    elif args.action == "search":
        results = search_references(args.query, cfg, workspace)
        if not results:
            print("No matching references")
        for r in results:
            print(f"  {r['score']}  {r['name']}")
    elif args.action == "style":
        profile = reference_style_profile(workspace)
        print(json.dumps(profile, indent=2, ensure_ascii=False))


def cmd_broll(args: argparse.Namespace) -> None:
    cfg = load_config()
    workspace = workspace_paths(cfg)
    from .analyze import run_analysis
    from .broll import generate_broll, overlay_broll, plan_broll

    analysis = run_analysis(args.video, cfg, workspace)
    inserts = plan_broll(analysis, cfg)
    if not inserts:
        print("No b-roll inserts planned for this video")
        return
    out_dir = str(Path(workspace["root"]) / "broll")
    for ins in inserts:
        video = generate_broll(ins["prompt"], out_dir, cfg)
        if video:
            ins["video"] = video
    layered = overlay_broll(args.video, inserts, out_dir, cfg)
    if layered:
        print(f"B-ROLL LAYERED: {layered}")
    else:
        print("B-roll generation/overlay did not produce an output "
              "(check ComfyUI is running and workflow configured)")


def cmd_explainer(args: argparse.Namespace) -> None:
    cfg = load_config()
    workspace = workspace_paths(cfg)
    from .explainer import render_explainer

    points = [p.strip() for p in args.points.split(",") if p.strip()] if args.points else []
    narration = None
    if args.narration:
        narration = [n.strip() for n in args.narration.split("|") if n.strip()]
    result = render_explainer(args.topic, points, cfg, workspace, narration_lines=narration)
    if result:
        print(f"EXPLAINER VIDEO: {result}")
    else:
        print("Explainer generation failed (install manim: pip install manim)")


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
    context = _build_context(cfg, workspace, args.trend, args.refs)
    if context:
        print(f"  context: trend={(context.get('trend') or {}).get('name')}, "
              f"refs={bool(context.get('reference'))}")
    from .plan import build_edl
    edl = build_edl(analysis, mode, cfg, context)
    save_json(edl, f"{workspace['analysis']}/{now_stamp()}_edl_{mode}.json")
    print(f"  mode={mode}, edl saved")

    log("STEP 4/4 RENDER")
    grade_lut = _prepare_grade(cfg, workspace, edl, video)

    # Explainer: standalone generated explainer video (runs alongside the edit)
    if args.explainer_script:
        from .explainer import render_explainer
        topic, _, points_csv = args.explainer_script.partition(":")
        points = [p.strip() for p in points_csv.split(",") if p.strip()]
        explainer = render_explainer(topic.strip(), points, cfg, workspace)
        if explainer:
            print(f"EXPLAINER VIDEO: {explainer}")

    # B-roll: generate + layer AI b-roll onto the source
    broll_video = None
    if args.broll:
        from .broll import generate_broll, overlay_broll, plan_broll
        inserts = plan_broll(analysis, cfg)
        broll_dir = str(Path(workspace["root"]) / "broll")
        for ins in inserts:
            bv = generate_broll(ins["prompt"], broll_dir, cfg)
            if bv:
                ins["video"] = bv
        broll_video = overlay_broll(video, inserts, broll_dir, cfg)
        if broll_video:
            print(f"B-ROLL LAYERED: {broll_video}")

    if mode == "shorts":
        from .render import render_shorts
        result = render_shorts(edl, analysis, cfg, workspace,
                               grade_lut=grade_lut, music_path=args.music)
        print(f"\nDONE — short clips in: {result['out_dir']}")
        if result["compilation"]:
            print(f"Compilation: {result['compilation']}")
    else:
        from .render import render_full
        path = render_full(edl, analysis, cfg, workspace,
                           grade_lut=grade_lut, music_path=args.music,
                           narration_path=args.narration)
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
    p_plan.add_argument("--trend", help="Trend profile name to apply")
    p_plan.add_argument("--refs", action="store_true", help="Use reference style profile")
    p_plan.set_defaults(func=cmd_plan)

    p_render = sub.add_parser("render", help="Render the EDL")
    p_render.add_argument("video")
    p_render.add_argument("--mode", choices=["shorts", "full"], default="shorts")
    p_render.add_argument("--trend", help="Trend profile name to apply")
    p_render.add_argument("--refs", action="store_true", help="Use reference style profile")
    p_render.add_argument("--music", help="Background music file (or omit)")
    p_render.add_argument("--narration", help="Narration audio file (full mode)")
    p_render.set_defaults(func=cmd_render)

    p_run = sub.add_parser("run", help="Full pipeline: ingest -> analyze -> plan -> render")
    p_run.add_argument("source")
    p_run.add_argument("--mode", choices=["shorts", "full"], default=None)
    p_run.add_argument("--interactive", action="store_true")
    p_run.add_argument("--trend", help="Trend profile name to apply")
    p_run.add_argument("--refs", action="store_true", help="Use reference style profile")
    p_run.add_argument("--music", help="Background music file (or omit)")
    p_run.add_argument("--narration", help="Narration audio file (full mode)")
    p_run.add_argument("--broll", action="store_true", help="Generate + layer AI b-roll (ComfyUI)")
    p_run.add_argument("--explainer-script",
                       help="Generate an explainer video: 'Topic: point1,point2'")
    p_run.set_defaults(func=cmd_run)

    p_broll = sub.add_parser("broll", help="Generate + layer AI b-roll onto a video")
    p_broll.add_argument("video")
    p_broll.set_defaults(func=cmd_broll)

    p_explainer = sub.add_parser("explainer", help="Generate an explainer video (Manim + TTS)")
    p_explainer.add_argument("topic")
    p_explainer.add_argument("--points", default="", help="comma-separated key points")
    p_explainer.add_argument("--narration", default="", help="narration lines separated by |")
    p_explainer.set_defaults(func=cmd_explainer)

    p_trend = sub.add_parser("trend", help="Build or inspect trend profiles")
    p_trend.add_argument("name")
    p_trend.add_argument("--build", action="store_true", help="Build a fresh profile")
    p_trend.add_argument("--queries", default="", help="comma-separated niche queries")
    p_trend.add_argument("--region", default="KE", help="YouTube trending region")
    p_trend.set_defaults(func=cmd_trend)

    p_ref = sub.add_parser("ref", help="Manage the reference-video library")
    p_ref.add_argument("action", choices=["add", "list", "search", "style"])
    p_ref.add_argument("video", nargs="?", help="video path (for add)")
    p_ref.add_argument("name", nargs="?", help="reference name (for add)")
    p_ref.add_argument("query", nargs="?", help="search query (for search)")
    p_ref.set_defaults(func=cmd_ref)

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
