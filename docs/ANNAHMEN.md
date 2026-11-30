# Annahmen – bitte prüfen

Diese Punkte waren nicht festgelegt. Sie sind so umgesetzt, dass sie sich später leicht
ändern lassen.

## Technik und Betrieb
1. **Server-Betriebssystem offen** → läuft unter Windows (geplante Aufgabe beim Systemstart)
   und unter Linux/Docker.
2. **Internet nur bei der Installation** (Python-Pakete laden), nicht im Betrieb. Die
   Oberfläche lädt nichts von außen.
3. **HTTP im Kanzleinetz ist zunächst akzeptabel**, HTTPS wird empfohlen (Passwörter, Handy-App).
4. **Zeitzone** ist immer deutsche Zeit (Europe/Berlin); Sommer-/Winterzeit wird berücksichtigt.
5. **Browser-Anmeldung** bleibt 14 Tage bestehen (verlängert sich bei Nutzung), das
   Tray-Programm ein Jahr. Nach 5 falschen Passwörtern ist das Konto 10 Minuten gesperrt.
6. **Mindestlänge Passwort** 10 Zeichen.

## Rechte
7. **Partner sehen alles** (Übersicht, Monatsansichten, Protokoll aller Personen), **korrigieren
   aber keine fremden Zeiten**. Fremde Zeiten korrigieren darf nur, wer das Recht „Verwaltung“
   hat – ebenfalls mit Protokoll.
8. **Mitarbeitende sehen ihr eigenes Protokoll** (Transparenz), nicht das anderer.
9. **Partner sehen, wer gerade eingestempelt ist** („Jetzt“-Spalte). Falls das aus
   Datenschutzsicht oder für den Betriebsfrieden nicht gewünscht ist, lässt sich die Spalte
   ausblenden. (Für die Vertretungsplanung in Etappe 2 kann sie nützlich sein.)

## Arbeitszeit
10. **Pausen** sind die Lücken zwischen „Pause“ und „Weiterarbeiten“. Nach § 4 ArbZG zählen nur
    Unterbrechungen ab 15 Minuten als Pause.
11. **Fehlende gesetzliche Pause wird nur angezeigt**, nicht abgezogen (umschaltbar in den
    Einstellungen; dann Abzug höchstens bis zur 6- bzw. 9-Stunden-Schwelle).
12. **Korrekturen sind unbegrenzt rückwirkend** möglich, solange der Monat nicht abgeschlossen
    ist (Monatsabschluss kommt mit den Exporten in Etappe 3). Zeiten in der Zukunft sind nicht möglich.
13. **Überstundenkonto** zählt ab dem Tag „Überstundenkonto ab“ jeder Person; der Bestand aus
    der bisherigen Erfassung wird als „Startsaldo“ gebucht. Keine automatische Kappung oder Verfall.
14. **Heiligabend und Silvester** sind normale Arbeitstage, bis sie als Sondertag eingetragen werden.
15. **Feiertage**: gesetzliche Feiertage NRW; Rosenmontag ist kein Feiertag (bei Bedarf als
    Sondertag eintragen).
16. **Vergessenes Ausstempeln** wird nicht automatisch beendet. Ab 12 Stunden erscheint ein
    Hinweis; das Ende wird per Korrektur eingetragen.
17. **Partner erfassen ihre Zeit** grundsätzlich wie alle anderen; ohne Sollzeit-Modell entsteht
    für sie kein Plus/Minus.

## Tray-Programm
18. **Erster einfacher Wurf** in Windows PowerShell (keine Installation, keine Admin-Rechte).
    Fragt einmal täglich beim Start „Arbeitszeit jetzt beginnen?“. Beim Herunterfahren wird
    **nicht** automatisch ausgestempelt.
19. Das Tray-Programm konnte in der Entwicklungsumgebung nicht unter Windows ausprobiert
    werden – bitte beim ersten Test besonders darauf achten.

## Ergänzungen (30.11.2026)
20. **Vorbelegung beim Nachtragen**: Es gibt noch keine vertraglichen Uhrzeiten je Person,
    nur Stunden je Wochentag. Vorausgefüllt wird daher ein **kanzleiweiter üblicher
    Arbeitsbeginn** (Verwaltung › Einstellungen, Standard 08:00); das Ende ergibt sich aus
    Beginn + Sollzeit des Tages + gesetzlicher Pause. Eigene Uhrzeiten je Person lassen sich
    später ergänzen.
21. **Nur Beginn nachtragen** geht für heute bzw. die letzten 24 Stunden. Läuft die Erfassung
    schon (z. B. seit dem Rechnerstart), wird die Zeit vom nachgetragenen Beginn bis dorthin ergänzt.
