' Startet das Uhr-Symbol der Kanzlei-Zeiterfassung ohne sichtbares Fenster.
' Mit /autostart (Verknuepfung im Autostart): nichts tun, wenn "Mit Windows starten"
' im Menue des Symbols ausgeschaltet wurde.
Option Explicit
Dim sh, fso, programm, skript, lokal
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
programm = fso.GetParentFolderName(WScript.ScriptFullName)
If WScript.Arguments.Count > 0 Then
  If LCase(WScript.Arguments(0)) = "/autostart" Then
    If fso.FileExists(sh.ExpandEnvironmentStrings("%APPDATA%\Kanzlei-Zeiterfassung\kein-autostart.txt")) Then WScript.Quit 0
  End If
End If
skript = programm & "\Zeiterfassung-Tray.ps1"
' Vom Server aktualisierte Fassung hat Vorrang (liegt im Benutzerprofil)
lokal = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Kanzlei-Zeiterfassung\Zeiterfassung-Tray.ps1")
If fso.FileExists(lokal) Then skript = lokal
sh.CurrentDirectory = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%")
' 0 = Fenster verborgen, False = nicht warten
sh.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File """ & skript & """ -Programmordner """ & programm & """ -Versteckt", 0, False
