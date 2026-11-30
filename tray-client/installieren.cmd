@echo off
rem Installiert das Tray-Programm fr den angemeldeten Benutzer (keine Administratorrechte n”tig):
rem  - kopiert die Dateien nach %LOCALAPPDATA%\Kanzlei-Zeiterfassung
rem  - legt eine Verknpfung im Autostart an
rem  - startet das Programm
setlocal
set ZIEL=%LOCALAPPDATA%\Kanzlei-Zeiterfassung
if not exist "%ZIEL%" mkdir "%ZIEL%"
copy /Y "%~dp0Zeiterfassung-Tray.ps1" "%ZIEL%\" >nul
copy /Y "%~dp0Zeiterfassung.cmd" "%ZIEL%\" >nul
if exist "%~dp0server.txt" copy /Y "%~dp0server.txt" "%ZIEL%\" >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\Kanzlei-Zeiterfassung.lnk');" ^
  "$s.TargetPath='%ZIEL%\Zeiterfassung.cmd'; $s.WorkingDirectory='%ZIEL%'; $s.WindowStyle=7; $s.Description='Kanzlei-Zeiterfassung'; $s.Save()"
echo Zeiterfassung wurde installiert und startet ab jetzt automatisch mit Windows.
call "%ZIEL%\Zeiterfassung.cmd"
timeout /t 3 >nul
