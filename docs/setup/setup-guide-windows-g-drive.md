# Setup Guide — Windows + External Drive G (everything on G, nothing on C)

This guide installs the **entire** Video Editing Agent stack on your external
hard drive `G:` — Python, the project, FFmpeg, Ollama models, ComfyUI, Manim,
and all workspace data — so your laptop's disk stays untouched.

Follow the steps **in order**, and verify each step before moving on. If a
step fails, stop and fix it before continuing.

> **⚠️ Read this first:**
> - **Confirm G is your external drive** — check the drive letter and free
>   space before doing anything. Do **not** format or initialize any drive.
> - **Speed warning:** if G is a spinning HDD (not an SSD), everything will
>   *work* but slowly. Run the pre-check below; if write speed is under
>   ~100 MB/s, expect slow model loading and rendering. A USB SSD is
>   strongly recommended for the model files.
> - We never modify the system PATH. Every path is explicit or provided by
>   `scripts\env.bat`, so nothing on C: changes.

---

## Step 0 — Pre-check (5 minutes, do not skip)

1. Plug in drive G and confirm it's the right one:
   - Open File Explorer → This PC → note G's label and free space.
   - You need **~150–200 GB free** for the full stack (models are the bulk).
2. Copy the repo's `scripts\capability_check.py` to your Desktop (or run from
   the repo after cloning) and test drive G's speed:
   ```bat
   python scripts\capability_check.py G:\
   ```
   - The output must show a **write speed ≥ 100 MB/s** for comfortable use.
   - If it's an HDD (50–100 MB/s), proceed but expect slower processing.

---

## Step 1 — Create the folder structure on G

```bat
mkdir G:\videoagent
mkdir G:\videoagent\workspace
mkdir G:\ffmpeg
mkdir G:\Ollama
mkdir G:\huggingface
```

---

## Step 2 — Install Python on G (not on C)

1. Download the **Python 3.11 or 3.12** installer from
   [python.org](https://www.python.org/downloads/windows/) (64-bit).
2. Run it with a custom target directory. Two ways:
   - **Silent (recommended):**
     ```bat
     python-3.12.x-amd64.exe InstallAllUsers=0 TargetDir=G:\Python311 PrependPath=0
     ```
   - **Or via the installer UI:** choose *Customize installation*, change the
     install location to `G:\Python311`, and **uncheck** "Add python.exe to PATH".
3. Verify:
   ```bat
   G:\Python311\python.exe --version
   ```

---

## Step 3 — Clone the repo to G

```bat
cd /d G:\videoagent
git clone https://github.com/pathtomillions001-bot/Clipperbytaffy-001.git repo
cd repo
```

---

## Step 4 — Create the project virtual environment on G

```bat
G:\Python311\python.exe -m venv G:\videoagent\venv
```

---

## Step 5 — Install project dependencies into the venv on G

```bat
call G:\videoagent\venv\Scripts\activate.bat
pip install -r requirements.txt
```

> **GPU note:** `audiocraft` (MusicGen) needs an NVIDIA GPU. If you have no
> NVIDIA card, it will still install but music generation will be skipped
> (you can still supply your own music files). `manim` (explainers) is **not**
> in `requirements.txt` — install it when you want explainers:
> ```bat
> pip install manim
> ```

---

## Step 6 — Install FFmpeg on G

1. Download the **ffmpeg-release-essentials** zip from
   [gyan.dev](https://www.gyan.dev/ffmpeg/builds/) (or BtbN's builds).
2. Extract the zip so the binaries land at `G:\ffmpeg\bin\`
   (e.g., extract contents into `G:\ffmpeg`).
3. Verify:
   ```bat
   G:\ffmpeg\bin\ffmpeg.exe -version
   G:\ffmpeg\bin\ffprobe.exe -version
   ```

---

## Step 7 — Install Ollama on G and pull the models

1. Download the **Windows (amd64) zip** from [ollama.com](https://ollama.com/download)
   (the standalone zip, not the installer).
2. Extract it to `G:\Ollama`.
3. **Start the Ollama server** in its own window (leave it running):
   ```bat
   G:\Ollama\ollama.exe serve
   ```
4. In a **new** terminal, set the model directory to G and pull the models:
   ```bat
   set OLLAMA_MODELS=G:\Ollama\models
   G:\Ollama\ollama.exe pull qwen3-vl
   G:\Ollama\ollama.exe pull qwen3
   G:\Ollama\ollama.exe pull nomic-embed-text
   ```
   - Model sizes: `qwen3-vl` ~5–8 GB, `qwen3` ~4–25 GB (choose a size that
     fits your VRAM), `nomic-embed-text` ~0.3 GB.
5. Verify:
   ```bat
   G:\Ollama\ollama.exe list
   ```

> **Tip:** to keep the Ollama server running and models on G permanently, set
> `OLLAMA_MODELS=G:\Ollama\models` as a **user environment variable**
> (System Properties → Environment Variables → User) or always run via
> `scripts\env.bat` (which sets it for the session).

---

## Step 8 — Configure the agent for drive G

1. Edit `config\config.yaml` in the repo and set:
   ```yaml
   workspace: G:/videoagent/workspace
   ```
   (All outputs, footage, trend profiles, and references will live under
   `G:\videoagent\workspace`.)
2. Create the environment helper (already in the repo) and run it before
   every session:
   ```bat
   scripts\env.bat
   ```
   This sets `VIDEOAGENT_WORKSPACE`, `OLLAMA_MODELS`, `HF_HOME` (so whisper
   model downloads also go to G), and puts the venv + ffmpeg on PATH **for
   that session only**.

---

## Step 9 — Verify the whole stack (doctor)

```bat
scripts\env.bat
call G:\videoagent\venv\Scripts\activate.bat
python -m videoagent doctor
```

Expected: `ffmpeg OK`, `ffprobe OK`, `ollama OK`, `faster-whisper OK`,
`opencv OK`, `pyscenedetect OK`. Missing items are listed with the exact
install command — fix only what's listed.

---

## Step 10 — Run a small end-to-end test (do this before any real job)

Use a **short** video (under 5 minutes) for the first test:

```bat
python -m videoagent run "https://youtu.be/<short-video-id>" --mode shorts
```

Or with a local file:

```bat
python -m videoagent run G:\videoagent\workspace\inbox\test.mp4 --mode shorts
```

Then check:
- `G:\videoagent\workspace\outputs\shorts\` contains rendered clips.
- `G:\videoagent\workspace\analysis\` contains the analysis JSON.

If it works, the core pipeline is live. Then test one advanced feature at a
time (see Step 11–13), fixing issues before moving on.

---

## Step 11 — Optional: ComfyUI (b-roll generation)

ComfyUI is the only component with its own separate Python environment.

```bat
git clone https://github.com/comfyanonymous/ComfyUI.git G:\ComfyUI
cd G:\ComfyUI
G:\Python311\python.exe -m venv venv
call venv\Scripts\activate.bat
pip install -r requirements.txt
```

1. Download the **Wan 2.2 TI2V-5B** model into `G:\ComfyUI\models\`.
2. Start ComfyUI:
   ```bat
   python main.py --listen 127.0.0.1 --port 8188
   ```
3. In the ComfyUI web UI, open your Wan2.2 text-to-video workflow and click
   **Export** → save the JSON into the repo's `workflows\` folder.
4. Point the config at it:
   ```yaml
   broll:
     enabled: true
     comfyui_url: http://127.0.0.1:8188
     workflow: G:/videoagent/repo/workflows/wan22_t2v.json
   ```
5. Test:
   ```bat
   python -m videoagent broll G:\videoagent\workspace\inbox\test.mp4
   ```

---

## Step 12 — Optional: Manim (explainers)

Already covered if you ran `pip install manim` in Step 5. Test:

```bat
python -m videoagent explainer "How AI video editing works" --points "transcribe,plan,render"
```

Manim needs FFmpeg (on G, already done) and no LaTeX for our text-based
scenes. Output lands in `G:\videoagent\workspace\explainers\`.

---

## Step 13 — Optional: TTS and music

- **TTS (narration):** `pip install kokoro` (best, Apache 2.0) — used
  automatically by `--narration` and explainers.
- **Music:** `pip install audiocraft` (MusicGen, GPU) or drop a royalty-free
  track into `G:\videoagent\workspace\` and pass it with `--music G:\...\track.mp3`.

---

## Safety rules (so nothing gets messed up)

1. **Never format or initialize G.** Double-check the drive letter before any
   destructive action.
2. **Never install to C:.** Use the explicit paths above; keep
   `PrependPath=0` / "Add to PATH" unchecked.
3. **Run `scripts\env.bat` first** in every new terminal. Don't manually edit
   system PATH.
4. **Keep Ollama's server window open** while processing; the agent talks to
   it on `127.0.0.1:11434`.
5. **Back up `config\config.yaml`** after you set it up (it's tiny, but it
   holds your choices).
6. **One change at a time:** if a render fails, re-run `doctor` to see what's
   missing, fix that item, then retry. Don't pile up changes.
7. **Large jobs:** start with short videos to validate, then run long ones.
   Long renders are safe to interrupt — outputs are written to disk.
8. **Keep the repo on G** — if you re-clone, re-apply the `config.yaml`
   changes.

---

## Quick reference — the exact sequence for a fresh session

```bat
1. Plug in drive G.
2. scripts\env.bat
3. call G:\videoagent\venv\Scripts\activate.bat
4. cd /d G:\videoagent\repo
5. python -m videoagent doctor        (all checks should pass)
6. python -m videoagent run "<video>" --mode shorts
```

That's it. When G is not plugged in, the agent simply won't run — that's
expected and safe.
