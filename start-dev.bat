@echo off
rem SENTINEL をダブルクリックで開発起動する(git pull → 依存の確認 → コア → デスクトップアプリ)
rem 中身は scripts\start_dev.py。引数はそのまま渡す(例: start-dev.bat --no-pull / --browser)
chcp 65001 > nul
cd /d "%~dp0"

if not exist "core\.venv\Scripts\python.exe" (
  echo [start-dev] core\.venv がありません。README の「初回だけ」を先に実行してください。
  pause
  exit /b 1
)

"core\.venv\Scripts\python.exe" scripts\start_dev.py %*
if errorlevel 1 pause
