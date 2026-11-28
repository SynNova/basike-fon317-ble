@echo off
chcp 65001 >nul
powershell.exe -NoLogo -NoProfile -NonInteractive -Command "Get-Process -Name FxSound -ErrorAction SilentlyContinue | Where-Object { $_.PriorityClass -eq 'Normal' } | ForEach-Object { $_.PriorityClass = 'AboveNormal' }"
"%~dp0.venv-ble\Scripts\python.exe" -u "%~dp0scripts\audio_basike.py" --saida-apps "Steam Streaming Speakers" --destino-mic "CABLE Input"
if errorlevel 1 pause
