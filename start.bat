@echo off
rem Start MediaVault. The first run creates a venv and installs the app into it.
rem shortcut: dependencies are installed once; after a dependency change, delete the venv.
cd /d "%~dp0"
rem The venv lives outside the project: Windows may forbid programs inside
rem Documents to write files, so its Python could not save the library.
set "VENV=%LOCALAPPDATA%\MediaVault\venv"
if not exist "%VENV%\.installed" (
    echo Erster Start: richte die Python-Umgebung ein ...
    py -3 -m venv "%VENV%" || python -m venv "%VENV%" || goto :error
    "%VENV%\Scripts\python.exe" -m pip install -e . || goto :error
    type nul > "%VENV%\.installed"
)
rem pythonw starts the app without a console window.
start "" "%VENV%\Scripts\pythonw.exe" -m mediavault
exit /b 0

:error
echo Einrichtung fehlgeschlagen. Ist Python 3.10 oder neuer installiert?
pause
exit /b 1
