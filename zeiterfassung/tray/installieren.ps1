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

function Stop-TrayProcesses {
    # Alle Prozesse mit Zeiterfassung-Tray.ps1 in der Befehlszeile (powershell, conhost …), außer uns
    $ps = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
            Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -like '*Zeiterfassung-Tray.ps1*' })
    foreach ($p in $ps) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    foreach ($p in $ps) { Wait-Process -Id $p.ProcessId -Timeout 10 -ErrorAction SilentlyContinue }
    if ($ps.Count) { Start-Sleep -Milliseconds 500 }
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
    # Laufendes Uhr-Symbol beenden und warten, bis es wirklich weg ist – sonst ist
    # Zeiterfassung-Tray.ps1 noch in Benutzung und lässt sich nicht überschreiben.
    if ($laufend.Count) { Log 'Beende das laufende Uhr-Symbol für die Installation …' }
    Stop-TrayProcesses
    New-Item -ItemType Directory -Force -Path $Ziel | Out-Null
    $kopiert = $true
    foreach ($f in $alles + @('server.txt', 'installieren.ps1', 'Pruefbericht.cmd')) {
        $src = Join-Path $Quelle $f
        if (-not (Test-Path $src)) { continue }
        $fehler = $null
        for ($versuch = 1; $versuch -le 6; $versuch++) {
            try { Copy-Item -Force $src $Ziel -ErrorAction Stop; $fehler = $null; break }
            catch { $fehler = $_.Exception.Message; Stop-TrayProcesses; Start-Sleep -Seconds 1 }
        }
        if ($fehler) {
            $kopiert = $false
            Problem "Konnte $f nicht kopieren: $fehler Bitte das Uhr-Symbol über Rechtsklick › Beenden schließen (oder den PC neu starten) und die Installation wiederholen."
        }
    }
    # Aus dem Internet/ZIP stammende Dateien sind von Windows markiert – Markierung entfernen
    Get-ChildItem $Ziel -File | ForEach-Object { try { Unblock-File -LiteralPath $_.FullName } catch { } }
    if (-not $AlleBenutzer -and (Test-Path (Join-Path $Quelle 'server.txt'))) {
        Remove-Item (Join-Path $DataDir 'server.txt') -ErrorAction SilentlyContinue
    }
    Remove-Item (Join-Path $DataDir 'kein-autostart.txt') -ErrorAction SilentlyContinue

    # Startwege ohne Fenster. Welcher funktioniert, hängt vom PC ab (auf manchen verhindert z. B.
    # der Virenschutz, dass wscript PowerShell startet). Darum der Reihe nach ausprobieren und den
    # ersten, der wirklich läuft, in starter.txt festhalten. Das Programm nutzt ihn dann überall.
    $sys = [Environment]::GetFolderPath('System')
    $ps1 = Join-Path $Ziel 'Zeiterfassung-Tray.ps1'
    $psArgs = "-NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File `"$ps1`" -Programmordner `"$Ziel`" -Versteckt"
    function Get-Weg([string]$name, [bool]$auto) {
        switch ($name) {
            'vbs'     { return @{ File = (Join-Path $sys 'wscript.exe');
                                  Args = '"' + (Join-Path $Ziel 'Zeiterfassung.vbs') + '"' + $(if ($auto) { ' /autostart' } else { '' }) } }
            'conhost' { return @{ File = (Join-Path $sys 'conhost.exe');
                                  Args = "--headless powershell.exe $psArgs" + $(if ($auto) { ' -Autostart' } else { '' }) } }
            default   { return @{ File = (Join-Path $sys 'WindowsPowerShell\v1.0\powershell.exe');
                                  Args = $psArgs + $(if ($auto) { ' -Autostart' } else { '' }) } }
        }
    }
    $build = 0; try { $build = [Environment]::OSVersion.Version.Build } catch { }
    $wege = if ($build -ge 22000) { @('vbs', 'conhost', 'direkt') } else { @('conhost', 'direkt', 'vbs') }
    $wege = @($wege | Where-Object { ($_ -ne 'vbs' -or $ws) -and ($_ -ne 'conhost' -or (Test-Path (Join-Path $sys 'conhost.exe'))) })
    $StarterFile = Join-Path $DataDir 'starter.txt'
    Remove-Item (Join-Path $DataDir 'neustart-versucht.txt') -ErrorAction SilentlyContinue

    $weg = $null
    if ($AlleBenutzer) {
        # Für alle Benutzer lässt sich hier nichts ausprobieren: wscript meiden, das ist der
        # Weg, der auf einzelnen PCs blockiert wird.
        $weg = if ($wege -contains 'conhost') { 'conhost' } else { 'direkt' }
        Log "Startweg für alle Benutzer: $weg"
    } elseif ($kopiert) {
        foreach ($w in $wege) {
            Stop-TrayProcesses
            try { Set-Content -Path $StarterFile -Value $w -Encoding ASCII } catch { }
            $c = Get-Weg $w $false
            Log "Probiere Startweg '$w' …"
            try { Start-Process -FilePath $c.File -ArgumentList $c.Args -WorkingDirectory $env:LOCALAPPDATA }
            catch { Log "  Start nicht möglich: $($_.Exception.Message)"; continue }
            $seit = $null
            for ($i = 0; $i -lt 15; $i++) {
                Start-Sleep -Seconds 1
                if (@(Get-TrayProcesses).Count -gt 0) {
                    if ($null -eq $seit) { $seit = $i } elseif ($i - $seit -ge 3) { break }
                } else { $seit = $null }
            }
            if ($null -ne $seit -and @(Get-TrayProcesses).Count -gt 0) { $weg = $w; break }
            Log "  Startweg '$w' hat nicht funktioniert."
        }
        if ($weg) {
            Log "Das Uhr-Symbol läuft (Startweg '$weg'; unten rechts, ggf. hinter dem Pfeil ˄)." 'Green'
        } else {
            $weg = 'direkt'
            Problem 'Das Uhr-Symbol hat sich auf keinem Weg starten lassen (oder sich gleich wieder beendet).'
            $prot = Join-Path $DataDir 'protokoll.txt'
            if (Test-Path $prot) {
                Log '--- Letzte Zeilen aus protokoll.txt ---'
                Get-Content $prot -Tail 15 | ForEach-Object { Log $_ }
            } else { Log 'Kein Protokoll vorhanden – das Programm ist gar nicht angelaufen (Virenschutz? Richtlinie?).' }
        }
        try { Set-Content -Path $StarterFile -Value $weg -Encoding ASCII } catch { }
    } else { $weg = 'direkt' }

    $sh = New-Object -ComObject WScript.Shell
    $links = if ($AlleBenutzer) { @('CommonStartup', 'CommonPrograms', 'CommonDesktopDirectory') } else { @('Startup', 'Programs', 'Desktop') }
    foreach ($ort in $links) {
        try {
            $p = Join-Path ([Environment]::GetFolderPath($ort)) 'Kanzlei-Zeiterfassung.lnk'
            $c = Get-Weg $weg ($ort -like '*Startup')
            $s = $sh.CreateShortcut($p)
            $s.TargetPath = $c.File
            $s.Arguments = $c.Args
            $s.WorkingDirectory = $Ziel
            $s.IconLocation = (Join-Path $Ziel 'Zeiterfassung.ico') + ',0'
            $s.Description = 'Kanzlei-Zeiterfassung'
            $s.WindowStyle = 7
            $s.Save()
            Log "Verknüpfung: $p"
        } catch { Problem "Verknüpfung ($ort) nicht anlegbar: $($_.Exception.Message)" }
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
