@echo off
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Kanzlei-Zeiterfassung.lnk" 2>nul
rmdir /S /Q "%LOCALAPPDATA%\Kanzlei-Zeiterfassung" 2>nul
rmdir /S /Q "%APPDATA%\Kanzlei-Zeiterfassung" 2>nul
echo Tray-Programm entfernt. Ein noch laufendes Symbol bitte per Rechtsklick ^> Beenden schlieáen.
pause
