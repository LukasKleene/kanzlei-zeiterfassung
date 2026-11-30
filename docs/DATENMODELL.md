# Datenmodell

Eine SQLite-Datei (`daten/zeiterfassung.sqlite3`). Änderungen am Schema erfolgen über
nummerierte Migrationen in `zeiterfassung/db.py`; bestehende Daten bleiben erhalten.

## Etappe 1 (in Benutzung)

| Tabelle | Inhalt |
|---|---|
| `users` | Personen: Rolle (Mitarbeitende/Partner), Verwaltungsrecht, Ein-/Austritt, Personalnummer (für Lohn/DATEV), E-Mail (für spätere Benachrichtigung), Beginn Überstundenkonto |
| `sessions` | Anmeldungen (Browser und Tray-Programm); gespeichert wird nur ein Hash des Schlüssels |
| `work_schedules` | Sollzeit-Modelle: Minuten je Wochentag, gültig ab Datum, Urlaubstage/Jahr |
| `time_entries` | Arbeitsabschnitte (Beginn/Ende in UTC); gelöschte Einträge bleiben markiert erhalten |
| `audit_log` | Änderungsprotokoll: wer, wann, für wen, was, alter/neuer Wert, Begründung. Per Datenbank-Trigger unveränderlich |
| `overtime_bookings` | Buchungen aufs Überstundenkonto: Startsaldo, Auszahlung, Verfall, Korrektur |
| `special_days` | Kanzleiweite Sondertage (frei oder halber Tag) |
| `settings` | Einstellungen (Kanzleiname, Pausenabzug) |

## Vorbereitet für Etappe 2 (Urlaub)

| Tabelle | Inhalt |
|---|---|
| `absence_types` | Arten: Urlaub, Krankheit, Kind krank, Sonderurlaub, Fortbildung, Überstundenabbau – je mit „Soll wird gutgeschrieben“, „braucht Genehmigung“, „zählt als Urlaubstag“ |
| `absences` | Anträge/Einträge mit Zeitraum, halben Tagen, Status (beantragt/genehmigt/abgelehnt/storniert), Ergebnis der automatischen Prüfung (Problempunkte), Entscheidung von wem/wann/mit welcher Notiz |
| `vacation_accounts` | Urlaubsanspruch je Person und Jahr, Übertrag aus dem Vorjahr mit Verfallsdatum |
| `org_groups`, `org_group_members` | Stellen und Vertretungsgruppen mit Mindestbesetzung |
| `check_rules` | Prüfregeln kanzleiweit, je Gruppe oder je Person (z. B. Sperrzeiten), Parameter als JSON |
| `notifications` | Benachrichtigungen im Programm (E-Mail später über `users.email`) |

Die Tagesberechnung berücksichtigt **genehmigte** Abwesenheiten bereits: Urlaub, Krankheit
usw. schreiben die Sollzeit gut, Überstundenabbau nicht (verringert also das Konto).

## Vorbereitet für Etappe 3 (Exporte)

| Tabelle | Inhalt |
|---|---|
| `period_locks` | Abgeschlossene Monate – Korrekturen darin werden abgelehnt (bereits wirksam) |
| `export_runs` | Protokoll erzeugter Exporte (Format, Zeitraum, Prüfsumme) |
