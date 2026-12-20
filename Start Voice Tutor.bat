@echo off
rem Double-click this file to start Voice Tutor on Windows. It runs run.ps1, which sets the app up the first
rem time (that takes a minute or two) and then opens it in the browser. Keep the window open while you use it.
title Voice Tutor
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1"
if errorlevel 1 (
  echo.
  echo Voice Tutor has stopped. If it did not start, the reason is above.
  pause
)
