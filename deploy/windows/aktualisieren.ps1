<#
  Zeiterfassung installieren oder aktualisieren – ohne Befehle eintippen.

  Wird aufgerufen
   - über das Symbol "Zeiterfassung aktualisieren" auf dem Desktop bzw. im Startmenü des
     Servers (legt installieren.ps1 an): lädt die neueste Version herunter und installiert sie,
   - über "Zeiterfassung installieren.cmd" im entpackten Ordner: installiert diesen Ordner
     (Parameter -Quelle, ohne Herunterladen).

  Holt sich selbst Administratorrechte (Windows fragt nach), ruft dann installieren.ps1 auf und
  lässt das Fenster am Ende offen. Klappt das Herunterladen nicht, wird eine im Browser geladene
  ZIP-Datei aus dem Ordner "Downloads" angeboten.
#>
param(
    [string]$Ziel = 'C:\Kanzlei-Zeiterfassung',
    [string]$Quelle = '',
    [string]$Downloads = "$env:USERPROFILE\Downloads"
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # sonst lädt Windows PowerShell 5.1 sehr langsam
$ZipAdresse = 'https://github.com/LukasKleene/kanzlei-zeiterfassung/archive/refs/heads/main.zip'
$Ziel = $Ziel.TrimEnd('\')

function Get-Version([string]$Ordner) {
    $datei = "$Ordner\zeiterfassung\__init__.py"
    if (-not (Test-Path -LiteralPath $datei)) { return $null }
    $m = Select-String -LiteralPath $datei -Pattern '__version__\s*=\s*"([^"]+)"' | Select-Object -First 1
    if ($m) { return [version]$m.Matches[0].Groups[1].Value }
    return $null
}

function Test-Administrator {
    ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Expand-Paket([string]$Zip, [string]$Nach) {
    # Entpackt in einen leeren Ordner und gibt den Programmordner darin zurück
    if (Test-Path -LiteralPath $Nach) { Remove-Item -LiteralPath $Nach -Recurse -Force }
    Expand-Archive -LiteralPath $Zip -DestinationPath $Nach -Force
    $o = Get-ChildItem -LiteralPath $Nach -Directory |
        Where-Object { Test-Path -LiteralPath "$($_.FullName)\deploy\windows\installieren.ps1" } | Select-Object -First 1
    if (-not $o) { throw "In $Zip wurde kein Programm gefunden." }
    return $o.FullName
}

function Get-Paket([string]$Arbeit) {
    try {
        Write-Host 'Lade die neueste Version herunter ...'
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        $zip = "$Arbeit\main.zip"
        Invoke-WebRequest -Uri $ZipAdresse -OutFile $zip -UseBasicParsing
        return Expand-Paket $zip "$Arbeit\paket"
    } catch {
        Write-Host "Das Herunterladen hat nicht geklappt: $($_.Exception.Message)" -ForegroundColor Yellow
    }
    $lokal = Get-ChildItem -Path "$Downloads\kanzlei-zeiterfassung*.zip" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $lokal) {
        throw "Bitte die ZIP-Datei im Browser herunterladen (GitHub: Code > Download ZIP), im Ordner $Downloads lassen und das Symbol erneut anklicken."
    }
    Write-Host "Gefunden: $($lokal.FullName) vom $($lokal.LastWriteTime.ToString('dd.MM.yyyy HH:mm'))"
    if ((Read-Host 'Diese Datei verwenden? (j/n)') -notmatch '^\s*j') { return $null }
    return Expand-Paket $lokal.FullName "$Arbeit\paket"
}

function Invoke-Aktualisierung {
    if (-not $Quelle) {
        # Nur Administratoren dürfen hier schreiben, denn der Inhalt läuft mit Administratorrechten
        $arbeit = "$Ziel\update"
        New-Item -ItemType Directory -Force -Path $arbeit | Out-Null
        & icacls.exe $arbeit /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Die Zugriffsrechte für $arbeit konnten nicht gesetzt werden." }
        $script:Quelle = Get-Paket $arbeit
        if (-not $script:Quelle) { Write-Host 'Abgebrochen, es wurde nichts geändert.'; return }
    }
    $neu = Get-Version $Quelle
    $alt = Get-Version "$Ziel\programm"
    if (-not $neu) { throw "Im Ordner $Quelle wurde kein Programm gefunden." }
    if ($alt -and $neu -le $alt) {
        Write-Host ''
        if ($neu -eq $alt) { Write-Host "Version $alt ist bereits installiert, es gibt nichts Neueres." -ForegroundColor Green }
        else { Write-Host "Achtung: Installiert ist $alt, das Paket enthält die ältere Version $neu." -ForegroundColor Yellow }
        if ((Read-Host 'Trotzdem installieren? (j/n)') -notmatch '^\s*j') { return }
    }
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$Quelle\deploy\windows\installieren.ps1" -Ziel $Ziel
    if ($LASTEXITCODE -ne 0) { throw 'Die Installation wurde nicht abgeschlossen (Meldung siehe oben).' }
}

$code = 0
try {
    if (-not (Test-Administrator)) {
        Write-Host 'Windows fragt gleich nach Administratorrechten – bitte mit "Ja" bestätigen.'
        $a = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Ziel `"$Ziel`" -Downloads `"$Downloads`""
        if ($Quelle) { $a += " -Quelle `"$Quelle`"" }
        try { Start-Process powershell.exe -Verb RunAs -ArgumentList $a }
        catch { throw 'Ohne Administratorrechte geht es nicht. Es wurde nichts geändert.' }
        exit 0
    }
    Invoke-Aktualisierung
} catch {
    Write-Host ''
    Write-Host "FEHLER: $($_.Exception.Message)" -ForegroundColor Red
    $code = 1
}
Write-Host ''
Read-Host 'Zum Schließen die Eingabetaste drücken' | Out-Null
exit $code
