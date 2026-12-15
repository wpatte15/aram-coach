@echo off
rem Starts the coach. Pass --demo to try it without a game running.
rem Run it again to restart: a coach that is already open and idle is stopped first.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run setup.bat first.
  exit /b 1
)
".venv\Scripts\python.exe" -m aramcoach %*
rem Keep the window open when the coach stops with a message, so that the message can be read.
if errorlevel 1 pause
