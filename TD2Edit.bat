@echo off
rem -----------------------------------------------------------------------
rem Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
rem -----------------------------------------------------------------------
rem TD2 Editor - tracks, scenery and cars for Test Drive II: The Duel (window via pywebview).
rem   TD2Edit.bat              open the editor
rem   TD2Edit.bat --browser    open it in the web browser instead of a window
rem Work on a copy of the game (for example work\vga\game made by TD2VGA.bat), not on the original.
setlocal
chcp 65001 >nul
cd /d "%~dp0"

rem Python: a private copy in python\ (if present) or the private environment .venv\ next to this file - never the
rem system Python's packages. Without them, offer to create .venv from any Python 3.11+ and install there.
set "PY="
set "PYANY="
for %%P in (python\python.exe .venv\Scripts\python.exe) do if not defined PY call :trypy %%P
if not defined PY for %%P in (python "py -3" "py -3.13" "py -3.12" "py -3.11") do if not defined PYANY call :trybase %%P
if not defined PY if not defined PYANY (
    echo Python 3.11+ not found. Install it from https://www.python.org/downloads/ ^(tick "Add python.exe to PATH"^).
    pause
    exit /b 1
)
rem an existing .venv from an older Python (e.g. "python -m venv" with 3.10) or a broken one is made again
set "OLDVENV="
if not defined PY if exist ".venv\Scripts\python.exe" call :oldvenv
if defined OLDVENV (
    echo The folder .venv next to this file was made with Python older than 3.11 or does not work.
    echo It will be deleted and made again with: %PYANY%
)
if not defined PY (
    echo The Python packages are not installed yet. They go into a private folder .venv next to this
    echo file ^(about 150 MB, needs internet^); your system Python is not changed.
    choice /c YN /m "Create .venv and install them now"
    if errorlevel 2 exit /b 1
    if defined OLDVENV rmdir /s /q .venv
    if not exist ".venv\Scripts\python.exe" %PYANY% -m venv .venv
    if not exist ".venv\Scripts\python.exe" (
        echo Could not create .venv with: %PYANY% -m venv .venv
        pause
        exit /b 1
    )
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Installing the packages failed - see the messages above.
        pause
        exit /b 1
    )
    set "PY=.venv\Scripts\python.exe"
)
%PY% -m td2edit %*
if errorlevel 1 pause
exit /b 0

:trypy
if not exist "%~1" exit /b 0
"%~1" -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul || exit /b 0
"%~1" -c "import numpy, scipy, PIL, fastapi, uvicorn" >nul 2>nul && set "PY=%~1"
exit /b 0

:oldvenv
".venv\Scripts\python.exe" -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul || set "OLDVENV=1"
exit /b 0

:trybase
%~1 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul && set "PYANY=%~1"
exit /b 0
