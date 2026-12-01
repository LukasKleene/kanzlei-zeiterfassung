# Tray-Programm (Windows)

Kleines Uhr-Symbol im Infobereich der Taskleiste. **Grün** = Arbeitszeit läuft, **grau** = aus.

- Rechtsklick: Arbeit beginnen / Weiterarbeiten, Pause, Feierabend, Zeiten im Browser öffnen
- Doppelklick: Web-Oberfläche öffnen
- Beim ersten Start des Tages: Frage „Arbeitszeit jetzt beginnen?“
- Beim Beenden mit laufender Zeit: Frage „Feierabend buchen?“

Benötigt nur Windows 10/11 (enthaltene Windows PowerShell 5.1). Keine Administratorrechte.

## Verteilen (IT)

1. Diesen Ordner auf ein Netzlaufwerk kopieren.
2. Datei `server.txt` anlegen (Vorlage: `server.txt.beispiel`) mit der Serveradresse,
   z. B. `http://zeiterfassung` (bzw. mit Portnummer, falls der Server nicht auf Port 80 läuft) – dann fragt das Programm nicht danach.
3. Jede Person führt einmal **`installieren.cmd`** aus. Das kopiert das Programm nach
   `%LOCALAPPDATA%\Kanzlei-Zeiterfassung`, legt eine Verknüpfung im Autostart an und startet es.
4. Beim ersten Start meldet man sich mit Benutzername und Passwort an. Danach bleibt das
   Programm ein Jahr angemeldet (verschlüsselt im Windows-Benutzerprofil gespeichert).
   Hinweis: Vor der ersten Nutzung muss das vorläufige Passwort einmal im Browser geändert werden.

Entfernen: `deinstallieren.cmd`.

> Erster einfacher Wurf (Etappe 1). Er konnte während der Entwicklung nicht unter Windows
> getestet werden. Rückmeldungen beim ersten Ausprobieren bitte an die Entwicklung.
