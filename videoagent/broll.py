"""
Generative b-roll: AI-generated insert shots layered onto the edit.

ComfyUI (running locally, e.g. Wan 2.2 / LTX-Video / HunyuanVideo) is driven
over its HTTP API:
    submit a workflow prompt  ->  poll history  ->  download the video

The workflow template is a JSON file you provide (see workflows/ for a Wan
2.2 example); the module substitutes the prompt text into it. If ComfyUI is
not running, b-roll is skipped gracefully.

Layering: b-roll clips are overlaid onto the base edit at planned times via
FFmpeg (scale + overlay with an enable window).
"""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

from .utils import log, now_stamp, run_cmd, which


# ---------------------------------------------------------------------------
# ComfyUI HTTP client
# ---------------------------------------------------------------------------

class ComfyUIClient:
    def __init__(self, base_url: str):
        self.base = base_url.rstrip("/")

    def _get(self, path: str, timeout: int = 60) -> dict:
        with urllib.request.urlopen(f"{self.base}{path}", timeout=timeout) as resp:
            return json.loads(resp.read().decode())

    def _post(self, path: str, payload: dict, timeout: int = 120) -> dict:
        req = urllib.request.Request(
            f"{self.base}{path}", data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())

    def alive(self) -> bool:
        try:
            self._get("/system_stats", timeout=10)
            return True
        except Exception:
            return False

    def submit(self, workflow: dict, client_id: str) -> str:
        data = self._post("/prompt", {"prompt": workflow, "client_id": client_id})
        return data["prompt_id"]

    def poll(self, prompt_id: str, timeout: int = 1800, interval: float = 5.0) -> dict:
        """Wait for the prompt to finish; returns the history entry."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            history = self._get(f"/history/{prompt_id}")
            if prompt_id in history and history[prompt_id].get("outputs"):
                return history[prompt_id]
            time.sleep(interval)
        raise TimeoutError(f"ComfyUI prompt {prompt_id} timed out")

    def fetch(self, filename: str, subfolder: str = "", type_: str = "output") -> bytes:
        url = (f"{self.base}/view?filename={filename}&subfolder={subfolder}"
               f"&type={type_}")
        with urllib.request.urlopen(url, timeout=120) as resp:
            return resp.read()


# ---------------------------------------------------------------------------
# Workflow handling
# ---------------------------------------------------------------------------

def load_workflow(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def set_prompt_in_workflow(workflow: dict, prompt: str) -> dict:
    """Set the prompt text on the workflow's text-to-video prompt node."""
    for node_id, node in workflow.items():
        inputs = node.get("inputs", {})
        if "text" in inputs and isinstance(inputs.get("text"), str):
            inputs["text"] = prompt
            return workflow
    log("No prompt node found in workflow — b-roll prompt not set")
    return workflow


def _first_output_video(outputs: dict) -> tuple[str, str] | None:
    for node in outputs.values():
        for f in node.get("files", []):
            if f.get("type") == "output" and f.get("filename", "").endswith(
                    (".mp4", ".webm", ".mkv")):
                return f["filename"], f.get("subfolder", "")
    return None


# ---------------------------------------------------------------------------
# B-roll planning (pure logic, testable)
# ---------------------------------------------------------------------------

def plan_broll(analysis: dict, cfg: dict) -> list[dict]:
    """Decide where to insert b-roll shots.

    Heuristic: insert a b-roll shot during low-energy segments and after
    topic keywords (explainer-style moments). Returns list of
    {"time": sec, "prompt": str, "duration": sec, "layer": "overlay"}.
    """
    bcfg = cfg["broll"]
    energy = analysis.get("energy", [])
    vlm = analysis.get("vlm", {})
    topics = vlm.get("topics", []) or ["subject"]
    duration = float(vlm.get("duration") or 0)
    if not duration and energy:
        duration = len(energy)
    if duration <= 0:
        return []

    inserts: list[dict] = []
    interval = bcfg.get("check_interval", 30)
    clip_len = bcfg.get("clip_length", 4)

    t = 0.0
    while t < duration:
        window = energy[int(t):int(t + interval)] if energy else []
        avg = sum(window) / len(window) if window else 0.5
        if avg < bcfg.get("energy_threshold", 0.18):
            topic = topics[int(t // max(1, duration / len(topics))) % len(topics)]
            inserts.append({
                "time": round(t, 2),
                "prompt": f"cinematic b-roll of {topic}, shallow depth of field, "
                          f"moody lighting, no text",
                "duration": clip_len,
                "layer": "overlay",
            })
            t += clip_len + bcfg.get("gap", 6)
        else:
            t += interval
    log(f"B-roll plan: {len(inserts)} inserts")
    return inserts


# ---------------------------------------------------------------------------
# Generation + layering
# ---------------------------------------------------------------------------

def generate_broll(prompt: str, out_dir: str, cfg: dict,
                   workflow_path: str | None = None) -> str | None:
    """Generate one b-roll clip via ComfyUI. Returns local path or None."""
    bcfg = cfg["broll"]
    if not bcfg.get("enabled", True):
        return None
    if workflow_path is None:
        workflow_path = bcfg.get("workflow")
    if not workflow_path or not Path(workflow_path).exists():
        log("No ComfyUI workflow configured — skipping b-roll generation "
            "(set broll.workflow in config to a workflow JSON)")
        return None

    client = ComfyUIClient(bcfg.get("comfyui_url", "http://127.0.0.1:8188"))
    if not client.alive():
        log("ComfyUI not reachable — skipping b-roll generation "
            f"({bcfg.get('comfyui_url')})")
        return None

    workflow = set_prompt_in_workflow(load_workflow(workflow_path), prompt)
    prompt_id = client.submit(workflow, client_id=now_stamp())
    log(f"ComfyUI submitted prompt {prompt_id} for: {prompt[:60]}")
    history = client.poll(prompt_id, timeout=bcfg.get("timeout", 1800))
    out = _first_output_video(history.get("outputs", {}))
    if not out:
        log("ComfyUI returned no video output")
        return None

    filename, subfolder = out
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    data = client.fetch(filename, subfolder)
    path = str(Path(out_dir) / f"broll_{now_stamp()}_{len(prompt) % 1000}.mp4")
    with open(path, "wb") as f:
        f.write(data)
    log(f"B-roll generated -> {path}")
    return path


def overlay_broll(base_video: str, inserts: list[dict], out_dir: str,
                  cfg: dict) -> str | None:
    """Overlay generated b-roll clips onto the base video at planned times."""
    if not which("ffmpeg") or not inserts:
        return None
    bcfg = cfg["broll"]
    out_path = str(Path(out_dir) / f"broll_layered_{now_stamp()}.mp4")

    cmd = ["ffmpeg", "-y", "-i", base_video]
    filters: list[str] = []
    prev_label = "0:v"
    for i, ins in enumerate(inserts):
        if not ins.get("video"):
            continue
        cmd += ["-i", ins["video"]]
        scale = bcfg.get("overlay_scale", 0.5)
        pos = bcfg.get("overlay_position", "bottom-right")
        x, y = {"bottom-right": "(W-w)", "bottom-left": "0",
                "top-right": "(W-w)", "top-left": "0",
                "center": "(W-w)/2"}[pos], \
               {"bottom-right": "(H-h)", "bottom-left": "(H-h)",
                "top-right": "0", "top-left": "0",
                "center": "(H-h)/2"}[pos]
        start = ins["time"]
        end = start + ins.get("duration", 4)
        filters.append(
            f"[{i + 1}:v]scale=w=iw*{scale}:h=-2,format=rgba,"
            f"overlay=x='{x}':y='{y}':enable='between(t,{start},{end})'[ov{i}]")
        prev_label = f"[ov{i}]"

    if not filters:
        return None
    cmd += ["-filter_complex", ";".join(filters),
            "-map", prev_label, "-c:a", "copy",
            "-movflags", "+faststart", out_path]
    proc = run_cmd(cmd, timeout=3600)
    if proc.returncode != 0:
        log(f"B-roll overlay failed: {proc.stderr[-500:]}")
        return None
    log(f"B-roll layered -> {out_path}")
    return out_path
