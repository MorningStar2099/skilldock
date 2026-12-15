@echo off
setlocal
cd /d "%~dp0"
if exist "dist\SkillDock\SkillDock.exe" (
  start "" "dist\SkillDock\SkillDock.exe"
  exit /b
)
python app.py
if errorlevel 1 pause
