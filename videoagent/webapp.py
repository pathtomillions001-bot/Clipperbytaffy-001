"""
Minimal local web UI for the agent.

Endpoints:
    POST /api/jobs           {"source": "<file path or URL>"}   -> job id
    GET  /api/jobs           -> list of jobs
    GET  /api/jobs/{id}      -> job status (step, progress, results)
    GET  /api/jobs/{id}/download/{filename}  -> download a rendered file
    GET  /                    -> simple HTML dashboard

The web server binds to 127.0.0.1 by default (local host only). It is a
thin wrapper around the CLI pipeline; heavy work runs in a background thread.
"""
from __future__ import annotations

import threading
import uuid

from .config import load_config, workspace_paths
from .utils import log


def create_app(cfg: dict):
    try:
        from fastapi import FastAPI, File, Form, HTTPException, UploadFile
        from fastapi.responses import FileResponse, HTMLResponse
    except ImportError as e:
        raise RuntimeError(
            "webapp requires fastapi: pip install fastapi uvicorn") from e

    app = FastAPI(title="Video Editing Agent")
    workspace = workspace_paths(cfg)

    jobs: dict[str, dict] = {}
    lock = threading.Lock()

    def _run_job(job_id: str, source: str) -> None:
        job = jobs[job_id]
        try:
            job["step"] = "ingest"
            from .ingest import ingest_source
            video = ingest_source(source, workspace)
            job["video"] = video

            job["step"] = "analyze"
            from .analyze import run_analysis
            analysis = run_analysis(video, cfg, workspace)
            job["analysis_summary"] = {
                "segments": len(analysis["transcript"]["segments"]),
                "scenes": len(analysis["scenes"]),
            }

            job["step"] = "plan"
            from .plan import build_edl
            mode = job.get("mode", "shorts")
            context: dict = {}
            if job.get("trend"):
                from .trend import load_trend_profile
                trend = load_trend_profile(job["trend"], workspace)
                if trend:
                    context["trend"] = trend
            if job.get("refs"):
                from .reference import reference_style_profile
                ref_profile = reference_style_profile(workspace)
                if ref_profile:
                    context["reference"] = ref_profile
            edl = build_edl(analysis, mode, cfg, context)

            job["step"] = "render"
            if mode == "shorts":
                from .render import render_shorts
                result = render_shorts(edl, analysis, cfg, workspace)
                job["results"] = result["clips"]
                if result["compilation"]:
                    job["results"].append(result["compilation"])
            else:
                from .render import render_full
                path = render_full(edl, analysis, cfg, workspace)
                job["results"] = [path]

            job["status"] = "done"
            job["step"] = "done"
        except Exception as e:
            job["status"] = "error"
            job["error"] = str(e)
            log(f"Job {job_id} failed: {e}")

    @app.post("/api/jobs")
    def create_job(payload: dict):
        source = (payload or {}).get("source", "").strip()
        if not source:
            raise HTTPException(400, "source required")
        mode = (payload or {}).get("mode", "shorts")
        job_id = uuid.uuid4().hex[:12]
        with lock:
            jobs[job_id] = {"id": job_id, "status": "queued", "step": "queued",
                            "source": source, "mode": mode,
                            "trend": (payload or {}).get("trend") or None,
                            "refs": bool((payload or {}).get("refs")),
                            "results": []}
        threading.Thread(target=_run_job, args=(job_id, source), daemon=True).start()
        return {"job_id": job_id}

    @app.get("/api/jobs")
    def list_jobs():
        with lock:
            return list(jobs.values())

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        with lock:
            job = jobs.get(job_id)
        if not job:
            raise HTTPException(404, "job not found")
        return job

    @app.get("/api/jobs/{job_id}/download/{filename}")
    def download(job_id: str, filename: str):
        with lock:
            job = jobs.get(job_id)
        if not job:
            raise HTTPException(404, "job not found")
        for path in job.get("results", []):
            if path.endswith(filename) or path.split("/")[-1] == filename:
                return FileResponse(path, filename=filename)
        raise HTTPException(404, "file not found")

    @app.get("/", response_class=HTMLResponse)
    def index():
        return HTMLResponse(_INDEX_HTML)

    return app


_INDEX_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Video Editing Agent</title>
<style>
body{font-family:system-ui;max-width:720px;margin:2rem auto;padding:0 1rem}
input,select,button{font-size:1rem;padding:.5rem;margin:.3rem}
#jobs{margin-top:1.5rem} .card{border:1px solid #ddd;border-radius:8px;
padding:.7rem;margin:.5rem 0} .ok{color:#0a0} .err{color:#c00}
</style></head><body>
<h1>Local Video Editing Agent</h1>
<p>Paste a YouTube/Dropbox/file URL or a local path, pick a mode, and run.</p>
<input id="src" size="60" placeholder="https://youtube.com/watch?v=... or /path/to/video.mp4">
<select id="mode"><option value="shorts">Short clips</option>
<option value="full">Full edited video</option></select>
<button onclick="run()">Run pipeline</button>
<div id="jobs"></div>
<script>
async function run(){
  const r = await fetch('/api/jobs',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({source:document.getElementById('src').value,
      mode:document.getElementById('mode').value})});
  const j = await r.json(); poll(j.job_id);
}
async function poll(id){
  const el = document.getElementById('jobs');
  const t = setInterval(async ()=>{
    const r = await fetch('/api/jobs/'+id); const j = await r.json();
    el.innerHTML = '<div class="card"><b>Job '+id+'</b> — '+j.step+' ['+j.status+']'
      + (j.error?'<div class="err">'+j.error+'</div>':'')
      + (j.results&&j.results.length?('<ul>'+j.results.map(f=>
        '<li><a href="/api/jobs/'+id+'/download/'+f.split('/').pop()+'">'
        +f.split('/').pop()+'</a></li>').join('')+'</ul>'):'')+'</div>';
    if(j.status==='done'||j.status==='error') clearInterval(t);
  },1500);
}
</script></body></html>"""
