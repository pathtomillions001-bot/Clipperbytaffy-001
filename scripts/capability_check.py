#!/usr/bin/env python3
"""
Video Editing Agent — Hardware & Environment Capability Check
=============================================================
Run this ON YOUR LAPTOP to see if your machine + external hard drive can
handle the local video-editing agent build.

    python3 scripts/capability_check.py

Optionally test a specific external drive's read/write speed:

    python3 scripts/capability_check.py /Volumes/MyDrive   # macOS/Linux
    python3 scripts/capability_check.py D:                # Windows

No third-party dependencies. Python 3.8+ stdlib only.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def run(cmd, timeout=15):
    """Run a command, return (ok, output). Never raises."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode == 0, (p.stdout or "") + (p.stderr or "")
    except Exception:
        return False, ""


def gpu_info():
    """Best-effort GPU + VRAM detection (NVIDIA, AMD, Apple Silicon, intel)."""
    info = {"name": None, "vram_mb": None, "vendor": None}

    # --- NVIDIA ---
    ok, out = run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version",
                   "--format=csv,noheader,nounits"])
    if ok and out.strip():
        lines = [l.strip() for l in out.strip().splitlines() if l.strip()]
        name, vram, drv = lines[0].split(",")
        info["name"] = name.strip()
        info["vram_mb"] = int(vram.strip())
        info["vendor"] = "NVIDIA"
        info["driver"] = drv.strip()
        return info

    # --- AMD (Linux) ---
    if sys.platform.startswith("linux"):
        ok, out = run(["lspci"])
        if ok and "amd" in out.lower() and ("vga" in out.lower() or "3d" in out.lower()):
            for line in out.splitlines():
                if re.search(r"vga|3d controller", line, re.I) and "amd" in line.lower():
                    info["name"] = line.split(":")[-1].strip()
                    info["vendor"] = "AMD"
                    break
        ok, out = run(["rocminfo"])
        if ok:
            m = re.search(r"Size:?\s*(\d+)\s*MB", out)
            if m and not info["vram_mb"]:
                info["vram_mb"] = int(m.group(1))

    # --- Apple Silicon ---
    if sys.platform == "darwin":
        ok, out = run(["system_profiler", "SPDisplaysDataType"])
        if ok:
            m = re.search(r"Chipset Model:\s*(.+)", out)
            if m:
                info["name"] = m.group(1).strip()
                info["vendor"] = "Apple"
                info["vram_mb"] = None  # unified memory, reported via RAM
                # unified memory shares system RAM
                return info

    # --- Windows ---
    if os.name == "nt":
        ok, out = run(["wmic", "path", "win32_VideoController", "get", "Name,AdapterRAM"])
        if not ok:
            ok, out = run(["powershell", "-Command",
                           "Get-WmiObject Win32_VideoController | Select-Object Name,AdapterRAM"])
        if ok and out.strip():
            for line in out.splitlines():
                if re.search(r"(NVIDIA|AMD|Radeon|Intel|Apple|M1|M2|M3|M4)", line, re.I):
                    m = re.search(r"([\d.]+)\s*([TG]?B)?", line)
                    parts = line.split()
                    if len(parts) >= 2:
                        info["name"] = parts[0].strip()
                        vram_str = parts[1].strip()
                        if vram_str.endswith("GB"):
                            info["vram_mb"] = int(float(vram_str[:-2]) * 1024)
                        elif vram_str.endswith("TB"):
                            info["vram_mb"] = int(float(vram_str[:-2]) * 1024 * 1024)
                        elif re.match(r"^\d+$", vram_str):
                            info["vram_mb"] = int(vram_str) // (1024 * 1024)
                        break
            info["vendor"] = "unknown"

    return info


def ram_info():
    """Total system RAM in GB."""
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemTotal"):
                        return int(line.split()[1]) / 1024 / 1024
        except Exception:
            pass
    if sys.platform == "darwin":
        ok, out = run(["sysctl", "-n", "hw.memsize"])
        if ok and out.strip().isdigit():
            return int(out.strip()) / 1024 ** 3
    if os.name == "nt":
        ok, out = run(["powershell", "-Command", "(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory"])
        if ok and out.strip().isdigit():
            return int(out.strip()) / 1024 ** 3
    return None


def cpu_info():
    if sys.platform.startswith("linux"):
        ok, out = run(["lscpu"])
        if ok:
            m = re.search(r"Model name:\s*(.+)", out)
            cores = re.search(r"^CPU\(s\):\s*(\d+)", out, re.M)
            arch = re.search(r"Architecture:\s*(.+)", out)
            return {
                "name": m.group(1).strip() if m else "unknown",
                "cores": int(cores.group(1)) if cores else None,
                "arch": arch.group(1).strip() if arch else None,
            }
    if sys.platform == "darwin":
        ok, out = run(["sysctl", "-n", "machdep.cpu.brand_string"])
        ok2, out2 = run(["sysctl", "-n", "hw.ncpu"])
        return {"name": out.strip() if ok else "unknown",
                "cores": int(out2.strip()) if ok2 and out2.strip().isdigit() else None,
                "arch": "arm64" if sys.platform == "darwin" else None}
    if os.name == "nt":
        ok, out = run(["powershell", "-Command",
                       "(Get-CimInstance Win32_Processor).Name; (Get-CimInstance Win32_Processor).NumberOfCores"])
        lines = [l.strip() for l in out.splitlines() if l.strip()]
        return {"name": lines[0] if lines else "unknown",
                "cores": int(lines[1]) if len(lines) > 1 and lines[1].isdigit() else None,
                "arch": None}
    return {"name": "unknown", "cores": None, "arch": None}


def disk_info(path=None):
    """Disk type + free space for a given path (or system disk)."""
    if os.name == "nt":
        import string as _string
        drives = [d + os.sep for d in _string.ascii_uppercase if os.path.exists(d + ":\\")]
        path = path or (drives[0] if drives else os.getcwd())
    else:
        path = path or "/"
    result = {"path": path, "exists": os.path.exists(path), "free_gb": None,
              "total_gb": None, "type": None}
    if not result["exists"]:
        return result
    try:
        usage = shutil.disk_usage(path)
        result["free_gb"] = round(usage.free / 1024 ** 3, 1)
        result["total_gb"] = round(usage.total / 1024 ** 3, 1)
    except Exception:
        pass

    # Disk type heuristic
    if sys.platform.startswith("linux"):
        ok, out = run(["lsblk", "-o", "NAME,ROTA,TYPE", "-n"])
        if ok:
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0] in path or (len(parts) >= 3 and "disk" in parts):
                    rota = parts[1] == "1"
                    result["type"] = "HDD (rotating)" if rota else "SSD/Flash"
                    break
        if not result["type"]:
            # fallback: test filesystem mount
            ok, out = run(["findmnt", "-n", "-o", "SOURCE,FSTYPE", path])
            result["type"] = "unknown" if not ok else out.strip().splitlines()[0]
    elif sys.platform == "darwin":
        ok, out = run(["diskutil", "info", path])
        if ok:
            m = re.search(r"Solid State|SSD", out, re.I)
            result["type"] = "SSD/Flash" if m else "HDD (rotating)"
    else:
        result["type"] = "unknown (Windows: assume SSD unless told otherwise)"
    return result


def speed_test(path, size_mb=200):
    """Quick sequential write + read test. Safe: small temp file, cleaned up."""
    if not os.path.exists(path):
        return None
    tmp = os.path.join(path, f".agentspeed_test_{int(time.time())}.tmp")
    result = {"write_mb_s": None, "read_mb_s": None}
    try:
        t0 = time.time()
        with open(tmp, "wb") as f:
            f.write(os.urandom(1024 * 1024))
            for _ in range(size_mb):
                f.write(os.urandom(1024 * 1024))
        result["write_mb_s"] = round(size_mb / (time.time() - t0), 1)

        t0 = time.time()
        with open(tmp, "rb") as f:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
        result["read_mb_s"] = round(size_mb / (time.time() - t0), 1)
    except Exception as e:
        result["error"] = str(e)
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass
    return result


def tool_check():
    tools = {}
    for name, cmd in [("ffmpeg", ["ffmpeg", "-version"]),
                      ("ffprobe", ["ffprobe", "-version"]),
                      ("ollama", ["ollama", "--version"]),
                      ("python3", [sys.executable, "--version"]),
                      ("git", ["git", "--version"])]:
        ok, out = run(cmd)
        tools[name] = ok
    return tools


def ollama_models():
    """Query Ollama for installed models (works if daemon is running)."""
    ok, out = run(["curl", "-s", "--max-time", "5", "http://localhost:11434/api/tags"])
    if not ok:
        return None
    try:
        import json
        data = json.loads(out)
        return [m.get("name", "?") for m in data.get("models", [])]
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    print("=" * 64)
    print("  VIDEO EDITING AGENT — HARDWARE / ENVIRONMENT CHECK")
    print("=" * 64)

    print("\n[1] CPU")
    cpu = cpu_info()
    print(f"    Model:   {cpu['name']}")
    print(f"    Cores:   {cpu['cores'] or '?'}")
    print(f"    Arch:    {cpu['arch'] or '?'}")

    print("\n[2] Memory (RAM)")
    ram = ram_info()
    print(f"    Total RAM: {ram:.1f} GB" if ram else "    RAM: unknown")

    print("\n[3] GPU")
    gpu = gpu_info()
    if gpu["name"]:
        vram = f"{gpu['vram_mb']} MB VRAM" if gpu["vram_mb"] else "VRAM shared with system RAM"
        print(f"    {gpu['name']}")
        print(f"    {vram}  (vendor: {gpu['vendor']})")
        if gpu.get("driver"):
            print(f"    Driver: {gpu['driver']}")
    else:
        print("    NO DETECTED GPU (CPU-only build only)")

    print("\n[4] Disks")
    target = sys.argv[1] if len(sys.argv) > 1 else None
    if target:
        print(f"    External drive under test: {target}")
        d = disk_info(target)
        print(f"    Free: {d['free_gb']} GB / Total: {d['total_gb']} GB  Type: {d['type']}")
        s = speed_test(target)
        if s and s.get("write_mb_s") is not None:
            print(f"    Speed test (200MB): write {s['write_mb_s']} MB/s, read {s['read_mb_s']} MB/s")
        else:
            print(f"    Speed test: could not run ({s.get('error') if s else 'path issue'})")
    else:
        print("    (pass a drive path as argument to test it, e.g. ./capability_check.py /Volumes/MyDrive)")
    d = disk_info()
    print(f"    System disk: {d['path']}  free: {d['free_gb']} GB  type: {d['type']}")

    print("\n[5] Required tools")
    tools = tool_check()
    for name, present in tools.items():
        print(f"    {'OK ' if present else 'MISSING'} {name}")

    print("\n[6] Ollama")
    models = ollama_models()
    if models is None:
        print("    Ollama daemon NOT reachable (start it with `ollama serve`, then `ollama pull qwen3-vl`)")
    elif not models:
        print("    Ollama running, but NO models installed yet (pull qwen3-vl / qwen3)")
    else:
        print(f"    Ollama running with {len(models)} model(s):")
        for m in models:
            print(f"      - {m}")
        vlm = [m for m in models if re.search(r"vl|vision", m, re.I)]
        llm = [m for m in models if not re.search(r"vl|vision", m, re.I)]
        print(f"      Vision model: {vlm[0] if vlm else 'NONE (need qwen3-vl / qwen2.5vl)'}")
        print(f"      Text model:   {llm[0] if llm else 'NONE (need qwen3 / qwen2.5)'}")

    # ---------------------------------------------------------------------
    # Verdict
    # ---------------------------------------------------------------------
    print("\n" + "=" * 64)
    print("  VERDICT")
    print("=" * 64)
    vram_mb = gpu.get("vram_mb") or 0
    ram_gb = ram or 0

    reasons = []
    if vram_mb >= 16384:
        tier = "FULL STACK — Phase 1-4 buildable (VLM + ComfyUI b-roll + everything)"
    elif vram_mb >= 8192:
        tier = "MID — Phase 1-3 buildable; b-roll possible but slow/tight"
    elif vram_mb >= 4000:
        tier = "LEAN — Phase 1-3 buildable; no AI b-roll generation"
    elif vram_mb > 0:
        tier = "LIMITED — small models only; transcription/analysis OK, no b-roll"
    else:
        tier = "CPU-ONLY — transcription + analysis possible, extremely slow; not recommended"

    print(f"    Tier: {tier}")

    if ram_gb < 16:
        reasons.append("RAM < 16 GB — upgrade to 32 GB for video work (minimum 16)")
    elif ram_gb < 32:
        reasons.append("RAM 16-32 GB — OK for lean build; 32+ recommended for full stack")
    else:
        print("    RAM: adequate for full stack")

    if not tools.get("ffmpeg"):
        reasons.append("ffmpeg MISSING — required (install via your OS package manager / gyan.dev)")
    if not tools.get("ollama"):
        reasons.append("ollama MISSING — required (install from ollama.com)")
    if not tools.get("ffprobe"):
        reasons.append("ffprobe MISSING — comes with the ffmpeg install")

    # disk speed guidance
    ext = None
    if len(sys.argv) > 1:
        s = speed_test(sys.argv[1])
        ext = s
    if ext and ext.get("write_mb_s"):
        w = ext["write_mb_s"]
        if w < 100:
            reasons.append(f"External drive write speed {w} MB/s is slow (HDD-like) — use an SSD "
                           "for models and working files")
        else:
            print(f"    External drive speed: adequate ({w} MB/s write)")
    else:
        reasons.append("Run with an external drive path argument to verify its speed "
                       "(e.g. python3 capability_check.py /path/to/drive)")

    if reasons:
        print("\n    Action items:")
        for r in reasons:
            print(f"      * {r}")
    else:
        print("\n    No blocking issues detected. You can approve the build plan.")

    print()
    print("    Model storage budget on the drive: ~100 GB+ for the full stack "
          "(VLM ~8GB, LLM ~25GB, whisper ~4GB, b-roll models ~30GB, headroom)")
    print("=" * 64)


if __name__ == "__main__":
    main()
