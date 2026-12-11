@echo off
rem Installiert das Tray-Programm fuer die angemeldete Person (keine Administratorrechte noetig):
rem  - kopiert die Dateien nach %LOCALAPPDATA%\Kanzlei-Zeiterfassung
rem  - legt eine Verknuepfung im Autostart und im Startmenue an
rem  - startet das Programm
rem Aufruf mit /still: ohne Rueckfrage und ohne Pause am Ende.
chcp 65001 >nul
setlocal
set "ZIEL=%LOCALAPPDATA%\Kanzlei-Zeiterfassung"
if not exist "%~dp0Zeiterfassung-Tray.ps1" (
  echo Bitte installieren.cmd aus dem entpackten Ordner starten.
  pause
  exit /b 1
)
call :beenden
if not exist "%ZIEL%" mkdir "%ZIEL%"
copy /Y "%~dp0Zeiterfassung-Tray.ps1" "%ZIEL%\" >nul
copy /Y "%~dp0Zeiterfassung.cmd" "%ZIEL%\" >nul
copy /Y "%~dp0Zeiterfassung.vbs" "%ZIEL%\" >nul
copy /Y "%~dp0Zeiterfassung.ico" "%ZIEL%\" >nul
copy /Y "%~dp0deinstallieren.cmd" "%ZIEL%\" >nul
copy /Y "%~dp0Fehlersuche.cmd" "%ZIEL%\" >nul
if exist "%~dp0server.txt" copy /Y "%~dp0server.txt" "%ZIEL%\" >nul
rem Frueher von Hand gespeicherte Adresse verwerfen, damit die aus dem Paket gilt
if exist "%~dp0server.txt" del "%APPDATA%\Kanzlei-Zeiterfassung\server.txt" 2>nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ^
  "$w=New-Object -ComObject WScript.Shell;" ^
  "foreach($p in @(([Environment]::GetFolderPath('Startup')+'\Kanzlei-Zeiterfassung.lnk'),([Environment]::GetFolderPath('Programs')+'\Kanzlei-Zeiterfassung.lnk'),([Environment]::GetFolderPath('Desktop')+'\Kanzlei-Zeiterfassung.lnk'))){" ^
  "$s=$w.CreateShortcut($p); $s.TargetPath=[Environment]::GetFolderPath('System')+'\wscript.exe'; $s.Arguments='\"%ZIEL%\Zeiterfassung.vbs\"'; $s.WorkingDirectory='%ZIEL%'; $s.IconLocation='%ZIEL%\Zeiterfassung.ico,0'; $s.Description='Kanzlei-Zeiterfassung';" ^
  "if($p -like '*Startup*'){$s.Arguments+=' /autostart'}; $s.Save()}"
del "%APPDATA%\Kanzlei-Zeiterfassung\kein-autostart.txt" 2>nul
echo Die Zeiterfassung wurde installiert und startet ab jetzt automatisch mit Windows.
echo Das Uhr-Symbol erscheint unten rechts in der Taskleiste (ggf. unter dem Pfeil ^^).
cd /d "%ZIEL%"
start "" wscript.exe "%ZIEL%\Zeiterfassung.vbs"
if /I not "%~1"=="/still" timeout /t 5 >nul
exit /b 0

:beenden
rem Laufendes Tray-Programm beenden (bei Aktualisierung)
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ^
  "Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | Where-Object { $_.CommandLine -like '*Zeiterfassung-Tray.ps1*' -and $_.ProcessId -ne $PID } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
exit /b 0
