@echo off
rem Installiert das Uhr-Symbol fuer ALLE Personen, die sich an diesem PC anmelden.
rem Fuer die IT: einmal je PC "Als Administrator ausfuehren" (oder per Softwareverteilung
rem mit dem Schalter /still). Danach startet das Uhr-Symbol bei jeder Anmeldung automatisch;
rem jede Person meldet sich beim ersten Start einmal mit Benutzername und Passwort an.
chcp 65001 >nul
setlocal
net session >nul 2>&1
if errorlevel 1 (
  echo Bitte per Rechtsklick "Als Administrator ausfuehren".
  if /I not "%~1"=="/still" pause
  exit /b 1
)
if not exist "%~dp0installieren.ps1" (
  echo Bitte die ZIP-Datei zuerst entpacken und dann aus dem entpackten Ordner starten.
  if /I not "%~1"=="/still" pause
  exit /b 1
)
set "STILL="
if /I "%~1"=="/still" set "STILL=-Still"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0installieren.ps1" -AlleBenutzer %STILL%
if errorlevel 1 (
  echo Die Installation hat Probleme gemeldet ^(siehe oben^).
  if not defined STILL pause
  exit /b 1
)
echo Das Uhr-Symbol erscheint ab der naechsten Anmeldung unten rechts in der Taskleiste.
if not defined STILL pause
exit /b 0
