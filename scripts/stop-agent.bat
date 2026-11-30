@echo off
REM ==========================================================================
REM  Video Editing Agent — STOP
REM  Stops the Ollama server (the long-running service behind the agent).
REM  Your rendered files and workspace data are NOT touched.
REM ==========================================================================

echo [videoagent] Stopping Ollama server...
taskkill /IM ollama.exe /F >nul 2>&1
if errorlevel 1 (
    echo [videoagent] Ollama was not running — nothing to stop.
) else (
    echo [videoagent] Ollama server stopped.
)
echo [videoagent] Workspace files on G are safe. Re-run Start when you want to work again.
echo.
exit
