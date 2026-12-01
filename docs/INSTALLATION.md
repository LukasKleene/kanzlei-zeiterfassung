# Installation (für den IT-Betreuer)

> **Annahme:** Das Betriebssystem des Kanzlei-Servers steht noch nicht fest. Der Server läuft
> deshalb sowohl unter **Windows** (als geplante Aufgabe, die wie ein Dienst beim Systemstart
> anläuft) als auch unter **Linux** bzw. überall, wo **Docker** läuft. Beide Wege sind unten beschrieben.

Anforderungen: sehr gering (1 CPU-Kern, 1 GB RAM, < 1 GB Platte für Jahre). Der Server muss
dauerhaft laufen und im Kanzleinetz unter einem festen Namen oder einer festen IP erreichbar sein.
Internetzugang ist nur während der Installation nötig (Python-Pakete), nicht im Betrieb.

## Variante A: Windows (ohne Docker)

1. **Python 3.11 oder neuer** von python.org installieren – „Install for all users“ und
   „Add python.exe to PATH“ anhaken.
2. Projekt (ZIP von GitHub) auf den Server kopieren und entpacken.
3. PowerShell **als Administrator** öffnen, in den entpackten Ordner wechseln und ausführen:
   ```powershell
   powershell -ExecutionPolicy Bypass -File deploy\windows\installieren.ps1
   ```
   Optional `-Ziel D:\Zeiterfassung -Port 8080`.
4. Das Skript zeigt am Ende die Adresse (z. B. `http://SERVER01:8080`) und das **erste
   Admin-Passwort** (liegt auch in `C:\Kanzlei-Zeiterfassung\daten\ERSTES-ADMIN-PASSWORT.txt`;
   Datei nach der ersten Anmeldung löschen).

Was eingerichtet wird: Programm in `C:\Kanzlei-Zeiterfassung\programm`, Daten in `...\daten`
(nur Administratoren/SYSTEM haben Zugriff), geplante Aufgabe **„Kanzlei-Zeiterfassung“**
(Start bei Systemstart als SYSTEM, Neustart nach Absturz), Firewall-Freigabe für den Port
(nur Domänen-/Privatnetz). Protokoll des Servers: `...\daten\server.log`.

**Aktualisieren:** neue Version entpacken, Skript erneut ausführen. Daten bleiben erhalten;
die Datenbank wird bei Bedarf automatisch auf den neuen Stand gebracht. Angemeldet bleibt man
dabei, weil die Anmeldungen im Datenordner liegen.
Das Skript beendet den alten Server vollständig, ersetzt die Programmdateien und fragt am Ende
die laufende Version ab. Grün „Fertig … Version x.y.z“ heißt: Update hat geklappt. Rot
„ACHTUNG: Die Aktualisierung hat NICHT geklappt“ heißt: Server-Rechner neu starten und Skript
erneut ausführen. Die laufende Version steht auch unter „Mein Konto“ unten bzw.
`http://<Server>:8080/api/health`. Im Browser danach einmal **Strg+F5** drücken.

## Variante B: Linux oder Windows mit Docker

```bash
git clone <repository> kanzlei-zeiterfassung   # oder ZIP entpacken
cd kanzlei-zeiterfassung
docker compose up -d --build
cat daten/ERSTES-ADMIN-PASSWORT.txt
```
Der Server läuft dann auf Port 8080 und startet nach einem Neustart automatisch.
Aktualisieren: neue Version holen, `docker compose up -d --build`.

## HTTPS (empfohlen)

Im Kanzleinetz funktioniert alles auch mit `http://`. Zwei Gründe sprechen für HTTPS:
Passwörter gehen sonst unverschlüsselt durchs Netz, und Handys bieten „Zum Startbildschirm
hinzufügen“ als vollwertige App (PWA) nur bei HTTPS an.

Zertifikat und Schlüssel (PEM) in den Datenordner legen, dann
- Windows: in `C:\Kanzlei-Zeiterfassung\server-starten.cmd` die beiden `KZ_SSL_...`-Zeilen aktivieren,
  geplante Aufgabe neu starten;
- Docker: in `docker-compose.yml` `KZ_SSL_CERT`/`KZ_SSL_KEY` eintragen.

Am saubersten ist ein Zertifikat einer internen Zertifizierungsstelle, deren Stammzertifikat
auf den Kanzlei-PCs und Diensthandys installiert ist. Alternativ kann ein vorhandener
Reverse-Proxy (z. B. auf der Firewall/NAS) HTTPS übernehmen.

## Datensicherung

- Der Server legt **täglich** eine konsistente Kopie der Datenbank in `daten\sicherungen\` ab
  (30 Tage, einstellbar über `KZ_BACKUP_TAGE`).
- Bitte den **gesamten Ordner `daten`** in die normale Kanzlei-Datensicherung aufnehmen.
- Sofortige Sicherung: `python -m zeiterfassung sichern` (mit gesetztem `KZ_DATEN`).
- Wiederherstellen: Server stoppen, `zeiterfassung.sqlite3` durch eine Sicherung ersetzen
  (Dateien `-wal`/`-shm` daneben löschen), Server starten.

## Notfall: Admin-Passwort vergessen

Auf dem Server (Windows, als Administrator):
```bat
set KZ_DATEN=C:\Kanzlei-Zeiterfassung\daten
C:\Kanzlei-Zeiterfassung\venv\Scripts\python.exe -m zeiterfassung admin-passwort
```
Docker: `docker compose exec zeiterfassung python -m zeiterfassung admin-passwort`

Wurde das Konto `admin` umbenannt, den Benutzernamen anhängen, z. B. `… admin-passwort m.müller`.
Ohne Namen wird – falls es kein Konto `admin` mehr gibt – das älteste Verwaltungskonto zurückgesetzt.

## Tray-Programm auf den Arbeitsplätzen

Siehe [tray-client/LIESMICH.md](../tray-client/LIESMICH.md). Kurz: Ordner `tray-client` auf ein
Netzlaufwerk legen, `server.txt` mit der Serveradresse dazulegen, jede Person führt einmal
`installieren.cmd` aus (keine Administratorrechte nötig).

## Einstellungen (Umgebungsvariablen)

| Variable | Bedeutung | Standard |
|---|---|---|
| `KZ_DATEN` | Datenordner | `./daten` |
| `KZ_PORT` | Port | `8080` |
| `KZ_HOST` | Netzwerkadresse | `0.0.0.0` (alle) |
| `KZ_SSL_CERT`, `KZ_SSL_KEY` | HTTPS-Zertifikat und -Schlüssel | – |
| `KZ_BACKUP_TAGE` | Aufbewahrung der täglichen Sicherungen | `30` |
