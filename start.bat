@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem ==========================================================================
rem  Customs Command (Smart Customs and Border Informatics) - one-click launcher
rem
rem  First run : finds 64-bit Python 3.10+ (installs Python 3.13 with winget if
rem              there is none), creates .venv, installs requirements.txt,
rem              builds the data snapshot, starts the dashboard, opens browser.
rem  Later runs: confirms the setup is intact and goes straight to launching.
rem
rem  This file only gets Python and .venv in place; everything after that is
rem  scripts\launcher.py (dependencies, data, port, server, health check).
rem
rem  Options   : start.bat --help
rem  Env vars  : CUSTOMS_PORT=9000            serve on another port
rem              CUSTOMS_NO_PAUSE=1           never wait for a key after an error
rem              CUSTOMS_NO_PYTHON_INSTALL=1  never install Python automatically
rem ==========================================================================
title Customs Command - Beitbridge

pushd "%~dp0" 2>nul
if errorlevel 1 goto :err_folder

rem --- options start.bat must handle itself (before any Python exists) -------
set "WANT_RESET="
set "WANT_HELP="
:scan_args
if "%~1"=="" goto :args_done
if /i "%~1"=="--reset" set "WANT_RESET=1"
if /i "%~1"=="--help" set "WANT_HELP=1"
if /i "%~1"=="-h" set "WANT_HELP=1"
if "%~1"=="/?" set "WANT_HELP=1"
shift
goto :scan_args
:args_done
if defined WANT_HELP goto :help

if not exist "requirements.txt" goto :err_project
if not exist "scripts\launcher.py" goto :err_project
if not exist "customs\api.py" goto :err_project
if not exist "logs" mkdir "logs" 2>nul

rem --- --reset: start over from scratch --------------------------------------
if not defined WANT_RESET goto :check_venv
echo.
echo [setup] --reset: removing the virtual environment and the built data...
if exist ".venv" rmdir /s /q ".venv" 2>nul
if exist ".venv" goto :err_locked
if exist "artifacts\snapshot.json" del /f /q "artifacts\snapshot.json" 2>nul

rem --- existing virtual environment still usable? -----------------------------
:check_venv
set "VPY=%CD%\.venv\Scripts\python.exe"
if not exist "%VPY%" goto :create_venv
"%VPY%" -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 goto :run
echo.
echo [setup] The existing .venv no longer works - Python was probably moved,
echo         upgraded or uninstalled. Rebuilding it.
rmdir /s /q ".venv" 2>nul
if exist ".venv" goto :err_locked

rem --- first run: find (or install) Python, create .venv ---------------------
:create_venv
echo.
echo [setup] First-time setup: looking for 64-bit Python 3.10 or newer...
call :find_python
if not defined PYEXE call :install_python
if not defined PYEXE goto :err_nopython
echo [setup] Using Python %PYVER%: %PYEXE%
echo [setup] Creating the virtual environment in .venv ...
"%PYEXE%" -m venv ".venv" > "logs\venv.log" 2>&1
if errorlevel 1 goto :err_venv
if not exist "%VPY%" goto :err_venv

rem --- hand over to the launcher -----------------------------------------------
:run
"%VPY%" "scripts\launcher.py" %*
set "RC=%ERRORLEVEL%"
goto :finish


rem ==========================================================================
rem  Python discovery
rem ==========================================================================
:find_python
set "PYEXE="
set "PYVER="
where py >nul 2>&1
if errorlevel 1 goto :find_python_on_path
for %%V in (3.13 3.12 3.11 3.10) do if not defined PYEXE call :probe py -%%V
:find_python_on_path
if not defined PYEXE call :probe python
if not defined PYEXE call :probe python3
if not defined PYEXE call :probe_dir "%LOCALAPPDATA%\Programs\Python"
if not defined PYEXE call :probe_dir "%ProgramFiles%"
exit /b 0

:probe_dir
for %%N in (Python313 Python312 Python311 Python310) do if not defined PYEXE if exist "%~1\%%N\python.exe" call :probe "%~1\%%N\python.exe"
exit /b 0

rem Runs the given Python command; accepts it if it is 64-bit and 3.10+.
rem Output goes through a temp file: safer than for /f quoting with arbitrary paths.
:probe
set "CAND="
set "PROBE_FILE=%TEMP%\customs-python-probe-%RANDOM%%RANDOM%.txt"
%* -c "import sys; ok = sys.version_info[:2] >= (3, 10) and sys.maxsize > 2**32; print(sys.executable + '|' + sys.version.split()[0] if ok else '')" > "%PROBE_FILE%" 2>nul
if errorlevel 1 goto :probe_done
set /p "CAND=" < "%PROBE_FILE%"
if not defined CAND goto :probe_done
for /f "tokens=1,2 delims=|" %%A in ("%CAND%") do (
    set "PYEXE=%%A"
    set "PYVER=%%B"
)
:probe_done
del /q "%PROBE_FILE%" 2>nul
exit /b 0

:install_python
if defined CUSTOMS_NO_PYTHON_INSTALL exit /b 0
where winget >nul 2>&1
if errorlevel 1 exit /b 0
echo.
echo [setup] No suitable Python found. Installing Python 3.13 for this user with winget.
echo         This is a one-time step and can take a few minutes.
winget install --id Python.Python.3.13 --exact --scope user --silent --accept-package-agreements --accept-source-agreements
echo [setup] winget finished - looking for the new Python...
call :probe_dir "%LOCALAPPDATA%\Programs\Python"
if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Launcher\py.exe" call :probe "%LOCALAPPDATA%\Programs\Python\Launcher\py.exe" -3.13
exit /b 0


rem ==========================================================================
rem  Help, errors and exit
rem ==========================================================================
:help
echo.
echo Usage: start.bat [options]
echo.
echo   (no options)     First run: set everything up, then launch.
echo                    Later runs: launch straight away.
echo   --port N         Serve on port N (default 8765, or set CUSTOMS_PORT).
echo   --no-browser     Do not open the dashboard in a browser.
echo   --rebuild-data   Retrain the models and rebuild the data snapshot.
echo   --reinstall      Force-reinstall all Python packages.
echo   --setup-only     Run setup/checks, then exit without starting the server.
echo   --reset          Delete .venv and the built data, then set up from scratch.
echo   --help           Show this help.
echo.
echo Logs are written to the logs\ folder next to this file.
set "RC=0"
goto :finish

:err_folder
echo [ERROR] Cannot open the folder that contains start.bat: "%~dp0"
set "RC=1"
goto :finish_no_popd

:err_project
call :banner "start.bat is not inside the Customs Command project folder"
echo  Expected requirements.txt, customs\ and scripts\launcher.py next to it.
echo.
echo  How to fix:
echo    1. Keep start.bat in the project's top folder, next to requirements.txt.
echo    2. Run it from there, or use a shortcut that points to it.
set "RC=1"
goto :finish

:err_nopython
call :banner "No 64-bit Python 3.10 or newer was found"
if defined CUSTOMS_NO_PYTHON_INSTALL echo  Automatic install is off because CUSTOMS_NO_PYTHON_INSTALL is set.
echo.
echo  How to fix:
echo    1. Install Python 3.13, 64-bit, from https://www.python.org/downloads/
echo       and tick "Add python.exe to PATH" in the installer,
echo       or run:  winget install --id Python.Python.3.13 --scope user
echo    2. Close this window, then double-click start.bat again.
set "RC=1"
goto :finish

:err_venv
call :banner "Could not create the virtual environment in .venv"
echo  Python output:
type "logs\venv.log" 2>nul
echo.
echo  How to fix:
echo    1. Make sure this folder is writable and the disk is not full.
echo    2. If antivirus software blocked python.exe, allow it and try again.
echo    3. Run start.bat --reset
if exist ".venv" rmdir /s /q ".venv" 2>nul
set "RC=1"
goto :finish

:err_locked
call :banner "Could not remove .venv - some of its files are in use"
echo  How to fix:
echo    1. Close any other Customs Command window, and stop the server with Ctrl+C.
echo    2. Close editors or terminals that use .venv, then run start.bat --reset again.
set "RC=1"
goto :finish

:banner
echo.
echo ========================================================================
echo  ERROR: %~1
echo ========================================================================
exit /b 0

:finish
popd
:finish_no_popd
if "%RC%"=="0" exit /b 0
if "%RC%"=="130" exit /b 130
call :maybe_pause
exit /b %RC%

rem Pause only when double-clicked (cmd /c), so the error stays readable;
rem when run from an open terminal the message is already on screen.
:maybe_pause
if defined CUSTOMS_NO_PAUSE exit /b 0
setlocal EnableDelayedExpansion
set "CMDLINE=!cmdcmdline!"
if /i "!CMDLINE:/c =!"=="!CMDLINE!" (
    endlocal
    exit /b 0
)
endlocal
echo.
echo Press any key to close this window...
pause >nul
exit /b 0
