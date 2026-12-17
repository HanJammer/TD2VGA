@echo off
rem -----------------------------------------------------------------------
rem Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
rem -----------------------------------------------------------------------
rem TD2VGA - builds the VGA copy of Test Drive II: The Duel and runs it in DOSBox Staging.
rem   TD2VGA.bat          run the copy (builds it first if there is none yet)
rem   TD2VGA.bat build    build again, then run
rem   TD2VGA.bat speaker  PC speaker only (TD2VGA /S: no Sound Blaster, no AdLib)
rem   TD2VGA.bat ega      original TD2EGA.EXE from the same copy (for comparison)
rem   TD2VGA.bat build --etap CCC:4 --krotki    test options (see README)
rem Folders next to this file: game\  PC (DOS) game files, amiga\  Amiga disk images (.adf / .zip).
rem The copy is written to work\vga\game - the files in game\ are never changed.
rem Environment: DOSBOX = path to dosbox.exe, TD2_CYCLES = DOSBox cycles (default 3000).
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

if not defined DOSBOX if exist "%ProgramFiles%\DOSBox Staging\dosbox.exe" set "DOSBOX=%ProgramFiles%\DOSBox Staging\dosbox.exe"
if not defined DOSBOX if exist "%LOCALAPPDATA%\Programs\DOSBox Staging\dosbox.exe" set "DOSBOX=%LOCALAPPDATA%\Programs\DOSBox Staging\dosbox.exe"
if not defined DOSBOX for /f "delims=" %%D in ('where dosbox 2^>nul') do if not defined DOSBOX set "DOSBOX=%%D"
if not defined TD2_CYCLES set "TD2_CYCLES=3000"

set "MODE=%~1"
if /i "%MODE%"=="build" goto build
if /i "%MODE%"=="ega" goto run
if /i "%MODE%"=="speaker" goto run
if exist "work\vga\td2vga_dosbox.conf" goto run

:build
if /i "%MODE%"=="build" shift
%PY% -m td2edit.vga game --cycles %TD2_CYCLES% %1 %2 %3 %4 %5 %6
if errorlevel 1 (
    echo.
    echo Build failed - see the messages above.
    pause
    exit /b 1
)

:run
if not exist "work\vga\td2vga_dosbox.conf" (
    echo No game copy yet - run: TD2VGA.bat build
    pause
    exit /b 1
)
if not defined DOSBOX (
    echo.
    echo The game copy is ready in work\vga\game, but DOSBox Staging was not found.
    echo Install it from https://www.dosbox-staging.org/ or set DOSBOX to the path of dosbox.exe,
    echo then run TD2VGA.bat again. Config file: work\vga\td2vga_dosbox.conf
    pause
    exit /b 1
)
cd /d "%~dp0work\vga\game"
if /i "%MODE%"=="ega" (
    start "" "%DOSBOX%" -noprimaryconf -nolocalconf -conf "..\td2ega_dosbox.conf"
    exit /b 0
)
if /i "%MODE%"=="speaker" (
    start "" "%DOSBOX%" -noprimaryconf -nolocalconf -conf "..\td2vga_speaker_dosbox.conf"
    exit /b 0
)
start "" "%DOSBOX%" -noprimaryconf -nolocalconf -conf "..\td2vga_dosbox.conf"
exit /b 0

:trypy
if not exist "%~1" exit /b 0
"%~1" -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul || exit /b 0
"%~1" -c "import numpy, scipy, PIL" >nul 2>nul && set "PY=%~1"
exit /b 0

:oldvenv
".venv\Scripts\python.exe" -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul || set "OLDVENV=1"
exit /b 0

:trybase
%~1 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul && set "PYANY=%~1"
exit /b 0
