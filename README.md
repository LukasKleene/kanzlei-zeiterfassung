# Kanzlei-Zeiterfassung

Zeiterfassung und Urlaubsplanung für die Kanzlei. Läuft ausschließlich im
Kanzleinetz auf einem eigenen Server – keine Cloud, keine externen Dienste, keine
Inhalte aus dem Internet zur Laufzeit.

| Teil | Wofür | Ort |
|---|---|---|
| Server | Datenbank, Regeln, Web-Oberfläche | `zeiterfassung/` |
| Web-Oberfläche | Stempeluhr, Monatsübersicht, Urlaub, Protokoll, Verwaltung – im Browser auf den Kanzlei-PCs | `zeiterfassung/static/` |
| Tray-Programm | Uhr-Symbol in der Windows-Taskleiste: Arbeit beginnen / Pause / Feierabend, wird vom Server verteilt und aktualisiert | `zeiterfassung/tray/` |

## Stand: Etappe 1

- **Anmeldung** mit eigener Benutzerverwaltung (kein Active Directory nötig). Rollen:
  Mitarbeitende, Partner, zusätzlich das Recht „Verwaltung“ (Personen und Einstellungen pflegen).
- **Stempeluhr**: Arbeit beginnen, Pause, Feierabend – im Browser oder per Tray-Symbol.
- **Korrekturen** darf jede Person für sich selbst vornehmen (z. B. Arbeit vor dem Rechnerstart).
  Eine Begründung ist freiwillig. Jede Korrektur landet mit altem und neuem Wert, Zeitpunkt und
  Urheber im **Änderungsprotokoll**. Das Protokoll ist für alle Partner einsehbar und kann
  technisch weder geändert noch gelöscht werden.
- **Sollzeiten** je Person als Wochenarbeitszeit (Abrechnung je Woche), mit Gültigkeit ab einem Datum.
  Jede Person sieht ihre eigene unter *Meine Sollzeit*, ändern kann sie nur die Verwaltung.
- **Feiertage NRW** automatisch, zusätzlich kanzleiweite Sondertage (z. B. Heiligabend halber Tag).
- **Feste Arbeitszeiten** je Wochentag (freiwillig, z. B. Do 8–16 Uhr mit 30 Min. Pause); die
  Vertretungsprüfung beim Urlaub achtet dann darauf, wer zu welcher Uhrzeit da ist.
- **Mindestpausen** werden berechnet (wahlweise automatischer Abzug fehlender Pausen); gesetzliche
  Hinweistexte zeigt das Programm auf Wunsch der Kanzlei nicht an.
- **Überstunden je Tag**: Plus/Minus gegen das Tagessoll und Summe seit Montag, beim Feierabend, auf
  der Startseite, in „Meine Zeiten“ und im Monatsnachweis; abgerechnet wird je Woche.
- **Überstundenkonto** aus den Tageswerten plus Buchungen (Startsaldo, Auszahlung, Verfall).
- **Ausbildung**: Arbeitszeitplan der Auszubildenden je Gruppe und Person mit Berufsschule, Schulferien und
  langen Tagen; lange Tage lassen sich untereinander tauschen (die andere Person bestätigt).
- **Übersicht** (Partner und Verwaltung): Mitarbeitende nach Gruppen mit Anwesenheit, Monatsstunden,
  Über-/Unterstunden, Überstundenkonto und Summen; Filter nach Über- oder Unterstunden.
- **Anwesenheit je Gruppe** (nur Partner): wie viele aus jeder Gruppe gerade da sind, wer fehlt und
  warum, mit Ampel bei Unterschreitung der Mindestbesetzung; aktualisiert sich selbst.
- **Monatsnachweis als PDF** (eine Seite, ohne Wochenenden ohne Arbeitszeit, Wochen mit Abstand getrennt) zum Herunterladen.
- **Tägliche Datensicherung** (Ordner einstellbar, auch NAS; 30 Tage aufbewahrt) mit Liste der
  Sicherungen und Wiederherstellung per Knopf unter *Verwaltung › Datensicherung*.
- **Umzug auf einen anderen Rechner**: gesamten Stand samt Passwörtern und Zugangsdaten als eine
  verschlüsselte Datei exportieren und auf dem neuen Rechner importieren (gleiche Seite).

## Stand: Etappe 2 (Urlaubsplanung)

- **Urlaubsantrag** im Programm (auch stundenweise, z. B. halbe Tage – angerechnet nach Stunden). Schon beim Ausfüllen zeigt das Programm die
  Zahl der Arbeitstage, den Resturlaub danach und die **Problempunkte** der automatischen Prüfung:
  - Urlaubsanspruch reicht nicht,
  - Überschneidung mit Personen derselben **Gruppe** (mit einstellbarer Grenze
    „höchstens … gleichzeitig abwesend“ bzw. „mindestens … anwesend“),
  - weitere **Prüfregeln** kanzleiweit, je Gruppe oder je Person (zunächst: Sperrzeiten; weitere
    Regelarten lassen sich ergänzen),
  - **Vertretung aus der Gruppe** (z. B. Empfang, einstellbar je Gruppe): je Zeitbereich (Tag oder
    Uhrzeit) wird eine Vertretung aus der Gruppe, einer übergreifenden Gruppe (z. B. Auszubildende)
    oder eine einzeln vertretungsberechtigte Person angefragt – eine bestimmte Person, mehrere oder
    alle, die da sind – und bestätigt selbst; dann geht der Antrag an die Partner.
    Partner können auch vorher genehmigen, die angefragte Vertretung gilt dann verbindlich.
  - Bei Unterschreitung der **Mindestbesetzung** nennt der Hinweis die genaue Uhrzeit.
- **Entscheidung durch die Partner**: genehmigen oder ablehnen mit Kommentar; das Ergebnis geht
  an die antragstellende Person zurück. Über eigene Anträge entscheidet ein anderer Partner.
- **Benachrichtigungen** im Programm (Glocke oben rechts). Partner bekommen sie
  auf Wunsch zusätzlich **per E-Mail** – je Partner und Ereignis einstellbar: sofort, täglich gesammelt
  oder gar nicht (Verwaltung › E-Mail an Partner).
- **Urlaubskonto** je Person und Jahr: Anspruch aus dem Sollzeit-Modell (Teilzeit, Wechsel im
  Jahr, Ein-/Austritt anteilig), **Übertrag** des Resturlaubs mit einstellbarem Verfall-Stichtag,
  Abweichungen (Resturlaub bei Einführung, Zusatzurlaub, Korrekturen).
- **Krankheit, Kind krank, Sonderurlaub, Fortbildung, Überstundenabbau** erfassen. Krankheit im
  Urlaub wird nicht als Urlaub gezählt (§ 9 BUrlG).
- Urlaub, Krankheit usw. **erfüllen die Sollzeit** im Überstundenkonto; Überstundenabbau
  mindert ebenfalls das Wochensoll, wird aber vom Überstundenkonto abgezogen.
- **Partner-Ansichten**: offene Anträge, Jahresübersicht aller Personen (Anspruch, Übertrag,
  genommen, geplant, beantragt, Rest, Krankheitstage), Abwesenheitskalender je Monat, nach Gruppen gegliedert
  (je Gruppe und für die Partner bei Mitarbeitenden ausblendbar); wer jemanden vertritt, ist dort mit „V“ eingetragen.
- Feiertage NRW und Sondertage zählen nicht als Urlaubstage (Heiligabend als halber Tag = ½ Urlaubstag).

Vorbereitet für Etappe 3 (Monatsabschluss, Exporte) – siehe [docs/DATENMODELL.md](docs/DATENMODELL.md).

## Dokumentation

- [docs/INSTALLATION.md](docs/INSTALLATION.md) – Installationsanleitung für den IT-Betreuer (Windows-Server; Installation, Update, sprechende Adresse, HTTPS, Datensicherung, Fehlersuche)
- [docs/ERSTE-SCHRITTE.md](docs/ERSTE-SCHRITTE.md) – Einrichtung und Bedienung für die Kanzlei
- [docs/ANNAHMEN.md](docs/ANNAHMEN.md) – getroffene Annahmen, bitte prüfen
- [docs/TRAY-PROGRAMM.md](docs/TRAY-PROGRAMM.md) – Uhr-Symbol in der Taskleiste: Bedienung und Verteilung auf die PCs

## Für Entwickler

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m pytest                                  # automatische Tests
KZ_DATEN=./daten python -m zeiterfassung          # Server auf http://localhost:8080
```

Technik: Python 3.11+, FastAPI, SQLite (eine Datei, keine separate Datenbank),
Web-Oberfläche ohne externe Bibliotheken, Tray-Programm in Windows PowerShell 5.1.
