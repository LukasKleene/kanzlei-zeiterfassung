@echo off
rem Prueft diesen PC fuer das Uhr-Symbol der Zeiterfassung und legt den Bericht
rem "Zeiterfassung-Pruefbericht.txt" auf den Desktop. Installiert nichts.
chcp 65001 >nul
setlocal
if exist "%~dp0installieren.ps1" (
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0installieren.ps1" -Pruefen
  if not errorlevel 1 goto :ende
)
rem Falls PowerShell-Skripte gar nicht laufen: Grunddaten ohne Skript sammeln
set "BER=%USERPROFILE%\Desktop\Zeiterfassung-Pruefbericht-einfach.txt"
(
  echo Rechner: %COMPUTERNAME%  Benutzer: %USERNAME%
  ver
  powershell.exe -NoProfile -Command "$PSVersionTable.PSVersion.ToString(); $ExecutionContext.SessionState.LanguageMode; Get-ExecutionPolicy -List | Format-Table -AutoSize | Out-String"
  reg query "HKCU\Software\Microsoft\Windows Script Host\Settings" /v Enabled 2^>nul
  reg query "HKLM\Software\Microsoft\Windows Script Host\Settings" /v Enabled 2^>nul
  dir "%LOCALAPPDATA%\Kanzlei-Zeiterfassung" 2^>nul
  type "%APPDATA%\Kanzlei-Zeiterfassung\protokoll.txt" 2^>nul
) > "%BER%" 2>&1
start notepad "%BER%"
:ende
pause
