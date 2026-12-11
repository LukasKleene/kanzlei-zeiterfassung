@echo off
rem Installiert das Tray-Programm fuer ALLE Personen, die sich an diesem PC anmelden.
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
if not exist "%~dp0Zeiterfassung-Tray.ps1" (
  echo Bitte aus dem entpackten Ordner starten.
  if /I not "%~1"=="/still" pause
  exit /b 1
)
set "ZIEL=%ProgramFiles%\Kanzlei-Zeiterfassung"
if not exist "%ZIEL%" mkdir "%ZIEL%"
copy /Y "%~dp0Zeiterfassung-Tray.ps1" "%ZIEL%\" >nul
copy /Y "%~dp0Zeiterfassung.cmd" "%ZIEL%\" >nul
copy /Y "%~dp0Zeiterfassung.vbs" "%ZIEL%\" >nul
copy /Y "%~dp0Zeiterfassung.ico" "%ZIEL%\" >nul
copy /Y "%~dp0deinstallieren.cmd" "%ZIEL%\" >nul
copy /Y "%~dp0Fehlersuche.cmd" "%ZIEL%\" >nul
if exist "%~dp0server.txt" copy /Y "%~dp0server.txt" "%ZIEL%\" >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ^
  "$w=New-Object -ComObject WScript.Shell;" ^
  "foreach($p in @(([Environment]::GetFolderPath('CommonStartup')+'\Kanzlei-Zeiterfassung.lnk'),([Environment]::GetFolderPath('CommonPrograms')+'\Kanzlei-Zeiterfassung.lnk'),([Environment]::GetFolderPath('CommonDesktopDirectory')+'\Kanzlei-Zeiterfassung.lnk'))){" ^
  "$s=$w.CreateShortcut($p); $s.TargetPath=[Environment]::GetFolderPath('System')+'\wscript.exe'; $s.Arguments='\"%ZIEL%\Zeiterfassung.vbs\"'; $s.WorkingDirectory='%ZIEL%'; $s.IconLocation='%ZIEL%\Zeiterfassung.ico,0'; $s.Description='Kanzlei-Zeiterfassung';" ^
  "if($p -like '*Startup*'){$s.Arguments+=' /autostart'}; $s.Save()}"
echo Die Zeiterfassung wurde fuer alle Benutzer dieses PCs installiert:
echo   %ZIEL%
echo Das Uhr-Symbol erscheint ab der naechsten Anmeldung unten rechts in der Taskleiste.
if /I not "%~1"=="/still" pause
exit /b 0
