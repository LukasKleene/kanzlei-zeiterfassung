# Erste Schritte

## 1. Einrichten (Verwaltung)

1. Im Browser die Serveradresse öffnen (z. B. `http://zeiterfassung`) und mit `admin`
   und dem Erst-Passwort anmelden. Das Programm verlangt sofort ein eigenes Passwort.
2. **Verwaltung › Einstellungen**: Name der Kanzlei eintragen. Entscheiden, ob fehlende
   Mindestpausen automatisch abgezogen werden (Standard: nein).
3. **Verwaltung › Personen › + Person anlegen** für jede Mitarbeiterin, jeden Mitarbeiter und
   jeden Partner:
   - Rolle „Partner“ für die vier Partner (sehen Übersicht und Protokoll aller Personen).
   - Häkchen „darf verwalten“ für die Person(en), die Benutzer und Sollzeiten pflegen.
   - Sollzeit: wöchentliche Arbeitszeit in Stunden (z. B. 40 oder 19,5). Abgerechnet wird je
     Woche, egal an welchen Tagen gearbeitet wird. Die Verteilung auf Wochentage ist freiwillig (nur nötig, wenn jemand fest an bestimmten Tagen nicht arbeitet). Kommt jemand nur an festen Tagen, verteilt die Stunden darauf aber frei, unter „Feste Arbeitstage, Stunden frei verteilt“ nur die Tage ankreuzen.
   - Überstundenkonto: beginnt normalerweise **automatisch mit der ersten Zeiteintragung** der Person.
     Nur bei Bedarf das Häkchen entfernen und einen festen Tag eintragen.
   - Nach dem Anlegen wird ein **vorläufiges Passwort** angezeigt – der Person persönlich mitteilen.
4. Bestehende Überstunden aus der bisherigen Liste: **Verwaltung › Überstunden-Start** – je Person
   den Stand davor eintragen und „automatisch“ (ab der ersten Zeiteintragung) oder einen festen
   Stichtag wählen, oder einzeln unter Person › „Beginn / Startsaldo ändern“. Wer vorher getestet hat: zuerst *Verwaltung › Datensicherung ›
   „Testdaten löschen“* (nur Partner).
5. **Urlaub › Sondertage** (nur Partner): z. B. Heiligabend und Silvester als halbe Tage. Die Tage erscheinen danach bei allen im Urlaubskalender.
   **Verwaltung › Einstellungen**: Stichtag für den Verfall von Resturlaub (Standard 31.03.).
6. Optional ein eigenes Konto mit Verwaltungsrecht für sich anlegen und das `admin`-Konto
   danach deaktivieren.

## 2. Täglich (alle)

- **Stempeluhr**: „Arbeit beginnen“, „Pause“, „Weiterarbeiten“, „Feierabend“. Beim ersten Einstempeln des Tages und bei „Feierabend“ wird je 1 Minute fürs Hoch- bzw. Herunterfahren des Rechners dazugerechnet (einstellbar). Ist beim Feierabend für den Tag noch keine Pause erfasst (weder mit „Pause“ und „Weiterarbeiten“ gestempelt noch als Pausendauer eingetragen), wird nach den Pausenminuten gefragt; leer lassen = keine Pause. Dasselbe gilt beim Nachtragen eines vergessenen Ausstempelns. Die Zeit zwischen „Pause“ und „Weiterarbeiten“ wird automatisch als Pause mit Minutenzahl angezeigt (Stempeluhr „Heute erfasst“ und Monatsübersicht). Wird dieselbe Pause gestempelt und zusätzlich von Hand eingetragen, weist das Programm darauf hin und fragt, ob beide zählen sollen.
  Oder über das Uhr-Symbol unten rechts in der Taskleiste (Tray-Programm, siehe [TRAY-PROGRAMM.md](TRAY-PROGRAMM.md)).
- **Vor dem Rechnerstart gearbeitet / Stempeln vergessen?** „Zeit nachtragen“ (die übliche
  Arbeitszeit ist vorausgefüllt; für heute genügt der echte Beginn, „Bis“ leer lassen) oder bei einem
  Eintrag „Korrigieren“ – eine Begründung ist freiwillig. Die Änderung wird protokolliert.
- **Meine Zeiten**: Monatsübersicht mit Zeiten, Pausen, Wochensummen (Soll, Ist, Plus/Minus) und Hinweisen nach dem
  Arbeitszeitgesetz; „PDF herunterladen“ erzeugt einen einseitigen Nachweis. Je Tag
  steht dort auch, wie viel über oder unter dem Tagessoll gearbeitet wurde, und die Summe seit Montag. Dasselbe
  zeigen die Startseite und die Meldung beim Feierabend.
- **Meine Sollzeit** (auf der Startseite unter „Diese Woche“ und in „Meine Zeiten“): eigene
  Wochenstunden, Arbeitstage und feste Zeiten, dazu frühere und künftige Sollzeiten. Nur zum Ansehen.

## 3. Partner

- **Übersicht**: Mitarbeitende nach Gruppen: wer gerade da ist und seit wann, Stunden und
  Über-/Unterstunden in diesem Monat, aktuelles Überstundenkonto, Summen je Gruppe. Oben lässt sich
  auf Personen mit Überstunden oder Unterstunden filtern. Klick auf eine Person öffnet ihre
  Monatsansicht.
- **Protokoll**: alle Korrekturen mit altem/neuem Wert, Zeitpunkt und Begründung; Filter nach
  Person und Zeitraum. Korrekturen an fremden Zeiten (durch die Verwaltung) sind mit „fremd“ markiert.

## 4. Urlaub einrichten (Partner oder Verwaltung)

1. **Urlaubstage pro Jahr** stehen im Sollzeit-Modell der Person (Verwaltung › Personen ›
   Person öffnen), gezählt in Arbeitstagen Mo–Fr (z. B. 30) – auch bei Teilzeit.
2. **Resturlaub bei Einführung**: Urlaub › Jahresübersicht › Person anklicken › **+ Abweichung**
   › „Resturlaub bei Einführung“. Im Einführungsjahr vorher schon genommene Tage mit
   „Vor Einführung bereits genommen“ eintragen.
3. **Urlaub › Gruppen & Regeln › + Gruppe**: Gruppen (z. B. „Empfang“) mit Mitgliedern
   anlegen, optional „höchstens … gleichzeitig abwesend“ oder „mindestens … anwesend“. Für den
   Empfang zusätzlich „Vertretung aus der Gruppe muss bestätigen“ und ggf. die Auszubildenden als
   übergreifend einsetzbar ankreuzen. Mit „Urlaub dieser Gruppe nicht im Kalender anzeigen“
   sehen Mitarbeitende die Abwesenheiten der Mitglieder nicht; für die Partner geht das in der
   Zeile „Partner“ derselben Tabelle.
4. Optional **+ Regel**, z. B. eine Sperrzeit für eine Person, eine Gruppe oder alle.

## 5. Urlaub im Alltag

- **Mitarbeitende**: Urlaub › **Urlaub beantragen** (bzw. „Krankheit melden“, „Andere
  Abwesenheit“). Beim Ausfüllen zeigt das Programm sofort Arbeitstage, Resturlaub und mögliche
  Problempunkte. Die Entscheidung erscheint unter der Glocke oben rechts und in der Liste.
- **Urlaub für vergangene Tage**: Das Programm fragt vor dem Absenden nach, ob Datum und Jahr
  stimmen. Eintragen ist trotzdem möglich.
- **Genehmigten Urlaub stornieren**: bis zum Tag vor Urlaubsbeginn selbst möglich, über
  **Stornieren** auf der Startseite („Mein genehmigter Urlaub“), unter Urlaub › Mein Urlaub oder
  per Klick auf den eigenen Eintrag im Kalender. Die Partner werden benachrichtigt. Ab dem ersten
  Urlaubstag stornieren nur noch Partner oder Verwaltung.
- **Partner**: Die Glocke zeigt neue Anträge. Urlaub › **Anträge**: jeder Antrag mit
  Problempunkten, Resturlaub danach und Links zu Kalender und Urlaubskonto; **Genehmigen** oder
  **Ablehnen** (mit Begründung). **Jahresübersicht**: Anspruch, Übertrag, genommen, geplant,
  beantragt, Rest und Krankheitstage aller Personen. **Kalender**: wer wann abwesend ist,
  nach Gruppen gegliedert, die eigene Gruppe zuerst. „V“ heißt: Die Person vertritt an dem Tag
  jemanden. Wen und wann, steht beim Zeigen auf das Feld und in der Liste unter dem Kalender.
- **Für andere eintragen** (Partner und Verwaltung), z. B. wenn jemand telefonisch krank meldet:
  auf der Startseite in der Karte „Für andere eintragen“ **Urlaub**, **Krankheit** oder
  **Sonderurlaub** wählen, dann die Person. Dasselbe geht oben rechts auf allen Urlaub-Seiten
  (**+ Für andere eintragen**) und im **Kalender** per Klick auf das leere Feld der Person am
  gewünschten Tag. Auch stundenweise („nicht ganztägig“). Einträge eines Partners gelten sofort
  als genehmigt; die Person bekommt eine Benachrichtigung.
- Urlaub, Krankheit usw. werden in **Meine Zeiten** als erfüllte Sollzeit gezählt.

## 6. Auszubildende: Schule, Ferien, lange Tage (Partner oder Verwaltung)

1. **Ausbildung › Arbeitszeiten**: Gruppe der Auszubildenden wählen und **Arbeitszeit eintragen**:
   Wochenstunden, wer an welchem Wochentag lange bleibt (eine Person genügt, zwei sind möglich), und Vorgaben für einen normalen und einen
   langen Tag.
2. In derselben Ansicht je Person **bearbeiten**: für jeden Wochentag „Kanzlei“, „ganzer Schultag“,
   „Schule und Kanzlei“ oder „frei“ wählen und die Uhrzeiten eintragen, von wann bis wann die
   Person in der Schule und in der Kanzlei ist, bei Schultagen auch für die Ferien. Diese Zeiten
   gelten, auch am langen Tag. Darunter steht, wie viele Stunden die Woche ergibt. Zum neuen
   Schulhalbjahr einen neuen Stand mit späterem „gültig ab“ eintragen.
3. **Ausbildung › Ferien und Schultage**: Die Schulferien in NRW sind schon eingetragen, eigene
   Zeiträume (z. B. bewegliche Ferientage) können Sie ergänzen. Schultage sind dann Kanzleitage.
   Mit **+ Schultag** tragen Sie ein Datum ein, an dem die ganze Gruppe in der Schule ist.
4. **Ausbildung › Wochenplan**: wer wann in Schule und Kanzlei ist. Ist ein langer Tag nicht besetzt,
   meldet es die Glocke; mit **Ersatz bestimmen** teilen Sie jemanden für diesen Tag ein.

**Alle Mitglieder der Gruppe** sehen unter **Ausbildung** die einzelne Woche, den allgemeinen Wochenplan je Person und ihre nächsten langen Tage,
können ihn aber nicht ändern. Mit
**Tauschen …** fragen sie eine andere Person an; der Tausch gilt, sobald diese bestätigt.
