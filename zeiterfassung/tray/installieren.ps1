<#
  Kanzlei-Zeiterfassung – Installation und Prüfung des Uhr-Symbols (Tray-Programm)

  Wird von installieren.cmd, installieren-alle-benutzer.cmd und Pruefbericht.cmd aufgerufen.
    -AlleBenutzer   nach C:\Program Files, Verknüpfungen für alle (Administratorrechte nötig)
    -Pruefen        nichts installieren, nur Prüfbericht auf den Desktop schreiben
    -Still          keine Rückfragen, kein Warten am Ende
  Alles wird mitprotokolliert in %APPDATA%\Kanzlei-Zeiterfassung\installation.txt.
#>
param([switch]$AlleBenutzer, [switch]$Pruefen, [switch]$Still)

$ErrorActionPreference = 'Continue'
$Quelle  = $PSScriptRoot
$DataDir = Join-Path $env:APPDATA 'Kanzlei-Zeiterfassung'
$LogFile = Join-Path $DataDir 'installation.txt'
New-Item -ItemType Directory -Force -Path $DataDir -ErrorAction SilentlyContinue | Out-Null
$script:Probleme = New-Object System.Collections.Generic.List[string]
$script:Bericht  = New-Object System.Collections.Generic.List[string]

function Log([string]$text, [string]$farbe = 'Gray') {
    $z = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss') + '  ' + $text
    $script:Bericht.Add($text)
    try { Add-Content -Path $LogFile -Value $z -Encoding UTF8 } catch { }
    Write-Host $text -ForegroundColor $farbe
}
function Problem([string]$text) { $script:Probleme.Add($text); Log "PROBLEM: $text" 'Yellow' }

function Test-WscriptEnabled {
    foreach ($k in @('HKCU:\Software\Microsoft\Windows Script Host\Settings',
                     'HKLM:\Software\Microsoft\Windows Script Host\Settings')) {
        try {
            $v = (Get-ItemProperty -Path $k -Name Enabled -ErrorAction Stop).Enabled
            if ("$v" -eq '0') { return $false }
        } catch { }
    }
    return (Test-Path (Join-Path $env:SystemRoot 'System32\wscript.exe'))
}

function Get-TrayProcesses {
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like '*Zeiterfassung-Tray.ps1*' }
}

# ------------------------------------------------------------------ Prüfungen
Log '=================================================================='
Log ("Kanzlei-Zeiterfassung – " + $(if ($Pruefen) { 'Prüfbericht' } else { 'Installation' }) + " $(Get-Date -Format 'dd.MM.yyyy HH:mm')")
Log "Rechner: $env:COMPUTERNAME   Benutzer: $env:USERNAME"
try {
    $os = Get-CimInstance Win32_OperatingSystem
    Log "Windows: $($os.Caption) $($os.Version)"
} catch { Log 'Windows: unbekannt' }
Log "PowerShell: $($PSVersionTable.PSVersion)   Sprachmodus: $($ExecutionContext.SessionState.LanguageMode)"
if ($ExecutionContext.SessionState.LanguageMode -ne 'FullLanguage') {
    Problem 'PowerShell läuft eingeschränkt (z. B. durch AppLocker/Virenschutz). Das Programm kann so nicht laufen – die IT muss den Ordner freigeben.'
}
try {
    foreach ($p in Get-ExecutionPolicy -List) { Log ("Ausführungsrichtlinie {0,-14} {1}" -f $p.Scope, $p.ExecutionPolicy) }
    $mp = (Get-ExecutionPolicy -Scope MachinePolicy); $up = (Get-ExecutionPolicy -Scope UserPolicy)
    if ("$mp" -in @('AllSigned', 'Restricted') -or "$up" -in @('AllSigned', 'Restricted')) {
        Problem 'Eine Richtlinie verbietet PowerShell-Skripte. Das kann nur die IT ändern (Gruppenrichtlinie "Skriptausführung aktivieren").'
    }
} catch { }
$ws = Test-WscriptEnabled
Log "Windows Script Host (wscript): $(if ($ws) { 'verfügbar' } else { 'abgeschaltet' })"

$alles = @('Zeiterfassung-Tray.ps1', 'Zeiterfassung.cmd', 'Zeiterfassung.vbs', 'Zeiterfassung.ico',
           'deinstallieren.cmd', 'Fehlersuche.cmd')
$fehlt = @($alles | Where-Object { -not (Test-Path (Join-Path $Quelle $_)) })
if (-not $Pruefen -and $fehlt.Count) {
    if ($Quelle -like "$env:TEMP*") {
        Problem 'Die Datei wurde direkt aus der ZIP-Datei gestartet. Bitte die ZIP-Datei zuerst entpacken (Rechtsklick › Alle extrahieren) und dann installieren.cmd im entpackten Ordner starten.'
    } else {
        Problem "Im Ordner $Quelle fehlen Dateien: $($fehlt -join ', '). Wurde etwas vom Virenschutz entfernt?"
    }
}

# Serveradresse
$serverTxt = @((Join-Path $DataDir 'server.txt'), (Join-Path $Quelle 'server.txt'),
               (Join-Path $env:LOCALAPPDATA 'Kanzlei-Zeiterfassung\server.txt'),
               (Join-Path $env:ProgramFiles 'Kanzlei-Zeiterfassung\server.txt')) |
    Where-Object { Test-Path $_ } | Select-Object -First 1
$server = if ($serverTxt) { ((Get-Content $serverTxt -Raw) -as [string]).Trim().TrimEnd('/') } else { '' }
if ($server) {
    Log "Serveradresse: $server  (aus $serverTxt)"
    try {
        $h = Invoke-RestMethod -Uri "$server/api/health" -TimeoutSec 5 -UseBasicParsing
        Log "Server erreichbar, Version $($h.version)" 'Green'
    } catch { Problem "Server $server nicht erreichbar ($($_.Exception.Message)). Adresse prüfen bzw. ob der Server-PC läuft." }
} else { Log 'Serveradresse: noch keine (das Programm fragt beim Start danach)' }

$laufend = @(Get-TrayProcesses)
Log "Laufende Uhr-Symbol-Programme: $($laufend.Count)"

# ------------------------------------------------------------------ Installieren
if (-not $Pruefen -and $fehlt.Count -eq 0) {
    $Ziel = if ($AlleBenutzer) { Join-Path $env:ProgramFiles 'Kanzlei-Zeiterfassung' } else { Join-Path $env:LOCALAPPDATA 'Kanzlei-Zeiterfassung' }
    Log "Installiere nach $Ziel"
    foreach ($p in $laufend) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Force -Path $Ziel | Out-Null
    $kopiert = $true
    foreach ($f in $alles + @('server.txt', 'installieren.ps1', 'Pruefbericht.cmd')) {
        $src = Join-Path $Quelle $f
        if (-not (Test-Path $src)) { continue }
        try { Copy-Item -Force $src $Ziel -ErrorAction Stop }
        catch { $kopiert = $false; Problem "Konnte $f nicht kopieren: $($_.Exception.Message)" }
    }
    # Aus dem Internet/ZIP stammende Dateien sind von Windows markiert – Markierung entfernen
    Get-ChildItem $Ziel -File | ForEach-Object { try { Unblock-File -LiteralPath $_.FullName } catch { } }
    if (-not $AlleBenutzer -and (Test-Path (Join-Path $Quelle 'server.txt'))) {
        Remove-Item (Join-Path $DataDir 'server.txt') -ErrorAction SilentlyContinue
    }
    Remove-Item (Join-Path $DataDir 'kein-autostart.txt') -ErrorAction SilentlyContinue

    # Starter: wscript + .vbs (kein Fenster). Ist wscript abgeschaltet: PowerShell direkt,
    # über conhost --headless (kein Fenster, Windows 10 ab 1809 / Windows 11).
    $sys = [Environment]::GetFolderPath('System')
    $ps1 = Join-Path $Ziel 'Zeiterfassung-Tray.ps1'
    if ($ws) {
        $target = Join-Path $sys 'wscript.exe'; $args0 = '"' + (Join-Path $Ziel 'Zeiterfassung.vbs') + '"'
    } else {
        $psArgs = "-NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File `"$ps1`" -Programmordner `"$Ziel`" -Versteckt"
        if (Test-Path (Join-Path $sys 'conhost.exe')) {
            $target = Join-Path $sys 'conhost.exe'; $args0 = "--headless powershell.exe $psArgs"
        } else {
            $target = Join-Path $sys 'WindowsPowerShell\v1.0\powershell.exe'; $args0 = $psArgs
        }
        Log "wscript abgeschaltet – Start über $target"
    }
    $sh = New-Object -ComObject WScript.Shell
    $links = if ($AlleBenutzer) { @('CommonStartup', 'CommonPrograms', 'CommonDesktopDirectory') } else { @('Startup', 'Programs', 'Desktop') }
    foreach ($ort in $links) {
        try {
            $p = Join-Path ([Environment]::GetFolderPath($ort)) 'Kanzlei-Zeiterfassung.lnk'
            $s = $sh.CreateShortcut($p)
            $s.TargetPath = $target
            $s.Arguments = $args0 + $(if ($ws -and $ort -like '*Startup') { ' /autostart' } else { '' })
            $s.WorkingDirectory = $Ziel
            $s.IconLocation = (Join-Path $Ziel 'Zeiterfassung.ico') + ',0'
            $s.Description = 'Kanzlei-Zeiterfassung'
            $s.WindowStyle = 7
            $s.Save()
            Log "Verknüpfung: $p"
        } catch { Problem "Verknüpfung ($ort) nicht anlegbar: $($_.Exception.Message)" }
    }

    if (-not $AlleBenutzer -and $kopiert) {
        Log 'Starte das Uhr-Symbol …'
        try { Start-Process -FilePath $target -ArgumentList $args0 -WorkingDirectory $env:LOCALAPPDATA } catch { Problem "Start nicht möglich: $($_.Exception.Message)" }
        $ok = $false
        for ($i = 0; $i -lt 15; $i++) {
            Start-Sleep -Seconds 1
            if (@(Get-TrayProcesses).Count -gt 0) { $ok = $true; if ($i -ge 4) { break } }
        }
        if ($ok -and @(Get-TrayProcesses).Count -gt 0) {
            Log 'Das Uhr-Symbol läuft (unten rechts, ggf. hinter dem Pfeil ˄).' 'Green'
        } else {
            Problem 'Das Uhr-Symbol hat sich nach dem Start gleich wieder beendet oder ist nicht gestartet.'
            $prot = Join-Path $DataDir 'protokoll.txt'
            if (Test-Path $prot) {
                Log '--- Letzte Zeilen aus protokoll.txt ---'
                Get-Content $prot -Tail 15 | ForEach-Object { Log $_ }
            } else { Log 'Kein Protokoll vorhanden – das Programm ist gar nicht angelaufen (Virenschutz? Richtlinie?).' }
        }
    }
}

# ------------------------------------------------------------------ Ergebnis
Log '------------------------------------------------------------------'
if ($script:Probleme.Count -eq 0) {
    Log $(if ($Pruefen) { 'Keine Probleme gefunden.' } else { 'Fertig. Die Zeiterfassung startet ab jetzt automatisch mit Windows.' }) 'Green'
} else {
    Log 'Es gab Probleme. Bitte die Datei "Zeiterfassung-Pruefbericht.txt" vom Desktop an die Verwaltung schicken.' 'Yellow'
}
if ($Pruefen -or $script:Probleme.Count) {
    $ziel = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Zeiterfassung-Pruefbericht.txt'
    try {
        $text = @($script:Bericht)
        $prot = Join-Path $DataDir 'protokoll.txt'
        if ($Pruefen -and (Test-Path $prot)) { $text += '--- Letzte Zeilen aus protokoll.txt ---'; $text += Get-Content $prot -Tail 30 }
        Set-Content -Path $ziel -Value $text -Encoding UTF8
        if (-not $Still) { Start-Process notepad.exe $ziel }
    } catch { }
}
if ($script:Probleme.Count) { exit 2 } else { exit 0 }
