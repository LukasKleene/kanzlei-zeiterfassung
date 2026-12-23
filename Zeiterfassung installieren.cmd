@echo off
rem Installiert oder aktualisiert den Zeiterfassungs-Server aus diesem entpackten Ordner.
rem Einfach doppelklicken und die Windows-Nachfrage mit "Ja" bestaetigen.
setlocal
if not exist "%~dp0deploy\windows\aktualisieren.ps1" goto :nichtentpackt
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\windows\aktualisieren.ps1" -Quelle "%~dp0."
exit /b %errorlevel%

:nichtentpackt
echo Bitte die ZIP-Datei zuerst entpacken:
echo   Rechtsklick auf die ZIP-Datei ^> "Alle extrahieren ..." ^> "Extrahieren",
echo dann im entpackten Ordner "Zeiterfassung installieren.cmd" doppelklicken.
pause
exit /b 1
