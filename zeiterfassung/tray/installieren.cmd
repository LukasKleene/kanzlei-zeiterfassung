@echo off
rem Installiert das Uhr-Symbol der Zeiterfassung fuer die angemeldete Person
rem (keine Administratorrechte noetig). Die eigentliche Arbeit macht installieren.ps1;
rem es prueft dabei den PC und schreibt bei Problemen einen Pruefbericht auf den Desktop.
rem Aufruf mit /still: ohne Rueckfragen und ohne Pause am Ende.
chcp 65001 >nul
setlocal
if not exist "%~dp0installieren.ps1" goto :nichtentpackt
if not exist "%~dp0Zeiterfassung-Tray.ps1" goto :nichtentpackt
set "STILL="
if /I "%~1"=="/still" set "STILL=-Still"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0installieren.ps1" %STILL%
if errorlevel 1 (
  echo.
  echo Die Installation hat Probleme gemeldet ^(siehe oben^).
  echo Bitte ein Foto dieses Fensters oder die Datei Zeiterfassung-Pruefbericht.txt vom Desktop
  echo an die Verwaltung schicken.
  if not defined STILL pause
  exit /b 1
)
if not defined STILL timeout /t 8
exit /b 0

:nichtentpackt
echo Bitte die ZIP-Datei zuerst entpacken:
echo   Rechtsklick auf die ZIP-Datei ^> "Alle extrahieren ..." ^> "Extrahieren",
echo dann im entpackten Ordner installieren.cmd doppelklicken.
pause
exit /b 1
