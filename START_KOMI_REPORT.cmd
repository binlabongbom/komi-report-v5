@echo off
setlocal EnableExtensions DisableDelayedExpansion

pushd "%~dp0" >nul || (
  echo Cannot open the KOMI Report V5.3 project folder.
  exit /b 1
)

set "PROJECT_ROOT=%CD%"
set "SOURCE_ROOT=%PROJECT_ROOT%\source"
set "RUNTIME_ROOT=%LOCALAPPDATA%\KOMI Report V5.3\runtime-windows"
set "PYTHON_BIN=%RUNTIME_ROOT%\Scripts\python.exe"
set "STAMP_FILE=%RUNTIME_ROOT%\.komi-dependencies.sha256"
set "LAUNCH_MODE=%~1"
if "%LAUNCH_MODE%"=="" set "LAUNCH_MODE=desktop"
if /i not "%LAUNCH_MODE%"=="desktop" if /i not "%LAUNCH_MODE%"=="doctor" if /i not "%LAUNCH_MODE%"=="lab" if /i not "%LAUNCH_MODE%"=="web" (
  echo Usage: START_KOMI_REPORT.cmd [desktop^|doctor^|lab^|web]
  popd
  exit /b 2
)

for %%F in (app.py pyproject.toml requirements.txt uv.lock tools\launch_doctor.py) do (
  if not exist "%SOURCE_ROOT%\%%F" goto :missing_source
)

set "PYTHON_TARGET=3.14"
if exist "%PROJECT_ROOT%\.python-version" (
  for /f "delims=" %%V in ('findstr /r /x "[0-9][0-9]*\.[0-9][0-9]*\.[0-9][0-9]*" ".python-version"') do set "PYTHON_TARGET=%%V"
)
rem Detect installed interpreters without asking Python Install Manager to download one.
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "PYTHONDONTWRITEBYTECODE=1"
set "KOMI_PROJECT_ROOT=%PROJECT_ROOT%"
set "KOMI_SOURCE_ROOT=%SOURCE_ROOT%"

set "DEPENDENCY_HASH="
for /f "usebackq delims=" %%H in (`powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $files='pyproject.toml','uv.lock','requirements.txt'; $sha=[Security.Cryptography.SHA256]::Create(); $hashes=foreach($file in $files){[BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes([IO.Path]::Combine($env:SOURCE_ROOT,$file)))).Replace('-','')}; $bytes=[Text.Encoding]::UTF8.GetBytes(($hashes -join '')); [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-','').ToLowerInvariant()"`) do set "DEPENDENCY_HASH=%%H"
if not defined DEPENDENCY_HASH goto :runtime_error

call :prepare_runtime
if errorlevel 1 goto :runtime_error

set "DOCTOR_MODE=%LAUNCH_MODE%"
if /i "%LAUNCH_MODE%"=="lab" set "DOCTOR_MODE=desktop"
if /i "%LAUNCH_MODE%"=="web" set "DOCTOR_MODE=desktop"
"%PYTHON_BIN%" "%SOURCE_ROOT%\tools\launch_doctor.py" "%DOCTOR_MODE%" || goto :source_error
if /i "%LAUNCH_MODE%"=="doctor" (
  popd
  exit /b 0
)

cd /d "%SOURCE_ROOT%" || goto :source_error
if /i "%LAUNCH_MODE%"=="lab" (
  "%PYTHON_BIN%" "%SOURCE_ROOT%\tools\setup_lab.py"
) else if /i "%LAUNCH_MODE%"=="web" (
  "%PYTHON_BIN%" "%SOURCE_ROOT%\app.py" --open-web
) else (
  "%PYTHON_BIN%" "%SOURCE_ROOT%\app.py"
)
set "APP_EXIT=%ERRORLEVEL%"
popd
exit /b %APP_EXIT%

:prepare_runtime
call :runtime_usable
if errorlevel 1 goto :create_runtime
set "INSTALLED_HASH="
if exist "%STAMP_FILE%" set /p INSTALLED_HASH=<"%STAMP_FILE%"
if /i "%DEPENDENCY_HASH%"=="%INSTALLED_HASH%" exit /b 0
set "SYNC_PYTHON=%PYTHON_BIN%"
goto :sync_dependencies

:create_runtime
set "BASE_PYTHON="
where uv >nul 2>nul
if not errorlevel 1 goto :create_with_uv

rem Read sys.executable from a real run, not the presence of a Windows alias.
set "CHECK_PYTHON=import sys, venv, ensurepip; print(sys.executable) if sys.version_info >= (3, 11, 5) else sys.exit(1)"
where py >nul 2>nul
if not errorlevel 1 (
  for /f "delims=" %%P in ('py -3 -I -c "%CHECK_PYTHON%" 2^>nul') do if exist "%%P" set "BASE_PYTHON=%%P"
)
if not defined BASE_PYTHON (
  for /f "delims=" %%P in ('python -I -c "%CHECK_PYTHON%" 2^>nul') do if exist "%%P" set "BASE_PYTHON=%%P"
)
if not defined BASE_PYTHON (
  echo KOMI Report V5.3 needs a working Python 3.11.5 or newer.
  echo Install Python %PYTHON_TARGET% with: py install %PYTHON_TARGET%
  echo Then run START_KOMI_REPORT.cmd again.
  exit /b 1
)
call :archive_unusable_runtime || exit /b 1
echo Creating the V5.3 runtime using "%BASE_PYTHON%"...
"%BASE_PYTHON%" -I -m venv "%RUNTIME_ROOT%" || exit /b 1
set "SYNC_PYTHON=%PYTHON_BIN%"
goto :sync_dependencies

:create_with_uv
call :archive_unusable_runtime || exit /b 1
set "SYNC_PYTHON=%PYTHON_TARGET%"
goto :sync_dependencies

:archive_unusable_runtime
if not exist "%RUNTIME_ROOT%" exit /b 0
rem Keep the unusable V5.3 cache for inspection. Create the replacement at its final path.
set "ARCHIVE_NAME=runtime-windows.unusable-%RANDOM%-%RANDOM%"
ren "%RUNTIME_ROOT%" "%ARCHIVE_NAME%" || exit /b 1
echo Previous V5.3 runtime saved as "%ARCHIVE_NAME%".
exit /b 0

:sync_dependencies
echo Preparing the Windows runtime outside the source tree...
where uv >nul 2>nul
if not errorlevel 1 (
  set "UV_PROJECT_ENVIRONMENT=%RUNTIME_ROOT%"
  uv sync --project "%SOURCE_ROOT%" --python "%SYNC_PYTHON%" --no-dev --locked || exit /b 1
) else (
  "%PYTHON_BIN%" -I -m pip --version >nul 2>nul || (
    "%PYTHON_BIN%" -I -m ensurepip --upgrade || exit /b 1
  )
  "%PYTHON_BIN%" -I -m pip install --disable-pip-version-check -r "%SOURCE_ROOT%\requirements.txt" || exit /b 1
)
call :runtime_usable || exit /b 1
>"%STAMP_FILE%" echo %DEPENDENCY_HASH%
if errorlevel 1 exit /b 1
exit /b 0

:runtime_usable
if not exist "%PYTHON_BIN%" exit /b 1
"%PYTHON_BIN%" -I -c "import sys, ssl; sys.exit(not (sys.version_info >= (3, 11, 5) and sys.prefix != sys.base_prefix))" >nul 2>nul
exit /b %ERRORLEVEL%

:missing_source
echo KOMI Report V5.3 source files are missing from:
echo "%SOURCE_ROOT%"
echo Put this launcher in the project folder, next to the source folder.
goto :failed

:source_error
echo The KOMI Report V5.3 source is incomplete or unavailable.
goto :failed

:runtime_error
echo Unable to prepare the local KOMI Report V5.3 runtime.
echo Runtime folder: "%RUNTIME_ROOT%"

:failed
if /i not "%LAUNCH_MODE%"=="doctor" pause
popd
exit /b 1
