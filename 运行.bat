@echo off
rem Launch the PikPak 720p GUI v2.0 (prefers local .venv).
cd /d "%~dp0"
set "PY="
if defined PIKPAK_PY if exist "%PIKPAK_PY%" set "PY=%PIKPAK_PY%"
if not defined PY if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python314\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python314\python.exe"
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY for /f "delims=" %%I in ('where python 2^>nul') do if not defined PY set "PY=%%I"
if not defined PY (
  echo [ERROR] Python not found. Install Python 3.10+ and run: pip install -e .
  pause
  exit /b 1
)
set "PYTHONIOENCODING=utf-8"
"%PY%" main.py %*
if errorlevel 1 pause
