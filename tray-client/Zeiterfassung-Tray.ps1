<#
  Kanzlei-Zeiterfassung – Tray-Programm (erster einfacher Wurf, Etappe 1)

  Zeigt ein Uhr-Symbol im Infobereich der Taskleiste (unten rechts).
  Rechtsklick: Arbeit beginnen / Pause / Feierabend, Zeiten im Browser öffnen.
  Doppelklick: öffnet die Web-Oberfläche.

  Benötigt nur Windows PowerShell 5.1 (in Windows 10/11 enthalten), keine Installation.
  Die Serveradresse steht in der Datei "server.txt" neben diesem Skript
  (oder wird beim ersten Start abgefragt). Der Anmeldeschlüssel wird mit der
  Windows-Datenschutz-API (DPAPI) verschlüsselt im Benutzerprofil gespeichert.
#>

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName Microsoft.VisualBasic

# ---- Nur eine Instanz je Benutzer
$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, 'Local\KanzleiZeiterfassungTray', [ref]$createdNew)
if (-not $createdNew) { exit }

$AppName  = 'Kanzlei-Zeiterfassung'
$DataDir  = Join-Path $env:APPDATA 'Kanzlei-Zeiterfassung'
$TokenFile = Join-Path $DataDir 'anmeldung.dat'
$ServerFileUser = Join-Path $DataDir 'server.txt'
$ServerFileApp  = Join-Path $PSScriptRoot 'server.txt'
$AskFile  = Join-Path $DataDir 'gefragt-am.txt'
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null

$script:Server = $null
$script:Token = $null
$script:Status = $null

# ------------------------------------------------------------------ Hilfen
function Get-ServerUrl {
    foreach ($f in @($ServerFileUser, $ServerFileApp)) {
        if (Test-Path $f) {
            $u = (Get-Content $f -Raw).Trim()
            if ($u) { return $u.TrimEnd('/') }
        }
    }
    $u = [Microsoft.VisualBasic.Interaction]::InputBox(
        "Bitte die Adresse des Zeiterfassungs-Servers eingeben`n(erhalten Sie von der Verwaltung, z. B. http://zeiterfassung:8080):",
        $AppName, 'http://')
    if (-not $u -or $u -eq 'http://') { return $null }
    $u = $u.Trim().TrimEnd('/')
    Set-Content -Path $ServerFileUser -Value $u -Encoding UTF8
    return $u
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
    return ('{0}{1}:{2:00}' -f $sign, [Math]::Floor($m / 60), ($m % 60))
}

function Invoke-Api([string]$Method, [string]$Path, $Body = $null) {
    $headers = @{}
    if ($script:Token) { $headers['Authorization'] = "Bearer $($script:Token)" }
    $params = @{ Method = $Method; Uri = "$($script:Server)$Path"; Headers = $headers;
                 TimeoutSec = 10; UseBasicParsing = $true }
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
        $err = New-Object System.Exception($detail)
        $err.Data['code'] = $code
        throw $err
    }
}

# ------------------------------------------------------------ Anmeldung
function Show-Login {
    $form = New-Object System.Windows.Forms.Form
    $form.Text = "$AppName – Anmelden"
    $form.Size = New-Object System.Drawing.Size(360, 230)
    $form.StartPosition = 'CenterScreen'
    $form.FormBorderStyle = 'FixedDialog'
    $form.MaximizeBox = $false; $form.MinimizeBox = $false; $form.TopMost = $true

    $l1 = New-Object System.Windows.Forms.Label -Property @{ Text = 'Benutzername'; Location = '15,15'; AutoSize = $true }
    $u = New-Object System.Windows.Forms.TextBox -Property @{ Location = '15,35'; Width = 310; Text = $env:USERNAME }
    $l2 = New-Object System.Windows.Forms.Label -Property @{ Text = 'Passwort'; Location = '15,65'; AutoSize = $true }
    $p = New-Object System.Windows.Forms.TextBox -Property @{ Location = '15,85'; Width = 310; UseSystemPasswordChar = $true }
    $msg = New-Object System.Windows.Forms.Label -Property @{ Location = '15,115'; Size = '310,30'; ForeColor = 'Firebrick' }
    $ok = New-Object System.Windows.Forms.Button -Property @{ Text = 'Anmelden'; Location = '150,150'; Width = 85 }
    $cancel = New-Object System.Windows.Forms.Button -Property @{ Text = 'Abbrechen'; Location = '240,150'; Width = 85; DialogResult = 'Cancel' }
    $form.Controls.AddRange(@($l1, $u, $l2, $p, $msg, $ok, $cancel))
    $form.AcceptButton = $ok; $form.CancelButton = $cancel
    $ok.Add_Click({
        try {
            $script:Token = $null
            $r = Invoke-Api 'POST' '/api/auth/login' @{ username = $u.Text; password = $p.Text;
                                                       device = $true; label = $env:COMPUTERNAME }
            if (-not $r.token) { throw (New-Object System.Exception($r.detail)) }
            if ($r.user.must_change_password) {
                $msg.Text = 'Bitte zuerst im Browser ein eigenes Passwort festlegen.'
                Start-Process $script:Server
                return
            }
            $script:Token = $r.token
            Save-Token $r.token
            $form.DialogResult = 'OK'
            $form.Close()
        } catch { $msg.Text = $_.Exception.Message }
    })
    $form.Add_Shown({ if ($u.Text) { $p.Focus() } })
    return ($form.ShowDialog() -eq 'OK')
}

# --------------------------------------------------------------- Symbol
function New-StatusIcon([bool]$running) {
    $bmp = New-Object System.Drawing.Bitmap(32, 32)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = 'AntiAlias'
    $g.Clear([System.Drawing.Color]::Transparent)
    $fill = if ($running) { [System.Drawing.Color]::FromArgb(47, 74, 61) } else { [System.Drawing.Color]::FromArgb(150, 142, 126) }   # Moosgrün / Grau-Beige (CD)
    $g.FillEllipse((New-Object System.Drawing.SolidBrush($fill)), 1, 1, 30, 30)
    $hand = if ($running) { [System.Drawing.Color]::FromArgb(236, 185, 0) } else { [System.Drawing.Color]::White }   # Senfgelb
    $pen = New-Object System.Drawing.Pen($hand, 3)
    $g.DrawLine($pen, 16, 16, 16, 7)
    $g.DrawLine($pen, 16, 16, 23, 20)
    $g.Dispose()
    return [System.Drawing.Icon]::FromHandle($bmp.GetHicon())
}
$IconOn = New-StatusIcon $true
$IconOff = New-StatusIcon $false

$tray = New-Object System.Windows.Forms.NotifyIcon
$tray.Icon = $IconOff
$tray.Text = $AppName
$tray.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$miStatus = $menu.Items.Add('Wird geladen …'); $miStatus.Enabled = $false
$menu.Items.Add('-') | Out-Null
$miStart = $menu.Items.Add('Arbeit beginnen')
$miPause = $menu.Items.Add('Pause')
$miStop  = $menu.Items.Add('Feierabend')
$menu.Items.Add('-') | Out-Null
$miOpen  = $menu.Items.Add('Zeiten im Browser öffnen')
$miLogout = $menu.Items.Add('Abmelden')
$miExit  = $menu.Items.Add('Beenden')
$miStart.Font = New-Object System.Drawing.Font($miStart.Font, [System.Drawing.FontStyle]::Bold)
$tray.ContextMenuStrip = $menu

function Show-Balloon([string]$text, [string]$kind = 'Info') {
    $tray.BalloonTipTitle = $AppName
    $tray.BalloonTipText = $text
    $tray.BalloonTipIcon = $kind
    $tray.ShowBalloonTip(4000)
}

function Update-Ui {
    $st = $script:Status
    if ($null -eq $st) {
        $miStatus.Text = 'Nicht verbunden'
        $miStart.Enabled = $false; $miPause.Enabled = $false; $miStop.Enabled = $false
        $tray.Icon = $IconOff
        $tray.Text = "$AppName – nicht verbunden"
        return
    }
    $worked = Format-Min $st.today.net
    $bal = Format-Min $st.balance_until_last_week
    if ($st.running) {
        $since = $st.running_since.Substring(11, 5)
        $miStatus.Text = "Läuft seit $since Uhr · heute $worked h"
        $tray.Icon = $IconOn
    } else {
        $miStatus.Text = "Nicht eingestempelt · heute $worked h"
        $tray.Icon = $IconOff
    }
    $miStart.Text = if ($st.today.entries.Count -gt 0) { 'Weiterarbeiten' } else { 'Arbeit beginnen' }
    $miStart.Enabled = -not $st.running
    $miPause.Enabled = [bool]$st.running
    $miStop.Enabled = [bool]$st.running
    $t = "Zeiterfassung: " + $(if ($st.running) { 'läuft' } else { 'aus' }) + " · heute $worked · Konto $bal"
    if ($t.Length -gt 63) { $t = $t.Substring(0, 63) }   # Windows-Grenze für Tooltips
    $tray.Text = $t
}

function Refresh-Status {
    try {
        $script:Status = Invoke-Api 'GET' '/api/clock/status'
    } catch {
        $script:Status = $null
        if ($_.Exception.Data['code'] -eq 401) {
            $script:Token = $null
            Remove-Item $TokenFile -ErrorAction SilentlyContinue
            Show-Balloon 'Bitte neu anmelden (Rechtsklick auf das Uhr-Symbol).' 'Warning'
        }
    }
    Update-Ui
}

function Ensure-Login {
    if ($script:Token) { return $true }
    if (Show-Login) { Refresh-Status; return $true }
    return $false
}

function Do-Clock([string]$action, [string]$okText, [bool]$feierabend = $true) {
    if (-not (Ensure-Login)) { return }
    try {
        $body = $null
        if ($action -eq 'start') { $body = @{ source = 'tray' } }
        if ($action -eq 'stop') { $body = @{ feierabend = [bool]$feierabend } }
        $script:Status = Invoke-Api 'POST' "/api/clock/$action" $body
        Update-Ui
        Show-Balloon $okText
    } catch {
        Show-Balloon $_.Exception.Message 'Error'
        Refresh-Status
    }
}

# --------------------------------------------------------------- Aktionen
$miStart.Add_Click({ Do-Clock 'start' 'Arbeitszeit läuft.' })
$miPause.Add_Click({ Do-Clock 'stop' 'Pause – gute Erholung!' $false })
$miStop.Add_Click({ Do-Clock 'stop' 'Feierabend gebucht. Schönen Abend!' })
$miOpen.Add_Click({ Start-Process $script:Server })
$tray.Add_DoubleClick({ Start-Process $script:Server })
$miLogout.Add_Click({
    try { Invoke-Api 'POST' '/api/auth/logout' | Out-Null } catch { }
    $script:Token = $null
    Remove-Item $TokenFile -ErrorAction SilentlyContinue
    $script:Status = $null
    Update-Ui
    $miStatus.Text = 'Abgemeldet – Rechtsklick › Arbeit beginnen meldet wieder an'
    $miStart.Enabled = $true
})
$miExit.Add_Click({
    if ($script:Status -and $script:Status.running) {
        $a = [System.Windows.Forms.MessageBox]::Show(
            "Die Arbeitszeit läuft noch. Jetzt Feierabend buchen?", $AppName, 'YesNoCancel', 'Question')
        if ($a -eq 'Cancel') { return }
        if ($a -eq 'Yes') { try { Invoke-Api 'POST' '/api/clock/stop' | Out-Null } catch { } }
    }
    $tray.Visible = $false
    [System.Windows.Forms.Application]::Exit()
})

# Beim Abmelden/Herunterfahren von Windows nur einen Hinweis geben (keine automatische Buchung)
# – Annahme: Feierabend wird bewusst gebucht, vergessene Stopps werden im Browser korrigiert.

# ------------------------------------------------------------------ Start
$script:Server = Get-ServerUrl
if (-not $script:Server) { $tray.Visible = $false; exit }
$script:Token = Load-Token
if (-not $script:Token) { [void](Show-Login) }
Refresh-Status

# Einmal am Tag beim Start fragen, ob die Arbeitszeit beginnen soll
$today = (Get-Date).ToString('yyyy-MM-dd')
$asked = if (Test-Path $AskFile) { (Get-Content $AskFile -Raw).Trim() } else { '' }
if ($script:Status -and -not $script:Status.running -and $script:Status.today.entries.Count -eq 0 -and $asked -ne $today) {
    Set-Content -Path $AskFile -Value $today
    $a = [System.Windows.Forms.MessageBox]::Show(
        "Guten Morgen! Arbeitszeit jetzt beginnen?`n`n(Falls Sie schon früher angefangen haben, können Sie den Beginn danach im Browser korrigieren.)",
        $AppName, 'YesNo', 'Question')
    if ($a -eq 'Yes') { Do-Clock 'start' 'Arbeitszeit läuft.' }
}

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 60000
$timer.Add_Tick({ if ($script:Token) { Refresh-Status } })
$timer.Start()

[System.Windows.Forms.Application]::Run()
$timer.Stop()
$tray.Dispose()
$mutex.ReleaseMutex()
