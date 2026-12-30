# Annahmen – bitte prüfen

Diese Punkte waren nicht festgelegt. Sie sind so umgesetzt, dass sie sich später leicht
ändern lassen.

## Technik und Betrieb
1. **Server-Betriebssystem offen** → läuft unter Windows (geplante Aufgabe beim Systemstart)
   und unter Linux/Docker.
2. **Internet nur bei der Installation** (Python-Pakete laden), nicht im Betrieb. Die
   Oberfläche lädt nichts von außen.
3. **HTTP im Kanzleinetz ist zunächst akzeptabel**, HTTPS wird empfohlen (Passwörter). Eine Nutzung auf dem Handy ist nicht vorgesehen (nur Gäste-WLAN ohne Zugriff aufs Kanzleinetz).
4. **Zeitzone** ist immer deutsche Zeit (Europe/Berlin); Sommer-/Winterzeit wird berücksichtigt.
5. **Browser-Anmeldung** bleibt 14 Tage bestehen (verlängert sich bei Nutzung), das
   Tray-Programm ein Jahr. Nach 5 falschen Passwörtern ist das Konto 10 Minuten gesperrt.
6. **Mindestlänge Passwort** 10 Zeichen.

## Rechte
7. **Partner sehen alles** (Übersicht, Monatsansichten, Protokoll aller Personen), **korrigieren
   aber keine fremden Zeiten**. Fremde Zeiten korrigieren darf nur, wer das Recht „Verwaltung“
   hat – ebenfalls mit Protokoll.
8. **Das Änderungsprotokoll sehen nur Partner** – Mitarbeitende auch nicht ihr eigenes, und auch
   die Verwaltung (ohne Partnerrolle) nicht. Gelöscht werden kann es von niemandem.
9. **Partner sehen, wer gerade eingestempelt ist** („Jetzt“-Spalte). Falls das aus
   Datenschutzsicht oder für den Betriebsfrieden nicht gewünscht ist, lässt sich die Spalte
   ausblenden. (Für die Vertretungsplanung in Etappe 2 kann sie nützlich sein.)

## Arbeitszeit
10. **Pausen** sind die Lücken zwischen „Pause“ und „Weiterarbeiten“. Nach § 4 ArbZG zählen nur
    Unterbrechungen ab 15 Minuten als Pause. Zusätzlich kann je Tag eine **Pause ohne Uhrzeit**
    (reine Dauer) eingetragen werden – direkt, beim Korrigieren oder beim Nachtragen (dort wird sie
    zur Dauer des Tages addiert). Sie wird von der Arbeitszeit abgezogen und zählt für § 4 ArbZG
    voll mit (Annahme: in Abschnitten ab 15 Minuten genommen). Weil unbekannt ist, wann sie lag,
    entfällt an solchen Tagen der Hinweis „mehr als 6 Stunden am Stück“.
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
18. In Windows PowerShell 5.1 (keine Installation, keine Admin-Rechte), wird vom Server verteilt
    und aktualisiert sich selbst. Fragt einmal täglich beim Start bzw. ersten Entsperren
    „Arbeitszeit jetzt beginnen?“ (nicht an Feiertagen und bei eingetragener Abwesenheit). Beim
    Herunterfahren mit laufender Zeit hält es Windows an und fragt nach „Feierabend“; es wird
    **nicht** ungefragt ausgestempelt. Vergessenes Ausstempeln: Als Ende wird der Zeitpunkt
    vorgeschlagen, an dem der Rechner zuletzt entsperrt benutzt wurde.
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

## Urlaub und Abwesenheiten (Etappe 2)

### Urlaubsanspruch
22. **Urlaubstage werden als Arbeitstage Mo–Fr gezählt** (siehe auch Punkt 44): eine Woche
    Urlaub kostet 5 Tage, auch bei Teilzeit. Der Jahresanspruch wird deshalb in 5-Tage-Wochen
    angegeben (z. B. 30 Tage). Ein Tag zählt als ganzer Urlaubstag und mindert das Wochensoll um 1/5.
23. **Anspruch anteilig**: Je vollem Kalendermonat der Beschäftigung 1/12 des Jahresanspruchs
    des dann gültigen Sollzeit-Modells, ohne Rundung (siehe 156). Bei einem Wechsel in Teilzeit
    während des Jahres wird also anteilig gerechnet; bereits erworbene Tage werden nicht umgerechnet.
    Sonderfälle (z. B. voller Anspruch bei Austritt in der zweiten Jahreshälfte, § 5 BUrlG;
    Zusatzurlaub bei Schwerbehinderung) trägt man als **Abweichung** am Urlaubskonto ein.
24. **Feiertage NRW und freie Sondertage** zählen nicht als Urlaubstag; ein **halber Sondertag**
    (z. B. Heiligabend) zählt als halber Urlaubstag.
25. **Das Urlaubskonto beginnt mit dem Jahr von „Überstundenkonto ab“.** Resturlaub aus der Zeit
    davor und vor der Einführung schon genommene Tage werden einmalig als Abweichung eingetragen.

### Übertrag und Verfall
26. **Resturlaub wird automatisch ins Folgejahr übertragen** und dort zuerst verbraucht.
27. **Verfall am 31.03. des Folgejahres** (einstellbar unter Verwaltung › Einstellungen; leer =
    kein Verfall) – aber nur nach Hinweis durch einen Partner, siehe 64–67 (von Alexander am
    01.12.2026 so festgelegt).
28. **Überzogener Urlaub** (Rest unter 0) mindert den Anspruch des Folgejahres.

### Antrag und Entscheidung
29. **Problempunkte verhindern keinen Antrag** – die Partner entscheiden. Harte Fehler sind nur:
    keine Arbeitstage im Zeitraum oder Überschneidung mit einer eigenen Abwesenheit.
30. **Ein Partner genügt** für die Entscheidung. Über eigene Anträge eines Partners entscheidet
    ein anderer Partner. Personen nur mit Verwaltungsrecht (ohne Partnerrolle) sehen die Anträge,
    entscheiden aber nicht.
31. **Ablehnung nur mit Begründung**, Genehmigung mit optionalem Kommentar.
32. **Krankheit und „Kind krank“ brauchen keine Genehmigung**, sie werden nur erfasst; die
    Partner erhalten bei einer Krankmeldung eine Benachrichtigung. Sonderurlaub, Fortbildung und
    Überstundenabbau brauchen eine Genehmigung wie Urlaub. Ein ärztliches Attest wird nicht im
    Programm verwaltet.
33. **Krankheit während des Urlaubs**: Die Krankheitstage werden nicht als Urlaub gezählt
    (§ 9 BUrlG). Krankheit darf deshalb über einen eingetragenen Urlaub gelegt werden.
34. **Partner und Verwaltung dürfen für andere eintragen** (z. B. telefonische Krankmeldung).
    Trägt ein Partner ein, gilt der Eintrag sofort als genehmigt; trägt die Verwaltung (ohne
    Partnerrolle) genehmigungspflichtige Abwesenheit ein, geht sie den Partnern zur Entscheidung zu.
    Die betroffene Person wird benachrichtigt; alles steht im Änderungsprotokoll.
35. **Zurückziehen/Stornieren**: Offene Anträge kann die Person jederzeit zurückziehen; genehmigte
    Abwesenheiten selbst stornieren, solange sie noch nicht begonnen haben (die Partner werden
    informiert, eine erneute Genehmigung ist nicht nötig; Wunsch vom 23.12.2026). Ab dem ersten
    Urlaubstag nur durch Partner/Verwaltung. Knopf „Stornieren“ unter Mein Urlaub und auf der
    Startseite („Mein genehmigter Urlaub“), im Kalender per Klick auf den eigenen Eintrag.
    Eine Begründung ist bei eigenen Einträgen freiwillig; Pflicht nur, wenn Partner oder
    Verwaltung den Eintrag einer anderen Person stornieren. Abgelehnte Anträge bleiben sichtbar.
36. **Nachträge für die Vergangenheit** sind möglich und werden als Hinweis gekennzeichnet.
    In abgeschlossenen Monaten (Etappe 3) sind keine Änderungen möglich.

### Gruppen
37. **Ohne eingetragene Grenze ist jede Überschneidung** mit einer anderen Person derselben
    Gruppe ein Problempunkt. Mit „höchstens N gleichzeitig abwesend“ (einschließlich der
    antragstellenden Person) bzw. „mindestens N anwesend“ erst bei Überschreitung; darunter
    erscheint nur ein Hinweis.
38. **Für die Überschneidung zählen alle Abwesenheitsarten** (auch Krankheit) sowie offene Anträge
    anderer, und zwar an den Arbeitstagen der antragstellenden Person.
39. **Gruppen und Regeln pflegen Partner und Verwaltung.** Eine Person kann mehreren Gruppen angehören.
    Die frühere Auswahl „Stelle / Vertretungsgruppe / Team“ hatte keine Wirkung und ist entfallen;
    es gibt nur noch „Gruppen“ (z. B. „Empfang“).
    Beim **Anlegen einer Person** muss mindestens eine Gruppe gewählt werden (mehrere möglich),
    sobald es Gruppen gibt. Partner sind davon ausgenommen. Später ändern geht wie bisher über
    Urlaub › Gruppen & Regeln.

### Datenschutz
40. **Wer was sieht** (wird auf dem Server geprüft, nicht nur in der Oberfläche ausgeblendet):
    Partner und Verwaltung sehen alles. Mitarbeitende sehen nur ihre eigenen Zeiten, ihren eigenen
    Urlaub und ihre eigenen Anträge. Im Kalender sehen sie zusätzlich die (seit 0.2.29: aller
    Personen, siehe 100)
    **genehmigten** Abwesenheiten – als „Urlaub“ oder „abwesend“
    (Krankheit und andere Gründe ohne Art). Offene oder abgelehnte Anträge anderer, Kommentare und
    Begründungen sehen sie nie. Auch die automatische Prüfung des eigenen Antrags nennt ihnen nur
    genehmigte Abwesenheiten von Gruppenkollegen, ohne Status; die vollständige Prüfung (auch mit
    offenen Anträgen anderer, siehe 38) sehen nur Partner und Verwaltung.
41. **Partner sehen die Zahl der Krankheitstage** je Person in der Jahresübersicht.

### Benachrichtigungen
42. **Zunächst nur im Programm** (Glocke oben rechts). Benachrichtigt werden: alle Partner bei
    neuem Antrag, Krankmeldung und Stornierung; die Person bei Entscheidung und bei Einträgen durch
    andere. Für den späteren E-Mail-Versand ist alles vorbereitet (E-Mail-Adresse je Person,
    Versandvermerk je Nachricht); eine E-Mail enthält dann bewusst nur einen kurzen Hinweis.

### Sollzeit (Wochenstunden)
43. **Die Sollzeit wird nur als Wochenarbeitszeit eingegeben und je Woche (Mo–So) abgerechnet**:
    gearbeitete Stunden der Woche gegen die Wochenstunden. Wann und an welchen Tagen gearbeitet
    wird, spielt für das Konto keine Rolle. Das Überstundenkonto zeigt den Stand am Ende der
    letzten abgeschlossenen Woche; für die laufende Woche wird „gearbeitet“ und „noch offen“ angezeigt.
44. **Feiertage, Urlaub, Krankheit usw. mindern das Wochensoll um 1/5 je Tag (Mo–Fr)** (von
    Alexander am 01.12.2026 bestätigt), z. B. bei
    40 Wochenstunden um 8 Stunden. Urlaubstage werden entsprechend als Arbeitstage Mo–Fr gezählt.
    Wer regelmäßig an weniger als 5 Tagen arbeitet, bekommt für den Urlaub trotzdem Mo–Fr gerechnet;
    der Jahresanspruch ist daher wie bei Vollzeit in 5-Tage-Wochen anzugeben (z. B. 30 Tage).
    (Gilt nur, wenn die Wochenstunden nicht auf Tage verteilt sind, siehe 48.)
45. **Die gesetzlichen Hinweise (Pausen, 10 Stunden, Ruhezeit) bleiben tagesbezogen**, weil das
    Arbeitszeitgesetz so rechnet.
46. Ältere Sollzeit-Modelle mit Stunden je Wochentag bleiben gültig und werden als Wochensumme angezeigt.

### Stempeln: Zeit für Hoch- und Herunterfahren des Rechners
47. **Beim ersten Einstempeln des Tages wird 1 Minute fürs Hochfahren und beim Feierabend 1 Minute
    fürs Herunterfahren dazugerechnet** (Stempeluhr und Tray-Programm). Nicht bei „Pause“ und beim
    Weiterarbeiten nach einer Pause, nicht beim Nachtragen und nicht, wenn beim Einstempeln ein
    früherer Beginn von Hand eingegeben wird. Beide Werte sind unter Verwaltung › Einstellungen
    einstellbar (0–15 Minuten, 0 = aus). Der Zuschlag steht direkt in Beginn bzw. Ende des Eintrags,
    ist dort also sichtbar.

### Sollzeit: Verteilung auf Tage
48. **Die Verteilung der Wochenstunden auf Wochentage ist freiwillig.** Pflicht ist nur die
    Wochenarbeitszeit. Wer die Tage ausfüllt (z. B. Mo–Mi je 6,5 Std.), bei dem mindern Feiertage
    und Urlaub nur an diesen Tagen das Wochensoll, und Urlaub zählt nur an diesen Tagen als
    Urlaubstag. Die Tage müssen zusammen die Wochenarbeitszeit ergeben. Abgerechnet wird weiterhin je
    Woche.
49. **Sondertage pflegen nur Partner** (Menü „Urlaub“ › „Sondertage“). Die Verwaltung ohne
    Partnerrolle kann sie nicht mehr sehen oder ändern. Eingetragene Sondertage erscheinen für alle
    im Urlaubskalender (★, halber Tag ★½) – bei Teilzeit nur an den eigenen Arbeitstagen – und
    können dort nicht bearbeitet werden.

### Aneinandergrenzende Abschnitte und Korrekturzeitraum
50. **Aneinandergrenzende Abschnitte werden zusammengeführt.** Endet ein Abschnitt in derselben
    Minute, in der ein anderer derselben Person beginnt, entsteht automatisch ein Abschnitt – beim
    Stempeln, Nachtragen und Korrigieren. Notizen werden aneinandergehängt. Jede Zusammenführung
    steht im Änderungsprotokoll. Nicht zusammengeführt wird über Mitternacht, in abgeschlossenen
    Monaten und wenn der Abschnitt länger als 24 Stunden würde. Beim ersten Serverstart nach dem
    Update werden bestehende Abschnitte einmalig so bereinigt (im Protokoll als „System“).
51. **Eigene Zeiten nur 3 Werktage rückwirkend korrigieren.** Mitarbeitende können eigene Zeiten
    (auch Pausendauer) nur bis 3 Werktage zurück nachtragen, ändern oder löschen; Wochenenden und
    NRW-Feiertage zählen nicht mit. Beispiel: Am Montag geht es bis zum Mittwoch der Vorwoche.
    Partner und Verwaltung sind nicht eingeschränkt. Die Zahl ist unter Verwaltung › Einstellungen
    einstellbar (0 = unbegrenzt).
52. **Korrekturantrag für ältere Tage.** Liegt ein Tag außerhalb des Korrekturzeitraums, wird die
    Änderung im selben Formular als Korrekturantrag gestellt (Begründung Pflicht): nachtragen,
    ändern, löschen oder Pausendauer. Alle Partner werden über die Glocke benachrichtigt; ein Partner
    (nicht der Antragsteller selbst) genehmigt oder lehnt mit Begründung ab. Erst bei Genehmigung
    wird die Änderung übernommen und – mit dem Partner als Bearbeiter – protokolliert. Anträge
    sehen nur die antragstellende Person und die Partner (Seite „Korrekturanträge“, erreichbar über
    „Meine Zeiten“ bzw. die Übersicht). Offene Anträge können zurückgezogen werden.

### Vertretung aus der Gruppe (z. B. Empfang)
53. **Einstellung je Gruppe** unter Urlaub › Gruppen & Regeln › Gruppe bearbeiten › „Vertretung aus
    der Gruppe muss bestätigen“ (gedacht zusammen mit „mindestens 1 anwesend“). Dann braucht **jeder**
    genehmigungspflichtige Antrag eines Gruppenmitglieds (Urlaub, Gleittag, Fortbildung …, nicht
    Krankheit) eine bestätigte Vertretung – die Zusage sorgt dafür, dass jemand da ist.
54. **Wer vertreten kann:** nur andere Mitglieder derselben Gruppe sowie Mitglieder der dort als
    **übergreifend einsetzbar** eingetragenen Gruppen (z. B. Auszubildende) – keine Partner von
    außen. Angeboten wird nur, wer an **allen** Arbeitstagen des Antrags selbst arbeitet und nicht
    abwesend ist (auch kein offener Antrag, kein halber Tag). Beim Bestätigen wird das erneut geprüft.
55. **Übergreifende Gruppen zählen für „mindestens anwesend“ mit:** Sind Mitglieder der
    übergreifenden Gruppe an einem Tag da, zählen sie bei der Prüfung „mindestens … anwesend“ der
    Gruppe als anwesend. Für „höchstens … gleichzeitig abwesend“ zählen sie nicht.
56. **Ablauf:** Beim Antrag wählt die Person eine bestimmte Vertretung oder stellt eine **offene
    Anfrage** an alle, die infrage kommen. Die Vertretung muss **immer selbst bestätigen** (Glocke,
    Seite Urlaub › Vertretung). Erst dann geht der Antrag an die Partner (bis dahin „wartet auf
    Vertretung“; Partner sehen ihn in einer Liste, entscheiden können sie noch nicht; *seit 0.2.64 doch, siehe 136*). Lehnt die
    angefragte Person ab, geht er mit Hinweis zurück; die Person fragt jemand anderen an oder zieht
    zurück. Bei einer offenen Anfrage verschwindet sie nur für die Person, die „kann nicht“ klickt;
    erst wenn alle abgesagt haben, geht sie zurück.
57. **Ist niemand verfügbar**, kann der Antrag trotzdem gestellt werden; er geht dann sofort mit dem
    Problempunkt „Vertretung nötig, aber niemand aus der Gruppe an allen Tagen da“ an die Partner.
58. **Sichtbarkeit:** Die angefragte Vertretung sieht nur Name, Zeitraum und Tage – keine Begründung,
    als Art nur „Urlaub“ oder „abwesend“. Partner sehen bei der Entscheidung, wer wann bestätigt hat,
    und einen Problempunkt, falls die Vertretung inzwischen selbst nicht mehr da ist. Die Vertretung
    erfährt Genehmigung, Ablehnung oder Rückzug (ohne Begründung). Plant sie später selbst Urlaub an
    einem zugesagten Tag, erscheint ein Problempunkt.
59. **Eine Vertretung je Antrag.** Partner, die für jemanden eintragen, genehmigen direkt – dann ist
    keine Bestätigung nötig.

## Anwesenheit je Gruppe (Version 0.2.12)

60. **Nur Partner** sehen die Seite „Anwesenheit“ (auch nicht die Verwaltung ohne Partnerrolle), weil
    dort der Grund steht, also auch Krankheit.
61. **„Da“ heißt eingestempelt.** Alle anderen: Urlaub, krank (auch Kind krank), abwesend (andere
    genehmigte Abwesenheit), heute frei (kein Arbeitstag laut Sollzeit, Feiertag, Sondertag frei)
    oder „nicht eingestempelt“. Beantragte, noch nicht genehmigte Abwesenheiten zählen nicht.
62. **Ampel** gegen „mindestens anwesend“ der Gruppe: grün = erreicht; gelb = zu wenige da, aber mit
    den noch nicht Eingestempelten erreichbar; rot = wegen Abwesenheiten nicht erreichbar. Ohne
    Mindestbesetzung keine Ampel. Personen ohne Gruppe stehen unter „Ohne Gruppe“. Die Seite
    aktualisiert sich alle 30 Sekunden.
63. **Übergreifende Gruppen nur im Vertretungsfall** (Alexanders Wunsch, Version 0.2.13): Personen
    aus übergreifenden Gruppen (z. B. Auszubildende) zählen bei einer anderen Gruppe nur an Tagen,
    an denen sie dort als **bestätigte Vertretung einer genehmigten Abwesenheit** eingesetzt sind
    (markiert „vertritt Name“). In ihrer eigenen Gruppe stehen sie an diesen Tagen als „vertritt
    anderswo“ und zählen dort nicht als „da“ – keine Doppelzählung.
    Genauso bei der Prüfung „mindestens anwesend“ von Urlaubsanträgen: Auszubildende o. Ä. zählen
    nur an Tagen mit, an denen sie für diesen Antrag oder eine überschneidende Abwesenheit als
    Vertretung **bestätigt** haben. Vor der Zusage zeigt der Antrag deshalb ggf. den Problempunkt,
    nach der Zusage wird neu geprüft.

### Resturlaub: Verfall nur nach Hinweis (Wunsch Alexander, Version 0.2.15)
64. **Ab dem 01.01. sehen die Partner unter Urlaub › Resturlaub alle Personen mit Übertrag aus dem
    Vorjahr** und bekommen dazu einmal im Jahr eine Meldung (beim ersten Aufruf des Programms durch
    einen Partner ab dem 01.01.). Die Meldung kommt nur, wenn ein Stichtag eingestellt ist und noch
    Personen ohne Entscheidung offenen Resturlaub haben.
65. **Je Person „Hinweisen“ oder „Nicht melden“**, dazu „Alle benachrichtigen“ und „Alle nicht
    melden“ für alle noch offenen Personen. Beim Hinweis bekommt die Person sofort eine Meldung im
    Programm mit Zahl der Tage und Stichtag; Zeitpunkt und Partner werden gespeichert und stehen im
    Protokoll.
66. **Nur bei hingewiesenen Personen verfällt der Resturlaub am Stichtag** (Standard 31.03.). Bei
    „Nicht melden“ und solange nicht entschieden ist, verfällt nichts; der Rest wird ins nächste
    Jahr mitgenommen.
67. **Ein Hinweis ist nur bis zum Stichtag möglich und lässt sich nicht zurücknehmen.** „Nicht
    melden“ kann bis zum Stichtag noch in „Hinweisen“ geändert werden. Nur Partner entscheiden
    (nicht die Verwaltung ohne Partnerrolle).

### Ausstempeln vergessen, Höchstarbeitszeit (Wunsch Alexander, Version 0.2.18 – ab 0.2.22 teils ersetzt, siehe 77–84)
68. **Als vergessen gilt ein Abschnitt, der an einem früheren Tag begonnen hat und über 12 Stunden
    läuft.** Arbeit über Mitternacht, die noch keine 12 Stunden läuft, zählt nicht dazu.
69. **Beim nächsten Öffnen der Stempeluhr erscheint ein Hinweis mit Vorschlag:** Ende = Beginn +
    noch fehlende Sollzeit des Tages (schon erfasste Zeit wird angerechnet) + noch fehlende
    gesetzliche Pause, höchstens 10 Stunden Arbeit, spätestens 23:59 Uhr; ohne Sollzeit an dem Tag
    30 Minuten. Die Pause wird als Dauer ohne Uhrzeit gespeichert. Ende, Pause und der Beginn für
    heute (vorbelegt mit jetzt) sind änderbar; Speichern trägt beides ein und wird protokolliert.
70. **Das Nachtragen des vergessenen Endes geht auch außerhalb der Korrekturfrist**, weil sonst
    nicht weitergestempelt werden könnte. Die Partner bekommen dann eine Meldung im Programm.
71. **„Pause“/„Feierabend“ stempeln ist bei einem vergessenen Abschnitt gesperrt** (es würden sonst
    20 Stunden und mehr gebucht); die Stempeluhr öffnet stattdessen den Dialog.
72. **Ab 9:30 Stunden Arbeit am Tag erscheint auf der Stempeluhr eine Vorwarnung, ab 10 Stunden der
    Hinweis auf die Höchstarbeitszeit** (§ 3 ArbZG). Der Server liefert den Hinweis auch an das
    Tray-Programm.

## Datensicherung (0.2.19)

73. **Sicherungsordner und Aufbewahrung** stehen in `daten/sicherung.json`, nicht in der Datenbank –
    sonst würde eine Wiederherstellung auch die Sicherungseinstellungen zurückdrehen. Standard:
    `daten/sicherungen`, letzte 30 tägliche Sicherungen. Sicherungen „von Hand“ und „vor
    Wiederherstellung“ bleiben ebenso viele Tage liegen.
74. **Sichern und Wiederherstellen darf die Verwaltung** (Personen mit Verwaltungsrecht, auch
    Partner mit diesem Recht). Wiederherstellen nur nach Eintippen von „WIEDERHERSTELLEN“; vorher
    wird immer der aktuelle Stand gesichert.
75. **Nach einer Wiederherstellung bleiben alle angemeldet** (Browser und Tray-Programme), sofern
    es die Person in der Sicherung gibt. Der Vorgang steht im Änderungsprotokoll.
76. **Neuinstallationen laufen auf Port 80** (Adresse ohne Portnummer, z. B. `http://zeiterfassung`).
    Bestehende Installationen behalten bei einer Aktualisierung ihren bisherigen Port.

## Vergessenes Ausstempeln, keine gesetzlichen Hinweise, feste Arbeitszeiten (0.2.22)

77. **Niemand arbeitet über Mitternacht.** Läuft ein Abschnitt noch von einem früheren Tag, wurde
    das Ausstempeln vergessen – egal wie lange er läuft (ersetzt 68). Er zählt nicht weiter, weder
    am Vortag noch heute; in den Listen steht „Ende fehlt“.
78. **Der neue Tag beginnt frisch mit dem Einstempeln** (Stempeluhr oder Tray-Programm). Der alte
    Abschnitt wird dabei mit „Ende fehlt“ abgeschlossen (technisch: Ende = Beginn, 0 Minuten;
    protokolliert). Die Person muss danach nur noch das Ende des Vortags angeben; die Stempeluhr
    fragt danach, solange es fehlt. „Pause“/„Feierabend“ für heute funktionieren normal (ersetzt 71).
79. **Kein Abschnitt darf über Mitternacht gehen** – beim Nachtragen, Korrigieren und im
    Korrekturantrag. Feierabend-Zuschlag fürs Herunterfahren endet spätestens um 24:00 Uhr.
    Bereits gespeicherte Abschnitte über Mitternacht bleiben unverändert.
80. **Gesetzliche Hinweise entfallen überall** (Pause nach § 4, 10 Stunden, 6 Stunden am Stück,
    Ruhezeit, Sonn-/Feiertagsarbeit, Höchstarbeitszeit-Warnung auf der Stempeluhr, Abschnitt im
    PDF). Ersetzt 45 und 72. **Die Berechnung bleibt:** Mindestpause (30/45 Min.), Abzug fehlender
    Pause, wenn eingeschaltet (dann neutraler Hinweis „Pause automatisch abgezogen“), 10-Stunden-
    Grenze beim Vorschlag für vergessenes Ausstempeln. Übrige Hinweise: „Ende fehlt“ und
    „Eingetragene Pause länger als die erfasste Zeit“.
81. **Feste Arbeitszeiten je Wochentag sind freiwillig** und gehören zum Sollzeit-Modell (mit
    Gültigkeit ab Datum): von, bis, geplante Pause in Minuten. Die Stunden dieses Tages ergeben sich
    daraus (bis − von − Pause). Ohne Verteilung der übrigen Tage wird der Rest der Wochenstunden
    gleichmäßig auf die anderen Tage Mo–Fr verteilt (ersetzt durch 154).
82. **Vertretungsprüfung mit festen Zeiten:** Hat die antragstellende Person an einem Tag feste
    Zeiten, wird für genau diese Uhrzeiten geprüft, ob genug andere aus der Gruppe da sind
    (deren feste Zeiten; wer keine festen Zeiten hat, gilt als den ganzen Tag da). Fehlt in einem
    Zeitraum jemand, ist eine Vertretung nötig (Gruppen mit „nur wenn sonst zu wenige da“) bzw.
    die Partner sehen einen Problempunkt mit Uhrzeit. Ohne feste Zeiten der antragstellenden Person
    bleibt die tageweise Prüfung wie bisher.
83. **Als Vertretung kommt bei festen Zeiten nur infrage, wer die fehlenden Uhrzeiten selbst
    abdeckt** (z. B. Azubi Do 07:30–12:30 für die Lücke 08:00–12:00). Geplante Pausen werden bei der
    Prüfung nicht berücksichtigt (Annahme: Pausen werden untereinander abgestimmt).
    *Seit 0.2.62 steht ein früheres Arbeitsende nicht mehr entgegen, siehe 134.*
84. **Vorschläge nutzen die festen Zeiten:** beim Nachtragen (Beginn, Ende, Pause) und beim
    vergessenen Ausstempeln (Ende des Vortags).

## Sollzeit-Modelle bearbeiten (0.2.24)

85. **Sollzeit-Modelle lassen sich direkt bearbeiten** (Verwaltung › Person › Sollzeit-Modelle ›
    „bearbeiten“): gültig ab, Wochenstunden, Verteilung, feste Zeiten, Urlaubstage, Notiz.
86. **Eine Änderung gilt für alle Tage ab „gültig ab“ bis zum nächsten Modell – auch rückwirkend.**
    Überstundenkonto und Urlaubsanspruch werden neu berechnet. Das ist für Korrekturen gedacht
    (z. B. Tippfehler). Arbeitet jemand erst ab einem späteren Tag anders, legt man weiterhin ein
    neues Modell ab diesem Datum an; der Dialog weist bei vergangenem „gültig ab“ darauf hin.
87. **Abgeschlossene Monate bleiben geschützt:** Würde das Bearbeiten oder Entfernen eines Modells
    die Sollzeit eines abgeschlossenen Monats ändern, wird es abgelehnt. Jede Änderung steht mit
    altem und neuem Stand im Änderungsprotokoll.

## Personenliste, Löschen, Überstunden-Start, Testdaten löschen (0.2.25)

88. **Personenliste nach Gruppe:** Verwaltung › Personen zeigt zuerst die Partner, dann jede Gruppe
    (alphabetisch), dann „Ohne Gruppe“. Wer in mehreren Gruppen ist, steht in jeder davon (mit
    Hinweis „auch …“). Inaktive stehen innerhalb ihres Blocks unten.
89. **Löschen heißt: aus allen Listen entfernen, Daten aufbewahren.** Eine gelöschte Person kann sich
    nicht mehr anmelden (auch nicht im Tray), verschwindet aus Gruppen, Auswahllisten und
    Auswertungen; offene Urlaubs- und Korrekturanträge werden zurückgenommen, offene
    Vertretungsanfragen an sie entfallen. Zeiten, Abwesenheiten und Protokoll bleiben gespeichert,
    weil Arbeitszeit- und Lohnunterlagen aufbewahrt werden müssen (§ 16 ArbZG, Steuer- und
    Sozialversicherungsrecht). Bestätigung durch Eintippen von „LÖSCHEN“; das eigene Konto und die
    letzte Person mit Verwaltungsrecht können nicht gelöscht werden, eingestempelte Personen erst
    nach dem Ausstempeln. Unter „Gelöschte Personen“ lässt sich eine Löschung rückgängig machen
    (die Person bleibt dann inaktiv, Gruppen werden neu zugeordnet). Der Benutzername bleibt für
    die gelöschte Person reserviert. Löschen dürfen Partner und Verwaltung; protokolliert.
90. **Überstundenkonto ab Stichtag:** Je Person (Verwaltung › Person › „Beginn / Startsaldo
    ändern“) oder für alle auf einer Seite (Verwaltung › Überstunden-Start) wird ein Stichtag
    und der Stand davor eingetragen. Ab dem Stichtag rechnet das Programm, Tage davor zählen nicht;
    der Stand davor wird als Buchung „Startsaldo“ mit dem Datum des Stichtags gespeichert. Erneutes
    Eintragen ersetzt den früheren Startsaldo (es gibt je Person nur einen). Jede Änderung steht
    mit altem und neuem Stand im Änderungsprotokoll; betrifft sie einen abgeschlossenen Monat,
    wird sie abgelehnt. Wie alle Verwaltungsseiten nur für Personen mit Verwaltungsrecht (Partner
    mit diesem Recht oder Verwaltung).
91. **Testdaten löschen (nur Partner):** Verwaltung › Datensicherung › „Testdaten löschen“ für den
    Start nach der Testphase. Gelöscht werden Zeiten, Pausen, Abwesenheiten und Anträge,
    Korrekturanträge, Benachrichtigungen, Resturlaub-Hinweise, Monatsabschlüsse, Exporte und das
    Änderungsprotokoll, wahlweise auch Überstunden-Buchungen und Urlaubskorrekturen. Gelöschte
    Personen werden dabei endgültig entfernt. Es bleiben Personen und Passwörter, Gruppen und
    Regeln, Sollzeit-Modelle, Sondertage und Einstellungen; das Überstundenkonto aller rechnet ab
    dem gewählten Datum. Vorher wird automatisch eine Sicherung („vor ‚Testdaten löschen‘“)
    angelegt. Das ist die einzige Stelle, an der das Protokoll geleert wird; danach steht dort ein
    Eintrag, wer wann gelöscht hat und welche Sicherung vorher entstand.

## Fremder Urlaub nur bei Untergrenze (0.2.26)

92. **Fremden Urlaub sieht nur, wer ihn für die eigene Planung braucht** (Wunsch vom
    03.12.2026): Mitarbeitende sehen die genehmigten Abwesenheiten anderer nur aus Gruppen, in
    denen sie selbst Mitglied sind und die eine Untergrenze haben – „mindestens anwesend“ (ab 1),
    „höchstens gleichzeitig abwesend“ oder Vertretung „nur wenn sonst zu wenige da“ (dann muss
    mindestens eine Person da sein). Ohne solche Gruppe sehen sie von anderen gar nichts, auch
    keine Krankheit als „abwesend“. Das gilt für Kalender, Kalender-PDF und die automatische
    Prüfung des eigenen Antrags. *Seit 0.2.29 gilt das nur noch für die Prüfung, siehe 100.* „Vertretung bei jedem Antrag“ allein zählt nicht als Untergrenze;
    wer dort vertreten soll, wird ohnehin gefragt. Partner und Verwaltung sehen weiter alles, und
    die Prüfung für Partner nennt Überschneidungen unabhängig von Untergrenzen.

## Urlaub-Start (0.2.27)

93. **Urlaubsstände bei Einführung für alle auf einer Seite** (Wunsch vom 03.12.2026, Urlaub ›
    Urlaub-Start, auch aus Verwaltung verlinkt; nur Partner und Verwaltung): Je Person werden
    Urlaubstage pro Jahr, Übertrag aus dem Vorjahr, im Einführungsjahr vor dem Programmstart
    genommene Tage und – zur Kontrolle – „noch offen“ laut bisheriger Liste eingetragen. Das
    Programm prüft Übertrag + Anspruch − genommen = noch offen und zeigt Abweichungen sofort an.
94. **Urlaubstage pro Jahr gelten weiter:** Der Wert wird in das heute gültige Sollzeit-Modell
    geschrieben (und in alle Modelle seit dem 01.01. des Jahres). Er gilt damit automatisch auch
    ab dem 01.01. des Folgejahres, ein neues Modell ist nicht nötig. Künftige Modelle mit eigenem,
    abweichendem Wert bleiben unverändert. Jede Änderung steht als Sollzeit-Änderung im Protokoll.
95. **Anspruch im Einführungsjahr:** Beginnt das Sollzeit-Modell erst im Laufe des Jahres (etwa
    am Programmstart 01.12.), würde das Programm für dieses Jahr nur die Monate ab dem Modell
    zählen. Die Lücke wird mit einer Korrektur „Jahresanspruch angeglichen“ geschlossen. Wer erst
    im Laufe des Jahres eingetreten ist, bekommt den Anspruch anteilig (je voller Monat 1/12).
96. **Abweichung bei „noch offen“:** Beim Speichern wird gefragt, ob die Abweichung als Korrektur
    gebucht wird (Vorschlag: ja – dann entspricht das Konto der bisherigen Liste). Ohne Korrektur
    rechnet das Programm mit dem rechnerischen Wert.
97. **Erneutes Speichern ersetzt** Übertrag, vor Start genommene Tage und die beiden Korrekturen
    dieser Seite (auch einen vorher je Person eingetragenen Resturlaub bei Einführung); andere
    Korrekturen und Zusatzurlaub bleiben und werden in der Prüfung mitgerechnet. Protokolliert
    wird je Person ein Eintrag „übernommen (Urlaub-Start)“ mit altem und neuem Stand.
98. **Übertrag und Verfall:** Der eingetragene Übertrag verhält sich wie Resturlaub. Er verfällt
    am Stichtag (31.03.) nur, wenn ein Partner die Person unter Urlaub › Resturlaub darauf
    hingewiesen hat. Für das Einführungsjahr ist der Stichtag in der Regel schon vorbei und ohne
    Hinweis bleibt der Übertrag stehen; was davon damals tatsächlich verfallen ist, steckt im
    Stand „noch offen“ der bisherigen Liste. Ab 2027 läuft die normale Resturlaub-Logik.

## Urlaub vor dem ersten Sollzeit-Modell (0.2.28)

99. **Urlaubstage vor dem ersten Sollzeit-Modell** werden nach dem ersten Modell der Person
    gezählt. Vorher zählten solche Tage als 0 (Beispiel: Modell ab 03.12., Urlaub Di 01.12.–Fr
    04.12. ergab 2 statt 4 Tage). Wer solche Tage zusätzlich unter Urlaub › Urlaub-Start als
    „vor Programmstart genommen“ einträgt, zählt sie doppelt.

## Urlaubsanträge drucken, Kalender für alle (0.2.29)

100. **Abwesenheitskalender für alle** (Wunsch vom 04.12.2026): Alle Mitarbeitenden sehen im
    Kalender und im Kalender-PDF alle Personen der Kanzlei – aber nur, wer wann nicht da ist:
    nur **genehmigte** Abwesenheiten, als „Urlaub“ oder „abwesend“ (Krankheit, Sonderurlaub usw.
    ohne Grund). Offene Anträge, Kommentare, Urlaubsanspruch und Resturlaub anderer sehen sie nie.
    Die automatische Prüfung des eigenen Antrags bleibt wie in 92: Überschneidungen mit anderen
    nennt sie Mitarbeitenden nur in Gruppen mit Untergrenze. Partner und Verwaltung sehen alles.
101. **Antrag drucken:** Jeder Antrag hat eine Druckansicht (Urlaub › Mein Urlaub › „drucken“,
    für Partner auch unter Anträge › „Drucken / PDF“) mit Drucken und PDF herunterladen. Inhalt:
    Person, Gruppen, Art, Zeitraum, Arbeitstage, Bemerkung, Vertretung, Urlaubskonto des Jahres
    (Anspruch, Übertrag, Rest vor und nach dem Antrag), bei offenen Anträgen die automatische
    Prüfung (für Mitarbeitende in ihrer eingeschränkten Fassung), Entscheidung und zwei
    Unterschriftenfelder (Mitarbeiter/in, Partner/in) für die Papierakte. Sehen darf ihn nur die
    Person selbst sowie Partner und Verwaltung.

## Krankmeldung per E-Mail (0.2.33)

102. **Krankmeldung per E-Mail** (Wunsch vom 11.12.2026, Abruf per IMAP von Alexander
    bestätigt): Die Kanzlei legt beim Mailanbieter ein eigenes Postfach an (z. B.
    krank@kanzlei.de). Der Server ruft es im eingestellten Abstand (Standard 5 Minuten) ab –
    nur lesend, Mails bleiben ungelesen im Postfach. Er baut dazu selbst eine Verbindung zum
    Mailserver auf; von außen bleibt er unerreichbar. Mails, die vor dem Einschalten
    eingegangen sind, und Mails älter als 7 Tage werden nicht verarbeitet.
103. **Zuordnung nur über hinterlegte Absender:** dienstliche E-Mail der Person und beliebig
    viele weitere Adressen (z. B. privat, mit Komma getrennt). Unbekannte Absender werden nie eingetragen; sieht die
    Mail nach einer Krankmeldung aus, werden die Partner gebeten zu prüfen (Werbung stört nicht).
    Vermerkt der Mailanbieter eine fehlgeschlagene Absenderprüfung (DMARC/SPF), wird die Mail
    wie ein unbekannter Absender behandelt.
104. **Zeitraum** wird aus Betreff und Text gelesen: „heute“, „morgen“, Wochentage („bis
    Freitag“, „bis nächsten Mittwoch“), „bis Ende der Woche“, Daten mit/ohne Jahr („14.12.“,
    „15. Dezember“) und „vom … bis …“. Ohne Angabe: nur der Tag der Mail. Unklar (mehrere Daten
    ohne „bis“, Beginn mehr als 14 Tage zurück/voraus, länger als 70 Tage, abgeschlossener
    Monat) → nichts eintragen, Partner prüfen. Zitierte frühere Mails und Signaturen nach „--“
    werden nicht gelesen. Erwähnt die Mail Kind, Tochter oder Sohn, wird „Kind krank“ eingetragen.
105. **Verlängerung:** Schließt der neue Zeitraum an eine schon eingetragene Krankheit an
    (auch über ein Wochenende) oder überschneidet sich, wird diese verlängert statt doppelt
    eingetragen. Ganze Tage; halbe Tage per Mail gibt es nicht.
106. **Benachrichtigung:** alle Partner und die Person selbst, im Programm (mit Mailtext-Auszug
    für die Partner). Eine Antwort-Mail an den Absender folgt, wenn E-Mail-Versand kommt.
    Partner und Verwaltung sehen alle eingegangenen Mails mit Ergebnis unter Urlaub › Krank per
    E-Mail; Zugangsdaten pflegt nur die Verwaltung. Das Passwort steht in der Datenbank (und
    damit in den Sicherungen) und wird in der Oberfläche nie angezeigt.

## Stundenweise Abwesenheit und Vertretung je Zeitbereich (0.2.34)

107. **Stundenweise Abwesenheit** (Wunsch vom 11.12.2026, wegen halber Tage): Statt „halber Tag“
    gibt man im Antrag „nicht ganztägig“ mit Uhrzeit an – bei einem Tag „von–bis“, bei mehreren
    Tagen „erster Tag erst ab“ und „letzter Tag nur bis“. Angerechnet werden die abwesenden
    Stunden, höchstens die Sollzeit des Tages: 4 von 8 Sollstunden = 0,5 Urlaubstage, 2 Stunden
    = 0,25 Tage. Urlaubstage werden deshalb mit bis zu zwei Nachkommastellen angezeigt. Bei
    festen Arbeitszeiten zählt nur die Zeit innerhalb der Arbeitszeit (eine geplante Pause wird
    nicht abgezogen). Ohne feste Zeiten gilt für ein offenes Ende („ab 14:30“) die angenommene
    Arbeitszeit des Tages: ab dem üblichen Arbeitsbeginn (Einstellung, Standard 08:00) für die
    Sollzeit plus Mindestpause. Alte Einträge „halber Tag“ bleiben gültig (0,5 Tage) und zählen
    bei der Besetzungsprüfung weiter als ganztägig abwesend, weil die Hälfte nicht bekannt ist.
    Zwei stundenweise Abwesenheiten am selben Tag sind erlaubt, wenn sie sich zeitlich nicht
    überschneiden.
108. **Mindestbesetzung mit Uhrzeit:** Der Problempunkt nennt jetzt immer, wann genau zu wenige
    da wären („Mindestbesetzung unterschritten: 04.03.2027 12:00–16:00 Uhr“, „ganztägig“,
    „ab 15:00 Uhr“). Abwesenheiten anderer zählen nur in ihren Zeiten. Ist die antragstellende
    Person ganztägig weg und hat keine festen Zeiten, gelten die anderen wie bisher als den
    ganzen Tag da (abzüglich ihrer stundenweisen Abwesenheiten). Kolleginnen und Kollegen,
    die an dem Tag laut Sollzeit nicht arbeiten (Teilzeit), zählen nicht als anwesend.
109. **Vertretung je Zeitbereich:** Ist eine Vertretung nötig, zeigt der Antrag die einzelnen
    Zeitbereiche (je Tag ganztägig oder mit Uhrzeit). Für jeden Zeitbereich fragt man eine
    Person, mehrere ausgewählte Personen (wer zuerst zusagt) oder alle an, die in dieser Zeit da
    sind; „für alle Zeitbereiche gleich“ geht auch. Jede Vertretung bestätigt weiterhin selbst
    (auch einzelne Zeitbereiche). Der Antrag geht an die Partner, sobald alle Zeitbereiche, für
    die jemand infrage kommt, bestätigt sind; Zeitbereiche ohne mögliche Vertretung stehen als
    Problempunkt beim Antrag. Bei einer Absage wird nur dieser Zeitbereich neu angefragt,
    bestätigte bleiben. Ein direktes Eintragen ohne Bestätigung gibt es bewusst nicht
    (Entscheidung vom 01.12.2026: Vertretung muss immer selbst bestätigen).
    *Seit 0.2.64 kann ein Partner die Vertretung mit der Genehmigung festlegen, siehe 136.*
110. **Einzelne Personen vertretungsberechtigt:** In der Gruppe (Urlaub › Gruppen) lassen sich
    einzelne Personen anderer Gruppen als vertretungsberechtigt ankreuzen, ohne ihre ganze
    Gruppe übergreifend einsetzbar zu machen. Sie werden nicht Mitglied und zählen – wie
    übergreifende Gruppen – erst nach ihrer Zusage für die Besetzung mit.


## Abwesenheit für andere eintragen (0.2.36)

111. **Für andere eintragen leicht auffindbar:** Partner und Verwaltung tragen Urlaub, Krankheit,
     Sonderurlaub usw. für andere über einen gemeinsamen Dialog mit Personenauswahl ein. Er ist
     erreichbar über die Startseiten-Karte „Für andere eintragen“, den Knopf „+ Für andere
     eintragen“ auf allen Urlaub-Seiten, einen Klick auf ein leeres Arbeitstag-Feld im Kalender
     (Person und Tag vorbelegt), die Knöpfe im Urlaubskonto einer Person und „Urlaub/Krankheit
     eintragen“ bei der Person in der Verwaltung. Regeln wie bisher: Einträge eines Partners
     gelten sofort als genehmigt, Einträge der Verwaltung gehen bei genehmigungspflichtigen
     Arten (ggf. nach Bestätigung der Vertretung) an die Partner; die Person wird benachrichtigt.
     Im Auswahlfeld stehen nur aktive Personen; die eigene Person ist mit „(ich)“ wählbar.
112. **Überstundenabbau kostet Stunden, keinen Urlaubstag:** Antragsdialog, Antragsliste, Partner-Ansicht
     und Druck/PDF zeigen „Wird vom Überstundenkonto abgezogen: X Std. – kein Urlaubstag“. Je Tag
     wird das Tagessoll laut Modell berechnet; ohne feste Arbeitstage ist das 1/5 des Wochensolls je
     Werktag. Wer z. B. 8 Std./Woche ohne feste Tage arbeitet und eine ganze Woche Überstunden
     abbaut, wählt alle Tage aus und verliert genau 8 Std.; ein Feiertag in der Woche mindert das um
     1/5 (wie beim Wochensoll). Stundenweise: anteilig, höchstens das Tagessoll.
113. **Woche über den Monatswechsel (11.12.2026):** Abgerechnet wird je Kalenderwoche (Mo–So),
     auch wenn sie in zwei Monaten liegt. Anteilig wird eine Woche nur bei einem echten
     Stundenwechsel gerechnet: Gilt vorher ein anderes Modell, zählen die Tage davor nach dem
     alten Modell. Gab es vorher gar kein Modell, gilt das erste Modell für die ganze Woche, in
     der es beginnt; ebenso zählen Eintritt und Überstundenkonto-Stichtag ab dem Montag dieser
     Woche (8 Std./Woche ohne feste Tage, Start Di 01.12., nur Freitag gearbeitet → Soll 8:00,
     ausgeglichen). Der Startsaldo ist der Stand vor diesem Montag. Wer vorher andere Stunden
     hatte, trägt das alte Modell mit ein. Monats-Überstunden bestehen aus ganzen, abgeschlossenen
     Wochen; eine Woche zählt im Monat ihres Sonntags, nie doppelt.
     Nachtrag 14.12.2026: Bei einem Modellwechsel in der Woche zeigt die Wochenzeile das Soll vor
     und nach dem Wechsel getrennt plus Summe, z. B. „Soll 8:00 bis 30.11. + 14:24 ab 01.12.
     (= 22:24)“ – bei festen Tagen und auch bei reinen Wochenstunden (Rückmeldung Alexander).
     Maßgeblich ist die Wochensumme bis Wochenende.
     Urlaub, Krankheit u. Ä. (mit Sollzeit-Gutschrift) mindern das Soll von Tag, Woche und Monat,
     statt als gearbeitete Zeit im Ist zu stehen (Wunsch Alexander 14.12.2026). Das Ist zeigt nur
     echte Arbeitszeit; die Überstunden ändern sich dadurch nicht.
114. **Erledigte Anträge verschwinden aus den Benachrichtigungen (11.12.2026):** Sobald ein
     Urlaubs-/Abwesenheitsantrag entschieden oder storniert, ein Korrekturantrag entschieden oder
     zurückgezogen oder eine Vertretungsanfrage beantwortet bzw. von jemand anderem übernommen ist,
     werden die zugehörigen Aufforderungen („Neuer Antrag“, „Korrekturantrag“, „bittet um
     Vertretung“) bei allen Empfängern gelöscht – egal, welcher Partner entschieden hat. Ergebnis-
     Nachrichten (genehmigt, abgelehnt, storniert, Vertretung steht fest usw.) bleiben. Beim Update
     werden alte Aufforderungen gelöscht, zu denen es für die Person nichts Offenes mehr gibt.
115. **Arbeitszeitnachweis-PDF ohne Wochenenden und Unterschriften (11.12.2026):** Samstag und
     Sonntag erscheinen im Monatsnachweis nur noch, wenn dort Arbeitszeit, eine Gutschrift oder ein
     Hinweis erfasst ist – so geht keine Wochenendarbeit verloren. Die Wochen sind statt durch die
     Wochenendzeilen durch einen größeren Abstand nach der Wochensumme getrennt. Die
     Unterschriftszeilen am Ende entfallen (Wunsch Alexander).
115. **Alte Aufforderungen nachträglich aufräumen (11.12.2026):** Benachrichtigungen von vor 0.2.41
     tragen keinen Bezug zum Antrag. Beim Update auf 0.2.43 wird über den Namen im Titel erkannt,
     wessen Antrag gemeint ist; hat diese Person nichts mehr offen, verschwindet die Aufforderung.
117. **Überstunden je Woche (11.12.2026):** In „Meine Zeiten“ und im Arbeitszeitnachweis-PDF steht
     unter jeder abgeschlossenen Woche eine zweite Zeile: „Überstunden diese Woche“ (Ist minus
     Wochensoll) und „Überstundenkonto nach Ende der Woche“ (Stand am Sonntag, inkl. Startsaldo
     und Buchungen bis dahin). Vor dem Start des Überstundenkontos entfällt der Kontostand; bei
     laufenden Wochen bleibt es bei „noch offen“. Der Wochensaldo stand vorher in der Wochenzeile
     selbst und ist in die neue Zeile gewandert.

## Krankmeldung: Person an der Signatur erkennen (0.2.51)

118. **Signatur** (Wunsch vom 14.12.2026): Kommt eine Krankmeldung von einer Adresse, die
    keiner Person zugeordnet ist, sucht das Programm den Namen in Grußformel/Signatur und im
    Absendernamen. Der volle Name (alle Namensteile, Reihenfolge egal) zählt; der Vorname allein
    nur in einer kurzen Zeile („LG Mia“) und nur, wenn ihn genau eine Person der Kanzlei trägt.
    Hinterlegte Absender-Adressen haben Vorrang.
119. **Nur mit Bestätigung** (Entscheidung Alexander 14.12.2026): Ein Signatur-Treffer wird
    nicht eingetragen, sondern den Partnern unter Urlaub › Krank per E-Mail mit Person und
    Zeitraum vorgeschlagen. Ein Partner trägt mit einem Klick ein; „Absender merken“ (Standard
    an) hinterlegt die Adresse bei der Person, so dass die nächste Mail von dort direkt
    eingetragen wird. Partner und Verwaltung können Vorschläge und Hinweise als erledigt
    markieren. Die gespeicherte Mail enthält jetzt auch die Signatur, damit man sie prüfen kann.

## Lohnbuchhaltung, Nachbearbeiten, Benachrichtigungen (0.2.52)

120. **Meldung an die Lohnbuchhaltung** (Wunsch vom 14.12.2026): Reiter Urlaub ›
    Lohnbuchhaltung für Partner und Verwaltung. Er listet alle Krankheitstage (Krankheit und
    Kind krank, auch von Hand eingetragene) mit Stand: noch nicht gemeldet, gemeldet, geändert
    seit Meldung, storniert (Storno melden). „Mail vorbereiten“ öffnet eine fertige Mail
    (Name, Personalnummer, Art, Zeitraum, Arbeitstage; bei Änderung der bisher gemeldete
    Zeitraum), die vor dem Senden angepasst werden kann. Nichts geht automatisch raus. „Ohne Mail
    als gemeldet vermerken“ für Fälle, die schon anders gemeldet wurden. Keine Diagnosen.
121. **Versand per SMTP** beim Mailanbieter (nur ausgehend, Port 587 STARTTLS oder 465 SSL).
    Ohne eigenen SMTP-Benutzer wird der Zugang des Krankmeldungs-Postfachs verwendet.
    Empfänger, Kopie, Server und Absender pflegt die Verwaltung auf derselben Seite.
122. **Nachbearbeiten:** Unter Krank per E-Mail lassen sich eingetragene Krankmeldungen ändern
    (Person, Art, Zeitraum; Partner und Verwaltung) oder zurücknehmen (storniert). Noch nicht
    eingetragene Mails (unklar, verworfen, unbekannter Absender, zurückgenommen) kann ein
    Partner von Hand eintragen, wahlweise mit „Absender merken“. Alles im Änderungsprotokoll;
    betroffene Personen werden benachrichtigt.
123. **Benachrichtigungen erledigen sich:** „Krankmeldung bitte prüfen/bestätigen“ verschwindet
    bei allen Partnern, sobald einer die Mail bearbeitet hat (bestätigt, eingetragen,
    geändert, verworfen). „Krankmeldung … – bitte an die Lohnbuchhaltung melden“ verschwindet,
    sobald sie gemeldet ist.

## Feste Arbeitstage, Stunden frei verteilt (0.2.53)

124. **Feste Arbeitstage ohne feste Tagesstunden** (Wunsch vom 14.12.2026): Im Sollzeit-Modell
    lassen sich Arbeitstage ankreuzen (z. B. Mo, Di, Do bei 18 Std./Woche). Die Person verteilt
    die Wochenstunden frei auf diese Tage; abgerechnet wird wie immer nur die ganze Woche.
    Rechnerisch gilt je Arbeitstag Wochenstunden / Anzahl Arbeitstage (hier 6 Std.): um so viel
    mindern Feiertag, Urlaub, Krankheit oder Überstundenabbau an einem Arbeitstag das
    Wochensoll; an den übrigen Tagen mindern sie nichts und es zählt kein Urlaubstag. Für
    Anwesenheit, Vertretungsprüfung und Mindestbesetzung ist die Person an Arbeitstagen
    ganztags da, an den übrigen Tagen nicht. Feste Uhrzeiten an einzelnen Arbeitstagen sind
    zusätzlich möglich; der Rest der Wochenstunden verteilt sich dann auf die übrigen
    Arbeitstage. Nicht kombinierbar mit einer eigenen Stundenverteilung je Tag.

## Installation und Update per Doppelklick (0.2.55)

125. **Update ohne Befehle** (Wunsch vom 23.12.2026): Das Symbol „Zeiterfassung aktualisieren“ auf
    dem Server lädt die neueste Version nur auf Doppelklick; das Programm selbst sucht nicht von
    allein im Internet nach Updates (Betrieb nur im Kanzleinetz).

## Überstundenkonto automatisch ab der ersten Zeiteintragung (0.2.56)

126. **Automatischer Beginn** (Wunsch Alexander 23.12.2026): Das Überstundenkonto kann je Person am
    Tag der ersten (nicht gelöschten) Zeiteintragung beginnen. Es zählt **genau ab diesem Tag**:
    Wer am Mittwoch anfängt einzutragen, hat in dieser Woche nur das Soll von Mittwoch bis
    Freitag und keine Minusstunden für Montag und Dienstag. Das weicht bewusst vom festen
    Stichtag ab, bei dem weiterhin die ganze Woche ab Montag zählt (Nr. 113).
    - Ohne feste Arbeitstage gilt je Werktag 1/5 des Wochensolls. Arbeitet jemand mit wenigen
      Wochenstunden nur an einem frei gewählten Tag, kann die Startwoche dadurch zu günstig
      ausfallen; dann einen festen Stichtag wählen oder eine Korrektur buchen.
    - Wird später eine frühere Zeit nachgetragen, rückt der Beginn auf diesen Tag vor, und alle
      Tage dazwischen zählen mit. Wird die erste Eintragung gelöscht, rückt er nach hinten.
    - Der Startsaldo ist der Stand vor dem Beginn und bleibt bei einer Verschiebung erhalten.
    - Wer noch keine Zeit eingetragen hat, sammelt keine Minusstunden.
    - Abwesenheiten vor der ersten Eintragung (auch Überstundenabbau) zählen fürs Konto nicht.
    - Neue Personen beginnen automatisch. Bestehende behalten beim Update ihren Stichtag, bis
      sie unter Verwaltung › Überstunden-Start umgestellt werden („Alle automatisch“). Das
      Urlaubskonto ändert sich dadurch nicht.

## Überstunden je Abteilung (0.2.57)

*Seit 0.2.63 durch die gemeinsame Übersicht ersetzt, siehe 135.*

127. **Reiter „Überstunden je Abteilung“** in der Übersicht (Wunsch Alexander 23.12.2026), für
    Partner und Verwaltung. Abteilungen sind die Gruppen; Partner bilden wie in der Personenliste
    einen eigenen Block, wer keiner Gruppe angehört, steht unter „Ohne Gruppe“.
    - Stand ist wie in der Übersicht das Ende der letzten Woche; Plus- und Minusstunden sind
      verrechnet und für die ganze Kanzlei zusätzlich getrennt ausgewiesen.
    - Wer in mehreren Gruppen ist, zählt in jeder davon, in der Gesamtsumme nur einmal. Die
      Abteilungen können zusammen deshalb mehr ergeben als die Gesamtsumme.
    - Personen ohne Sollzeit-Modell werden nicht mitgerechnet (sonst wäre ihre ganze Arbeitszeit
      Überstunden) und unter der Tabelle genannt. Inaktive Personen zählen nicht.

## Vertretung nach Uhrzeit aufteilen, Mittagspause (0.2.58)

128. **Aufteilen:** Beim Antrag gilt eine Vertretung für den ganzen Tag (bzw. Zeitbereich) oder
    er wird mit „nach Uhrzeit aufteilen“ frei auf mehrere Personen verteilt (Wunsch Alexander
    23.12.2026), z. B. bis 12:30 Uhr eine Kollegin, ab 14:00 Uhr eine Auszubildende. Leeres
    „von“/„bis“ heißt ab Arbeitsbeginn/bis Arbeitsende. Bei mehreren Tagen ist jeder Tag eigens
    aufteilbar; „Aufteilung für alle Tage übernehmen“ kopiert sie. Jede angefragte Person
    bestätigt wie bisher selbst.
    - Zur Auswahl steht nur, wer in dem gewählten Zeitraum da ist. Dass jemand erst nachmittags
      kommt, weiß das Programm aus den festen Arbeitszeiten im Sollzeit-Modell. Ohne feste
      Zeiten gilt jemand als ganztags da.
    - Neu: Für den ganzen Tag wird niemand mehr vorgeschlagen, der laut festen Zeiten nur einen
      Teil davon da ist (*seit 0.2.62 nur noch bei späterem Beginn, siehe 134*). Ist die Arbeitszeit der abwesenden Person nicht fest hinterlegt, dürfen
      Beginn und Ende der Vertretung bis zu einer Stunde von der angenommenen Arbeitszeit abweichen.
    - Lücken sind nur erlaubt, wenn in dieser Zeit niemand da ist, der vertreten könnte. Sie
      gehen als Problempunkt an die Partner.
129. **Mittagspause 12:30–14:00 Uhr** gilt für die ganze Kanzlei: Dort ist keine Vertretung nötig
    und es wird keine Unterschreitung der Mindestbesetzung gemeldet. Die Zeit steht fest im
    Programm (`LUNCH` in `zeiterfassung/zeitfenster.py`). „Höchstens gleichzeitig abwesend“ und
    die Anwesenheits-Ampel bleiben unberührt.
130. **Anwesenheit:** Eine nach Uhrzeit begrenzte Vertretung zählt auf der Seite „Anwesenheit“ nur
    in dieser Zeit in der vertretenen Gruppe, in der Mittagspause gelten alle des Tages.

## Kalender nach Gruppen (0.2.59)

131. **Abwesenheitskalender nach Gruppen** (Wunsch vom 23.12.2026), am Bildschirm, im Ausdruck und
    im PDF: zuerst die eigene(n) Gruppe(n), dann Partner, die übrigen Gruppen alphabetisch,
    zuletzt „Ohne Gruppe“. Wer in mehreren Gruppen ist, steht in jeder davon; Partner stehen im
    Block „Partner“ und zusätzlich in Gruppen, denen sie angehören. Alle sehen weiterhin alle
    Personen; was bei anderen angezeigt wird (nur Genehmigtes, ohne Grund), bleibt unverändert.

## Gruppen im Kalender ausblenden (0.2.60)

132. **Urlaub einer Gruppe nicht im Kalender anzeigen** (Wunsch vom 23.12.2026), einstellbar je
    Gruppe und für die Partner unter Urlaub › Gruppen & Regeln. Annahmen:
    - Ausgeblendet wird für Mitarbeitende, am Bildschirm, im Ausdruck und im PDF. Partner und
      Verwaltung sehen weiterhin alles. Die eigene Zeile sieht jede Person immer.
    - Ausgeblendet sind alle Abwesenheiten, nicht nur Urlaub, und die ganze Zeile. Eine leere
      Zeile sähe so aus, als wäre die Person da. Unter dem Kalender steht, welche Gruppen fehlen.
    - Wer mehreren Gruppen angehört, fehlt in allen, sobald eine davon ausgeblendet ist. Auch
      Mitglieder der ausgeblendeten Gruppe sehen einander nicht.
    - Antragsprüfung, Vertretung und Anwesenheit bleiben unverändert.

## Urlaubsvertretung direkt bei der Person (0.2.61)

133. **Vertretungspflicht für einzelne Personen** (Wunsch Alexander 23.12.2026), ohne dafür eine
    Gruppe anzulegen: einstellbar auf der Personenseite (Verwaltung) und unter Urlaub › Gruppen &
    Regeln (Partner und Verwaltung). Eingetragen wird, wer vertreten darf (mindestens eine Person,
    aus der ganzen Kanzlei, auch Partner).
    - Gilt wie die Gruppeneinstellung „bei jedem Antrag“ für alle genehmigungspflichtigen
      Abwesenheiten, nicht für Krankheit. Die Vertretung bestätigt wie bisher selbst.
    - Verlangt zusätzlich eine Gruppe eine Vertretung, reicht eine gemeinsame Zusage; zur Auswahl
      stehen dann die Berechtigten der Person und der Gruppe.
    - Ist an den Tagen niemand der Berechtigten da, geht der Antrag mit Hinweis an die Partner.
    - Für die Mindestbesetzung einer Gruppe zählt eine solche Vertretung nur, wenn sie dort
      Mitglied oder vertretungsberechtigt ist.
    - Bestehende Hilfsgruppen werden nicht automatisch umgestellt oder gelöscht.

## Vertretung trotz früherem Arbeitsende (0.2.62)

134. **Ein früheres reguläres Arbeitsende schließt niemanden als Vertretung aus** (Wunsch Alexander
    28.12.2026). Wer an dem Tag arbeitet, kann auch dann angefragt werden und zusagen, wenn die
    eigene feste Arbeitszeit vor der der abwesenden Person endet. Annahmen:
    - Ein späterer Arbeitsbeginn und eigene Abwesenheiten schließen weiterhin aus (z. B. Azubis, die
      erst nachmittags kommen: nur für den Nachmittag wählbar).
    - Partner sehen beim Antrag einen Hinweis, wenn die reguläre Arbeitszeit der Vertretung früher
      endet. Die Mindestbesetzung wird weiter nach den eingetragenen Arbeitszeiten geprüft.
    - Ist laut Arbeitszeit niemand den ganzen Zeitraum da, kann der Antrag wie bisher auch ohne
      Vertretung mit Hinweis an die Partner gehen („Keine Vertretung“ in der Auswahl).

## Eine Übersicht nach Gruppen (0.2.63)

135. **Nur noch eine Übersichtsseite** (Wunsch Alexander 28.12.2026) statt der Reiter „Personen“ und
    „Überstunden je Abteilung“: Mitarbeitende nach Gruppen mit Anwesenheit (seit wann), Stunden in
    diesem Monat, Über-/Unterstunden in diesem Monat und aktuellem Überstundenkonto. Wochen- und
    Tageswerte entfallen, Partner werden nicht angezeigt und nicht mitgerechnet. Filter: nur
    Personen mit Überstunden bzw. Unterstunden in diesem Monat. Annahmen:
    - „Aktuell“ heißt Stand gestern Abend, tagesgenau. Mit dem laufenden Tag stünde morgens jede
      Person mit einem vollen Tag im Minus. „Meine Zeiten“ und die Startseite zeigen weiterhin den
      Stand Ende der letzten Woche und können deshalb abweichen.
    - Die Über-/Unterstunden zählen ab dem 1. des Monats, nicht nach ganzen Wochen. Bei frei
      verteilten Wochenstunden gilt je Tag 1/5 des Wochensolls, mitten in der Woche kann der Wert
      daher schwanken.
    - Summen je Gruppe und gesamt bleiben erhalten und gelten für die angezeigten Personen. Wer in
      mehreren Gruppen ist, steht in jeder davon, zählt gesamt aber nur einmal.
    - Personen ohne Sollzeit stehen ohne Überstundenwerte in der Liste. Hinweise (z. B. fehlendes
      Ende) stehen als Markierung neben dem Namen.

## Genehmigen trotz offener Vertretungsanfrage (0.2.64)

136. **Partner können Anträge genehmigen, bevor die Vertretung geantwortet hat** (Wunsch Alexander
    28.12.2026). Mit der Genehmigung gilt die angefragte Vertretung verbindlich, als hätte sie selbst
    zugesagt. Das ersetzt für diesen Fall die Regel, dass die Vertretung immer selbst bestätigt.
    Annahmen:
    - Sind mehrere Personen angefragt, wählt der Partner beim Genehmigen aus, wer übernimmt.
    - Festgelegt werden kann nur, wer angefragt ist und in der Zeit selbst da ist.
    - Hat die Vertretung bereits abgelehnt, muss zuerst jemand anderes angefragt werden. Das geht
      direkt auf der Seite Urlaub › Anträge, danach kann sofort genehmigt werden.
    - Die Vertretung wird benachrichtigt. Dort, beim Antrag, im Ausdruck und im Änderungsprotokoll
      steht „festgelegt von …“ statt „bestätigt“.
    - Partner können wartende Anträge auch ablehnen; die Angefragten erfahren, dass die Vertretung
      entfällt.
    - Die Benachrichtigung über einen neuen Antrag bekommen Partner weiterhin erst, wenn die
      Vertretung geantwortet hat. Vorher stehen die Anträge unter „Warten noch auf die Vertretung“.

## Rückfrage bei doppelt eingetragener Pause (0.2.65)

137. **Ist an dem Tag schon eine Pause erfasst, fragt das Programm vor dem Eintragen einer weiteren
    von Hand nach** (Wunsch Alexander 28.12.2026), ob sie zusätzlich gemacht wurde. „Nein“ trägt
    sie nicht ein, „Zurück“ führt zur Eingabe. Annahmen:
    - Das gilt überall, wo eine Pausendauer eingegeben wird: „+ Pause“, „Zeit nachtragen“,
      „Korrigieren“ und Korrekturantrag. Beim Nachtragen zählt auch die Lücke, die durch den neuen
      Abschnitt entsteht; „Nein“ speichert dort die Zeit ohne die zusätzliche Pause.
    - Umgekehrte Reihenfolge (erst von Hand, dann „Weiterarbeiten“): Rückfrage direkt nach dem
      Weiterarbeiten, im Browser und beim Uhr-Symbol. „Nein“ entfernt die gesamte von Hand
      eingetragene Pausendauer des Tages; das steht im Änderungsprotokoll.
    - Bereits doppelt eingetragene Pausen werden nicht automatisch bereinigt.

## Vertretungen im Kalender (0.2.66)

138. **Wer jemanden vertritt, steht mit „V“ im Abwesenheitskalender** (Wunsch Alexander 28.12.2026),
    am Bildschirm, im Druck und im PDF. Beim Zeigen auf das Feld erscheint, wer wann vertreten wird;
    beim Urlaub der abwesenden Person steht die Vertretung. Unter dem Kalender steht die Liste der
    Vertretungen des Monats. Annahmen:
    - Eingetragen werden nur zugesagte oder von einem Partner festgelegte Vertretungen, keine
      offenen Anfragen.
    - Solange der Urlaub noch nicht genehmigt ist, ist das „V“ gestrichelt und nur für Partner,
      Verwaltung und die beiden Beteiligten sichtbar. Danach sehen es alle.
    - Ist eine der beiden Personen im Kalender ausgeblendet, sehen andere Mitarbeitende die
      Vertretung nicht. Die Beteiligten sehen sie immer.
    - Wird der Urlaub storniert oder ist die Vertretung in der Zeit selbst abwesend, entfällt der
      Eintrag.

## Rückfrage bei Urlaub in der Vergangenheit (0.2.67)

139. **Wer Urlaub für vergangene Tage einträgt, wird vor dem Absenden gefragt, ob Datum und Jahr
    stimmen** (Wunsch Alexander 29.12.2026). Eintragen bleibt möglich. Annahmen:
    - Die Rückfrage kommt, wenn der erste Tag vor heute liegt, auch wenn Partner oder Verwaltung
      für andere eintragen.
    - Sie gilt für alle genehmigungspflichtigen Arten (auch Sonderurlaub, Überstundenabbau usw.),
      nicht für Krankheit, die üblicherweise nachträglich gemeldet wird.
    - Bei vergangenem genehmigtem Urlaub steht unter Mein Urlaub, dass nur Partner oder Verwaltung
      ihn stornieren können. Die Regel selbst (Nr. 35) ist unverändert.

## Arbeitszeiten der Auszubildenden (0.2.68, eigene Zeiten je Person 0.2.70)

140. **Plan je Gruppe und Person** (Wunsch Alexander 29.12.2026) unter *Ausbildung*. Partner und
    Verwaltung tragen alles selbst ein. Fest eingebaute Werte gibt es nicht.
    - **Jede Person hat ihren eigenen Wochenplan** (Wunsch Alexander 29.12.2026, 0.2.70): für jeden
      Wochentag, von wann bis wann sie in der Schule und in der Kanzlei ist, dazu die Kanzleizeiten
      an ihren Schultagen in den Ferien. Diese Zeiten gelten, auch am langen Tag.
    - Für die Gruppe stehen Wochenstunden, wer an welchem Wochentag lange bleibt, und Vorgaben für
      einen normalen und einen langen Tag. **Annahme:** Die Vorgaben gelten nur, bis für eine Person
      eigene Zeiten eingetragen sind, und an Tagen, an denen nach Tausch oder Ersatz jemand anderes
      lange bleibt als sonst: Wer übernimmt, hat dann die Zeiten des langen Tages, wer abgibt, die
      des normalen. Neben der Schule ändert sich nur das Ende.
    - Die angerechneten Schulstunden sind eintragbar; leer zählt die ganze Schulzeit.
    - **Schulzeit zählt als Arbeitszeit** mit den eingetragenen Stunden, ohne Stempeln, nicht an
      Feiertagen und nicht in den Ferien. Ob die Stunden § 15 BBiG entsprechen, prüft die Kanzlei.
    - **In den Schulferien** sind ganze und halbe Schultage Kanzleitage. Die langen Tage bleiben
      unverändert (Alexander 29.12.2026).
    - **Soll:** Der Plan ersetzt das Sollzeit-Modell der Person, solange er gilt; die Urlaubstage pro
      Jahr kommen weiter von dort. Ein später beginnendes Sollzeit-Modell beendet ihn (Übernahme
      nach der Ausbildung). Abgerechnet wird je Woche. Feiertag, Urlaub und Krankheit mindern das
      Wochensoll je Tag um Wochenstunden / Anzahl der nicht freien Tage, auch an Schultagen.
    - **Annahme:** Ein Schultag im Urlaub kostet einen Urlaubstag; die Prüfung weist auf die
      Berufsschule hin. Die Schule zählt neben Urlaub oder Krankheit nicht doppelt.
    - An ganzen Schultagen gilt die Person als nicht da (Vertretung, Mindestbesetzung, Anwesenheit),
      an halben ab dem eingetragenen Beginn.
141. **Langer Tag:** Montag bis Freitag, nicht an Feiertagen und Sondertagen. Je Tag lassen sich bis
    zu zwei Personen einteilen, besetzt ist er schon mit einer (Wunsch Alexander 29.12.2026, 0.2.72).
    Fehlen alle Eingeteilten in der letzten Stunde, meldet das Programm Partnern und Verwaltung den
    unbesetzten Tag, und sie bestimmen Ersatz. Beim Tausch wird nur die abgebende Person ersetzt.
    Enden die eigenen Zeiten vor dem Ende des langen Tages, steht das im Wochenplan und unter
    Arbeitszeiten, ohne Nachricht. Beim Urlaubsantrag ist ein unbesetzter langer Tag ein Problempunkt.
    Automatisch eingeteilt wird niemand.
142. **Tausch:** Tag gegen Tag oder Übernahme ohne Gegentag. Er gilt, sobald die andere Person
    bestätigt; die Partner werden nur informiert. Angeboten wird nur, wer an dem Tag am Abend da
    sein kann. Wird eine offene Anfrage durch eine Änderung unmöglich, schließt das Programm sie.
143. **Einsicht:** Alle Mitglieder der Gruppe sehen ihren Wochenplan, ändern können ihn nur Partner
    und Verwaltung (Wunsch Alexander 29.12.2026). Das gilt auch für Mitglieder ohne eigenen Plan;
    tauschen kann, wer einen Plan hat. Abwesenheiten anderer sehen sie nur als „abwesend“ (gar nicht,
    wenn die Gruppe im Kalender ausgeblendet ist). Neben der einzelnen Woche sehen sie den
    allgemeinen Wochenplan je Person (0.2.73), ohne die Wochenstunden der anderen.

## Überstundenabbau mindert das Soll (0.2.69)

144. **Wie Urlaub, nur vom Überstundenkonto (Wunsch Alexander 29.12.2026):** Genehmigter
    Überstundenabbau senkt das Soll von Woche und Monat (Startseite, „Meine Zeiten“,
    Nachweis-PDF). Wer sonst sein Soll arbeitet, hat in der Woche 0 Über-/Unterstunden statt eines
    Minus. Die Stunden gehen genau einmal vom Überstundenkonto ab und stehen in der Wochenzeile als
    „Überstundenabbau: −8:00“. Der Kontostand ändert sich gegenüber früher nicht. In der Übersicht
    der Partner zählt Überstundenabbau nicht als Unterstunden des Monats, nur der Kontostand sinkt.
    Wird an dem Tag doch gearbeitet, zählt diese Zeit als Überstunden. Berufsschule am selben Tag
    findet statt und mindert den Abbau (wie bisher).

## Sicherheit (0.2.71)

145. **Partnerrechte:** Das Änderungsprotokoll sehen nur Partner. Deshalb können auch nur Partner mit
    Verwaltungsrecht Partnerrechte vergeben und Passwörter von Partnern zurücksetzen. Gibt es keinen
    anderen aktiven Partner mit Verwaltungsrecht (z. B. bei der Einrichtung), kann es die Verwaltung;
    die Partner werden dann benachrichtigt. Alles andere an Partnerkonten pflegt die Verwaltung weiter.
146. **Fehlversuche:** Nach 5 falschen Passwörtern ist ein Konto 10 Minuten gesperrt, nach 50 von
    einem Rechner innerhalb von 10 Minuten dieser Rechner. Vorhandene Passwörter gelten weiter;
    strengere Regeln (nicht leicht zu erraten, ohne Benutzernamen) gelten erst bei der nächsten Änderung.
147. **Mailserver:** Wer den Server eines Postfachs ändert, gibt das Passwort neu ein. Das Zertifikat
    des Mailservers wird geprüft, unverschlüsselter Versand ist nicht mehr möglich.
148. **Wiederherstellung:** Alle anderen Partner werden benachrichtigt, wenn eine Sicherung
    eingespielt wurde.

## Schulferien und Schultage der Ausbildung (0.2.73)

149. **Schulferien NRW** (Wunsch Alexander 29.12.2026, 0.2.73) sind mitgeliefert, weil der Server
    keinen Internetzugang hat: bis zu den Osterferien 2030 nach der Ferienordnung (BASS 12-65 Nr. 1).
    Spätere Jahre kommen mit einem Update, sobald sie amtlich feststehen. **Annahmen:** Sie sind
    normale Einträge und lassen sich ändern oder entfernen, dann kommen sie nicht wieder. Von Hand
    eingetragene Ferien gehen vor und werden nicht verdoppelt. Vergangene Ferien und abgeschlossene
    Monate bleiben unberührt. Bewegliche Ferientage legt jede Schule selbst fest; sie sind von Hand
    einzutragen.
150. **Schultag für alle** (Wunsch Alexander 29.12.2026, 0.2.73): ein frei gewähltes Datum mit
    Uhrzeit, an dem die ganze Gruppe in der Schule ist. **Annahmen:** Er ersetzt den Plan dieses
    Tages für alle, auch in den Ferien; niemand ist in der Kanzlei, einen langen Tag gibt es nicht,
    offene Tauschanfragen dafür erledigen sich. Die Schulzeit zählt als Arbeitszeit, wahlweise mit
    anderer Stundenzahl. Die Gruppe wird benachrichtigt. Nicht an Wochenenden und Feiertagen.

## Vorlage für die Mail an die Lohnbuchhaltung (0.2.74)

151. **Änderbare E-Mail-Vorlage** (Wunsch Alexander 29.12.2026): Unter Urlaub › Lohnbuchhaltung ›
    „E-Mail-Vorlage ändern“ lassen sich Betreff und Text je Anlass (Krankmeldung, Änderung,
    Stornierung) jederzeit anpassen, mit Platzhaltern wie {Name} und {Zeitraum} und einer Vorschau.
    Vorbelegt ist der bisherige Text; er lässt sich wiederherstellen. **Annahmen:** Partner und
    Verwaltung dürfen die Vorlage ändern, sie gilt für die ganze Kanzlei, Änderungen stehen im
    Änderungsprotokoll. Unbekannte Platzhalter werden beim Speichern abgelehnt. Die einzelne Mail
    bleibt vor dem Senden änderbar. „Erneut senden“ verwendet dieselbe Art wie die letzte Meldung.

## E-Mail an Partner (0.2.75)

152. **E-Mail an Partner** (Wunsch Alexander 29.12.2026): je Partner und Ereignis „keine E-Mail“,
    „sofort“ oder „täglich gesammelt“ (eigene Uhrzeit je Partner), Versand über den Postausgang der
    Lohnbuchhaltung. **Annahmen:** Anfangs ist alles aus, die Verwaltung stellt es ein. In der
    Mail stehen weder Namen noch Zeiträume, weil sie das Kanzleinetz verlässt; je Partner
    zuschaltbar, bei Krankheit nie. Was vor dem Versand schon gelesen oder erledigt ist, kommt nicht
    mehr per E-Mail. Die Sammelmail kommt an jedem Tag, an dem es etwas Neues gibt. Bei einer Störung
    wird der Versand bis zu 7 Tage lang wiederholt.

## Eigene Sollzeit ansehen (0.2.76)

153. **Meine Sollzeit** (Wunsch Alexander 30.12.2026): Alle sehen ihre eigene Sollzeit mit
    Wochenstunden, Verteilung auf die Tage, festen Zeiten und Urlaubstagen pro Jahr, bei
    Auszubildenden die Woche laut Ausbildungsplan. **Annahmen:** nur ansehen, ändern kann weiterhin
    nur die Verwaltung; niemand sieht hier fremde Sollzeiten. Auch frühere und schon eingetragene
    künftige Sollzeiten sind sichtbar. Das Feld „Notiz“ am Sollzeit-Modell bleibt der Verwaltung
    vorbehalten.

## Wochenstunden aus festen Zeiten (0.2.77)

154. **Nur eine Quelle für die Wochenstunden** (Wunsch Alexander 30.12.2026): Sind feste
    Arbeitszeiten eingetragen, berechnet das Programm die wöchentliche Arbeitszeit daraus (Summe
    der Tage, Pausen abgezogen); das Feld ist dann gesperrt. Ohne feste Zeiten wird sie von Hand
    eingetragen. Ersetzt in 81 und 124 die automatische Verteilung des Rests auf die übrigen Tage:
    Tage ohne Eintrag zählen nicht mehr mit. Auslöser: Mi 8:00 + Do 6:00 fest, aber mehr
    Wochenstunden angegeben – der Rest wurde still verteilt und am Freitag als Soll verlangt. Die
    Überstundenberechnung selbst ist unverändert. **Annahmen:** Wer nur an einzelnen Tagen feste
    Zeiten hat, trägt die Stunden der übrigen Tage unter „Auf Wochentage verteilen“ ein; sie zählen
    zur Summe. Auch bei bloßen Stunden je Tag ist das Feld oben die Summe. Feste Arbeitstage mit
    frei verteilten Stunden sind nicht mit festen Zeiten kombinierbar. **Bestehende Modelle**
    bleiben unverändert, bis sie gespeichert werden; bei Abweichung steht „prüfen“ in der
    Personenliste und beim Modell. Das Speichern wirkt ab „gültig ab“, also auch rückwirkend.

## Überstunden je Tag (0.2.78)

155. **Überstunden je Tag** (Wunsch Alexander 30.12.2026): Jeder Tag zeigt gearbeitete Zeit minus
     Tagessoll und die Summe seit Montag: auf der Startseite, beim Feierabend (Browser und
     Uhr-Symbol), in „Meine Zeiten“ und im Arbeitszeitnachweis-PDF. Tagessoll ist die Zeit des
     Tages laut Sollzeit, bei reinen Wochenstunden der Tagesdurchschnitt (1/5 bzw. Wochenstunden
     durch Anzahl fester Arbeitstage). **Annahmen:** Das Konto wird weiter je Woche abgerechnet; die
     Summe am Sonntag ist gleich „Überstunden diese Woche“. Bei reinen Wochenstunden steht an
     freien Tagen deshalb ein Minus in Höhe des Durchschnitts. Urlaub, Krankheit, Feiertag und
     Überstundenabbau mindern das Tagessoll. Der laufende Tag zeigt bis zum Erreichen des Solls nur
     die offene Zeit. Fehlt das Ende, bleibt der Tag und die weitere Wochensumme leer.

## Urlaubsanspruch ohne Rundung (0.2.79)

156. **Urlaubsanspruch genau** (Wunsch Alexander 30.12.2026): Der Anspruch wird nicht mehr auf halbe
     Tage aufgerundet. Gerechnet wird mit dem genauen Wert, angezeigt werden bis zu zwei
     Nachkommastellen (28 Tage/Jahr, 7 volle Monate = 16,33 statt bisher 16,5). Bei Urlaub-Start und
     Abweichungen am Urlaubskonto sind zwei Nachkommastellen erlaubt. **Annahmen:** Das gilt auch
     rückwirkend und damit für den Übertrag. Die Korrekturen aus dem Urlaub-Start, die gegen den
     gerundeten Wert gebucht waren, rechnet das Update einmalig um (im Änderungsprotokoll); ein mit
     der bisherigen Liste abgeglichener Stand „noch offen“ bleibt gleich. Die Aufrundung von
     Bruchteilen ab einem halben Tag nach § 5 Abs. 2 BUrlG (Teilurlaub bei Ein-/Austritt) nimmt das
     Programm nicht vor; bei Bedarf als Abweichung eintragen.
     Mitkorrigiert: Beginnt das erste Sollzeit-Modell in einer Woche, die in den Vormonat reicht
     (Di 01.12.2026, Woche ab Mo 30.11.), zählte seit 0.2.39 der ganze Vormonat zum Anspruch mit.

## Umzug auf den Server (0.2.80)

157. **Gesamten Stand exportieren und importieren** (Wunsch Alexander 30.12.2026): Verwaltung ›
     Datensicherung. Eine Datei enthält den kompletten Datenbestand samt Passwörtern der Personen und
     der E-Mail-Postfächer. **Annahmen:** Sie ist immer mit einem beim Export gewählten Passwort
     verschlüsselt (AES-256-GCM); die täglichen Sicherungen bleiben ohne Postfach-Passwörter.
     Gibt es einen Partner mit Verwaltungsrecht, darf nur ein solcher exportieren und importieren,
     weil die Datei auch das Änderungsprotokoll enthält; auf dem leeren Server genügt der Erst-Admin.
     Der Import ersetzt alles (kein Zusammenführen), vorher wird gesichert. Uhr-Symbole bleiben
     angemeldet, Browser nicht. Sicherungsordner, Port und Zertifikat gehören zum Rechner und ziehen
     nicht mit um. Beides steht im Änderungsprotokoll, die übrigen Partner werden benachrichtigt.
