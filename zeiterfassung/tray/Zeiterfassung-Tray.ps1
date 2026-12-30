<#
  Kanzlei-Zeiterfassung – Tray-Programm (Uhr-Symbol im Infobereich der Taskleiste)

  Rechtsklick: Arbeit beginnen (auch mit geänderter Startzeit), Pause, Feierabend,
               Zeiterfassung öffnen, Mit Windows starten, Abmelden, Beenden.
  Doppelklick: öffnet die Zeiterfassung im Browser.

  Zusätzlich:
   - Morgens (Programmstart oder erstes Entsperren des Tages): "Arbeitszeit beginnen?" mit
     änderbarer Startzeit. Ohne Änderung rechnet der Server die Minute fürs Hochfahren dazu.
   - Beim Herunterfahren mit laufender Zeit: Hinweis mit "Feierabend buchen und herunterfahren".
   - Wurde das Ausstempeln vergessen: Vorschlag für das Ende (Zeitpunkt, an dem der Rechner
     zuletzt benutzt wurde) und – falls heute noch nicht gestempelt – für den Beginn heute.
   - Aktualisiert sich selbst vom Zeiterfassungs-Server.

  Benötigt nur Windows PowerShell 5.1 (in Windows 10/11 enthalten), keine Installation, keine
  Administratorrechte, kein Internet. Die Serveradresse steht in "server.txt". Der
  Anmeldeschlüssel wird mit der Windows-Datenschutz-API (DPAPI) verschlüsselt im
  Benutzerprofil gespeichert.
#>
param([string]$Programmordner = $PSScriptRoot,
      [switch]$Versteckt,   # ohne Fenster gestartet (über starter.txt gewählten Weg)
      [switch]$Autostart,   # aus der Autostart-Verknüpfung
      [switch]$Sichtbar)    # aus Fehlersuche.cmd: Fenster bewusst offen lassen

$ErrorActionPreference = 'Stop'

# ---- Protokoll für die Fehlersuche: %APPDATA%\Kanzlei-Zeiterfassung\protokoll.txt
$DataDir = Join-Path $env:APPDATA 'Kanzlei-Zeiterfassung'        # Einstellungen, Anmeldung
$LogFile = Join-Path $DataDir 'protokoll.txt'
try { New-Item -ItemType Directory -Force -Path $DataDir | Out-Null } catch { }
function Write-Log([string]$text) {
    try {
        if ((Test-Path $LogFile) -and (Get-Item $LogFile).Length -gt 200KB) {
            Move-Item -Force $LogFile "$LogFile.alt"
        }
        Add-Content -Path $LogFile -Encoding UTF8 -Value ((Get-Date).ToString('yyyy-MM-dd HH:mm:ss') + '  ' + $text)
    } catch { }
}
# Unerwarteter Fehler beim Start: sichtbar melden statt still zu verschwinden
trap {
    $m = $_.Exception.Message
    Write-Log ("FEHLER: $m | " + $_.InvocationInfo.PositionMessage)
    try {
        Add-Type -AssemblyName System.Windows.Forms
        [void][System.Windows.Forms.MessageBox]::Show(
            "Das Uhr-Symbol der Zeiterfassung konnte nicht starten:`n`n$m`n`nDetails stehen in:`n$LogFile",
            'Kanzlei-Zeiterfassung', 'OK', 'Error', 'Button1', 'DefaultDesktopOnly')
    } catch { }
    exit 1
}
Write-Log "Start aus $PSCommandPath (PowerShell $($PSVersionTable.PSVersion), Sprachmodus $($ExecutionContext.SessionState.LanguageMode))"

# ---- Ohne Fenster laufen
# Unter Windows 11 (Windows-Terminal als Standard) bleibt beim Start über "powershell -WindowStyle
# Hidden" ein PowerShell-Fenster offen. Über Zeiterfassung.vbs (wscript) gestartet, gibt es kein
# Fenster. Ältere Installationen starten noch über Zeiterfassung.cmd: Dann legt das Programm die
# .vbs an, stellt die Verknüpfungen um und startet sich einmal ohne Fenster neu.
$VbsText = @'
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
'@
$LocalDir = Join-Path $env:LOCALAPPDATA 'Kanzlei-Zeiterfassung'
function Test-WscriptEnabled {
    foreach ($k in @('HKCU:\Software\Microsoft\Windows Script Host\Settings',
                     'HKLM:\Software\Microsoft\Windows Script Host\Settings')) {
        try { if ("$((Get-ItemProperty -Path $k -Name Enabled -ErrorAction Stop).Enabled)" -eq '0') { return $false } } catch { }
    }
    return (Test-Path (Join-Path $env:SystemRoot 'System32\wscript.exe'))
}
# Startweg ohne Fenster – in %APPDATA%\Kanzlei-Zeiterfassung\starter.txt festgehalten
# (die Installation probiert die Wege der Reihe nach aus und merkt sich den, der funktioniert):
#   vbs      wscript + Zeiterfassung.vbs (Windows 11, kein Fenster)
#   conhost  conhost.exe --headless powershell …  (Windows 10 ab 1809 / 11, kein Fenster)
#   direkt   powershell -WindowStyle Hidden …  (immer verfügbar; unter Windows 11 evtl. sichtbares Fenster)
# Auf manchen PCs verhindert z. B. der Virenschutz, dass wscript PowerShell startet. Darum gilt:
# Schlägt ein Neustart ohne Fenster fehl, fällt das Programm beim nächsten Start auf "direkt" zurück.
$StarterFile = Join-Path $DataDir 'starter.txt'
$RelaunchMarker = Join-Path $DataDir 'neustart-versucht.txt'
function Get-Starter {
    $t = ''
    try { if (Test-Path $StarterFile) { $t = ([string](Get-Content $StarterFile -Raw)).Trim() } } catch { }
    if ($t -in @('vbs', 'conhost', 'direkt')) { return $t }
    # Ältere Installation ohne starter.txt: ohne Fenster gestartet -> Weg der Verknüpfung übernehmen
    if ($Versteckt) {
        try {
            $w = New-Object -ComObject WScript.Shell
            foreach ($ort in @('Startup', 'Programs')) {
                $p = Join-Path ([Environment]::GetFolderPath($ort)) 'Kanzlei-Zeiterfassung.lnk'
                if (-not (Test-Path $p)) { continue }
                $z = [IO.Path]::GetFileName($w.CreateShortcut($p).TargetPath).ToLower()
                if ($z -eq 'wscript.exe') { return 'vbs' }
                if ($z -eq 'conhost.exe') { return 'conhost' }
            }
        } catch { }
    }
    return 'direkt'
}
function Set-Starter([string]$t) {
    try { Set-Content -Path $StarterFile -Value $t -Encoding ASCII; Write-Log "Startweg: $t" } catch { }
}
function Get-TrayScript {
    $f = Join-Path $LocalDir 'Zeiterfassung-Tray.ps1'
    if (Test-Path $f) { return $f }
    return (Join-Path $Programmordner 'Zeiterfassung-Tray.ps1')
}
function Get-Launcher {
    if (-not (Test-WscriptEnabled)) { return $null }
    foreach ($d in @($Programmordner, $LocalDir)) {
        $f = Join-Path $d 'Zeiterfassung.vbs'
        if ($d -and (Test-Path $f)) { return $f }
    }
    try {
        New-Item -ItemType Directory -Force -Path $LocalDir | Out-Null
        $f = Join-Path $LocalDir 'Zeiterfassung.vbs'
        $t = $VbsText
        if ($Programmordner -and ($Programmordner.TrimEnd('\') -ne $LocalDir.TrimEnd('\'))) {
            $t = $t.Replace('programm = fso.GetParentFolderName(WScript.ScriptFullName)',
                            'programm = "' + $Programmordner.TrimEnd('\') + '"')
        }
        [IO.File]::WriteAllText($f, $t.Replace("`r`n", "`n").Replace("`n", "`r`n"), [Text.Encoding]::Default)
        Write-Log "Zeiterfassung.vbs angelegt: $f"
        return $f
    } catch { Write-Log "Zeiterfassung.vbs nicht anlegbar: $($_.Exception.Message)"; return $null }
}
# Programm und Argumente für den gewählten Startweg
function Get-StartCommand([string]$starter, [bool]$autostart = $false) {
    $sys = [Environment]::GetFolderPath('System')
    $ps = "-NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File `"$(Get-TrayScript)`" -Programmordner `"$($Programmordner.TrimEnd('\'))`" -Versteckt"
    if ($autostart) { $ps += ' -Autostart' }
    if ($starter -eq 'vbs') {
        $vbs = Get-Launcher
        if ($vbs) { return @{ File = (Join-Path $sys 'wscript.exe'); Args = ('"' + $vbs + '"' + $(if ($autostart) { ' /autostart' } else { '' })) } }
        $starter = 'conhost'
    }
    if ($starter -eq 'conhost' -and (Test-Path (Join-Path $sys 'conhost.exe'))) {
        return @{ File = (Join-Path $sys 'conhost.exe'); Args = "--headless powershell.exe $ps" }
    }
    return @{ File = (Join-Path $sys 'WindowsPowerShell\v1.0\powershell.exe'); Args = $ps }
}
function Set-ShortcutStart($s, [string]$starter, [bool]$autostart) {
    $c = Get-StartCommand $starter $autostart
    $s.TargetPath = $c.File
    $s.Arguments = $c.Args
    $s.WorkingDirectory = $LocalDir
    $s.WindowStyle = 7
    foreach ($d in @($Programmordner, $LocalDir)) {
        $ico = Join-Path $d 'Zeiterfassung.ico'
        if ($d -and (Test-Path $ico)) { $s.IconLocation = "$ico,0"; break }
    }
}
function Repair-Shortcuts([string]$starter) {
    # Nur die eigenen Verknüpfungen des angemeldeten Benutzers auf den Startweg einstellen
    $w = New-Object -ComObject WScript.Shell
    foreach ($ort in @('Startup', 'Programs', 'Desktop')) {
        $p = Join-Path ([Environment]::GetFolderPath($ort)) 'Kanzlei-Zeiterfassung.lnk'
        try {
            if (-not (Test-Path $p)) { continue }
            $s = $w.CreateShortcut($p)
            $old = "$($s.TargetPath) $($s.Arguments)"
            Set-ShortcutStart $s $starter ($ort -eq 'Startup')
            if ("$($s.TargetPath) $($s.Arguments)" -ne $old) { $s.Save(); Write-Log "Verknüpfung auf Startweg '$starter' gestellt: $p" }
        } catch { Write-Log "Verknüpfung nicht umstellbar ($p): $($_.Exception.Message)" }
    }
}

if ($Autostart -and (Test-Path (Join-Path $DataDir 'kein-autostart.txt'))) { exit 0 }
if ($Versteckt) {
    Remove-Item $RelaunchMarker -ErrorAction SilentlyContinue
} elseif (-not $Sichtbar) {
    $starter = Get-Starter
    if (Test-Path $RelaunchMarker) {
        # Der letzte Neustart ohne Fenster ist nie angekommen (z. B. Virenschutz blockiert wscript)
        Remove-Item $RelaunchMarker -ErrorAction SilentlyContinue
        Write-Log "Neustart über '$starter' kam nicht an – künftig direkter Start."
        Set-Starter 'direkt'
        Repair-Shortcuts 'direkt'
    } elseif ($starter -ne 'direkt') {
        Repair-Shortcuts $starter
        $c = Get-StartCommand $starter
        Write-Log "Mit Fenster gestartet – starte ohne Fenster neu ($starter)."
        Set-Content -Path $RelaunchMarker -Value (Get-Date).ToString('s')
        Start-Process -FilePath $c.File -ArgumentList $c.Args -WorkingDirectory $env:LOCALAPPDATA
        exit 0
    }
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName Microsoft.VisualBasic
[System.Windows.Forms.Application]::EnableVisualStyles()

# ---- Nur eine Instanz je Benutzer
# Läuft das Programm schon (Symbol unter Windows 11 oft unter dem Pfeil ˄ versteckt), meldet sich
# die laufende Instanz und holt ein offenes Fenster nach vorn. Antwortet sie nicht (hängt), kann
# man sie beenden und neu starten – statt dass ein zweiter Start stillschweigend endet.
$PingName = 'Local\KanzleiZeiterfassungTrayZeigen'
$AckName  = 'Local\KanzleiZeiterfassungTrayDa'
function Stop-OtherInstances {
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like '*Zeiterfassung-Tray.ps1*' -and $_.ProcessId -ne $PID } |
        ForEach-Object { Write-Log "Beende hängende Instanz $($_.ProcessId)"; Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}
$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, 'Local\KanzleiZeiterfassungTray', [ref]$createdNew)
if (-not $createdNew) {
    Write-Log 'Läuft bereits – frage die laufende Instanz.'
    $ping = New-Object System.Threading.EventWaitHandle($false, 'AutoReset', $PingName)
    $ack  = New-Object System.Threading.EventWaitHandle($false, 'AutoReset', $AckName)
    [void]$ack.Reset()
    [void]$ping.Set()
    if ($ack.WaitOne(4000)) {
        Write-Log 'Laufende Instanz hat geantwortet – zweiter Start beendet.'
        [void][System.Windows.Forms.MessageBox]::Show(
            "Die Zeiterfassung läuft bereits.`n`nDas Uhr-Symbol finden Sie unten rechts in der Taskleiste – unter Windows 11 eventuell hinter dem kleinen Pfeil ˄.`n`nTipp: Das Symbol mit der Maus aus dem Pfeil-Bereich in die Taskleiste ziehen, dann bleibt es immer sichtbar.",
            'Kanzlei-Zeiterfassung', 'OK', 'Information', 'Button1', 'DefaultDesktopOnly')
        exit
    }
    Write-Log 'Laufende Instanz antwortet nicht.'
    $a = [System.Windows.Forms.MessageBox]::Show(
        "Die Zeiterfassung läuft bereits, reagiert aber nicht.`n`nSoll sie beendet und neu gestartet werden?",
        'Kanzlei-Zeiterfassung', 'YesNo', 'Question', 'Button1', 'DefaultDesktopOnly')
    if ($a -ne 'Yes') { exit }
    Stop-OtherInstances
    try { $createdNew = $mutex.WaitOne(5000) } catch [System.Threading.AbandonedMutexException] { $createdNew = $true }
    if (-not $createdNew) { Write-Log 'Mutex nach Neustart nicht frei – beendet.'; exit }
    Write-Log 'Hängende Instanz beendet, starte neu.'
}
# Auf Nachfrage eines zweiten Starts antworten (läuft auch während offener Fenster)
$script:CurrentForm = $null
$script:PingEvent = New-Object System.Threading.EventWaitHandle($false, 'AutoReset', $PingName)
$script:AckEvent  = New-Object System.Threading.EventWaitHandle($false, 'AutoReset', $AckName)
$pingTimer = New-Object System.Windows.Forms.Timer
$pingTimer.Interval = 500
$pingTimer.Add_Tick({
    if (-not $script:PingEvent.WaitOne(0)) { return }
    [void]$script:AckEvent.Set()
    Write-Log 'Zweiter Start gemeldet.'
    try {
        if ($script:CurrentForm) {
            $script:CurrentForm.WindowState = 'Normal'; $script:CurrentForm.TopMost = $true; $script:CurrentForm.Activate()
        } elseif (Get-Variable tray -Scope Script -ErrorAction SilentlyContinue) {
            Show-Balloon 'Die Zeiterfassung läuft – hier ist das Uhr-Symbol.'
        }
    } catch { }
})
$pingTimer.Start()
# Arbeitsordner neutral setzen: sonst bleibt z. B. der entpackte Download-Ordner belegt
try { Set-Location -LiteralPath $env:LOCALAPPDATA; [Environment]::CurrentDirectory = $env:LOCALAPPDATA } catch { }

$AppName   = 'Kanzlei-Zeiterfassung'
$LocalDir  = Join-Path $env:LOCALAPPDATA 'Kanzlei-Zeiterfassung'   # Programm (Aktualisierungen)
$TokenFile = Join-Path $DataDir 'anmeldung.dat'
$UserFile  = Join-Path $DataDir 'benutzername.txt'   # leer = nicht merken
$ServerFileUser = Join-Path $DataDir 'server.txt'
$AskFile   = Join-Path $DataDir 'gefragt-am.txt'
$ActivityFile = Join-Path $DataDir 'zuletzt-benutzt.txt'
$NoAutostartFile = Join-Path $DataDir 'kein-autostart.txt'
$NoShutdownAskFile = Join-Path $DataDir 'beim-herunterfahren-nicht-fragen.txt'
$LinkName  = 'Kanzlei-Zeiterfassung.lnk'
New-Item -ItemType Directory -Force -Path $DataDir, $LocalDir | Out-Null

$script:Server = $null
$script:Token = $null
$script:Status = $null
$script:Locked = $false
$script:Suspended = $false
$script:DialogOpen = $false
$script:LastUpdateCheck = [datetime]::MinValue
$script:ForgottenAsked = $null
$script:HintsShown = @{}

# ------------------------------------------------- Windows-Nachrichten
# Kleines Hilfsfenster (unsichtbar), das Herunterfahren, Sperren/Entsperren und Ruhezustand
# meldet. Läuft im selben Thread wie das Symbol, daher ohne Umwege nutzbar.
$script:HasMessages = $true
if (-not ('KzNachrichten' -as [type])) {
  try {
    Add-Type -ReferencedAssemblies System.Windows.Forms -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Windows.Forms;
public class KzNachrichten : NativeWindow {
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern bool ShutdownBlockReasonCreate(IntPtr hWnd, string reason);
    [DllImport("user32.dll")]
    public static extern bool ShutdownBlockReasonDestroy(IntPtr hWnd);
    [DllImport("wtsapi32.dll")]
    static extern bool WTSRegisterSessionNotification(IntPtr hWnd, int flags);

    public event EventHandler Herunterfahren;   // Windows fragt, ob beendet werden darf
    public event EventHandler Beendet;          // Windows fährt jetzt wirklich herunter
    public event EventHandler Gesperrt;
    public event EventHandler Entsperrt;
    public event EventHandler Ruhezustand;
    public event EventHandler Aufgewacht;
    public bool Blockieren;

    public KzNachrichten() {
        CreateHandle(new CreateParams());
        try { WTSRegisterSessionNotification(Handle, 0); } catch { }
    }

    void Melden(EventHandler h) {
        if (h != null) { try { h(this, EventArgs.Empty); } catch { } }
    }

    protected override void WndProc(ref Message m) {
        switch (m.Msg) {
            case 0x0011:   // WM_QUERYENDSESSION
                Melden(Herunterfahren);
                m.Result = Blockieren ? IntPtr.Zero : (IntPtr)1;
                return;
            case 0x0016:   // WM_ENDSESSION
                if (m.WParam != IntPtr.Zero) Melden(Beendet);
                break;
            case 0x02B1:   // WM_WTSSESSION_CHANGE
                if ((int)m.WParam == 7) Melden(Gesperrt);
                else if ((int)m.WParam == 8) Melden(Entsperrt);
                break;
            case 0x0218:   // WM_POWERBROADCAST
                int w = (int)m.WParam;
                if (w == 4) Melden(Ruhezustand);
                else if (w == 7 || w == 0x12) Melden(Aufgewacht);
                break;
        }
        base.WndProc(ref m);
    }
}
'@
  } catch {
    # z. B. Virenscanner blockiert das Übersetzen: dann ohne Hinweis beim Herunterfahren weiter
    $script:HasMessages = $false
    Write-Log "Hinweis: Windows-Meldungen nicht verfügbar ($($_.Exception.Message))"
  }
}

# ------------------------------------------------------------------ Hilfen
function Read-Text([string]$f) {
    if (Test-Path $f) { try { return ([string](Get-Content $f -Raw)).Trim() } catch { } }
    return ''
}

# "localhost" zeigt auf den eigenen PC – nur brauchbar, wenn der Server auf diesem PC läuft
function Test-LocalAddress([string]$u) {
    try { $h = ([Uri]$u).Host.ToLower() } catch { return $false }
    return ($h -eq 'localhost' -or $h -eq '::1' -or $h -eq '[::1]' -or $h.StartsWith('127.'))
}
function Test-ServerReachable([string]$u) {
    try { Invoke-RestMethod -Uri "$u/api/health" -TimeoutSec 3 -UseBasicParsing | Out-Null; return $true } catch { return $false }
}

function Ask-ServerUrl([string]$current) {
    if (-not $current) { $current = 'http://' }
    # Eigenes Fenster (immer im Vordergrund) statt InputBox, die hinter anderen Fenstern landen kann
    $form = New-Dialog "$AppName – Serveradresse" 380 150
    $l1 = New-Label 'Adresse des Zeiterfassungs-Servers (erhalten Sie von der Verwaltung, z. B. http://PC-148:8080):' 15 14 350
    $box = New-Object System.Windows.Forms.TextBox -Property @{ Location = '15,58'; Width = 350; Text = $current }
    $ok = New-Button 'Übernehmen' 165 104 100
    $no = New-Button 'Abbrechen' 270 104 95
    $no.DialogResult = 'Cancel'
    $form.Controls.AddRange(@($l1, $box, $ok, $no))
    $form.AcceptButton = $ok; $form.CancelButton = $no
    $ok.Add_Click({ $form.DialogResult = 'OK'; $form.Close() })
    $u = $null
    try { if ($form.ShowDialog() -eq 'OK') { $u = $box.Text } } finally { $form.Dispose() }
    if (-not $u -or $u.Trim() -eq 'http://') { Write-Log 'Keine Serveradresse eingegeben.'; return $null }
    $u = $u.Trim().TrimEnd('/')
    if ($u -notmatch '^https?://') { $u = "http://$u" }
    Set-Content -Path $ServerFileUser -Value $u -Encoding UTF8
    Write-Log "Serveradresse geändert: $u"
    return $u
}

function Get-ServerUrl {
    $skipped = ''
    foreach ($f in @($ServerFileUser, (Join-Path $Programmordner 'server.txt'),
                     (Join-Path $PSScriptRoot 'server.txt'))) {
        $u = (Read-Text $f).TrimEnd('/')
        if (-not $u) { continue }
        if ((Test-LocalAddress $u) -and -not (Test-ServerReachable $u)) {
            Write-Log "Adresse $u aus $f übersprungen (localhost, auf diesem PC läuft kein Server)"
            $skipped = $u
            continue
        }
        return $u
    }
    return (Ask-ServerUrl $(if ($skipped) { 'http://' } else { '' }))
}

function Save-Token([string]$t) {
    $sec = ConvertTo-SecureString $t -AsPlainText -Force
    ConvertFrom-SecureString $sec | Set-Content -Path $TokenFile -Encoding ASCII
}

function Load-Token {
    if (-not (Test-Path $TokenFile)) { return $null }
    try {
        $sec = Get-Content $TokenFile -Raw | ConvertTo-SecureString
        $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
        try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) }
        finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
    } catch { return $null }
}

function Format-Min([int]$m) {
    $sign = if ($m -lt 0) { '-' } else { '' }
    $m = [Math]::Abs($m)
    return ('{0}{1}:{2:00}' -f $sign, [int][Math]::Floor($m / 60), ($m % 60))
}

function Has-Prop($obj, [string]$name) {
    return ($null -ne $obj) -and ($obj.PSObject.Properties.Name -contains $name)
}

function Invoke-Api([string]$Method, [string]$Path, $Body = $null, [int]$Timeout = 10) {
    $headers = @{}
    if ($script:Token) { $headers['Authorization'] = "Bearer $($script:Token)" }
    $params = @{ Method = $Method; Uri = "$($script:Server)$Path"; Headers = $headers;
                 TimeoutSec = $Timeout; UseBasicParsing = $true }
    if ($null -ne $Body) {
        $params['ContentType'] = 'application/json; charset=utf-8'
        $params['Body'] = [Text.Encoding]::UTF8.GetBytes(($Body | ConvertTo-Json -Compress))
    }
    try {
        return Invoke-RestMethod @params
    } catch {
        $code = $null
        $detail = $null
        if ($_.Exception.Response) {
            $code = [int]$_.Exception.Response.StatusCode
            try { $detail = ($_.ErrorDetails.Message | ConvertFrom-Json).detail } catch { }
        }
        if (-not $detail) { $detail = 'Der Server ist nicht erreichbar. Sind Sie im Kanzleinetz?' }
        $err = New-Object System.Exception([string]$detail)
        $err.Data['code'] = $code
        throw $err
    }
}

# Zeitpunkt, an dem der Rechner zuletzt benutzt wurde (nicht gesperrt). Dient als Vorschlag
# für das Ende, wenn das Ausstempeln vergessen wurde.
function Save-Activity {
    try { Set-Content -Path $ActivityFile -Value ((Get-Date).ToString('yyyy-MM-ddTHH:mm')) } catch { }
}

# ------------------------------------------------------ Selbstaktualisierung
function Restart-Self {
    $c = Get-StartCommand (Get-Starter)
    $tray.Visible = $false
    try { $mutex.ReleaseMutex(); $mutex.Dispose() } catch { }
    Start-Process -FilePath $c.File -ArgumentList $c.Args -WorkingDirectory $env:LOCALAPPDATA
    [System.Windows.Forms.Application]::Exit()
}

# Lädt eine neue Fassung vom Server, wenn sich die Prüfsumme unterscheidet.
# Gibt $true zurück, wenn eine neue Fassung bereitliegt (dann neu starten).
function Update-Self {
    $script:LastUpdateCheck = Get-Date
    try {
        $v = Invoke-Api 'GET' '/api/tray/version' -Timeout 5
        if (-not (Has-Prop $v 'sha256') -or -not $v.sha256) { return $false }
        $mine = (Get-FileHash -Algorithm SHA256 -LiteralPath $PSCommandPath).Hash.ToLower()
        if ($mine -eq $v.sha256.ToLower()) { return $false }
        $tmp = Join-Path $LocalDir 'Zeiterfassung-Tray.neu'
        Invoke-WebRequest -Uri "$($script:Server)/api/tray/datei/Zeiterfassung-Tray.ps1" `
            -OutFile $tmp -UseBasicParsing -TimeoutSec 20
        if ((Get-FileHash -Algorithm SHA256 -LiteralPath $tmp).Hash.ToLower() -ne $v.sha256.ToLower()) {
            Remove-Item $tmp -ErrorAction SilentlyContinue
            return $false
        }
        Move-Item -Force $tmp (Join-Path $LocalDir 'Zeiterfassung-Tray.ps1')
        return $true
    } catch { Write-Log "Aktualisierung nicht möglich: $($_.Exception.Message)"; return $false }
}

# ------------------------------------------------------ Programmsymbol
# Eigenes Symbol (Zeiterfassung.ico) für Verknüpfungen und Fenster. Fehlt es (ältere
# Installation), wird es vom Server geholt. Außerdem einmalig eine Verknüpfung auf dem Desktop,
# damit man das Uhr-Symbol nach dem Beenden leicht wieder starten kann.
function Get-AppIconPath {
    foreach ($d in @($Programmordner, $LocalDir)) {
        if ($d -and (Test-Path (Join-Path $d 'Zeiterfassung.ico'))) { return (Join-Path $d 'Zeiterfassung.ico') }
    }
    try {
        $f = Join-Path $LocalDir 'Zeiterfassung.ico'
        Invoke-WebRequest -Uri "$($script:Server)/api/tray/datei/Zeiterfassung.ico" -OutFile $f -UseBasicParsing -TimeoutSec 10
        return $f
    } catch { return $null }
}

function Update-AppShortcuts {
    $ico = Get-AppIconPath
    $w = New-Object -ComObject WScript.Shell
    $marker = Join-Path $DataDir 'desktop-verknuepfung.txt'
    $desk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Kanzlei-Zeiterfassung.lnk'
    $common = Join-Path ([Environment]::GetFolderPath('CommonDesktopDirectory')) 'Kanzlei-Zeiterfassung.lnk'
    if (-not (Test-Path $marker)) {
        # nur einmal anlegen: wer sie löscht, bekommt sie nicht wieder
        try {
            if (-not (Test-Path $desk) -and -not (Test-Path $common)) {
                $s = $w.CreateShortcut($desk)
                Set-ShortcutStart $s (Get-Starter) $false
                $s.Description = 'Kanzlei-Zeiterfassung (Uhr-Symbol starten)'
                if ($ico) { $s.IconLocation = "$ico,0" }
                $s.Save()
                Write-Log "Desktop-Verknüpfung angelegt: $desk"
            }
            Set-Content -Path $marker -Value (Get-Date).ToString('yyyy-MM-dd')
        } catch { Write-Log "Desktop-Verknüpfung nicht anlegbar: $($_.Exception.Message)" }
    }
    if (-not $ico) { return }
    foreach ($p in @((Join-Path ([Environment]::GetFolderPath('Startup')) 'Kanzlei-Zeiterfassung.lnk'),
                     (Join-Path ([Environment]::GetFolderPath('Programs')) 'Kanzlei-Zeiterfassung.lnk'), $desk)) {
        try {
            if (-not (Test-Path $p)) { continue }
            $s = $w.CreateShortcut($p)
            if ($s.IconLocation -like '*Zeiterfassung.ico*') { continue }
            $s.IconLocation = "$ico,0"
            $s.Save()
        } catch { }
    }
}

# ------------------------------------------------------------- Dialoge
# Farben wie in der Web-Oberfläche (Corporate Design der Kanzlei)
$Farbe = @{
    Moos    = [System.Drawing.Color]::FromArgb(47, 74, 61)
    Moos2   = [System.Drawing.Color]::FromArgb(62, 97, 80)
    Senf    = [System.Drawing.Color]::FromArgb(236, 185, 0)
    Grund   = [System.Drawing.Color]::FromArgb(246, 244, 239)
    Linie   = [System.Drawing.Color]::FromArgb(226, 221, 211)
    Text    = [System.Drawing.Color]::FromArgb(28, 36, 32)
    Weiss   = [System.Drawing.Color]::White
}
$script:AppIcon = $null

# Alle Steuerelemente eines Fensters einfärben: Hauptknopf moosgrün, weitere Knöpfe weiß mit
# grünem Rand, fette Überschriften in Moosgrün, oben ein schmaler grüner Streifen.
function Set-Theme($form) {
    $form.BackColor = $Farbe.Grund
    $form.ForeColor = $Farbe.Text
    if ($script:AppIcon) { $form.Icon = $script:AppIcon }
    $band = New-Object System.Windows.Forms.Panel
    $band.Dock = 'Top'; $band.Height = 4; $band.BackColor = $Farbe.Moos
    $form.Controls.Add($band)
    foreach ($c in @($form.Controls)) {
        if ($c -is [System.Windows.Forms.Button]) {
            $c.FlatStyle = 'Flat'
            $c.Cursor = [System.Windows.Forms.Cursors]::Hand
            if ($c -eq $form.AcceptButton) {
                $c.BackColor = $Farbe.Moos; $c.ForeColor = $Farbe.Weiss
                $c.FlatAppearance.BorderColor = $Farbe.Moos
                $c.FlatAppearance.MouseOverBackColor = $Farbe.Moos2
                $c.Font = New-Object System.Drawing.Font($c.Font, [System.Drawing.FontStyle]::Bold)
            } else {
                $c.BackColor = $Farbe.Weiss; $c.ForeColor = $Farbe.Moos
                $c.FlatAppearance.BorderColor = $Farbe.Moos
                $c.FlatAppearance.MouseOverBackColor = $Farbe.Linie
            }
        } elseif ($c -is [System.Windows.Forms.Label]) {
            if ($c.Font.Bold) { $c.ForeColor = $Farbe.Moos }
        } elseif ($c -is [System.Windows.Forms.CheckBox]) {
            $c.BackColor = $Farbe.Grund
        }
    }
}

function New-Dialog([string]$title, [int]$w, [int]$h) {
    $f = New-Object System.Windows.Forms.Form
    $f.Text = $title
    $f.ClientSize = New-Object System.Drawing.Size($w, $h)
    $f.StartPosition = 'CenterScreen'
    $f.FormBorderStyle = 'FixedDialog'
    $f.MaximizeBox = $false; $f.MinimizeBox = $false; $f.TopMost = $true
    $f.ShowInTaskbar = $true
    $f.Font = New-Object System.Drawing.Font('Segoe UI', 9.5)
    $f.Add_Load({ try { Set-Theme $this } catch { Write-Log "Farben nicht gesetzt: $($_.Exception.Message)" } })
    $f.Add_Shown({ $script:CurrentForm = $this; $this.Activate() })
    $f.Add_FormClosed({ if ($script:CurrentForm -eq $this) { $script:CurrentForm = $null } })
    return $f
}

function New-Label([string]$text, [int]$x, [int]$y, [int]$w, [int]$h = 0) {
    $l = New-Object System.Windows.Forms.Label
    $l.Text = $text
    $l.Location = New-Object System.Drawing.Point($x, $y)
    if ($h -gt 0) { $l.Size = New-Object System.Drawing.Size($w, $h) }
    else { $l.MaximumSize = New-Object System.Drawing.Size($w, 0); $l.AutoSize = $true }
    return $l
}

function New-Button([string]$text, [int]$x, [int]$y, [int]$w) {
    $b = New-Object System.Windows.Forms.Button
    $b.Text = $text
    $b.Location = New-Object System.Drawing.Point($x, $y)
    $b.Size = New-Object System.Drawing.Size($w, 30)
    return $b
}

# Uhrzeit-Feld zum Durchschreiben: "0800", "800", "8", "08:00", "8.15" werden verstanden.
# Beim Hineinklicken ist der Inhalt markiert, so dass man ihn einfach überschreibt.
function New-TimeBox([int]$x, [int]$y, [datetime]$value) {
    $t = New-Object System.Windows.Forms.TextBox
    $t.Location = New-Object System.Drawing.Point($x, $y)
    $t.Width = 70
    $t.MaxLength = 5
    $t.Text = $value.ToString('HH:mm')
    $t.Add_Enter({ $this.SelectAll() })
    $t.Add_MouseUp({ if ($this.SelectionLength -eq 0) { $this.SelectAll() } })
    $t.Add_Leave({ $hm = ConvertTo-HM $this.Text; if ($hm) { $this.Text = $hm } })
    return $t
}

# Eingabe in "HH:mm" umwandeln; $null, wenn keine gültige Uhrzeit
function ConvertTo-HM([string]$text) {
    $t = ([string]$text).Trim()
    if ($t -match '^(\d{1,2})[:.,](\d{2})$') { $h = [int]$Matches[1]; $m = [int]$Matches[2] }
    elseif ($t -match '^\d{3,4}$') { $h = [int]$t.Substring(0, $t.Length - 2); $m = [int]$t.Substring($t.Length - 2) }
    elseif ($t -match '^\d{1,2}$') { $h = [int]$t; $m = 0 }
    else { return $null }
    if ($h -gt 23 -or $m -gt 59) { return $null }
    return ('{0:00}:{1:00}' -f $h, $m)
}

function Show-Login {
    $form = New-Dialog "$AppName – Anmelden" 340 228
    $l1 = New-Label 'Benutzername' 15 12 300
    $u = New-Object System.Windows.Forms.TextBox -Property @{ Location = '15,34'; Width = 310; Text = (Read-Text $UserFile) }
    $l2 = New-Label 'Passwort' 15 66 300
    $p = New-Object System.Windows.Forms.TextBox -Property @{ Location = '15,88'; Width = 310; UseSystemPasswordChar = $true }
    $remember = New-Object System.Windows.Forms.CheckBox -Property @{ Location = '15,116'; Width = 310; Text = 'Benutzername merken' }
    $remember.Checked = (-not (Test-Path $UserFile)) -or [bool](Read-Text $UserFile)
    $msg = New-Label '' 15 142 310 36
    $msg.ForeColor = [System.Drawing.Color]::Firebrick
    $ok = New-Button 'Anmelden' 140 186 90
    $cancel = New-Button 'Abbrechen' 235 186 90
    $cancel.DialogResult = 'Cancel'
    $form.Controls.AddRange(@($l1, $u, $l2, $p, $remember, $msg, $ok, $cancel))
    $form.AcceptButton = $ok; $form.CancelButton = $cancel
    $ok.Add_Click({
        try {
            $script:Token = $null
            if ($remember.Checked) { Set-Content -Path $UserFile -Value $u.Text.Trim() -Encoding UTF8 }
            else { Set-Content -Path $UserFile -Value '' -Encoding UTF8 }
            $r = Invoke-Api 'POST' '/api/auth/login' @{ username = $u.Text.Trim(); password = $p.Text;
                                                       device = $true; label = $env:COMPUTERNAME }
            if (-not (Has-Prop $r 'token') -or -not $r.token) { throw (New-Object System.Exception([string]$r.detail)) }
            if ($r.user.must_change_password) {
                $msg.Text = 'Bitte zuerst im Browser ein eigenes Passwort festlegen, dann hier erneut anmelden.'
                Start-Process $script:Server
                return
            }
            $script:Token = $r.token
            Save-Token $r.token
            $form.DialogResult = 'OK'
            $form.Close()
        } catch { $msg.Text = $_.Exception.Message }
    })
    $form.Add_Shown({ if ($u.Text) { [void]$p.Focus() } else { [void]$u.Focus() } })
    $script:DialogOpen = $true
    try { return ($form.ShowDialog() -eq 'OK') } finally { $script:DialogOpen = $false; $form.Dispose() }
}

# Startzeit abfragen. Rückgabe: $null = abgebrochen, '' = jetzt (Server rechnet die Minute fürs
# Hochfahren dazu), 'HH:mm' = von Hand geänderter Beginn.
function Show-StartDialog([bool]$morning) {
    $resume = $script:Status -and $script:Status.today.entries.Count -gt 0
    $title = if ($morning) { 'Guten Morgen!' } elseif ($resume) { 'Weiterarbeiten' } else { 'Arbeit beginnen' }
    $form = New-Dialog "$AppName – $title" 360 175
    $head = if ($morning) { 'Guten Morgen! Arbeitszeit jetzt beginnen?' }
            elseif ($resume) { 'Ab wann arbeiten Sie weiter?' } else { 'Ab wann arbeiten Sie heute?' }
    $l1 = New-Label $head 15 14 330
    $l1.Font = New-Object System.Drawing.Font('Segoe UI', 10.5, [System.Drawing.FontStyle]::Bold)
    $l2 = New-Label $(if ($resume) { 'Weiter ab' } else { 'Beginn' }) 15 52 90
    $picker = New-TimeBox 110 48 (Get-Date)
    $l3 = New-Label 'Schon früher angefangen, z. B. vor dem Rechnerstart? Uhrzeit einfach eintippen, z. B. 0745.' 15 84 330
    $l3.ForeColor = [System.Drawing.Color]::DimGray
    $ok = New-Button 'Starten' 150 132 95
    $no = New-Button $(if ($morning) { 'Nicht jetzt' } else { 'Abbrechen' }) 250 132 95
    $no.DialogResult = 'Cancel'
    $form.Controls.AddRange(@($l1, $l2, $picker, $l3, $ok, $no))
    $form.AcceptButton = $ok; $form.CancelButton = $no
    $script:StartEdited = $false
    $script:PickerAuto = $false
    $picker.Add_TextChanged({ if (-not $script:PickerAuto) { $script:StartEdited = $true } })
    # Solange nichts geändert wurde, zeigt das Feld die aktuelle Uhrzeit (Dialog bleibt evtl. offen)
    $tick = New-Object System.Windows.Forms.Timer
    $tick.Interval = 15000
    $tick.Add_Tick({ if (-not $script:StartEdited) { $script:PickerAuto = $true; $picker.Text = (Get-Date).ToString('HH:mm'); $script:PickerAuto = $false } })
    $tick.Start()
    $ok.Add_Click({
        if ($script:StartEdited -and -not (ConvertTo-HM $picker.Text)) {
            [void][System.Windows.Forms.MessageBox]::Show('Bitte eine Uhrzeit wie 0800 oder 08:00 eingeben.', $AppName, 'OK', 'Warning')
            [void]$picker.Focus(); return
        }
        $form.DialogResult = 'OK'; $form.Close()
    })
    $script:DialogOpen = $true
    try {
        if ($form.ShowDialog() -ne 'OK') { return $null }
        if (-not $script:StartEdited) { return '' }
        $hm = ConvertTo-HM $picker.Text
        if ($hm -eq (Get-Date).ToString('HH:mm')) { return '' }
        return $hm
    } finally { $tick.Stop(); $tick.Dispose(); $script:DialogOpen = $false; $form.Dispose() }
}

# Ausstempeln vergessen: Ende vorschlagen (zuletzt benutzt, sonst Vorschlag des Servers),
# Pause nachfragen (leer = keine Pause), Beginn heute vorbelegt und änderbar.
function Show-ForgottenDialog($v) {
    $day = [datetime]::ParseExact($v.datum, 'yyyy-MM-dd', $null)
    $begin = [datetime]::ParseExact($v.beginn, 'yyyy-MM-ddTHH:mm', $null)
    $suggest = $null; $fromPc = $false
    $act = Read-Text $ActivityFile
    if ($act) {
        try {
            $a = [datetime]::ParseExact($act, 'yyyy-MM-ddTHH:mm', $null)
            if ($a.Date -eq $day.Date -and $a -gt $begin) { $suggest = $a; $fromPc = $true }
        } catch { }
    }
    if (-not $suggest -and (Has-Prop $v 'ende_vorschlag') -and $v.ende_vorschlag) {
        try { $suggest = [datetime]::ParseExact($v.ende_vorschlag, 'yyyy-MM-ddTHH:mm', $null) } catch { }
    }
    if (-not $suggest) { $suggest = $begin.AddHours(8) }
    $pauseBefore = 0
    if ((Has-Prop $v 'pause_bisher') -and $v.pause_bisher) { $pauseBefore = [int]$v.pause_bisher }

    $de = New-Object System.Globalization.CultureInfo('de-DE')
    $dayText = $day.ToString('dddd, dd.MM.', $de)
    $form = New-Dialog "$AppName – Feierabend nachtragen" 420 330
    $l1 = New-Label "Am $dayText wurde kein Feierabend gebucht." 15 14 390
    $l1.Font = New-Object System.Drawing.Font('Segoe UI', 10.5, [System.Drawing.FontStyle]::Bold)
    $why = if ($fromPc) { "Die Zeit läuft seit $($begin.ToString('HH:mm')) Uhr. Ihr Rechner wurde zuletzt um $($suggest.ToString('HH:mm')) Uhr benutzt – das ist als Ende vorgeschlagen." }
           else { "Die Zeit läuft seit $($begin.ToString('HH:mm')) Uhr. Als Ende ist Beginn plus Sollzeit vorgeschlagen." }
    $l2 = New-Label "$why Bitte prüfen und bei Bedarf ändern." 15 44 390
    $l3 = New-Label "Ende am $($day.ToString('dd.MM.'))" 15 112 150
    $end = New-TimeBox 175 108 $suggest
    $l4 = New-Label $(if ($pauseBefore) { 'Weitere Pause (Min.)' } else { 'Pause an dem Tag (Min.)' }) 15 146 150
    $num = New-Object System.Windows.Forms.TextBox -Property @{ Location = '175,142'; Width = 60; MaxLength = 3 }
    $l4b = New-Label $(if ($pauseBefore) { "bereits $pauseBefore Min.; leer = keine weitere" } else { 'leer = keine Pause' }) 245 146 160
    $l4b.ForeColor = [System.Drawing.Color]::DimGray
    $chk = New-Object System.Windows.Forms.CheckBox -Property @{ Location = '15,180'; Width = 160; Text = 'Heute einstempeln ab'; Checked = $true }
    $start = New-TimeBox 175 178 (Get-Date)
    $chk.Add_CheckedChanged({ $start.Enabled = $chk.Checked })
    # Heute schon eingestempelt (Ende vom Vortag fehlt nur noch): kein Beginn für heute nötig
    if ((Has-Prop $v 'noch_offen') -and -not $v.noch_offen) { $chk.Checked = $false; $chk.Visible = $false; $start.Visible = $false }
    $note = ''
    if ((Has-Prop $v 'ausserhalb_frist') -and $v.ausserhalb_frist) {
        $note = 'Der Tag liegt außerhalb der Korrekturfrist. Die Partner erhalten einen Hinweis.'
    }
    $l5 = New-Label $note 15 214 390
    $l5.ForeColor = [System.Drawing.Color]::DimGray
    $msg = New-Label '' 15 244 390 30
    $msg.ForeColor = [System.Drawing.Color]::Firebrick
    $ok = New-Button 'Übernehmen' 175 286 110
    $later = New-Button 'Später' 295 286 110
    $later.DialogResult = 'Cancel'
    $form.Controls.AddRange(@($l1, $l2, $l3, $end, $l4, $num, $l4b, $chk, $start, $l5, $msg, $ok, $later))
    $form.AcceptButton = $ok; $form.CancelButton = $later
    $ok.Add_Click({
        $pauseMin = Read-PauseMinutes $num.Text
        if ($null -eq $pauseMin) { $msg.Text = 'Bitte die Pause in Minuten angeben (0–600) oder das Feld leer lassen.'; return }
        $reason = if ($fromPc) { 'Ende nach letzter Benutzung des Rechners (Tray-Programm)' } else { 'Feierabend nachgetragen (Tray-Programm)' }
        $endHm = ConvertTo-HM $end.Text
        $startHm = ConvertTo-HM $start.Text
        if (-not $endHm -or ($chk.Checked -and -not $startHm)) { $msg.Text = 'Bitte Uhrzeiten wie 1700 oder 17:00 eingeben.'; return }
        $body = @{ entry_id = [int]$v.entry_id; ende = $endHm; pause = [int]$pauseMin;
                   beginn_heute = $null; begruendung = $reason; source = 'tray' }
        if ($chk.Checked) { $body.beginn_heute = $startHm }
        try {
            $script:Status = Invoke-Api 'POST' '/api/clock/vergessen' $body
            Update-Ui
            $form.DialogResult = 'OK'
            $form.Close()
        } catch { $msg.Text = $_.Exception.Message }
    })
    $script:DialogOpen = $true
    try { return ($form.ShowDialog() -eq 'OK') } finally { $script:DialogOpen = $false; $form.Dispose() }
}

# Pause in Minuten aus einem Textfeld: leer = 0 (keine Pause), sonst 0 bis 600. $null = ungültig.
function Read-PauseMinutes([string]$text) {
    $t = $text.Trim()
    if (-not $t) { return 0 }
    $n = 0
    if (-not [int]::TryParse($t, [ref]$n) -or $n -lt 0 -or $n -gt 600) { return $null }
    return $n
}

# Feierabend ohne erfasste Pause: nachfragen. Rückgabe: Minuten (0 = keine Pause, Feld leer
# gelassen) oder $null = abgebrochen.
function Show-PauseDialog {
    $form = New-Dialog "$AppName – Feierabend" 360 190
    $l1 = New-Label 'Für heute ist noch keine Pause erfasst.' 15 14 330
    $l1.Font = New-Object System.Drawing.Font('Segoe UI', 10.5, [System.Drawing.FontStyle]::Bold)
    $l2 = New-Label 'Wie viele Minuten Pause haben Sie heute gemacht?' 15 44 330
    $l3 = New-Label 'Pause (Min.)' 15 76 90
    $box = New-Object System.Windows.Forms.TextBox -Property @{ Location = '110,72'; Width = 60; MaxLength = 3 }
    $l4 = New-Label 'Keine Pause gemacht? Feld leer lassen und weiterklicken.' 15 104 330
    $l4.ForeColor = [System.Drawing.Color]::DimGray
    $msg = New-Label '' 180 76 165 20
    $msg.ForeColor = [System.Drawing.Color]::Firebrick
    $ok = New-Button 'Weiter zum Feierabend' 90 146 160
    $no = New-Button 'Abbrechen' 255 146 90
    $no.DialogResult = 'Cancel'
    $form.Controls.AddRange(@($l1, $l2, $l3, $box, $l4, $msg, $ok, $no))
    $form.AcceptButton = $ok; $form.CancelButton = $no
    $script:PauseAnswer = $null
    $ok.Add_Click({
        $m = Read-PauseMinutes $box.Text
        if ($null -eq $m) { $msg.Text = 'Bitte Minuten (0–600).'; return }
        $script:PauseAnswer = $m
        $form.DialogResult = 'OK'
        $form.Close()
    })
    $form.Add_Shown({ $form.Activate(); $box.Focus() })
    $script:DialogOpen = $true
    try {
        if ($form.ShowDialog() -ne 'OK') { return $null }
        return [int]$script:PauseAnswer
    } finally { $script:DialogOpen = $false; $form.Dispose() }
}

# --------------------------------------------------------------- Symbol
# Grün mit gelben Zeigern = Zeit läuft, Ocker = Pause, Grau = aus, Grau mit rotem Punkt = keine Verbindung
function New-StatusIcon([string]$state) {
    $bmp = New-Object System.Drawing.Bitmap(32, 32)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = 'AntiAlias'
    $g.Clear([System.Drawing.Color]::Transparent)
    switch ($state) {
        'on'    { $fill = [System.Drawing.Color]::FromArgb(47, 74, 61);   $hand = [System.Drawing.Color]::FromArgb(236, 185, 0) }
        'pause' { $fill = [System.Drawing.Color]::FromArgb(176, 128, 32); $hand = [System.Drawing.Color]::White }
        default { $fill = [System.Drawing.Color]::FromArgb(150, 142, 126); $hand = [System.Drawing.Color]::White }
    }
    $g.FillEllipse((New-Object System.Drawing.SolidBrush($fill)), 1, 1, 30, 30)
    $pen = New-Object System.Drawing.Pen($hand, 3)
    $g.DrawLine($pen, 16, 16, 16, 7)
    $g.DrawLine($pen, 16, 16, 23, 20)
    if ($state -eq 'offline') {
        $g.FillEllipse((New-Object System.Drawing.SolidBrush([System.Drawing.Color]::White)), 18, 18, 14, 14)
        $g.FillEllipse((New-Object System.Drawing.SolidBrush([System.Drawing.Color]::Firebrick)), 20, 20, 10, 10)
    }
    $g.Dispose()
    return [System.Drawing.Icon]::FromHandle($bmp.GetHicon())
}
$Icons = @{ on = (New-StatusIcon 'on'); pause = (New-StatusIcon 'pause'); off = (New-StatusIcon 'off'); offline = (New-StatusIcon 'offline') }

$tray = New-Object System.Windows.Forms.NotifyIcon
$tray.Icon = $Icons.off
$tray.Text = $AppName
$tray.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$miStatus = $menu.Items.Add('Wird geladen …'); $miStatus.Enabled = $false
$menu.Items.Add('-') | Out-Null
$miStart   = $menu.Items.Add('Arbeit beginnen')
$miStartAt = $menu.Items.Add('Arbeit beginnen ab …')
$miPause   = $menu.Items.Add('Pause')
$miStop    = $menu.Items.Add('Feierabend')
$menu.Items.Add('-') | Out-Null
$miOpen    = $menu.Items.Add('Zeiterfassung öffnen')
$miAuto    = New-Object System.Windows.Forms.ToolStripMenuItem('Mit Windows starten')
$miAsk     = New-Object System.Windows.Forms.ToolStripMenuItem('Beim Herunterfahren an Feierabend erinnern')
$menu.Items.Add($miAuto) | Out-Null
$menu.Items.Add($miAsk) | Out-Null
$miServer  = $menu.Items.Add('Serveradresse ändern …')
$miLogin   = $menu.Items.Add('Anmelden …')
$miExit    = $menu.Items.Add('Beenden')
$miStart.Font = New-Object System.Drawing.Font($miStart.Font, [System.Drawing.FontStyle]::Bold)
$tray.ContextMenuStrip = $menu

function Show-Balloon([string]$text, [string]$kind = 'Info') {
    $tray.BalloonTipTitle = $AppName
    $tray.BalloonTipText = $text
    $tray.BalloonTipIcon = $kind
    $tray.ShowBalloonTip(5000)
}

function Get-RunningSince {
    $s = [string]$script:Status.running_since
    if (-not $s) { return '' }
    if ($s.Substring(0, 10) -eq (Get-Date).ToString('yyyy-MM-dd')) { return $s.Substring(11, 5) }
    return ([datetime]::ParseExact($s, 'yyyy-MM-ddTHH:mm', $null)).ToString('dd.MM. HH:mm')
}

function Update-Ui {
    $st = $script:Status
    $miLogin.Text = if ($script:Token) { 'Abmelden' } else { 'Anmelden …' }
    if ($null -eq $st) {
        $miStatus.Text = if ($script:Token) { 'Keine Verbindung zum Server' } else { 'Nicht angemeldet' }
        $miStart.Enabled = -not $script:Token; $miStartAt.Enabled = $miStart.Enabled
        $miPause.Enabled = $false; $miStop.Enabled = $false
        $tray.Icon = if ($script:Token) { $Icons.offline } else { $Icons.off }
        $tray.Text = if ($script:Token) { "$AppName – keine Verbindung" } else { "$AppName – nicht angemeldet" }
        return
    }
    $worked = Format-Min $st.today.net
    $bal = Format-Min $st.balance_until_last_week
    $hasToday = $st.today.entries.Count -gt 0
    if ($st.running) {
        $miStatus.Text = "Läuft seit $(Get-RunningSince) Uhr · heute $worked h"
        $tray.Icon = $Icons.on
        $state = 'läuft'
    } elseif ($hasToday) {
        $miStatus.Text = "Pause oder Feierabend · heute $worked h"
        $tray.Icon = $Icons.pause
        $state = 'Pause'
    } else {
        $miStatus.Text = 'Heute noch nicht begonnen'
        $tray.Icon = $Icons.off
        $state = 'aus'
    }
    $miStart.Text = if ($hasToday) { 'Weiterarbeiten' } else { 'Arbeit beginnen' }
    $miStartAt.Text = if ($hasToday) { 'Weiterarbeiten ab …' } else { 'Arbeit beginnen ab …' }
    $miStart.Enabled = -not $st.running
    $miStartAt.Enabled = -not $st.running
    $miPause.Enabled = [bool]$st.running
    $miStop.Enabled = [bool]$st.running
    $t = "Zeiterfassung: $state · heute $worked · Konto $bal"
    if ($t.Length -gt 63) { $t = $t.Substring(0, 63) }   # Windows-Grenze für Tooltips
    $tray.Text = $t
}

function Refresh-Status {
    if (-not $script:Token) { $script:Status = $null; Update-Ui; return }
    try {
        $script:Status = Invoke-Api 'GET' '/api/clock/status'
    } catch {
        $script:Status = $null
        Write-Log "Status nicht abrufbar: $($_.Exception.Message)"
        if ($_.Exception.Data['code'] -eq 401) {
            $script:Token = $null
            Remove-Item $TokenFile -ErrorAction SilentlyContinue
            Show-Balloon 'Bitte neu anmelden (Rechtsklick auf das Uhr-Symbol › Anmelden).' 'Warning'
        }
    }
    Update-Ui
    Show-Hints
}

# Sprechblasen, die der Server liefert (derzeit keine; ältere Server) – je Text einmal am Tag
function Show-Hints {
    $st = $script:Status
    if (-not (Has-Prop $st 'hoechstarbeitszeit')) { return }
    $h = $st.hoechstarbeitszeit
    if (-not (Has-Prop $h 'hinweis') -or -not $h.hinweis) { return }
    $key = (Get-Date).ToString('yyyy-MM-dd') + '|' + $h.hinweis
    if ($script:HintsShown.ContainsKey($key)) { return }
    $script:HintsShown[$key] = $true
    Show-Balloon ([string]$h.hinweis) 'Warning'
}

function Ensure-Login {
    if ($script:Token) { return $true }
    if (Show-Login) { Refresh-Status; return $true }
    return $false
}

function Do-Start([string]$at) {
    try {
        $body = @{ source = 'tray' }
        if ($at) { $body.start = $at }
        $script:Status = Invoke-Api 'POST' '/api/clock/start' $body
        Update-Ui
        $text = if ($at) { "Arbeitszeit läuft seit $at Uhr." } else { 'Arbeitszeit läuft.' }
        $p = $null
        # Weiterarbeiten nach „Pause“: die Unterbrechung ist automatisch als Pause erfasst
        if ((Has-Prop $script:Status.today 'pauses') -and $script:Status.today.pauses) {
            $p = @($script:Status.today.pauses | Where-Object { $_.bis -eq $script:Status.running_since }) | Select-Object -First 1
            if ($p) { $text += " Pause $($p.minuten) Min. erfasst." }
        }
        Show-Balloon $text
        # Dieselbe Pause wurde evtl. schon von Hand eingetragen
        if ($p -and $script:Status.today.break_duration -gt 0) { Ask-ManualBreak $p }
    } catch {
        Show-Balloon $_.Exception.Message 'Error'
        Refresh-Status
    }
}

# Pause gerade gestempelt, obwohl für heute schon eine Pause von Hand eingetragen ist: fragen, ob
# beide zählen. „Nein“ entfernt die von Hand eingetragene Pause.
function Ask-ManualBreak($p) {
    $day = [string]$script:Status.today.date
    $manual = [int]$script:Status.today.break_duration
    $text = "Ihre Pause von $(([string]$p.von).Substring(11, 5)) bis $(([string]$p.bis).Substring(11, 5)) Uhr " +
        "($($p.minuten) Min.) wurde gerade automatisch erfasst. Für heute sind außerdem schon $manual Min. " +
        "Pause von Hand eingetragen.`n`nWurden die von Hand eingetragenen $manual Min. zusätzlich gemacht?`n`n" +
        "Ja = beide zählen`nNein = Eintrag von Hand wird entfernt"
    $script:DialogOpen = $true
    try {
        $a = [System.Windows.Forms.MessageBox]::Show($text, "$AppName – Pause bereits eingetragen", 'YesNo',
            'Question', 'Button1', 'DefaultDesktopOnly')
    } finally { $script:DialogOpen = $false }
    if ($a -ne 'No') { return }
    [void](Invoke-Api 'PUT' "/api/days/$day/pause" @{ minutes = 0; reason = 'Pause war doppelt erfasst (bereits gestempelt)' })
    Refresh-Status
    Show-Balloon 'Von Hand eingetragene Pause entfernt.'
}

# Feierabend: Ist heute noch keine Pause erfasst, wird vorher nachgefragt (leer = keine Pause).
# Abbrechen in der Nachfrage bucht nichts.
function Do-Stop([bool]$feierabend) {
    $pause = 0
    if ($feierabend -and $script:Status -and (Has-Prop $script:Status 'pause_fehlt') -and $script:Status.pause_fehlt) {
        $answer = Show-PauseDialog
        if ($null -eq $answer) { return $false }
        $pause = [int]$answer
    }
    try {
        $body = @{ feierabend = $feierabend }
        if ($pause -gt 0) { $body.pause = $pause }
        $script:Status = Invoke-Api 'POST' '/api/clock/stop' $body
        Update-Ui
        $text = if ($feierabend) { 'Feierabend gebucht. Schönen Abend!' } else { 'Pause – gute Erholung!' }
        if ($pause -gt 0) { $text += " (Pause $pause Min. eingetragen)" }
        # Tagesergebnis gegen das Tagessoll (fehlt bei älteren Servern)
        $day = $script:Status.today
        if ($feierabend -and (Has-Prop $day 'day_diff') -and $null -ne $day.day_diff) {
            $plus = if ($day.day_diff -gt 0) { '+' } else { '' }
            $text += " Heute $plus$(Format-Min $day.day_diff) Std. gegenüber dem Tagessoll"
            if ($null -ne $day.week_diff) {
                $plus = if ($day.week_diff -gt 0) { '+' } else { '' }
                $text += ", diese Woche bisher $plus$(Format-Min $day.week_diff)"
            }
            $text += '.'
        }
        Show-Balloon $text
        return $true
    } catch {
        Show-Balloon $_.Exception.Message 'Error'
        Refresh-Status
        return $false
    }
}

# Morgens fragen bzw. vergessenes Ausstempeln klären. Aufruf beim Start, beim Entsperren
# und nach dem Ruhezustand.
function Check-Day {
    if ($script:DialogOpen -or $script:Locked -or $script:Suspended -or -not $script:Status) { return }
    $st = $script:Status
    if ((Has-Prop $st 'vergessen') -and $st.vergessen) {
        if ($script:ForgottenAsked -eq $st.vergessen.entry_id) { return }
        $script:ForgottenAsked = $st.vergessen.entry_id
        [void](Show-ForgottenDialog $st.vergessen)
        return
    }
    $today = (Get-Date).ToString('yyyy-MM-dd')
    if ($st.running -or $st.today.entries.Count -gt 0) { return }
    if ($st.today.holiday -or $st.today.absence) { return }     # Feiertag, Urlaub, krank …
    if ((Read-Text $AskFile) -eq $today) { return }
    Set-Content -Path $AskFile -Value $today
    $at = Show-StartDialog $true
    if ($null -ne $at) { Do-Start $at }
}

# ------------------------------------------------------------- Autostart
function Get-LinkPaths {
    return @((Join-Path ([Environment]::GetFolderPath('Startup')) $LinkName),
             (Join-Path ([Environment]::GetFolderPath('CommonStartup')) $LinkName))
}
function Test-AutostartLink { foreach ($p in (Get-LinkPaths)) { if (Test-Path $p) { return $true } }; return $false }

function Update-OptionChecks {
    $miAuto.Checked = (Test-AutostartLink) -and -not (Test-Path $NoAutostartFile)
    $miAsk.Checked = -not (Test-Path $NoShutdownAskFile)
}

$miAuto.Add_Click({
    if ($miAuto.Checked) {
        Set-Content -Path $NoAutostartFile -Value 'Autostart ausgeschaltet'
    } else {
        Remove-Item $NoAutostartFile -ErrorAction SilentlyContinue
        if (-not (Test-AutostartLink)) {
            try {
                $s = (New-Object -ComObject WScript.Shell).CreateShortcut((Get-LinkPaths)[0])
                Set-ShortcutStart $s (Get-Starter) $true
                $s.Description = $AppName
                $s.Save()
            } catch { Show-Balloon 'Autostart konnte nicht eingerichtet werden.' 'Error' }
        }
    }
    Update-OptionChecks
})
$miAsk.Add_Click({
    if ($miAsk.Checked) { Set-Content -Path $NoShutdownAskFile -Value 'nicht fragen' }
    else { Remove-Item $NoShutdownAskFile -ErrorAction SilentlyContinue }
    Update-OptionChecks
})

# --------------------------------------------------------- Herunterfahren
$msgWin = $null
if ($script:HasMessages) { try { $msgWin = New-Object KzNachrichten } catch { Write-Log "Hinweis: $($_.Exception.Message)" } }
$ShutdownReason = 'Die Arbeitszeit läuft noch. Bitte zuerst Feierabend buchen.'

function Release-Shutdown {
    if (-not $msgWin) { return }
    $msgWin.Blockieren = $false
    try { [void][KzNachrichten]::ShutdownBlockReasonDestroy($msgWin.Handle) } catch { }
}

function Show-ShutdownDialog {
    $form = New-Dialog "$AppName – Rechner herunterfahren" 430 175
    $l1 = New-Label 'Die Arbeitszeit läuft noch.' 15 14 400
    $l1.Font = New-Object System.Drawing.Font('Segoe UI', 10.5, [System.Drawing.FontStyle]::Bold)
    $l2 = New-Label "Sie arbeiten seit $(Get-RunningSince) Uhr. Soll vor dem Herunterfahren Feierabend gebucht werden?" 15 44 400
    $b1 = New-Button 'Feierabend + herunterfahren' 15 92 195
    $b2 = New-Button 'Feierabend + neu starten' 220 92 195
    $b3 = New-Button 'Zeit weiterlaufen lassen' 15 132 195
    $b4 = New-Button 'Abbrechen' 220 132 195
    $form.Controls.AddRange(@($l1, $l2, $b1, $b2, $b3, $b4))
    $form.CancelButton = $b4
    $script:ShutdownChoice = 'cancel'
    $b1.Add_Click({ $script:ShutdownChoice = 'shutdown'; $form.Close() })
    $b2.Add_Click({ $script:ShutdownChoice = 'restart'; $form.Close() })
    $b3.Add_Click({ $script:ShutdownChoice = 'continue'; $form.Close() })
    $b4.Add_Click({ $script:ShutdownChoice = 'cancel'; $form.Close() })
    $form.Add_Shown({ try { [void][KzNachrichten]::ShutdownBlockReasonCreate($form.Handle, $ShutdownReason) } catch { }; $form.Activate() })
    $script:DialogOpen = $true
    try { [void]$form.ShowDialog() } finally { $script:DialogOpen = $false; $form.Dispose() }
    Release-Shutdown
    switch ($script:ShutdownChoice) {
        'shutdown' { if (Do-Stop $true) { Start-Process shutdown.exe -ArgumentList '/s', '/t', '0' -WindowStyle Hidden } }
        'restart'  { if (Do-Stop $true) { Start-Process shutdown.exe -ArgumentList '/r', '/t', '0' -WindowStyle Hidden } }
        'continue' { Show-Balloon 'Die Zeit läuft weiter. Sie können den Rechner jetzt herunterfahren.' }
        default    { }
    }
}

$shutdownTimer = New-Object System.Windows.Forms.Timer
$shutdownTimer.Interval = 200
$shutdownTimer.Add_Tick({ $shutdownTimer.Stop(); Show-ShutdownDialog })

if ($msgWin) {
    $msgWin.add_Herunterfahren({
        Save-Activity
        $ask = -not (Test-Path $NoShutdownAskFile)
        if ($ask -and $script:Status -and $script:Status.running -and -not $script:DialogOpen) {
            # Herunterfahren aufhalten, Windows zeigt den Grund an; danach unser Dialog
            $msgWin.Blockieren = $true
            try { [void][KzNachrichten]::ShutdownBlockReasonCreate($msgWin.Handle, $ShutdownReason) } catch { }
            $shutdownTimer.Start()
        } elseif (-not $script:DialogOpen) {
            $msgWin.Blockieren = $false
        }
    })
    $msgWin.add_Beendet({ Save-Activity })
    $msgWin.add_Gesperrt({ Save-Activity; $script:Locked = $true })
    $msgWin.add_Ruhezustand({ Save-Activity; $script:Suspended = $true })
    $onWake = {
        $script:Locked = $false
        $script:ForgottenAsked = $null
        Save-Activity
        Refresh-Status
        Check-Day
    }
    $msgWin.add_Entsperrt($onWake)
    $msgWin.add_Aufgewacht({
        $script:Suspended = $false
        Refresh-Status
        Check-Day      # nur wenn nicht gesperrt; sonst beim Entsperren
    })
}

# --------------------------------------------------------------- Aktionen
$miStart.Add_Click({
    if (-not (Ensure-Login)) { return }
    if ($script:Status -and $script:Status.running) { return }
    Do-Start ''
})
$miStartAt.Add_Click({
    if (-not (Ensure-Login)) { return }
    $at = Show-StartDialog $false
    if ($null -ne $at) { Do-Start $at }
})
$miPause.Add_Click({ [void](Do-Stop $false) })
$miStop.Add_Click({ [void](Do-Stop $true) })
$miOpen.Add_Click({ Start-Process $script:Server })
$tray.Add_DoubleClick({ Start-Process $script:Server })
$menu.Add_Opening({ Update-OptionChecks })
$miServer.Add_Click({
    $u = Ask-ServerUrl $script:Server
    if (-not $u -or $u -eq $script:Server) { return }
    $script:Server = $u
    Refresh-Status
    if ($script:Status) { Show-Balloon "Verbunden mit $u" } elseif (-not $script:Token) { if (Ensure-Login) { Check-Day } }
})
$miLogin.Add_Click({
    if ($script:Token) {
        try { Invoke-Api 'POST' '/api/auth/logout' | Out-Null } catch { }
        $script:Token = $null
        Remove-Item $TokenFile -ErrorAction SilentlyContinue
        $script:Status = $null
        Update-Ui
    } else {
        if (Ensure-Login) { Check-Day }
    }
})
$miExit.Add_Click({
    if ($script:Status -and $script:Status.running) {
        $a = [System.Windows.Forms.MessageBox]::Show(
            "Die Arbeitszeit läuft noch (das Beenden des Symbols hält sie nicht an).`n`nJetzt Feierabend buchen?",
            $AppName, 'YesNoCancel', 'Question', 'Button1', 'DefaultDesktopOnly')
        if ($a -eq 'Cancel') { return }
        if ($a -eq 'Yes') { [void](Do-Stop $true) }
    }
    $tray.Visible = $false
    [System.Windows.Forms.Application]::Exit()
})

# ------------------------------------------------------------------ Start
$script:Server = Get-ServerUrl
Write-Log "Server: $($script:Server)"
if (-not $script:Server) { Write-Log 'Keine Serveradresse – beendet.'; $tray.Visible = $false; exit }
if (Update-Self) { Write-Log 'Neue Fassung geladen – Neustart.'; Restart-Self; exit }
try { Update-AppShortcuts } catch { Write-Log "Verknüpfungen: $($_.Exception.Message)" }
$icoPath = Get-AppIconPath
if ($icoPath) { try { $script:AppIcon = New-Object System.Drawing.Icon($icoPath) } catch { } }
$script:Token = Load-Token
Update-OptionChecks
if (-not $script:Token) { [void](Show-Login) }
Refresh-Status
Save-Activity
Check-Day

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 60000
$timer.Add_Tick({
    if (-not $script:Locked -and -not $script:Suspended) { Save-Activity }
    if ($script:Token) { Refresh-Status }
    # Alle 4 Stunden nach einer neuen Fassung sehen (nicht während eines Dialogs)
    if (-not $script:DialogOpen -and ((Get-Date) - $script:LastUpdateCheck).TotalHours -ge 4) {
        if (Update-Self) { Restart-Self }
    }
})
$timer.Start()
Write-Log 'Uhr-Symbol läuft.'

[System.Windows.Forms.Application]::Run()
$timer.Stop()
$tray.Visible = $false
$tray.Dispose()
try { $msgWin.DestroyHandle() } catch { }
try { $mutex.ReleaseMutex() } catch { }
