@echo off
rem Startet das Tray-Programm ohne sichtbares Konsolenfenster.
start "" powershell.exe -NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File "%~dp0Zeiterfassung-Tray.ps1"
