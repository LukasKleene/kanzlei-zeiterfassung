# Kanzlei-Zeiterfassung

Zeiterfassung und (ab Etappe 2) Urlaubsplanung für die Kanzlei. Läuft ausschließlich im
Kanzleinetz auf einem eigenen Server – keine Cloud, keine externen Dienste, keine
Inhalte aus dem Internet zur Laufzeit.

| Teil | Wofür | Ort |
|---|---|---|
| Server | Datenbank, Regeln, Web-Oberfläche | `zeiterfassung/` |
| Web-Oberfläche (PWA) | Stempeluhr, Monatsübersicht, Protokoll, Verwaltung – im Browser und auf dem Handy im Kanzlei-WLAN | `zeiterfassung/static/` |
| Tray-Programm | Uhr-Symbol in der Windows-Taskleiste: Arbeit beginnen / Pause / Feierabend | `tray-client/` |

## Stand: Etappe 1

- **Anmeldung** mit eigener Benutzerverwaltung (kein Active Directory nötig). Rollen:
  Mitarbeitende, Partner, zusätzlich das Recht „Verwaltung“ (Personen und Einstellungen pflegen).
- **Stempeluhr**: Arbeit beginnen, Pause, Feierabend – im Browser, auf dem Handy oder per Tray-Symbol.
- **Korrekturen** darf jede Person für sich selbst vornehmen (z. B. Arbeit vor dem Rechnerstart).
  Eine Begründung ist freiwillig. Jede Korrektur landet mit altem und neuem Wert, Zeitpunkt und
  Urheber im **Änderungsprotokoll**. Das Protokoll ist für alle Partner einsehbar und kann
  technisch weder geändert noch gelöscht werden.
- **Sollzeiten** je Person und Wochentag (Teilzeit), mit Gültigkeit ab einem Datum.
- **Feiertage NRW** automatisch, zusätzlich kanzleiweite Sondertage (z. B. Heiligabend halber Tag).
- **Arbeitszeitgesetz**: Hinweise bei fehlender Pause (§ 4), mehr als 6 Stunden am Stück,
  mehr als 10 Stunden am Tag (§ 3), weniger als 11 Stunden Ruhezeit (§ 5), Sonn-/Feiertagsarbeit.
  Wahlweise automatischer Abzug fehlender Pausen.
- **Überstundenkonto** aus den Tageswerten plus Buchungen (Startsaldo, Auszahlung, Verfall).
- **Partner-Übersicht**: wer arbeitet gerade, Tages- und Monatswerte, Überstundenstand, Hinweise.
- **Monatsnachweis als PDF** (eine Seite, mit Unterschriftszeilen) zum Herunterladen.
- **Tägliche Datensicherung** in den Datenordner (30 Tage aufbewahrt).

Das Datenmodell enthält schon die Tabellen für Etappe 2 (Urlaub, Krankheit, Sonderurlaub,
Urlaubskonten mit Übertrag, Stellen/Vertretungsgruppen, Prüfregeln, Benachrichtigungen) und
Etappe 3 (Monatsabschluss, Exporte) – siehe [docs/DATENMODELL.md](docs/DATENMODELL.md).

## Dokumentation

- [docs/INSTALLATION.md](docs/INSTALLATION.md) – Installation für den IT-Betreuer (Windows oder Linux/Docker)
- [docs/ERSTE-SCHRITTE.md](docs/ERSTE-SCHRITTE.md) – Einrichtung und Bedienung für die Kanzlei
- [docs/ANNAHMEN.md](docs/ANNAHMEN.md) – getroffene Annahmen, bitte prüfen
- [tray-client/LIESMICH.md](tray-client/LIESMICH.md) – Tray-Programm verteilen

## Für Entwickler

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m pytest                                  # automatische Tests
KZ_DATEN=./daten python -m zeiterfassung          # Server auf http://localhost:8080
```

Schnittstellenbeschreibung (für spätere Erweiterungen): `http://<server>:8080/api/docs`.

Technik: Python 3.11+, FastAPI, SQLite (eine Datei, keine separate Datenbank),
Web-Oberfläche ohne externe Bibliotheken, Tray-Programm in Windows PowerShell 5.1.
