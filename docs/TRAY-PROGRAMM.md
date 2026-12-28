# Uhr-Symbol in der Taskleiste (Tray-Programm)

Kleines Windows-Programm im Infobereich der Taskleiste (unten rechts, ggf. unter dem Pfeil ˄).
Damit stempelt man ein und aus, ohne den Browser zu öffnen. Es spricht nur mit dem
Zeiterfassungs-Server im Kanzleinetz – kein Internet, keine Administratorrechte, keine
zusätzliche Software (nur die in Windows 10/11 enthaltene Windows PowerShell 5.1).

## Bedienung (für alle)

| Symbol | Bedeutung |
|---|---|
| Grün mit gelben Zeigern | Arbeitszeit läuft |
| Ocker | Pause oder Feierabend (heute wurde schon gearbeitet) |
| Grau | heute noch nicht begonnen |
| Grau mit rotem Punkt | keine Verbindung zum Server |

Mit der Maus über dem Symbol: Stand heute und Überstundenkonto.

**Rechtsklick** auf das Symbol:

- **Arbeit beginnen** / **Weiterarbeiten** – sofort. Beim ersten Einstempeln des Tages rechnet
  der Server wie im Browser die Minute fürs Hochfahren dazu.
- **Arbeit beginnen ab …** – mit anderer Uhrzeit, z. B. wenn man schon vor dem Rechnerstart
  gearbeitet hat. Dann wird keine Minute dazugerechnet; die Änderung steht im Protokoll.
- **Pause**, **Feierabend** – bei Feierabend kommt die Minute fürs Herunterfahren dazu. Ist für
  heute noch keine Pause erfasst, fragt das Programm vorher, wie viele Minuten Pause man gemacht
  hat. Keine Pause gemacht? Feld leer lassen und „Weiter zum Feierabend“. Ist beim Weiterarbeiten
  nach „Pause“ für heute schon eine Pause von Hand eingetragen, fragt es, ob beide zählen.
- **Zeiterfassung öffnen** – Browser mit allen Funktionen (auch Doppelklick auf das Symbol).
- **Mit Windows starten** – Häkchen entfernen, wenn das Symbol nicht automatisch starten soll.
- **Beim Herunterfahren an Feierabend erinnern** – siehe unten.
- **Serveradresse ändern …** – falls die Adresse falsch ist oder sich geändert hat.
- **Abmelden** / **Anmelden …**, **Beenden**.

**Wieder starten**, falls man das Symbol beendet hat: Doppelklick auf „Kanzlei-Zeiterfassung“ auf dem
Desktop oder im Startmenü (grünes Uhr-Symbol). Die Desktop-Verknüpfung wird einmalig angelegt.

Automatisch:

- **Morgens** (beim ersten Start oder Entsperren des Tages) fragt das Programm „Arbeitszeit
  jetzt beginnen?“. Die Uhrzeit lässt sich vorher ändern. An Feiertagen und bei eingetragenem
  Urlaub/Krankheit wird nicht gefragt.
- **Herunterfahren mit laufender Zeit**: Windows hält kurz an und meldet „Die Arbeitszeit läuft
  noch“. Im Fenster des Programms wählt man „Feierabend + herunterfahren“, „Feierabend + neu
  starten“ oder „Zeit weiterlaufen lassen“. Wer „Trotzdem herunterfahren“ wählt, wird am nächsten
  Morgen erinnert.
- **Ausstempeln vergessen**: Am nächsten Morgen schlägt das Programm als Ende den Zeitpunkt vor,
  an dem der Rechner zuletzt benutzt wurde (gesperrt oder heruntergefahren), fragt nach der Pause
  (leer = keine Pause) und –
  falls heute noch nicht eingestempelt wurde – den Beginn für heute. Alles lässt sich ändern, dann „Übernehmen“. Die Änderung wird
  protokolliert.
- **Neue Fassungen** holt sich das Programm selbst vom Server (beim Start und alle 4 Stunden).

Uhrzeiten lassen sich einfach eintippen, z. B. `0745` für 07:45.

Beim ersten Start meldet man sich einmal mit Benutzername und Passwort der Zeiterfassung an
(„Benutzername merken“ füllt den Namen beim nächsten Mal vor).
Danach bleibt das Programm ein Jahr angemeldet (verschlüsselt im Windows-Benutzerprofil).
Wer noch das vorläufige Passwort hat, legt zuerst im Browser ein eigenes fest.

## Verteilen auf die Arbeitsplätze (für die IT)

### 1. Paket holen

Im Browser an einem Kanzlei-PC aufrufen (Adresse des Servers anpassen):

    http://zeiterfassung/api/tray/paket.zip

Das ZIP enthält das Programm und eine Datei `server.txt`, in der die Serveradresse schon steht
(die Adresse, unter der das Paket abgerufen wurde; wird es am Server selbst über `localhost` geholt,
setzt der Server seinen Rechnernamen ein, z. B. `http://PC-148:8080`. Fest vorgeben lässt sich
die Adresse mit der Umgebungsvariable `KZ_ADRESSE`). Entpacken, z. B. auf ein Netzlaufwerk
oder einen USB-Stick.

### 2. Installieren – eine der beiden Arten

**a) Jede Person selbst (ohne Administratorrechte):** Doppelklick auf `installieren.cmd`.
Das kopiert das Programm nach `%LOCALAPPDATA%\Kanzlei-Zeiterfassung`, legt Verknüpfungen im
Autostart und im Startmenü an und startet es. Dauert wenige Sekunden.

**b) Einmal je PC für alle Personen (mit Administratorrechten):** Rechtsklick auf
`installieren-alle-benutzer.cmd` › „Als Administrator ausführen“. Das kopiert nach
`C:\Program Files\Kanzlei-Zeiterfassung` und legt die Verknüpfungen für alle Benutzer an. Ab der
nächsten Anmeldung erscheint das Symbol bei jeder Person. Für Softwareverteilung oder ein
Startskript per Gruppenrichtlinie: `installieren-alle-benutzer.cmd /still` (ohne Rückfragen).

Bei ~25 PCs ist (a) meist am einfachsten: Link auf den entpackten Ordner per E-Mail oder Zettel,
jede Person klickt einmal. Erneutes Ausführen schadet nicht.

### 3. Aktualisieren

Nicht nötig. Nach einem Update des Servers holt sich jedes Tray-Programm die neue Fassung
automatisch (Vergleich per Prüfsumme, Download vom eigenen Server, kein Internet).

### 4. Entfernen

`deinstallieren.cmd` (liegt auch im Programmordner). Als Administrator ausgeführt, entfernt es
zusätzlich die Installation für alle Benutzer.

### Wenn kein Uhr-Symbol erscheint

**Prüfbericht:** Im entpackten Paket bzw. im Programmordner `Pruefbericht.cmd` doppelklicken. Das
prüft den PC (Windows- und PowerShell-Version, Richtlinien, Windows Script Host, Serververbindung,
laufende Programme, Protokoll) und legt `Zeiterfassung-Pruefbericht.txt` auf den Desktop. Diese Datei
bitte an die Verwaltung bzw. Entwicklung schicken. `installieren.cmd` macht dieselben Prüfungen und
legt den Bericht automatisch ab, wenn etwas nicht klappt.

0. Unter Windows 11 versteckt Windows neue Symbole oft hinter dem kleinen Pfeil ˄ unten rechts.
   Startet man das Programm dann erneut, meldet es „Die Zeiterfassung läuft bereits“. Das Symbol
   lässt sich aus dem Pfeil-Bereich in die Taskleiste ziehen. Hängt die laufende Instanz, bietet
   der zweite Start an, sie zu beenden und neu zu starten.
1. Im Programmordner (`%LOCALAPPDATA%\Kanzlei-Zeiterfassung`, bei Installation für alle
   `C:\Program Files\Kanzlei-Zeiterfassung`) **`Fehlersuche.cmd`** doppelklicken. Das startet das
   Programm mit sichtbarem Fenster und zeigt Fehlermeldungen, die Ausführungsrichtlinien von
   PowerShell und die letzten Zeilen des Protokolls.
2. Das Protokoll liegt in `%APPDATA%\Kanzlei-Zeiterfassung\protokoll.txt`.
3. Bei einem Fehler beim Start zeigt das Programm jetzt ein Meldungsfenster mit dem Grund.

### Hinweise für die IT

- Start ohne Fenster: Die Installation probiert die Startwege der Reihe nach aus und merkt sich
  in `%APPDATA%\Kanzlei-Zeiterfassung\starter.txt` den ersten, bei dem das Programm wirklich
  läuft: `vbs` (wscript + `Zeiterfassung.vbs`), `conhost` (`conhost.exe --headless powershell …`)
  und `direkt` (`powershell -WindowStyle Hidden …`). Windows 11 beginnt mit `vbs`, Windows 10 mit
  `conhost`. Hintergrund: Auf manchen PCs verhindert z. B. der Virenschutz, dass wscript PowerShell
  startet. Kommt ein Neustart ohne Fenster nicht an, schaltet das Programm beim nächsten Start
  selbst auf `direkt` um. Falls ein Virenscanner oder AppLocker PowerShell-Skripte blockiert, den
  Ordner `%LOCALAPPDATA%\Kanzlei-Zeiterfassung` bzw. `C:\Program Files\Kanzlei-Zeiterfassung`
  freigeben.
- Beim Start wird ein kleiner Programmteil für die Windows-Meldungen (Herunterfahren, Sperren)
  mit dem in Windows enthaltenen .NET-Compiler übersetzt.
- Dateien im Benutzerprofil: `%APPDATA%\Kanzlei-Zeiterfassung` (Anmeldung verschlüsselt,
  Einstellungen, Zeitpunkt der letzten Benutzung), `%LOCALAPPDATA%\Kanzlei-Zeiterfassung`
  (Programm und Aktualisierungen).
- Ändert sich die Serveradresse: `server.txt` im Programmordner anpassen und
  `%APPDATA%\Kanzlei-Zeiterfassung\server.txt` löschen (falls vorhanden).
- Abrufbare Dateien: `/api/tray/version`, `/api/tray/datei/<Name>`, `/api/tray/paket.zip`.
  Sie enthalten nur das Programm, keine Daten, und brauchen daher keine Anmeldung.

> Das Programm wurde während der Entwicklung nicht unter Windows ausprobiert (die
> Entwicklungsumgebung hat kein Windows). Bitte zuerst an einem PC testen und Rückmeldungen an
> die Entwicklung geben, vor allem zum Hinweis beim Herunterfahren.
