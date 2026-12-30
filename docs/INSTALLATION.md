# Installationsanleitung für den IT-Betreuer

Diese Anleitung beschreibt Einrichtung, Aktualisierung, Datensicherung und Fehlersuche des
Zeiterfassungs-Servers der Kanzlei auf einem **Windows-Server** (oder einem dauerhaft
laufenden Windows-PC).

**Rahmenbedingungen**

- Betrieb **ausschließlich im Kanzleinetz**. Kein Zugriff aus dem Internet, keine Portfreigabe
  im Router, keine Nutzung per Handy (Gäste-WLAN hat keinen Zugriff aufs Kanzleinetz).
- Keine Cloud, keine externen Dienste. Internet wird nur **während der Installation und bei Updates**
  gebraucht (Python und Python-Pakete), nicht im Betrieb.
- Keine Anbindung an Active Directory oder Microsoft 365 – das Programm hat eine eigene
  Benutzerverwaltung.
- Arbeitsplätze: Windows-PCs mit aktuellem Browser (Edge, Chrome, Firefox) und optional dem
  Tray-Programm (Uhr-Symbol in der Taskleiste).

**Was am Ende läuft**

| Teil | Ort |
|---|---|
| Programm | `C:\Kanzlei-Zeiterfassung\programm` |
| Python-Umgebung | `C:\Kanzlei-Zeiterfassung\venv` |
| **Daten** (Datenbank, Sicherungen, Protokolldatei) | `C:\Kanzlei-Zeiterfassung\daten` |
| Startdatei (Port, HTTPS) | `C:\Kanzlei-Zeiterfassung\server-starten.cmd` |
| Autostart | geplante Aufgabe **„Kanzlei-Zeiterfassung“** (beim Systemstart, als SYSTEM, Neustart nach Absturz) |
| Adresse für alle | `http://zeiterfassung` (Port 80) |

Anforderungen an die Hardware sind gering: 1 CPU-Kern, 1 GB RAM, unter 1 GB Plattenplatz für
viele Jahre.

---

## 1. Vorbereitung

1. **Feste IP-Adresse** für den Server vergeben (im Router als DHCP-Reservierung oder statisch).
2. **Python 3.11 oder neuer** von <https://www.python.org/downloads/windows/> installieren.
   Im Installer **„Use admin privileges“ / „Install for all users“** und
   **„Add python.exe to PATH“** anhaken.
3. **Netzwerkprofil** des Servers auf „Privat“ bzw. „Domäne“ stellen (nicht „Öffentlich“) –
   die Firewall-Freigabe gilt nur für diese Profile.
   *Einstellungen › Netzwerk und Internet › Ethernet › Netzwerkprofiltyp: Privat.*
4. Port 80 muss frei sein. Läuft auf dem Server bereits IIS (Webserver-Rolle) oder ein anderer
   Webdienst, entweder diesen abschalten oder einen anderen Port wählen (siehe Abschnitt 3).

## 2. Installation

1. Aktuelle Version als ZIP herunterladen:
   <https://github.com/LukasKleene/kanzlei-zeiterfassung/archive/refs/heads/main.zip>
2. ZIP auf dem Server entpacken, z. B. nach `C:\Install\kanzlei-zeiterfassung-main`.
   (Rechtsklick auf die ZIP › Eigenschaften › ggf. „Zulassen“ anhaken, dann entpacken.)
3. Im entpackten Ordner **`Zeiterfassung installieren.cmd` doppelklicken** und die
   Windows-Nachfrage nach Administratorrechten mit „Ja“ bestätigen.

**Oder alles in einem Schritt:** PowerShell als Administrator öffnen und diese Zeile einfügen.
Sie lädt die aktuelle Version herunter, entpackt und installiert sie (auch als Update geeignet).
Die Zeile steht auch in `Installationsbefehl.txt`:

```powershell
$z="$env:TEMP\kanzlei-zeiterfassung"; Remove-Item $z -Recurse -Force -ErrorAction SilentlyContinue; Invoke-WebRequest https://github.com/LukasKleene/kanzlei-zeiterfassung/archive/refs/heads/main.zip -OutFile "$z.zip" -UseBasicParsing; Expand-Archive "$z.zip" $z -Force; powershell -ExecutionPolicy Bypass -File "$z\kanzlei-zeiterfassung-main\deploy\windows\installieren.ps1"
```

Anderer Installationsordner oder Port: `installieren.ps1` von Hand mit `-Ziel D:\Zeiterfassung`
bzw. `-Port 8080` aufrufen.

Das Skript erledigt:

- kopiert das Programm, richtet die Python-Umgebung ein und lädt die Pakete,
- legt die geplante Aufgabe „Kanzlei-Zeiterfassung“ an (Autostart beim Hochfahren, auch ohne
  angemeldeten Benutzer, Neustart nach Absturz),
- öffnet den Port in der Windows-Firewall – **nur** Profile Domäne/Privat und **nur** für
  Rechner aus dem eigenen Subnetz,
- schaltet **Standby und Ruhezustand** im Netzbetrieb ab,
- schränkt den Datenordner auf Administratoren und SYSTEM ein,
- legt die Textdatei **„Zeiterfassung Installationsbefehl“** (Befehl zum Kopieren) auf den Desktop,
- legt auf Desktop und im Startmenü das Symbol **„Zeiterfassung aktualisieren“** an,
- startet den Server und prüft, ob er antwortet.

Am Ende steht in Grün **„Fertig. Die Zeiterfassung läuft jetzt in Version …“** und darunter
das **Startpasswort** für das Konto `admin`.

### Startpasswort und erste Anmeldung

- Das Startpasswort steht auch in `C:\Kanzlei-Zeiterfassung\daten\ERSTES-ADMIN-PASSWORT.txt`.
- Im Browser `http://zeiterfassung` (oder vorerst `http://<IP-Adresse>`) öffnen, mit `admin` und
  dem Startpasswort anmelden. Das Programm verlangt sofort ein eigenes Passwort.
- Danach die Datei `ERSTES-ADMIN-PASSWORT.txt` **löschen**.
- Das neue Passwort an die Büroleitung bzw. die Partner übergeben. Die weitere Einrichtung
  (Personen, Sollzeiten, Gruppen) steht in [ERSTE-SCHRITTE.md](ERSTE-SCHRITTE.md).

## 3. Sprechende Adresse `http://zeiterfassung`

Damit alle die Zeiterfassung ohne IP-Adresse und ohne Portnummer erreichen:

1. **Port 80** – ist bei einer Neuinstallation voreingestellt. Dann braucht die Adresse keine
   Portnummer.
2. **DNS-Eintrag** `zeiterfassung` → feste IP des Servers anlegen. Je nach Netz:
   - **Router** (z. B. FRITZ!Box): *Heimnetz › Netzwerk* – dem Server den Namen
     `zeiterfassung` geben; die FRITZ!Box löst dann `zeiterfassung` bzw.
     `zeiterfassung.fritz.box` auf. Bei anderen Routern: „Lokaler DNS“ / „Hostname“ /
     „Static DNS“.
   - **Eigener DNS-Server** (Windows-Server mit DNS-Rolle): A-Eintrag `zeiterfassung` in der
     lokalen Zone.
   - Notlösung ohne DNS: Eintrag `192.168.x.y  zeiterfassung` in
     `C:\Windows\System32\drivers\etc\hosts` auf jedem PC.
3. Test von einem Arbeitsplatz: `http://zeiterfassung/api/health` im Browser öffnen – es muss
   `{"ok":true,"version":"…"}` erscheinen.

**Port nachträglich ändern:** Skript mit `-Port <Nummer>` erneut ausführen. Es passt
`server-starten.cmd` und die Firewall-Regel an. Danach Adresse im Tray-Programm
(`server.txt`) und in Browser-Lesezeichen anpassen. War bisher Port 8080 eingestellt, bleibt
er bei einer Aktualisierung ohne `-Port` erhalten.

## 4. HTTPS (empfohlen)

Im Kanzleinetz funktioniert alles mit `http://`. Dann gehen Passwörter, Personal- und
Krankheitsdaten aber unverschlüsselt durchs Netz, und das Uhr-Symbol kann nicht prüfen, ob seine
Updates wirklich vom Zeiterfassungs-Server kommen. HTTPS schließt beides.

1. Zertifikat für den Namen `zeiterfassung` (und ggf. den vollen Namen, z. B.
   `zeiterfassung.fritz.box`) erstellen – am besten von einer **internen Zertifizierungsstelle**,
   deren Stammzertifikat auf allen Kanzlei-PCs als „Vertrauenswürdige Stammzertifizierungsstelle“
   installiert ist. Ein selbst signiertes Zertifikat geht auch, erzeugt aber auf jedem PC eine
   Warnung, bis es dort als vertrauenswürdig eingetragen ist.
2. Zertifikat und privaten Schlüssel im **PEM-Format** nach
   `C:\Kanzlei-Zeiterfassung\daten\zertifikat.pem` und `…\daten\schluessel.pem` legen.
3. In `C:\Kanzlei-Zeiterfassung\server-starten.cmd` die beiden Zeilen `rem set KZ_SSL_…`
   aktivieren (das `rem ` entfernen). Für die übliche Adresse ohne Portnummer zusätzlich
   `set KZ_PORT=443` setzen und das Skript einmal mit `-Port 443` ausführen (passt die Firewall an).
4. Server neu starten (am einfachsten; nur die Aufgabe zu beenden lässt unter Umständen den
   alten Serverprozess weiterlaufen).
5. Adresse ist dann `https://zeiterfassung`; `server.txt` des Tray-Programms anpassen.

Hinweis: Das Installationsskript prüft am Ende per `http://`. Bei aktivem HTTPS meldet es
deshalb ggf. „Server antwortet nicht“, obwohl er läuft – dann `https://zeiterfassung/api/health`
im Browser prüfen.

## 5. Aktualisieren

1. Auf dem Server das Symbol **„Zeiterfassung aktualisieren“** doppelklicken (Desktop oder Startmenü).
2. Windows-Nachfrage nach Administratorrechten mit „Ja“ bestätigen.

**Oder mit dem Befehl:** Textdatei **„Zeiterfassung Installationsbefehl“** auf dem Desktop öffnen, die
Zeile kopieren und in PowerShell (Administrator) einfügen. Dieselbe Datei liegt als
`Installationsbefehl.txt` auch in `C:\Kanzlei-Zeiterfassung`. Der Befehl ist immer derselbe.

Mehr ist nicht nötig: Das Symbol lädt die neueste Version herunter und installiert sie. Ist schon
die neueste Version installiert, meldet es das und ändert nichts. Während des Updates ist die
Zeiterfassung kurz nicht erreichbar. Das Internet wird nur in diesem Moment gebraucht;
übertragen werden keine Kanzleidaten.

- **Symbol fehlt** (Installation vor Version 0.2.55): einmal wie in Abschnitt 2 installieren,
  danach ist es da.
- **Herunterladen klappt nicht** (z. B. weil das Repository auf „privat“ gestellt wurde): die ZIP
  im Browser herunterladen und im Ordner *Downloads* liegen lassen, dann das Symbol erneut
  doppelklicken. Es bietet diese Datei zur Installation an.

Das Skript zeigt oben „Neue Version“ und „Bisher installiert“, beendet den alten Server
vollständig, ersetzt die Programmdateien und fragt am Ende die laufende Version ab.

- Grün **„Fertig … Version x.y.z“**: Update hat geklappt.
- Rot **„ACHTUNG: Die Aktualisierung hat NICHT geklappt“**: Server neu starten und das Symbol erneut
  doppelklicken.

Daten, Anmeldungen, Port und eigene Anpassungen in `server-starten.cmd` bleiben erhalten; die
Datenbank wird bei Bedarf automatisch auf den neuen Stand gebracht. Vor größeren Updates
empfiehlt sich unter *Verwaltung › Datensicherung* ein Klick auf „Jetzt sichern“.

Nach dem Update auf den Arbeitsplätzen einmal **Strg+F5** im Browser drücken (siehe Abschnitt 9).

## 6. Datensicherung

### Automatisch im Programm

- Der Server sichert die Datenbank **jeden Tag automatisch** (erste Sicherung kurz nach dem
  Start, danach täglich nach Mitternacht). Die Sicherung ist eine konsistente Kopie, auch
  während gearbeitet wird.
- **Standardordner:** `C:\Kanzlei-Zeiterfassung\daten\sicherungen`.
  **Aufbewahrung:** die letzten 30 täglichen Sicherungen.
- Beides lässt sich im Browser unter **Verwaltung › Datensicherung** ändern. Dort stehen auch
  der Stand der letzten Sicherung (mit Warnung, wenn sie fehlgeschlagen oder älter als zwei
  Tage ist), die Liste aller Sicherungen, „Jetzt sichern“ und „Wiederherstellen“.

### Sicherung auf anderes Laufwerk oder NAS

Damit eine Sicherung einen Plattenschaden übersteht, sollte sie auf einem **anderen
Datenträger** liegen.

- **Zweite Platte / USB-Platte im Server:** einfach den Ordner eintragen, z. B. `D:\Sicherung\Zeiterfassung`.
- **NAS / Netzwerkfreigabe:** den vollständigen Pfad `\\NAS\Sicherung\Zeiterfassung` eintragen,
  **keinen Laufwerksbuchstaben** (verbundene Laufwerke wie `S:` gibt es für die geplante Aufgabe
  nicht). Beim Speichern prüft das Programm, ob es dort schreiben darf.

#### NAS ohne Active Directory

Der Server läuft als Konto **SYSTEM**. In einem Netz **ohne Active Directory** darf SYSTEM in
der Regel nicht auf ein NAS schreiben. Dann die geplante Aufgabe unter einem eigenen Konto
laufen lassen:

1. Auf dem Server ein lokales Konto anlegen, z. B. `zeiterfassung`, mit sicherem Kennwort
   (Kennwort läuft nicht ab).
2. Auf dem NAS einen Benutzer mit **gleichem Namen und Kennwort** anlegen und ihm Schreibrecht
   auf die Freigabe geben.
3. Dem Konto Vollzugriff auf `C:\Kanzlei-Zeiterfassung\daten` geben:
   `icacls C:\Kanzlei-Zeiterfassung\daten /grant zeiterfassung:(OI)(CI)F`
4. Aufgabenplanung › „Kanzlei-Zeiterfassung“ › Eigenschaften › „Benutzer oder Gruppe ändern“
   → `zeiterfassung`; „Unabhängig von der Benutzeranmeldung ausführen“ und „Mit höchsten
   Privilegien ausführen“ anhaken; Kennwort eingeben. Danach den Server neu starten.
5. Im Programm unter *Verwaltung › Datensicherung* den NAS-Pfad eintragen und speichern.

Das Installationsskript lässt eine Aufgabe, die unter einem eigenen Konto läuft, bei
Aktualisierungen unverändert.

### Zusätzlich: normale Kanzlei-Datensicherung

Bitte den **gesamten Ordner `C:\Kanzlei-Zeiterfassung\daten`** in die übliche Datensicherung
der Kanzlei aufnehmen (Sicherungssoftware, Image, NAS-Sync). Darin liegen die Datenbank
(`zeiterfassung.sqlite3`), die Sicherungseinstellungen (`sicherung.json`), ggf. Zertifikate
und die Protokolldatei `server.log`. Für eine Wiederherstellung aus der Kanzlei-Sicherung
bitte eine Datei aus dem Ordner `sicherungen` verwenden (die laufende Datenbank kann in einer
Datei-Sicherung unvollständig sein).

### Wiederherstellen

**Im Browser (Normalfall):** *Verwaltung › Datensicherung* › bei der gewünschten Sicherung
„Wiederherstellen“ › zur Bestätigung `WIEDERHERSTELLEN` eintippen. Das Programm

- prüft die Sicherung auf Beschädigung,
- legt **vorher automatisch eine Sicherung des jetzigen Stands** an (Art „vor
  Wiederherstellung“) – damit lässt sich die Wiederherstellung rückgängig machen,
- spielt die Sicherung ein, ohne dass der Server neu gestartet werden muss,
- lässt alle angemeldet (Browser und Tray-Programme) und vermerkt den Vorgang im
  Änderungsprotokoll.

**Auf dem Server (falls die Oberfläche nicht geht):** Eingabeaufforderung als Administrator
(der Server darf dabei weiterlaufen):
```bat
cd /d C:\Kanzlei-Zeiterfassung\programm
set KZ_DATEN=C:\Kanzlei-Zeiterfassung\daten
..\venv\Scripts\python.exe -m zeiterfassung sicherungen
..\venv\Scripts\python.exe -m zeiterfassung wiederherstellen zeiterfassung-2026-12-01.sqlite3
```
`sicherungen` listet die vorhandenen Dateien; beim Wiederherstellen gelten dieselben
Sicherheitsnetze wie im Browser (Prüfung, Vorab-Sicherung, Anmeldungen bleiben).
Sofortige Sicherung von Hand: `..\venv\Scripts\python.exe -m zeiterfassung sichern`.

**Neuer Server nach Totalausfall:** Programm wie in Abschnitt 2 installieren, die letzte Sicherungsdatei in den Ordner `C:\Kanzlei-Zeiterfassung\daten\sicherungen`
kopieren und wie oben mit `wiederherstellen` einspielen. Danach DNS-Eintrag auf die neue IP
zeigen lassen. Tray-Programme und Browser müssen sich in diesem Fall einmal neu anmelden; es gelten
wieder die bisherigen Passwörter (die neue Datei `ERSTES-ADMIN-PASSWORT.txt` ist dann ungültig und kann gelöscht werden).

### Umzug: gesamten Stand auf den Server übernehmen

Läuft das Programm bisher auf einem anderen Rechner, zieht alles in einer Datei um: Personen,
Benutzernamen und Passwörter, Gruppen und Regeln, Arbeitszeitmodelle, Zeiten, Urlaub und
Urlaubsansprüche, Überstunden, Änderungsprotokoll, Einstellungen und die Passwörter der
E-Mail-Postfächer.

1. **Neuer Server:** Programm wie in Abschnitt 2 installieren.
2. **Bisheriger Rechner:** Programm auf den neuesten Stand bringen. Als Partner mit
   Verwaltungsrecht anmelden, *Verwaltung › Datensicherung › „Stand exportieren …“*, ein Passwort
   für die Datei festlegen. Die Datei `Zeiterfassung-Umzug-<Datum>.kzumzug` liegt danach unter
   „Downloads“. Am besten nach Feierabend: Was später noch auf dem bisherigen Rechner erfasst
   wird, ist nicht enthalten.
3. **Bisheriger Rechner ausschalten**, damit dort niemand mehr stempelt und keine E-Mails doppelt
   abgerufen oder verschickt werden: *Aufgabenplanung › „Kanzlei-Zeiterfassung“ › Beenden*, dann
   *Deaktivieren*, danach den Rechner neu starten. Das Symbol „Zeiterfassung aktualisieren“ dort
   nicht mehr benutzen, es schaltet das Programm wieder ein. Die Daten bleiben als Reserve liegen.
4. **Neuer Server:** Die Datei per USB-Stick oder Netzlaufwerk übertragen. Am Server selbst
   `http://localhost` öffnen, mit dem Erst-Admin anmelden (das verlangte neue Passwort gilt nur
   bis zum Import), *Verwaltung › Datensicherung › „Stand importieren …“*, Datei und Passwort
   angeben. Danach mit dem bisherigen Benutzernamen und Passwort anmelden.
5. **Prüfen:** einige Personen, Urlaubskonten und Überstunden vergleichen.
   Anschließend den **Sicherungsordner** eintragen. Er wird nicht übernommen, ebenso wenig Port,
   HTTPS-Zertifikat und `KZ_ADRESSE`.
6. **Arbeitsplätze:** Ist die sprechende Adresse (Abschnitt 3) schon in Benutzung, genügt es, den
   DNS-Eintrag auf den Server zu zeigen. Sonst am Uhr-Symbol *„Serveradresse ändern …“*. Die
   Uhr-Symbole bleiben dabei angemeldet, im Browser melden sich alle einmal neu an.
7. Die Umzugsdatei vom USB-Stick und aus „Downloads“ löschen.

Das Passwort der Datei lässt sich nicht zurücksetzen; notfalls einfach neu exportieren. Eine Datei
aus einer älteren Programmversion wird beim Import angepasst, eine aus einer neueren abgelehnt.
Ist auf dem Zielrechner schon etwas erfasst, wird es ersetzt; das Programm verlangt dann eine
Bestätigung und legt vorher eine Sicherung an.

Sollen nur Personen und Einstellungen übernommen werden, aber keine Testdaten: nach dem Import als
Partner *Verwaltung › Datensicherung › „Testdaten löschen …“*.

## Krankmeldung per E-Mail (optional)

Wer sich krank meldet, kann eine Mail an ein eigenes Postfach schreiben (z. B. krank@kanzlei.de);
das Programm trägt die Krankheit dann selbst ein. Dafür:

1. Beim Mailanbieter ein Postfach anlegen und IMAP-Zugriff erlauben.
2. Der Server muss den IMAP-Server des Anbieters **ausgehend** erreichen (Port 993, TCP).
   Eingehend wird nichts freigegeben.
3. Im Programm als Verwaltung: Urlaub › Krank per E-Mail › Postfach eintragen,
   „Verbindung testen“, Abruf einschalten.
4. Bei jeder Person unter Verwaltung › Person die dienstliche und ggf. private Adresse
   hinterlegen, von der Krankmeldungen kommen dürfen.

Schlägt der Abruf fehl, steht unter Urlaub › Krank per E-Mail ein „Letzter Fehler“ mit
Hinweis, was zu prüfen ist. Häufige Ursachen:

- **Anmeldung abgelehnt:** IMAP ist beim Anbieter für das Postfach nicht eingeschaltet
  (GMX/WEB.DE: Einstellungen › POP3/IMAP Abruf), falsches Passwort, oder der Anbieter verlangt
  ein App-Passwort (Gmail) bzw. erlaubt keine Passwort-Anmeldung mehr (Microsoft 365/Outlook).
- **Server nicht gefunden / keine Antwort:** Der Server-PC kommt nicht ins Internet, oder die
  Firewall sperrt ausgehend Port 993. Test in PowerShell auf dem Server:
  `Test-NetConnection imap.ionos.de -Port 993` (eigenen IMAP-Server einsetzen) – bei
  „TcpTestSucceeded : True“ ist die Verbindung frei.
- **Verschlüsselung passt nicht:** Port 993 (SSL) verwenden; 995 ist POP3.

### Meldung an die Lohnbuchhaltung (optional)

Krankmeldungen lassen sich unter Urlaub › Lohnbuchhaltung per Mail an die Lohnbuchhaltung
schicken. Dafür braucht der Server **ausgehend** Zugang zum Postausgangsserver (SMTP) des
Mailanbieters, Port 587 (STARTTLS) oder 465 (SSL). Server, Absender und Adresse der
Lohnbuchhaltung trägt die Verwaltung auf derselben Seite ein; ohne eigenen SMTP-Benutzer wird
der Zugang des Krankmeldungs-Postfachs verwendet. Test in PowerShell:
`Test-NetConnection smtp.ionos.de -Port 587`.

### E-Mail an Partner (optional)

Partner können Nachrichten zusätzlich per E-Mail bekommen. Der Versand nutzt den Postausgang der
Lohnbuchhaltung (siehe oben):

1. Urlaub › Lohnbuchhaltung: SMTP-Server, Port, Absender-Adresse, Benutzer und Passwort eintragen,
   *Anmeldung testen*.
2. Verwaltung › E-Mail an Partner › *Einstellen*: E-Mail-Adresse und je Ereignis *keine E-Mail*,
   *sofort* oder *täglich gesammelt* wählen, speichern.
3. *Test-Mail senden* und im Postfach des Partners nachsehen (auch im Spam-Ordner).

Scheitert ein Versand, steht der Grund auf derselben Seite; der Server versucht es bis zu 7 Tage weiter.

## 7. Tray-Programm auf den Arbeitsplätzen

Siehe [TRAY-PROGRAMM.md](TRAY-PROGRAMM.md). Kurz: `http://zeiterfassung/api/tray/paket.zip` im
Browser abrufen und entpacken (die Serveradresse ist schon eingetragen), jede Person führt einmal
`installieren.cmd` aus (keine Administratorrechte nötig) – oder die IT einmal je PC
`installieren-alle-benutzer.cmd`. Aktualisierungen holt sich das Programm selbst vom Server.

## 8. Notfall: Admin-Passwort vergessen

Auf dem Server, Eingabeaufforderung als Administrator:
```bat
set KZ_DATEN=C:\Kanzlei-Zeiterfassung\daten
C:\Kanzlei-Zeiterfassung\venv\Scripts\python.exe -m zeiterfassung admin-passwort
```
Das neue Passwort wird angezeigt und muss bei der nächsten Anmeldung geändert werden.
Wurde das Konto `admin` umbenannt, den Benutzernamen anhängen, z. B. `… admin-passwort m.müller`.
Ohne Namen wird – falls es kein Konto `admin` mehr gibt – das älteste Verwaltungskonto zurückgesetzt.

## 9. Fehlersuche

| Beobachtung | Prüfen / Lösung |
|---|---|
| Seite lädt nicht | Auf dem Server `http://localhost/api/health` öffnen. Antwortet er dort, aber nicht vom Arbeitsplatz: Firewall-Regel „Kanzlei-Zeiterfassung“, Netzwerkprofil „Privat“, DNS-Eintrag (`ping zeiterfassung` vom Arbeitsplatz). |
| Server antwortet auch lokal nicht | Aufgabenplanung › „Kanzlei-Zeiterfassung“: Status „Wird ausgeführt“? Letzte Zeilen in `C:\Kanzlei-Zeiterfassung\daten\server.log` ansehen. Server neu starten. |
| Port belegt | Das Skript meldet „Port … wird von Windows selbst belegt“: IIS/Webserver-Rolle o. ä. beenden oder mit `-Port 8080` installieren (Adresse dann `http://zeiterfassung:8080`). |
| Nach Update alte Oberfläche / komische Anzeige | Im Browser **Strg+F5**. Hilft das nicht: Browserdaten für die Seite löschen (Edge/Chrome: Schloss- bzw. Info-Symbol links in der Adresszeile › Cookies und Websitedaten › Löschen), dann neu anmelden. Die laufende Version steht unter `/api/health` und unten unter „Mein Konto“. |
| Update „hat nicht geklappt“ (rot) | Server neu starten, Symbol „Zeiterfassung aktualisieren“ erneut doppelklicken. |
| Warnung unter *Verwaltung › Datensicherung* | Ordner erreichbar? Bei NAS: Konto der geplanten Aufgabe und Schreibrecht prüfen (Abschnitt 6). „Jetzt sichern“ zeigt die genaue Fehlermeldung. |
| Tray-Programm „Server nicht erreichbar“ | Inhalt von `server.txt` prüfen (Adresse inkl. `http://`, ggf. Port), `http://zeiterfassung/api/health` am selben PC im Browser testen. |
| Konto gesperrt nach falschen Passwörtern | Sperre löst sich nach kurzer Zeit von selbst; sonst in *Verwaltung › Personen* ein neues Passwort vergeben. |
| Server war aus (Stromausfall) | Startet beim Hochfahren automatisch. Wer in der Zeit gearbeitet hat, trägt die Zeit nach. |

**Checkliste nach der Installation:** Feste IP ✔ · Netzwerkprofil Privat ✔ · `http://zeiterfassung`
von einem Arbeitsplatz erreichbar ✔ · Startpasswort geändert und Datei gelöscht ✔ · Server
startet nach Neustart von selbst ✔ · kein Standby ✔ · Sicherungsordner auf anderem
Datenträger eingetragen, „Jetzt sichern“ erfolgreich ✔ · Ordner `daten` in Kanzlei-Sicherung ✔.

---

## Anhang: Sicherheit, Prüfliste für den IT-Betreuer

- **Zugriffsrechte:** Das Installationsskript lässt nur Administratoren den Programmordner ändern
  und nur sie den Datenordner lesen. Kontrolle: `icacls C:\Kanzlei-Zeiterfassung` darf für
  „Benutzer“ nur `RX` zeigen und „Authentifizierte Benutzer“ gar nicht.
- **Sicherungsordner** (NAS, zweite Festplatte): Dort liegen alle Personal- und Krankheitsdaten
  unverschlüsselt. Die Freigabe nur für das Konto des Servers und die Administratoren öffnen.
- **HTTPS** einrichten (Abschnitt 4).
- **Netz:** Port 80/443 des Servers nie im Router nach außen freigeben, Gäste-WLAN getrennt halten.
- **Updates** kommen aus dem GitHub-Konto der Kanzlei und laufen mit Administratorrechten. Das Konto
  braucht deshalb Zwei-Faktor-Anmeldung. Windows und Python auf dem Server aktuell halten.
- **Postfach-Passwörter** stehen seit 0.2.71 nicht mehr in den Sicherungen. Nach dem Einspielen auf
  einem neuen Server bitte unter *Krankmeldung per E-Mail* und *Lohnbuchhaltung* neu eingeben.
  Ausnahme ist die Umzugsdatei (Abschnitt 6): Sie enthält sie, ist dafür aber mit einem Passwort
  verschlüsselt.
  Ältere Sicherungen enthalten sie noch, bis sie nach der eingestellten Aufbewahrungszeit gelöscht
  werden.

## Anhang: Betrieb mit Docker (Linux)

Falls doch ein Linux-Server oder Docker verwendet wird:
```bash
# ZIP entpacken, dann im Ordner:
docker compose up -d --build
cat daten/ERSTES-ADMIN-PASSWORT.txt
```
Der Server läuft auf Port 8080 und startet nach einem Neustart automatisch. Aktualisieren:
neue Version entpacken, `docker compose up -d --build`. Befehle wie `sichern`,
`wiederherstellen` und `admin-passwort` mit `docker compose exec zeiterfassung python -m zeiterfassung …`.

## Anhang: Einstellungen über Umgebungsvariablen

Werden in `server-starten.cmd` gesetzt.

| Variable | Bedeutung | Standard |
|---|---|---|
| `KZ_DATEN` | Datenordner | `./daten` |
| `KZ_PORT` | Port | `80` bei Installation mit Skript (Programm ohne Angabe: `8080`) |
| `KZ_HOST` | Netzwerkadresse, auf der der Server lauscht | `0.0.0.0` (alle) |
| `KZ_SSL_CERT`, `KZ_SSL_KEY` | HTTPS-Zertifikat und -Schlüssel (PEM) | – |
| `KZ_BACKUP_TAGE` | Aufbewahrung, solange in der Verwaltung nichts eingestellt ist | `30` |
