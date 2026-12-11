@echo off
rem Startet das Uhr-Symbol mit sichtbarem Fenster, damit Fehlermeldungen zu sehen sind.
rem Das Fenster bleibt offen. Bitte einen Bildschirmfoto davon an die Entwicklung schicken.
chcp 65001 >nul
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ^
  "Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | Where-Object { $_.CommandLine -like '*Zeiterfassung-Tray.ps1*' -and $_.ProcessId -ne $PID } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
set "HIER=%~dp0"
set "HIER=%HIER:~0,-1%"
set "SKRIPT=%HIER%\Zeiterfassung-Tray.ps1"
if exist "%LOCALAPPDATA%\Kanzlei-Zeiterfassung\Zeiterfassung-Tray.ps1" set "SKRIPT=%LOCALAPPDATA%\Kanzlei-Zeiterfassung\Zeiterfassung-Tray.ps1"
echo Programm:  %SKRIPT%
if exist "%HIER%\server.txt" (echo Server-Datei: %HIER%\server.txt) else (echo Keine server.txt neben diesem Programm.)
echo.
echo Ausfuehrungsrichtlinien:
powershell.exe -NoProfile -Command "Get-ExecutionPolicy -List | Format-Table -AutoSize | Out-String"
echo Letzte Zeilen aus dem Protokoll:
powershell.exe -NoProfile -Command "if (Test-Path \"$env:APPDATA\Kanzlei-Zeiterfassung\protokoll.txt\") { Get-Content \"$env:APPDATA\Kanzlei-Zeiterfassung\protokoll.txt\" -Tail 15 } else { '(noch kein Protokoll)' }"
echo.
echo Starte das Uhr-Symbol mit sichtbaren Meldungen ...
echo (Zum Beenden: Rechtsklick auf das Uhr-Symbol, Beenden - oder dieses Fenster schliessen.)
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -STA -File "%SKRIPT%" -Programmordner "%HIER%" -Sichtbar
echo.
echo Das Programm wurde beendet (Rueckgabewert %ERRORLEVEL%).
pause
