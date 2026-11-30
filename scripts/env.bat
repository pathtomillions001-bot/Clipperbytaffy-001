@echo off
REM ==========================================================================
REM  Video Editing Agent — environment setup for external drive G
REM  Run this FIRST in every new terminal before using the agent.
REM  It isolates everything to G: (Python venv, ffmpeg, Ollama models,
REM  workspace, model caches) and touches NOTHING on your system disk.
REM ==========================================================================

REM --- Python on G (installed to G:\Python311) ---
set PYTHON_ROOT=G:\Python311

REM --- Project virtual environment on G ---
set VENV=G:\videoagent\venv

REM --- Project workspace (footage, outputs, analysis, trends, references) ---
set VIDEOAGENT_WORKSPACE=G:\videoagent\workspace

REM --- Ollama (app at G:\OllamaApp, models live under G:\OllamaModels) ---
set OLLAMA_MODELS=G:\OllamaModels
set OLLAMA_HOST=127.0.0.1:11434

REM --- Hugging Face / whisper model cache on G (keeps downloads off C:) ---
set HF_HOME=G:\huggingface

REM --- Put venv + ffmpeg + ollama on PATH for THIS session only ---
set PATH=%VENV%\Scripts;G:\ffmpeg\ffmpeg\ffmpeg-9.1-essentials_build\bin;G:\OllamaApp;%PATH%

echo.
echo [videoagent] Environment ready for drive G.
echo   Python:     %PYTHON_ROOT%
echo   Venv:       %VENV%
echo   Workspace:  %VIDEOAGENT_WORKSPACE%
echo   Ollama:     models=%OLLAMA_MODELS%
echo   FFmpeg:     G:\ffmpeg\ffmpeg\ffmpeg-9.1-essentials_build\bin
echo.
echo Next: activate the venv, then check the environment:
echo   call %VENV%\Scripts\activate.bat
echo   python -m videoagent doctor
echo.
