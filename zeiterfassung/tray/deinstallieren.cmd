@echo off
rem Entfernt das Tray-Programm fuer die angemeldete Person.
rem Als Administrator ausgefuehrt, wird zusaetzlich die Installation fuer alle Benutzer entfernt.
chcp 65001 >nul
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ^
  "Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | Where-Object { $_.CommandLine -like '*Zeiterfassung-Tray.ps1*' -and $_.ProcessId -ne $PID } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Kanzlei-Zeiterfassung.lnk" 2>nul
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Kanzlei-Zeiterfassung.lnk" 2>nul
powershell.exe -NoProfile -Command "Remove-Item -ErrorAction SilentlyContinue ([Environment]::GetFolderPath('Desktop')+'\Kanzlei-Zeiterfassung.lnk')"
rmdir /S /Q "%APPDATA%\Kanzlei-Zeiterfassung" 2>nul
set "ALLE="
net session >nul 2>&1
if not errorlevel 1 set "ALLE=1"
if defined ALLE (
  del "%ProgramData%\Microsoft\Windows\Start Menu\Programs\StartUp\Kanzlei-Zeiterfassung.lnk" 2>nul
  del "%ProgramData%\Microsoft\Windows\Start Menu\Programs\Kanzlei-Zeiterfassung.lnk" 2>nul
  del "%PUBLIC%\Desktop\Kanzlei-Zeiterfassung.lnk" 2>nul
)
echo Tray-Programm entfernt.
if /I not "%~1"=="/still" pause
rem Programmordner erst nach dem Ende dieses Skripts loeschen (es kann selbst darin liegen)
if defined ALLE (
  start "" /min cmd /c "timeout /t 2 >nul & rmdir /S /Q "%LOCALAPPDATA%\Kanzlei-Zeiterfassung" & rmdir /S /Q "%ProgramFiles%\Kanzlei-Zeiterfassung""
) else (
  start "" /min cmd /c "timeout /t 2 >nul & rmdir /S /Q "%LOCALAPPDATA%\Kanzlei-Zeiterfassung""
)
