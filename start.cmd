@echo off
rem Double-click to start the app. The first start sets it up and takes a few minutes.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  py -3 -m venv .venv || goto :failed
  .venv\Scripts\python -m pip install -e . || goto :failed
)
.venv\Scripts\python -m ecu_loop.server %*
if errorlevel 1 goto :failed
exit /b
:failed
echo.
echo The app did not start. The message above says why.
pause
