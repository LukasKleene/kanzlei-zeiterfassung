# Datenmodell

Eine SQLite-Datei (`daten/zeiterfassung.sqlite3`). Änderungen am Schema erfolgen über
nummerierte Migrationen in `zeiterfassung/db.py`; bestehende Daten bleiben erhalten.

## Etappe 1 (in Benutzung)

| Tabelle | Inhalt |
|---|---|
| `users` | Personen: Rolle (Mitarbeitende/Partner), Verwaltungsrecht, Ein-/Austritt, Personalnummer (für Lohn/DATEV), E-Mail (dienstlich), Beginn Überstundenkonto |
| `sessions` | Anmeldungen (Browser und Tray-Programm); gespeichert wird nur ein Hash des Schlüssels |
| `work_schedules` | Sollzeit-Modelle: Minuten je Wochentag, gültig ab Datum, Urlaubstage/Jahr, feste Zeiten je Wochentag (JSON `fixed_times`, freiwillig), feste Arbeitstage mit frei verteilten Stunden (JSON `workdays`, freiwillig), `hours_from_days` = 0: vor 0.2.77 gespeichert, Rest der Wochenstunden evtl. automatisch verteilt |
| `time_entries` | Arbeitsabschnitte (Beginn/Ende in UTC); gelöschte Einträge bleiben markiert erhalten |
| `day_breaks` | Pause ohne Uhrzeit je Person und Tag (Minuten), wird von der Arbeitszeit abgezogen (Migration 3) |
| `audit_log` | Änderungsprotokoll: wer, wann, für wen, was, alter/neuer Wert, Begründung. Per Datenbank-Trigger unveränderlich |
| `overtime_bookings` | Buchungen aufs Überstundenkonto: Startsaldo, Auszahlung, Verfall, Korrektur |
| `special_days` | Kanzleiweite Sondertage (frei oder halber Tag) |
| `settings` | Einstellungen (Kanzleiname, Pausenabzug) |

## Etappe 2 (Urlaub, in Benutzung)

| Tabelle | Inhalt |
|---|---|
| `absence_types` | Arten: Urlaub, Krankheit, Kind krank, Sonderurlaub, Fortbildung, Überstundenabbau – je mit „Soll wird gutgeschrieben“, „braucht Genehmigung“, „zählt als Urlaubstag“ |
| `absences` | Anträge/Einträge mit Zeitraum, Uhrzeit am ersten/letzten Tag (`start_time`/`end_time`, stundenweise) bzw. alten halben Tagen, Status (beantragt/genehmigt/abgelehnt/storniert), Ergebnis der automatischen Prüfung (Problempunkte, Stand Antrag bzw. Entscheidung), Entscheidung von wem/wann/mit welchem Kommentar |
| `vacation_adjustments` | Abweichungen am Urlaubskonto je Jahr: Resturlaub bei Einführung, vor Einführung genommen, Zusatzurlaub, Korrektur |
| `org_groups`, `org_group_members` | Gruppen mit Grenze „höchstens gleichzeitig abwesend“ (`max_absent`) und/oder „mindestens anwesend“ (`min_present`); `hide_in_calendar`: Mitglieder fehlen im Kalender der Mitarbeitenden (Partner: Einstellung `kalender_partner_ausblenden`) |
| `check_rules` | Weitere Prüfregeln kanzleiweit, je Gruppe oder je Person, Parameter als JSON. Regelart „sperrzeit“ ist eingebaut; neue Regelarten in `zeiterfassung/checks.py` |
| `notifications` | Benachrichtigungen im Programm; `mail_pending`/`emailed_at` für den E-Mail-Versand an Partner |
| `mail_prefs` | E-Mail je Partner: Ereignisse (aus/sofort/täglich), Uhrzeit der Sammelmail, mit oder ohne Namen |

Urlaubsanspruch und Übertrag werden **nicht gespeichert, sondern berechnet** (aus Sollzeit-Modell,
Ein-/Austritt, genehmigten Abwesenheiten und den Abweichungen). Dadurch wirken spätere
Korrekturen automatisch auf alle Folgejahre. Die Tabelle `vacation_accounts` aus Etappe 1 wurde
nie befüllt und mit Migration 2 durch `vacation_adjustments` ersetzt.

Die Tagesberechnung berücksichtigt **genehmigte** Abwesenheiten: Urlaub, Krankheit usw. schreiben
die Sollzeit gut, Überstundenabbau nicht (mindert das Wochensoll und verringert das Konto). Krankheit geht anderen
Abwesenheiten am selben Tag vor.

## Vorbereitet für Etappe 3 (Exporte)

| Tabelle | Inhalt |
|---|---|
| `period_locks` | Abgeschlossene Monate – Korrekturen darin werden abgelehnt (bereits wirksam) |
| `export_runs` | Protokoll erzeugter Exporte (Format, Zeitraum, Prüfsumme) |

Seit 0.2.34 (Migration 11):

| Tabelle | Inhalt |
|---|---|
| `absence_sub_slots` | Vertretung je Zeitbereich eines Antrags: Tag, Uhrzeit von/bis (leer = ganztägig), Stand (offen/bestätigt/abgelehnt), angefragte Personen, wer zugesagt hat; `set_by` (seit 0.2.64): Partner, der die Vertretung mit der Genehmigung festgelegt hat (leer = selbst zugesagt). `absences.sub_status` fasst sie zusammen. |
| `org_group_support_users` | Einzelne Personen, die in einer Gruppe vertreten dürfen, ohne Mitglied zu sein |


Seit 0.2.61 (Urlaubsvertretung je Person):

| Tabelle | Inhalt |
|---|---|
| `users.needs_substitute` | Person braucht bei jedem Antrag eine Vertretung, unabhängig von Gruppen |
| `user_substitutes` | Wer diese Person vertreten darf |
