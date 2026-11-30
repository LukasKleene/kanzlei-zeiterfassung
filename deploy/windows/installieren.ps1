<#
  Installiert den Zeiterfassungs-Server auf einem Windows-Rechner/-Server.

  Voraussetzung: Python 3.11 oder neuer (https://www.python.org, bei der Installation
  "Add python.exe to PATH" und "für alle Benutzer" wählen). Während der Installation
  wird einmalig Internet zum Laden der Python-Pakete benötigt; der Betrieb danach nicht.

  Aufruf (PowerShell als Administrator, im entpackten Projektordner):
     powershell -ExecutionPolicy Bypass -File deploy\windows\installieren.ps1
  Optional:  -Ziel D:\Zeiterfassung  -Port 8080

  Das Skript
   - kopiert das Programm nach <Ziel>\programm und legt <Ziel>\daten an,
   - richtet eine eigene Python-Umgebung ein,
   - registriert eine geplante Aufgabe "Kanzlei-Zeiterfassung", die den Server bei
     jedem Systemstart automatisch startet (und bei Absturz neu startet),
   - öffnet den Port in der Windows-Firewall (nur Domänen-/privates Netz),
   - startet den Server und zeigt das erste Admin-Passwort an.
  Erneutes Ausführen aktualisiert das Programm; die Daten bleiben erhalten.
#>
param(
    [string]$Ziel = 'C:\Kanzlei-Zeiterfassung',
    [int]$Port = 8080
)
$ErrorActionPreference = 'Stop'
$Quelle = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$TaskName = 'Kanzlei-Zeiterfassung'

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Bitte PowerShell "Als Administrator ausführen".'
}

$py = Get-Command py -ErrorAction SilentlyContinue
$pyArgs = @('-3')
if (-not $py) { $py = Get-Command python -ErrorAction SilentlyContinue; $pyArgs = @() }
if (-not $py) { throw 'Python wurde nicht gefunden. Bitte zuerst Python 3.11+ für alle Benutzer installieren.' }

Write-Host "Installiere nach $Ziel ..."
New-Item -ItemType Directory -Force -Path "$Ziel\programm", "$Ziel\daten" | Out-Null

# Laufenden Server anhalten (bei Aktualisierung)
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
}
# Stop-ScheduledTask beendet nur cmd.exe; der Python-Server kann weiterlaufen und würde
# dann die alte Version weiter ausliefern. Deshalb alle Server-Prozesse aus <Ziel>\venv beenden.
$venvPfad = (Join-Path $Ziel 'venv').ToLower()
Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.ExecutablePath -and $_.ExecutablePath.ToLower().StartsWith($venvPfad) } |
    ForEach-Object {
        Write-Host "Beende alten Server-Prozess $($_.ProcessId) ..."
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
Start-Sleep -Seconds 1

Remove-Item -Recurse -Force "$Ziel\programm\zeiterfassung" -ErrorAction SilentlyContinue
Copy-Item -Recurse -Force "$Quelle\zeiterfassung" "$Ziel\programm\"
Copy-Item -Force "$Quelle\requirements.txt" "$Ziel\programm\"

if (-not (Test-Path "$Ziel\venv\Scripts\python.exe")) {
    & $py.Source @pyArgs -m venv "$Ziel\venv"
}
& "$Ziel\venv\Scripts\python.exe" -m pip install --upgrade --quiet pip
& "$Ziel\venv\Scripts\python.exe" -m pip install --quiet -r "$Ziel\programm\requirements.txt"

# Startdatei (hier lassen sich Port und HTTPS-Zertifikat anpassen)
$start = @"
@echo off
rem Startet den Zeiterfassungs-Server. Wird von der geplanten Aufgabe aufgerufen.
set KZ_DATEN=$Ziel\daten
set KZ_PORT=$Port
rem Für HTTPS die beiden folgenden Zeilen aktivieren (rem entfernen) und Pfade anpassen:
rem set KZ_SSL_CERT=$Ziel\daten\zertifikat.pem
rem set KZ_SSL_KEY=$Ziel\daten\schluessel.pem
cd /d "$Ziel\programm"
"$Ziel\venv\Scripts\python.exe" -m zeiterfassung >> "$Ziel\daten\server.log" 2>&1
"@
if (-not (Test-Path "$Ziel\server-starten.cmd")) {
    Set-Content -Path "$Ziel\server-starten.cmd" -Value $start -Encoding ASCII
}

# Geplante Aufgabe: beim Systemstart, als SYSTEM, Neustart bei Fehler
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"$Ziel\server-starten.cmd`""
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Description 'Zeiterfassung der Kanzlei (Server)' -Force | Out-Null

# Firewall: nur im Firmen-/Privatnetz
if (-not (Get-NetFirewallRule -DisplayName $TaskName -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName $TaskName -Direction Inbound -Protocol TCP -LocalPort $Port `
        -Action Allow -Profile Domain, Private | Out-Null
}

# Datenordner nur für Administratoren und SYSTEM
icacls "$Ziel\daten" /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" | Out-Null

Start-ScheduledTask -TaskName $TaskName
Write-Host 'Server wird gestartet ...'
$ok = $false
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 1
    try { Invoke-RestMethod "http://127.0.0.1:$Port/api/health" -TimeoutSec 2 | Out-Null; $ok = $true; break } catch { }
}
if (-not $ok) { Write-Warning "Server antwortet nicht. Bitte $Ziel\daten\server.log prüfen."; exit 1 }

$pwFile = "$Ziel\daten\ERSTES-ADMIN-PASSWORT.txt"
if (Test-Path $pwFile) { Write-Host ''; Get-Content $pwFile -Encoding UTF8 }
$url = "http://$($env:COMPUTERNAME):$Port"
Write-Host ''
Write-Host '============================================================' -ForegroundColor Green
Write-Host ' Fertig. Die Zeiterfassung läuft.' -ForegroundColor Green
Write-Host " Im Browser öffnen:  $url" -ForegroundColor Green
Write-Host " (auf diesem Rechner auch: http://localhost:$Port)" -ForegroundColor Green
Write-Host '============================================================' -ForegroundColor Green
Start-Process "http://localhost:$Port"
