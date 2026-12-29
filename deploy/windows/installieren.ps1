<#
  Installiert den Zeiterfassungs-Server auf einem Windows-Rechner/-Server.

  Voraussetzung: Python 3.11 oder neuer (https://www.python.org, bei der Installation
  "Add python.exe to PATH" und "für alle Benutzer" wählen). Während der Installation
  wird einmalig Internet zum Laden der Python-Pakete benötigt; der Betrieb danach nicht.

  Am einfachsten: "Zeiterfassung installieren.cmd" im entpackten Ordner doppelklicken, später
  das Symbol "Zeiterfassung aktualisieren" auf dem Desktop (beides: aktualisieren.ps1).

  Aufruf von Hand (PowerShell als Administrator, im entpackten Projektordner):
     powershell -ExecutionPolicy Bypass -File deploy\windows\installieren.ps1
  Optional:  -Ziel D:\Zeiterfassung  -Port 80
  Ohne -Port: bei einer Neuinstallation Port 80 (Adresse ohne Portnummer, z. B.
  http://zeiterfassung), bei einer Aktualisierung der bisher eingestellte Port.

  Das Skript
   - kopiert das Programm nach <Ziel>\programm und legt <Ziel>\daten an,
   - richtet eine eigene Python-Umgebung ein,
   - registriert eine geplante Aufgabe "Kanzlei-Zeiterfassung", die den Server bei
     jedem Systemstart automatisch startet (und bei Absturz neu startet),
   - öffnet den Port in der Windows-Firewall (nur Domänen-/privates Netz, nur lokales Subnetz),
   - schaltet Standby/Ruhezustand im Netzbetrieb ab (der Server muss dauerhaft laufen),
   - legt die Textdatei "Zeiterfassung Installationsbefehl" auf den Desktop,
   - legt auf Desktop und im Startmenü das Symbol "Zeiterfassung aktualisieren" an,
   - startet den Server und zeigt das erste Admin-Passwort an.
  Erneutes Ausführen aktualisiert das Programm; die Daten bleiben erhalten.
#>
param(
    [string]$Ziel = 'C:\Kanzlei-Zeiterfassung',
    [int]$Port = 0
)
$ErrorActionPreference = 'Stop'
if ($Ziel.TrimEnd('\') -match '^[A-Za-z]:$') { throw 'Bitte als Ziel einen eigenen Ordner angeben, kein ganzes Laufwerk.' }
$Quelle = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$TaskName = 'Kanzlei-Zeiterfassung'

function Get-Version([string]$Datei) {
    if (-not (Test-Path $Datei)) { return $null }
    $m = Select-String -Path $Datei -Pattern '__version__\s*=\s*"([^"]+)"' | Select-Object -First 1
    if ($m) { return $m.Matches[0].Groups[1].Value }
    return $null
}
$NeueVersion = Get-Version "$Quelle\zeiterfassung\__init__.py"
if (-not $NeueVersion) { throw "Im Ordner $Quelle wurde kein Programm gefunden. Bitte das Skript aus dem entpackten Ordner starten." }
$AlteVersion = Get-Version "$Ziel\programm\zeiterfassung\__init__.py"

# Port: angegeben > bisher in server-starten.cmd eingestellt > 80
$StartCmd = "$Ziel\server-starten.cmd"
$BisherPort = $null
if (Test-Path $StartCmd) {
    $m = Select-String -Path $StartCmd -Pattern '^\s*set KZ_PORT=(\d+)' | Select-Object -First 1
    if ($m) { $BisherPort = [int]$m.Matches[0].Groups[1].Value }
}
if ($Port -le 0) { $Port = if ($BisherPort) { $BisherPort } else { 80 } }
$PortTeil = if ($Port -eq 80) { '' } else { ":$Port" }

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Bitte PowerShell "Als Administrator ausführen".'
}

$py = Get-Command py -ErrorAction SilentlyContinue
$pyArgs = @('-3')
if (-not $py) { $py = Get-Command python -ErrorAction SilentlyContinue; $pyArgs = @() }
if (-not $py) { throw 'Python wurde nicht gefunden. Bitte zuerst Python 3.11+ für alle Benutzer installieren.' }

Write-Host ''
Write-Host "Neue Version:        $NeueVersion  (aus $Quelle)"
if ($AlteVersion) { Write-Host "Bisher installiert:  $AlteVersion" }
Write-Host "Port:                $Port"
Write-Host "Installiere nach $Ziel ..."
New-Item -ItemType Directory -Force -Path "$Ziel\programm", "$Ziel\daten" | Out-Null

# Nur Administratoren dürfen Programm und Startdatei ändern: Der Server läuft mit Systemrechten.
# Ein Ordner direkt unter C:\ erbt sonst Schreibrechte für alle, die sich hier anmelden können.
& icacls.exe $Ziel /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Die Zugriffsrechte für $Ziel konnten nicht gesetzt werden." }
& icacls.exe $Ziel /setowner '*S-1-5-32-544' /Q | Out-Null
foreach ($p in "$Ziel\programm", "$Ziel\venv", "$Ziel\server-starten.cmd") {
    if (-not (Test-Path -LiteralPath $p)) { continue }
    & icacls.exe $p /setowner '*S-1-5-32-544' /T /C /Q | Out-Null
    & icacls.exe $p /reset /T /C /Q | Out-Null      # eigene Rechte entfernen, vom Ordner erben
    if ($LASTEXITCODE -ne 0) { Write-Host "Hinweis: Die Zugriffsrechte in $p konnten nicht überall gesetzt werden." -ForegroundColor Yellow }
}

# ---------------------------------------------------------------------------
# Laufenden Server sicher beenden (bei Aktualisierung)
# Achtung: Unter Windows ist venv\Scripts\python.exe nur ein Starter, der das eigentliche
# Python (z. B. C:\Program Files\Python312\python.exe) als Unterprozess startet. Wird nur der
# Starter beendet, läuft der alte Server weiter, blockiert den Port und liefert weiter die
# alte Version aus. Deshalb wird der ganze Prozessbaum beendet, und zusätzlich alles, was
# "-m zeiterfassung" ausführt oder auf dem Port lauscht.
# ---------------------------------------------------------------------------
function Get-PortProzesse {
    try {
        Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop |
            Select-Object -ExpandProperty OwningProcess -Unique | Where-Object { $_ -gt 4 }
    } catch { @() }
}

function Stop-AlterServer {
    $venvPfad = (Join-Path $Ziel 'venv').ToLower()
    $ids = @()
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | ForEach-Object {
        $exe = if ($_.ExecutablePath) { $_.ExecutablePath.ToLower() } else { '' }
        $cmd = if ($_.CommandLine) { $_.CommandLine.ToLower() } else { '' }
        if (($_.Name -match '^pythonw?\.exe$' -and ($exe.StartsWith($venvPfad) -or $cmd -match '-m\s+zeiterfassung')) -or
            ($_.Name -eq 'cmd.exe' -and $cmd -match 'server-starten\.cmd')) {
            $ids += $_.ProcessId
        }
    }
    $ids += @(Get-PortProzesse)
    foreach ($id in ($ids | Sort-Object -Unique)) {
        if ($id -eq $PID) { continue }
        $p = Get-Process -Id $id -ErrorAction SilentlyContinue
        if ($p) {
            Write-Host "Beende alten Server-Prozess $id ($($p.ProcessName)) ..."
            & taskkill.exe /PID $id /T /F 2>&1 | Out-Null
            Stop-Process -Id $id -Force -ErrorAction SilentlyContinue
        }
    }
}

$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($task) {
    Write-Host 'Halte laufenden Server an ...'
    # Aufgabe vorübergehend deaktivieren, damit sie sich während des Kopierens nicht neu startet
    Disable-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue | Out-Null
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
}
$frei = $false
for ($i = 0; $i -lt 15; $i++) {
    Stop-AlterServer
    Start-Sleep -Seconds 1
    if (-not (Get-PortProzesse)) { $frei = $true; break }
}
if ((Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Where-Object { $_.OwningProcess -eq 4 })) {
    throw "Port $Port wird von Windows selbst belegt (meist IIS/Webserver-Rolle oder ein anderer Dienst über http.sys). Bitte diesen Dienst beenden oder das Skript mit einem anderen Port starten, z. B. -Port 8080."
}
if (-not $frei) {
    $belegt = (Get-PortProzesse | ForEach-Object { $p = Get-Process -Id $_ -ErrorAction SilentlyContinue; "$_ ($($p.Path))" }) -join ', '
    throw "Port $Port ist noch belegt (Prozess: $belegt). Bitte den Rechner neu starten und das Skript dann erneut ausführen."
}

# Programmdateien vollständig ersetzen (inkl. alter __pycache__-Dateien)
$altOrdner = "$Ziel\programm\zeiterfassung"
for ($i = 0; (Test-Path $altOrdner) -and $i -lt 10; $i++) {
    try { Remove-Item -Recurse -Force $altOrdner -ErrorAction Stop }
    catch { Start-Sleep -Seconds 1 }
}
if (Test-Path $altOrdner) {
    throw "Der alte Programmordner $altOrdner lässt sich nicht löschen (Datei gesperrt). Bitte den Rechner neu starten und das Skript dann erneut ausführen."
}
Copy-Item -Recurse -Force "$Quelle\zeiterfassung" "$Ziel\programm\zeiterfassung"
Get-ChildItem "$Ziel\programm\zeiterfassung" -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item -Force "$Quelle\requirements.txt" "$Ziel\programm\"
$kopiert = Get-Version "$Ziel\programm\zeiterfassung\__init__.py"
if ($kopiert -ne $NeueVersion) { throw "Kopieren fehlgeschlagen: im Zielordner steht Version $kopiert statt $NeueVersion." }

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
if (-not (Test-Path $StartCmd)) {
    Set-Content -Path $StartCmd -Value $start -Encoding ASCII
} elseif ($BisherPort -ne $Port) {
    # Nur die Port-Zeile ändern, eigene Anpassungen (z. B. HTTPS) bleiben erhalten
    $zeilen = Get-Content $StartCmd | ForEach-Object { if ($_ -match '^\s*set KZ_PORT=') { "set KZ_PORT=$Port" } else { $_ } }
    Set-Content -Path $StartCmd -Value $zeilen -Encoding ASCII
    Write-Host "Port in server-starten.cmd auf $Port geändert."
}

# Geplante Aufgabe: beim Systemstart, als SYSTEM, Neustart bei Fehler
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"$Ziel\server-starten.cmd`""
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
# Läuft die Aufgabe bereits unter einem eigenen Konto (z. B. für Sicherungen auf ein NAS, siehe
# docs/INSTALLATION.md), bleibt sie unverändert – sonst ginge das gespeicherte Kennwort verloren.
$Konto = if ($task) { $task.Principal.UserId } else { $null }
$eigenesKonto = $Konto -and ($Konto -notmatch '^(NT AUTHORITY\\)?SYSTEM$') -and ($Konto -ne 'S-1-5-18')
if ($eigenesKonto) {
    Write-Host "Geplante Aufgabe läuft unter dem Konto $Konto – bleibt so."
} else {
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
        -Settings $settings -Description 'Zeiterfassung der Kanzlei (Server)' -Force | Out-Null
}

# Firewall: nur im Firmen-/Privatnetz und nur aus dem eigenen Netz (kein Zugriff von außen)
$regel = Get-NetFirewallRule -DisplayName $TaskName -ErrorAction SilentlyContinue
if (-not $regel) {
    New-NetFirewallRule -DisplayName $TaskName -Direction Inbound -Protocol TCP -LocalPort $Port `
        -RemoteAddress LocalSubnet -Action Allow -Profile Domain, Private | Out-Null
} else {
    $regel | Get-NetFirewallPortFilter | Set-NetFirewallPortFilter -Protocol TCP -LocalPort $Port
    $regel | Get-NetFirewallAddressFilter | Set-NetFirewallAddressFilter -RemoteAddress LocalSubnet
}

# Kein Standby/Ruhezustand im Netzbetrieb – sonst ist die Zeiterfassung plötzlich weg
try {
    & powercfg.exe /change standby-timeout-ac 0 | Out-Null
    & powercfg.exe /change hibernate-timeout-ac 0 | Out-Null
} catch { Write-Host 'Hinweis: Energieoptionen konnten nicht gesetzt werden – bitte Standby von Hand abschalten.' }

# Datenordner nur für Administratoren und SYSTEM
icacls "$Ziel\daten" /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" | Out-Null
if ($eigenesKonto) {
    icacls "$Ziel\daten" /grant:r "$($Konto):(OI)(CI)F" | Out-Null
    icacls $Ziel /grant "$($Konto):(OI)(CI)RX" | Out-Null
}

# Textdatei mit dem Installationsbefehl zum Kopieren: im Programmordner und auf dem Desktop
try {
    Copy-Item -Force "$Quelle\Installationsbefehl.txt" "$Ziel\Installationsbefehl.txt"
    Copy-Item -Force "$Quelle\Installationsbefehl.txt" (Join-Path ([Environment]::GetFolderPath('CommonDesktopDirectory')) 'Zeiterfassung Installationsbefehl.txt')
} catch { Write-Host "Hinweis: Die Textdatei mit dem Installationsbefehl konnte nicht abgelegt werden: $($_.Exception.Message)" -ForegroundColor Yellow }

# Symbol "Zeiterfassung aktualisieren": künftige Updates per Doppelklick. Der Ordner ist nur für
# Administratoren beschreibbar, weil das Skript darin mit Administratorrechten läuft.
try {
    $update = "$($Ziel.TrimEnd('\'))\update"
    New-Item -ItemType Directory -Force -Path $update | Out-Null
    icacls $update /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-545:(OI)(CI)RX" | Out-Null
    Copy-Item -Force "$Quelle\deploy\windows\aktualisieren.ps1" "$update\aktualisieren.ps1"
    $shell = New-Object -ComObject WScript.Shell
    foreach ($ordner in 'CommonDesktopDirectory', 'CommonPrograms') {
        $lnk = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath($ordner)) 'Zeiterfassung aktualisieren.lnk'))
        $lnk.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
        $lnk.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$update\aktualisieren.ps1`" -Ziel `"$($Ziel.TrimEnd('\'))`""
        $lnk.IconLocation = "$Ziel\programm\zeiterfassung\tray\Zeiterfassung.ico"
        $lnk.Description = 'Lädt die neueste Version der Zeiterfassung und installiert sie'
        $lnk.Save()
    }
} catch { Write-Host "Hinweis: Das Symbol 'Zeiterfassung aktualisieren' konnte nicht angelegt werden: $($_.Exception.Message)" -ForegroundColor Yellow }

Enable-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Host 'Server wird gestartet ...'
$laufend = $null
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Seconds 1
    try { $laufend = (Invoke-RestMethod "http://127.0.0.1$PortTeil/api/health" -TimeoutSec 2).version; break } catch { }
}
if (-not $laufend) {
    Write-Host ''
    Write-Host '============================================================' -ForegroundColor Red
    Write-Host ' FEHLER: Der Server antwortet nicht.' -ForegroundColor Red
    Write-Host " Bitte $Ziel\daten\server.log prüfen (letzte Zeilen unten)." -ForegroundColor Red
    Write-Host '============================================================' -ForegroundColor Red
    Get-Content "$Ziel\daten\server.log" -Tail 15 -ErrorAction SilentlyContinue
    exit 1
}
if ($laufend -ne $NeueVersion) {
    Write-Host ''
    Write-Host '============================================================' -ForegroundColor Red
    Write-Host ' ACHTUNG: Die Aktualisierung hat NICHT geklappt!' -ForegroundColor Red
    Write-Host " Installiert:  $NeueVersion" -ForegroundColor Red
    Write-Host " Es läuft:     $laufend" -ForegroundColor Red
    Write-Host ' Bitte den Rechner neu starten und das Skript erneut ausführen.' -ForegroundColor Red
    Write-Host '============================================================' -ForegroundColor Red
    exit 1
}

$pwFile = "$Ziel\daten\ERSTES-ADMIN-PASSWORT.txt"
if (Test-Path $pwFile) { Write-Host ''; Get-Content $pwFile -Encoding UTF8 }
$url = "http://$($env:COMPUTERNAME)$PortTeil"
Write-Host ''
Write-Host '============================================================' -ForegroundColor Green
Write-Host " Fertig. Die Zeiterfassung läuft jetzt in Version $laufend." -ForegroundColor Green
Write-Host " Im Browser öffnen:  $url" -ForegroundColor Green
Write-Host " (auf diesem Rechner auch: http://localhost$PortTeil)" -ForegroundColor Green
Write-Host ' Im Browser einmal Strg+F5 drücken, damit die neue Oberfläche geladen wird.' -ForegroundColor Green
Write-Host ' Nächstes Update: Symbol "Zeiterfassung aktualisieren" auf dem Desktop doppelklicken.' -ForegroundColor Green
Write-Host '============================================================' -ForegroundColor Green
Start-Process "http://localhost$PortTeil"
