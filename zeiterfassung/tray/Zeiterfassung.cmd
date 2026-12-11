@echo off
rem Startet das Tray-Programm (Uhr-Symbol) ohne sichtbares Fenster.
rem Mit /autostart (Verknuepfung im Autostart): nichts tun, wenn die Person
rem "Mit Windows starten" im Menue des Symbols ausgeschaltet hat.
setlocal
if /I "%~1"=="/autostart" if exist "%APPDATA%\Kanzlei-Zeiterfassung\kein-autostart.txt" exit /b 0
set "HIER=%~dp0"
set "HIER=%HIER:~0,-1%"
set "SKRIPT=%HIER%\Zeiterfassung-Tray.ps1"
rem Vom Server aktualisierte Fassung hat Vorrang (liegt im Benutzerprofil)
if exist "%LOCALAPPDATA%\Kanzlei-Zeiterfassung\Zeiterfassung-Tray.ps1" set "SKRIPT=%LOCALAPPDATA%\Kanzlei-Zeiterfassung\Zeiterfassung-Tray.ps1"
rem Bevorzugt ueber Zeiterfassung.vbs starten: dann bleibt auch unter Windows 11 kein Fenster offen
if exist "%HIER%\Zeiterfassung.vbs" (
  start "" /D "%LOCALAPPDATA%" wscript.exe "%HIER%\Zeiterfassung.vbs" %1
  exit /b 0
)
rem /D: Arbeitsordner = Programmordner, damit der Download-Ordner geloescht werden kann
start "" /D "%HIER%" powershell.exe -NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File "%SKRIPT%" -Programmordner "%HIER%"
