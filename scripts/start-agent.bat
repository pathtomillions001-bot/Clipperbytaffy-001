@echo off
REM ==========================================================================
REM  Video Editing Agent — START
REM  Sets up the environment on drive G, starts Ollama if needed,
REM  and opens a ready-to-use terminal in the repo folder.
REM ==========================================================================

cd /d G:\videoagent\repo

REM --- Set environment (drive G isolation) ---
set PYTHON_ROOT=G:\Python311
set VENV=G:\videoagent\venv
set VIDEOAGENT_WORKSPACE=G:\videoagent\workspace
set OLLAMA_MODELS=G:\OllamaModels
set OLLAMA_HOST=127.0.0.1:11434
set HF_HOME=G:\huggingface
set PATH=%VENV%\Scripts;G:\ffmpeg\ffmpeg\ffmpeg-9.1-essentials_build\bin;G:\OllamaApp;%PATH%

REM --- Start Ollama server if it is not running ---
ollama list >nul 2>&1
if errorlevel 1 (
    echo [videoagent] Starting Ollama server...
    start "Ollama" "G:\OllamaApp\ollama.exe" serve
    timeout /t 5 /nobreak >nul
)

echo [videoagent] Environment ready. Terminal is open and ready for commands.
echo   Try: python -m videoagent doctor
echo        python -m videoagent run "https://www.youtube.com/watch?v=..." --mode shorts
echo.

REM --- Open a persistent terminal (cmd /k keeps it open after commands) ---
start "VideoAgent" cmd /k "cd /d G:\videoagent\repo && set PATH=%VENV%\Scripts;G:\ffmpeg\ffmpeg\ffmpeg-9.1-essentials_build\bin;G:\OllamaApp;%%PATH%% && set OLLAMA_MODELS=G:\OllamaModels && set HF_HOME=G:\huggingface && set VIDEOAGENT_WORKSPACE=G:\videoagent\workspace && call %VENV%\Scripts\activate.bat && echo READY - type your videoagent command here"

exit
