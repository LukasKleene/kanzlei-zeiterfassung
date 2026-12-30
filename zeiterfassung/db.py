"""Datenbank (SQLite) und Datenmodell.

SQLite genügt für ~30 Personen locker, braucht keinen eigenen Datenbankserver
und lässt sich als einzelne Datei sichern. Das Schema wird über nummerierte
Migrationen gepflegt (PRAGMA user_version), damit spätere Etappen Tabellen
ergänzen können, ohne Bestandsdaten zu verlieren.

Das Schema enthält bereits Tabellen für Etappe 2 (Urlaub/Abwesenheiten,
Stellen und Vertretungsgruppen, Prüfregeln, Benachrichtigungen) und
Etappe 3 (Monatsabschluss, Exportläufe). Sie werden in Etappe 1 nur
teilweise genutzt.
"""

from __future__ import annotations

import sqlite3
import threading
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

MIGRATIONS: list[str] = [
    # ------------------------------------------------------------------ 1
    """
    CREATE TABLE settings (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );

    -- Personen. role: 'employee' (Mitarbeitende) oder 'partner'.
    -- is_admin ist davon unabhängig (z. B. ein Partner, der auch Benutzer verwaltet).
    CREATE TABLE users (
        id                   INTEGER PRIMARY KEY,
        username             TEXT NOT NULL UNIQUE COLLATE NOCASE,
        display_name         TEXT NOT NULL,
        email                TEXT,                 -- dienstliche Adresse
        personnel_number     TEXT,                 -- Personalnummer für Lohn/DATEV (Etappe 3)
        role                 TEXT NOT NULL CHECK (role IN ('employee','partner')),
        is_admin             INTEGER NOT NULL DEFAULT 0,
        active               INTEGER NOT NULL DEFAULT 1,
        password_hash        TEXT NOT NULL,
        must_change_password INTEGER NOT NULL DEFAULT 1,
        failed_logins        INTEGER NOT NULL DEFAULT 0,
        locked_until         TEXT,
        entry_date           TEXT,                 -- Eintritt (JJJJ-MM-TT)
        exit_date            TEXT,                 -- Austritt
        tracking_start       TEXT NOT NULL,        -- ab diesem Tag zählt das Überstundenkonto
        created_at           TEXT NOT NULL
    );

    -- Anmeldungen: Browser-Sitzungen ('web') und Geräte-Schlüssel des Tray-Clients ('device').
    CREATE TABLE sessions (
        token_hash   TEXT PRIMARY KEY,
        user_id      INTEGER NOT NULL REFERENCES users(id),
        kind         TEXT NOT NULL CHECK (kind IN ('web','device')),
        label        TEXT,
        created_at   TEXT NOT NULL,
        expires_at   TEXT NOT NULL,
        last_seen_at TEXT NOT NULL
    );
    CREATE INDEX sessions_user ON sessions(user_id);

    -- Sollzeit-Modelle mit Gültigkeit ab einem Datum (Teilzeit, Wechsel der Stundenzahl).
    -- Minuten je Wochentag; vacation_days_per_year für Etappe 2.
    CREATE TABLE work_schedules (
        id                     INTEGER PRIMARY KEY,
        user_id                INTEGER NOT NULL REFERENCES users(id),
        valid_from             TEXT NOT NULL,
        mon INTEGER NOT NULL DEFAULT 0, tue INTEGER NOT NULL DEFAULT 0,
        wed INTEGER NOT NULL DEFAULT 0, thu INTEGER NOT NULL DEFAULT 0,
        fri INTEGER NOT NULL DEFAULT 0, sat INTEGER NOT NULL DEFAULT 0,
        sun INTEGER NOT NULL DEFAULT 0,
        vacation_days_per_year REAL,
        note                   TEXT,
        created_at             TEXT NOT NULL,
        created_by             INTEGER REFERENCES users(id),
        UNIQUE (user_id, valid_from)
    );

    -- Arbeitszeit-Abschnitte. Pausen sind die Lücken zwischen Abschnitten eines Tages.
    -- Zeiten in UTC (ISO 8601). end_utc NULL = läuft gerade.
    -- Gelöschte Einträge bleiben erhalten (deleted_at), damit nichts verschwindet.
    CREATE TABLE time_entries (
        id         INTEGER PRIMARY KEY,
        user_id    INTEGER NOT NULL REFERENCES users(id),
        start_utc  TEXT NOT NULL,
        end_utc    TEXT,
        source     TEXT NOT NULL CHECK (source IN ('web','tray','manuell')),
        note       TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        deleted_at TEXT
    );
    CREATE INDEX time_entries_user_start ON time_entries(user_id, start_utc);
    CREATE UNIQUE INDEX time_entries_one_running
        ON time_entries(user_id) WHERE end_utc IS NULL AND deleted_at IS NULL;

    -- Lückenloses Änderungsprotokoll. Kann technisch weder geändert noch gelöscht werden.
    CREATE TABLE audit_log (
        id             INTEGER PRIMARY KEY,
        created_at     TEXT NOT NULL,
        actor_id       INTEGER REFERENCES users(id),
        target_user_id INTEGER REFERENCES users(id),
        entity         TEXT NOT NULL,
        entity_id      INTEGER,
        action         TEXT NOT NULL,
        old_json       TEXT,
        new_json       TEXT,
        reason         TEXT
    );
    CREATE INDEX audit_target ON audit_log(target_user_id, created_at);
    CREATE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log
        BEGIN SELECT RAISE(ABORT, 'Das Protokoll ist unveränderlich'); END;
    CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log
        BEGIN SELECT RAISE(ABORT, 'Das Protokoll ist unveränderlich'); END;

    -- Buchungen auf das Überstundenkonto außerhalb der Tageswerte
    -- (Startsaldo bei Einführung, Auszahlung, Verfall, Korrektur).
    CREATE TABLE overtime_bookings (
        id         INTEGER PRIMARY KEY,
        user_id    INTEGER NOT NULL REFERENCES users(id),
        date       TEXT NOT NULL,
        minutes    INTEGER NOT NULL,
        kind       TEXT NOT NULL CHECK (kind IN ('startsaldo','auszahlung','verfall','korrektur')),
        reason     TEXT NOT NULL,
        created_at TEXT NOT NULL,
        created_by INTEGER REFERENCES users(id)
    );

    -- Kanzleiweite Sondertage zusätzlich zu den NRW-Feiertagen,
    -- z. B. Heiligabend halber Tag (target_factor 0.5) oder Brückentag frei (0).
    CREATE TABLE special_days (
        date          TEXT PRIMARY KEY,
        name          TEXT NOT NULL,
        target_factor REAL NOT NULL CHECK (target_factor >= 0 AND target_factor <= 1)
    );

    -- ===================== Vorbereitung Etappe 2: Urlaub & Abwesenheiten
    CREATE TABLE absence_types (
        code            TEXT PRIMARY KEY,
        label           TEXT NOT NULL,
        credits_target  INTEGER NOT NULL,   -- 1 = Tag gilt als gearbeitet (Soll wird gutgeschrieben)
        needs_approval  INTEGER NOT NULL,   -- 1 = Partner muss entscheiden
        counts_vacation INTEGER NOT NULL,   -- 1 = zieht Urlaubstage ab
        active          INTEGER NOT NULL DEFAULT 1
    );
    INSERT INTO absence_types VALUES
        ('urlaub',            'Urlaub',                      1, 1, 1, 1),
        ('krank',             'Krankheit',                   1, 0, 0, 1),
        ('kind_krank',        'Kind krank',                  1, 0, 0, 1),
        ('sonderurlaub',      'Sonderurlaub',                1, 1, 0, 1),
        ('fortbildung',       'Fortbildung / Seminar',       1, 1, 0, 1),
        ('ueberstundenabbau', 'Überstundenabbau (Gleittag)', 0, 1, 0, 1);

    CREATE TABLE absences (
        id            INTEGER PRIMARY KEY,
        user_id       INTEGER NOT NULL REFERENCES users(id),
        type_code     TEXT NOT NULL REFERENCES absence_types(code),
        start_date    TEXT NOT NULL,
        end_date      TEXT NOT NULL,
        start_half    INTEGER NOT NULL DEFAULT 0,  -- 1 = erster Tag nur halb
        end_half      INTEGER NOT NULL DEFAULT 0,  -- 1 = letzter Tag nur halb
        status        TEXT NOT NULL CHECK (status IN ('beantragt','genehmigt','abgelehnt','storniert')),
        comment       TEXT,
        check_result  TEXT,                        -- JSON: Problempunkte der automatischen Prüfung
        created_at    TEXT NOT NULL,
        created_by    INTEGER REFERENCES users(id),
        decided_at    TEXT,
        decided_by    INTEGER REFERENCES users(id),
        decision_note TEXT
    );
    CREATE INDEX absences_user ON absences(user_id, start_date);

    -- Urlaubskonto je Jahr: Anspruch und Übertrag aus dem Vorjahr.
    CREATE TABLE vacation_accounts (
        user_id           INTEGER NOT NULL REFERENCES users(id),
        year              INTEGER NOT NULL,
        entitlement_days  REAL NOT NULL,
        carried_over_days REAL NOT NULL DEFAULT 0,
        carryover_expires TEXT,                   -- z. B. 31.03. des Folgejahres
        PRIMARY KEY (user_id, year)
    );

    -- Stellen / Vertretungsgruppen (konfigurierbar).
    CREATE TABLE org_groups (
        id          INTEGER PRIMARY KEY,
        name        TEXT NOT NULL UNIQUE,
        kind        TEXT NOT NULL CHECK (kind IN ('stelle','vertretung','team')),
        min_present INTEGER,                      -- Mindestbesetzung
        note        TEXT
    );
    CREATE TABLE org_group_members (
        group_id INTEGER NOT NULL REFERENCES org_groups(id),
        user_id  INTEGER NOT NULL REFERENCES users(id),
        role     TEXT,                            -- z. B. 'vertretung_fuer'
        PRIMARY KEY (group_id, user_id)
    );

    -- Prüfregeln (kanzleiweit, je Gruppe oder je Person), z. B. Sperrzeiten.
    CREATE TABLE check_rules (
        id        INTEGER PRIMARY KEY,
        user_id   INTEGER REFERENCES users(id),
        group_id  INTEGER REFERENCES org_groups(id),
        rule_type TEXT NOT NULL,
        params    TEXT NOT NULL DEFAULT '{}',     -- JSON
        active    INTEGER NOT NULL DEFAULT 1,
        note      TEXT
    );

    -- Benachrichtigungen im Programm (E-Mail später).
    CREATE TABLE notifications (
        id         INTEGER PRIMARY KEY,
        user_id    INTEGER NOT NULL REFERENCES users(id),
        created_at TEXT NOT NULL,
        kind       TEXT NOT NULL,
        title      TEXT NOT NULL,
        body       TEXT,
        link       TEXT,
        read_at    TEXT
    );
    CREATE INDEX notifications_user ON notifications(user_id, read_at);

    -- ===================== Vorbereitung Etappe 3: Exporte
    -- Abgeschlossene Monate können nicht mehr korrigiert werden.
    CREATE TABLE period_locks (
        month     TEXT PRIMARY KEY,               -- JJJJ-MM
        locked_at TEXT NOT NULL,
        locked_by INTEGER REFERENCES users(id)
    );
    CREATE TABLE export_runs (
        id          INTEGER PRIMARY KEY,
        created_at  TEXT NOT NULL,
        created_by  INTEGER REFERENCES users(id),
        format      TEXT NOT NULL,
        period_from TEXT NOT NULL,
        period_to   TEXT NOT NULL,
        file_name   TEXT,
        checksum    TEXT
    );
    """,
    # ------------------------------------------------------------------ 2
    # Etappe 2: Urlaubsplanung.
    # vacation_accounts wurde in Etappe 1 nie befüllt. Der Urlaubsanspruch wird jetzt aus den
    # Sollzeit-Modellen berechnet, der Übertrag aus dem Vorjahr ebenfalls; von Hand gepflegt
    # werden nur noch Abweichungen (vacation_adjustments).
    """
    DROP TABLE vacation_accounts;

    -- Abweichungen am Urlaubskonto, z. B. Resturlaub bei Einführung des Programms,
    -- vor Einführung bereits genommene Tage, Zusatzurlaub, Korrekturen.
    CREATE TABLE vacation_adjustments (
        id         INTEGER PRIMARY KEY,
        user_id    INTEGER NOT NULL REFERENCES users(id),
        year       INTEGER NOT NULL,
        kind       TEXT NOT NULL CHECK (kind IN ('startbestand','bereits_genommen','zusatz','korrektur')),
        days       REAL NOT NULL,
        reason     TEXT NOT NULL,
        created_at TEXT NOT NULL,
        created_by INTEGER REFERENCES users(id)
    );
    CREATE INDEX vacation_adjustments_user ON vacation_adjustments(user_id, year);

    -- Höchstzahl gleichzeitig abwesender Personen einer Stelle/Vertretungsgruppe.
    ALTER TABLE org_groups ADD COLUMN max_absent INTEGER;

    -- Für die spätere E-Mail-Benachrichtigung: wann die Nachricht per E-Mail rausging.
    ALTER TABLE notifications ADD COLUMN emailed_at TEXT;

    ALTER TABLE check_rules ADD COLUMN created_at TEXT;
    ALTER TABLE check_rules ADD COLUMN created_by INTEGER REFERENCES users(id);

    CREATE INDEX absences_dates ON absences(start_date, end_date);
    CREATE INDEX absences_status ON absences(status);
    """,
    # ------------------------------------------------------------------ 3
    # Pause als reine Dauer je Tag (ohne Uhrzeit), zusätzlich zu den Lücken zwischen
    # den Abschnitten. Wird von der Arbeitszeit des Tages abgezogen.
    """
    CREATE TABLE day_breaks (
        user_id    INTEGER NOT NULL REFERENCES users(id),
        date       TEXT NOT NULL,              -- Ortsdatum JJJJ-MM-TT
        minutes    INTEGER NOT NULL CHECK (minutes > 0),
        updated_at TEXT NOT NULL,
        updated_by INTEGER REFERENCES users(id),
        PRIMARY KEY (user_id, date)
    );
    """,
    # ------------------------------------------------------------------ 4
    # Korrekturanträge: Nach Ablauf des Korrekturzeitraums (Einstellung korrektur_werktage)
    # beantragen Mitarbeitende Änderungen an ihren Zeiten; ein Partner entscheidet.
    """
    CREATE TABLE correction_requests (
        id            INTEGER PRIMARY KEY,
        user_id       INTEGER NOT NULL REFERENCES users(id),
        kind          TEXT NOT NULL CHECK (kind IN ('nachtragen','aendern','loeschen','pause')),
        entry_id      INTEGER REFERENCES time_entries(id),   -- bei aendern/loeschen
        date          TEXT NOT NULL,                         -- betroffener Ortstag JJJJ-MM-TT
        start_utc     TEXT,                                  -- neuer Beginn (nachtragen/aendern)
        end_utc       TEXT,                                  -- neues Ende (nachtragen/aendern)
        minutes       INTEGER,                               -- Pause (pause) bzw. Pause beim Nachtragen
        note          TEXT,
        old_json      TEXT,                                  -- Stand bei Antragstellung
        reason        TEXT NOT NULL,
        status        TEXT NOT NULL DEFAULT 'beantragt'
                      CHECK (status IN ('beantragt','genehmigt','abgelehnt','zurueckgezogen')),
        created_at    TEXT NOT NULL,
        decided_at    TEXT,
        decided_by    INTEGER REFERENCES users(id),
        decision_note TEXT
    );
    CREATE INDEX correction_requests_status ON correction_requests(status, user_id);
    """,
    # ------------------------------------------------------------------ 5
    # Vertretung als Pflicht (Einstellung der Gruppe): Bevor ein Antrag an die Partner geht,
    # muss eine Vertretung aus derselben Gruppe selbst bestätigen.
    """
    ALTER TABLE absences ADD COLUMN sub_status TEXT
        CHECK (sub_status IS NULL OR sub_status IN ('offen','bestaetigt','abgelehnt'));
    ALTER TABLE absences ADD COLUMN sub_user_id INTEGER REFERENCES users(id);  -- angefragt/bestätigt
    ALTER TABLE absences ADD COLUMN sub_team INTEGER NOT NULL DEFAULT 0;       -- offene Anfrage
    ALTER TABLE absences ADD COLUMN sub_pool TEXT;     -- JSON: Personen, die angefragt wurden
    ALTER TABLE absences ADD COLUMN sub_days TEXT;     -- JSON: Tage, an denen vertreten wird
    ALTER TABLE absences ADD COLUMN sub_group TEXT;    -- Name der Gruppe(n)
    ALTER TABLE absences ADD COLUMN sub_at TEXT;       -- Zeitpunkt der Zusage/Absage
    ALTER TABLE absences ADD COLUMN sub_note TEXT;     -- Begründung einer Absage
    CREATE INDEX absences_sub ON absences(sub_status, sub_user_id);
    -- Gruppe: Bei jedem Antrag muss eine Vertretung aus der Gruppe selbst bestätigen.
    ALTER TABLE org_groups ADD COLUMN needs_substitute INTEGER NOT NULL DEFAULT 0;
    -- Übergreifend einsetzbare Gruppen (z. B. Auszubildende): Ihre Mitglieder können
    -- vertreten und zählen für „mindestens anwesend“ der Gruppe mit.
    CREATE TABLE org_group_support (
        group_id         INTEGER NOT NULL REFERENCES org_groups(id),
        support_group_id INTEGER NOT NULL REFERENCES org_groups(id),
        PRIMARY KEY (group_id, support_group_id)
    );
    """,
    # ------------------------------------------------------------------ 6
    # Verfall des Resturlaubs nur nach Hinweis: Die Partner entscheiden je Person und Jahr,
    # ob auf den drohenden Verfall hingewiesen wird. Nur dann verfällt der Übertrag am Stichtag.
    """
    CREATE TABLE vacation_expiry_notices (
        user_id     INTEGER NOT NULL REFERENCES users(id),
        year        INTEGER NOT NULL,           -- Jahr, in dem der Übertrag verfallen würde
        decision    TEXT NOT NULL CHECK (decision IN ('hinweisen','nicht_melden')),
        days        REAL,                       -- offener Übertrag beim Hinweis
        decided_by  INTEGER REFERENCES users(id),
        decided_at  TEXT NOT NULL,
        notified_at TEXT,                       -- Zeitpunkt der Meldung an die Person
        PRIMARY KEY (user_id, year)
    );
    """,
    # ------------------------------------------------------------------ 7
    # Feste Arbeitszeiten je Wochentag (freiwillig), z. B. Do 08:00–16:00 mit 30 Min. Pause.
    # JSON: {"thu": {"von": "08:00", "bis": "16:00", "pause": 30}, ...}. Die Stunden des Tages
    # (Spalte thu usw.) ergeben sich daraus. Genutzt für die Vertretungsprüfung (wer ist wann da)
    # und als Vorschlag beim Nachtragen.
    """
    ALTER TABLE work_schedules ADD COLUMN fixed_times TEXT;
    """,
    # ------------------------------------------------------------------ 8
    # Personen löschen: Die Person verschwindet aus allen Listen und kann sich nicht mehr
    # anmelden. Zeiten, Urlaub und Protokoll bleiben wegen der Aufbewahrungspflichten erhalten.
    """
    ALTER TABLE users ADD COLUMN deleted_at TEXT;
    ALTER TABLE users ADD COLUMN deleted_by INTEGER REFERENCES users(id);
    """,
    # ------------------------------------------------------------------ 9
    # Urlaub-Start (Sammeleingabe bei Einführung): Buchungen dieser Seite tragen eine Herkunft,
    # damit erneutes Speichern sie ersetzt statt doppelt zu buchen.
    #   'uebernahme_anspruch'  – Angleich des Jahresanspruchs im Einführungsjahr
    #   'uebernahme_abgleich'  – Abweichung zum bisherigen Stand „noch offen“
    """
    ALTER TABLE vacation_adjustments ADD COLUMN origin TEXT;
    """,
    # ------------------------------------------------------------------ 10
    # Krankmeldung per E-Mail: Der Server ruft ein Postfach ab (zeiterfassung/krankmail.py).
    # users.email_extra: weitere Absender-Adressen einer Person (z. B. privat), eine je Zeile.
    # sick_mails: jede abgeholte Mail mit Ergebnis – verhindert doppelte Verarbeitung und
    # zeigt Partnern/Verwaltung, was mit einer Mail passiert ist.
    """
    ALTER TABLE users ADD COLUMN email_extra TEXT;
    CREATE TABLE sick_mails (
        id          INTEGER PRIMARY KEY,
        message_key TEXT NOT NULL UNIQUE,      -- Message-ID (oder Ersatzschlüssel)
        received_at TEXT NOT NULL,             -- Datum der Mail (UTC)
        fetched_at  TEXT NOT NULL,
        sender      TEXT,
        subject     TEXT,
        body        TEXT,                      -- Anfang des Mailtextes
        status      TEXT NOT NULL CHECK (status IN
                        ('eingetragen','verlaengert','unklar','unbekannt','ignoriert')),
        user_id     INTEGER REFERENCES users(id),
        absence_id  INTEGER REFERENCES absences(id),
        note        TEXT                       -- Erklärung (z. B. was nicht erkannt wurde)
    );
    CREATE INDEX sick_mails_received ON sick_mails(received_at);
    """,
    # ------------------------------------------------------------------ 11
    # Stundenweise Abwesenheit und Vertretung je Zeitbereich (11.12.2026).
    #  - absences.start_time: erster Tag erst ab Uhrzeit, end_time: letzter Tag nur bis Uhrzeit
    #  - absence_sub_slots: je Tag und Zeitbereich eine Vertretung (Person, mehrere angefragte
    #    oder offene Anfrage). absences.sub_status bleibt als Zusammenfassung erhalten
    #    (offen/abgelehnt = wartet noch, bestaetigt = alle Zeitbereiche bestätigt).
    #  - org_group_support_users: einzelne Personen anderer Gruppen dürfen hier vertreten.
    """
    ALTER TABLE absences ADD COLUMN start_time TEXT;
    ALTER TABLE absences ADD COLUMN end_time TEXT;
    CREATE TABLE absence_sub_slots (
        id         INTEGER PRIMARY KEY,
        absence_id INTEGER NOT NULL REFERENCES absences(id),
        day        TEXT NOT NULL,
        von        INTEGER,                 -- Minuten seit Mitternacht; NULL = ganzer Tag
        bis        INTEGER,
        group_name TEXT,
        status     TEXT CHECK (status IS NULL OR status IN ('offen','bestaetigt','abgelehnt')),
        user_id    INTEGER REFERENCES users(id),   -- angefragte Einzelperson bzw. wer zu-/abgesagt hat
        pool       TEXT,                    -- JSON: angefragte Personen
        team       INTEGER NOT NULL DEFAULT 0,     -- mehrere angefragt, wer zuerst zusagt
        at         TEXT,
        note       TEXT
    );
    CREATE INDEX absence_sub_slots_absence ON absence_sub_slots(absence_id);
    CREATE INDEX absence_sub_slots_user ON absence_sub_slots(user_id, status);
    INSERT INTO absence_sub_slots (absence_id, day, group_name, status, user_id, pool, team, at, note)
        SELECT a.id, j.value, a.sub_group, a.sub_status, a.sub_user_id, a.sub_pool, a.sub_team,
               a.sub_at, a.sub_note
        FROM absences a, json_each(a.sub_days) j
        WHERE a.sub_days IS NOT NULL AND json_valid(a.sub_days);
    CREATE TABLE org_group_support_users (
        group_id INTEGER NOT NULL REFERENCES org_groups(id),
        user_id  INTEGER NOT NULL REFERENCES users(id),
        PRIMARY KEY (group_id, user_id)
    );
    """,
    # Erledigte Anträge verschwinden aus den Benachrichtigungen (11.12.2026).
    #  - notifications.ref: worauf sich eine „bitte bearbeiten“-Nachricht bezieht
    #    (z. B. absence:12, correction:5). Ist der Antrag entschieden, zurückgezogen oder
    #    die Vertretung vergeben, werden diese Nachrichten bei allen Empfängern gelöscht.
    #  - Altbestand ohne ref: Anfragen löschen, zu denen es für die Person nichts mehr zu
    #    tun gibt.
    """
    ALTER TABLE notifications ADD COLUMN ref TEXT;
    CREATE INDEX notifications_ref ON notifications(ref);
    DELETE FROM notifications WHERE kind = 'antrag_neu' AND NOT EXISTS (
        SELECT 1 FROM absences a WHERE a.status = 'beantragt'
            AND a.user_id != notifications.user_id);
    DELETE FROM notifications WHERE kind = 'korrektur_neu' AND NOT EXISTS (
        SELECT 1 FROM correction_requests r WHERE r.status = 'beantragt'
            AND r.user_id != notifications.user_id);
    DELETE FROM notifications WHERE kind = 'vertretung_anfrage' AND NOT EXISTS (
        SELECT 1 FROM absence_sub_slots s, json_each(s.pool) j
        WHERE s.status = 'offen' AND json_valid(s.pool) AND j.value = notifications.user_id);
    """,
    # Altbestand genauer aufräumen (11.12.2026): Aufforderungen von vor 0.2.41 haben keinen
    # Bezug (ref). Über den Namen im Titel wird die antragstellende Person erkannt; hat sie
    # nichts mehr offen, was die Nachricht betrifft, wird die Aufforderung gelöscht.
    """
    DELETE FROM notifications WHERE ref IS NULL AND kind = 'antrag_neu' AND NOT EXISTS (
        SELECT 1 FROM absences a JOIN users u ON u.id = a.user_id
        WHERE a.status = 'beantragt' AND a.user_id != notifications.user_id
          AND instr(notifications.title, 'Neuer Antrag: ' || u.display_name || ' –') = 1);
    DELETE FROM notifications WHERE ref IS NULL AND kind = 'korrektur_neu' AND NOT EXISTS (
        SELECT 1 FROM correction_requests r JOIN users u ON u.id = r.user_id
        WHERE r.status = 'beantragt' AND r.user_id != notifications.user_id
          AND instr(notifications.title, 'Korrekturantrag: ' || u.display_name || ' –') = 1);
    DELETE FROM notifications WHERE ref IS NULL AND kind = 'vertretung_anfrage' AND NOT EXISTS (
        SELECT 1 FROM absence_sub_slots s JOIN absences a ON a.id = s.absence_id
             JOIN users u ON u.id = a.user_id, json_each(s.pool) j
        WHERE s.status = 'offen' AND a.status = 'beantragt' AND json_valid(s.pool)
          AND j.value = notifications.user_id
          AND instr(notifications.title, u.display_name || ' bittet um Vertretung') = 1);
    """,
    # ------------------------------------------------------------------ 14
    # Krankmeldung per E-Mail: Absender unbekannt, aber die Signatur nennt eine Person →
    # Vorschlag, den ein Partner bestätigt (Person, Zeitraum, Art werden hier gemerkt).
    """
    ALTER TABLE sick_mails ADD COLUMN suggested_user_id INTEGER REFERENCES users(id);
    ALTER TABLE sick_mails ADD COLUMN period_start TEXT;
    ALTER TABLE sick_mails ADD COLUMN period_end TEXT;
    ALTER TABLE sick_mails ADD COLUMN type_code TEXT;
    """,
    # ------------------------------------------------------------------ 15
    # Meldung von Krankheit an die Lohnbuchhaltung per E-Mail (zeiterfassung/lohnmail.py).
    # Jede versandte Mail wird mit dem gemeldeten Stand festgehalten; ändert sich die
    # Abwesenheit danach, zeigt die Liste „geändert seit Meldung“.
    """
    CREATE TABLE payroll_reports (
        id          INTEGER PRIMARY KEY,
        absence_id  INTEGER NOT NULL REFERENCES absences(id),
        kind        TEXT NOT NULL CHECK (kind IN ('meldung','aenderung','storno')),
        user_id     INTEGER NOT NULL REFERENCES users(id),   -- gemeldete Person
        type_code   TEXT NOT NULL,
        start_date  TEXT NOT NULL,
        end_date    TEXT NOT NULL,
        recipients  TEXT NOT NULL,
        subject     TEXT NOT NULL,
        body        TEXT NOT NULL,
        sent_at     TEXT NOT NULL,
        sent_by     INTEGER REFERENCES users(id)
    );
    CREATE INDEX payroll_reports_absence ON payroll_reports(absence_id, sent_at);
    -- Alte „Krankmeldung bitte prüfen“ ohne Bezug: weg, wenn nichts mehr offen ist
    DELETE FROM notifications WHERE kind = 'krankmeldung_pruefen' AND ref IS NULL
        AND NOT EXISTS (SELECT 1 FROM sick_mails WHERE status = 'unklar');
    """,
    # ------------------------------------------------------------------ 16
    # Feste Arbeitstage, Wochenstunden frei darauf verteilt (Wunsch Alexander 14.12.2026),
    # z. B. ["mon", "tue", "thu"] bei 18 Std./Woche. Die Spalten mon … sun enthalten dann nur
    # die rechnerische Verteilung (Wochenstunden / Anzahl Arbeitstage) – sie bestimmt, um wie
    # viel Urlaub, Feiertag und Krankheit an einem Arbeitstag das Wochensoll mindern.
    """
    ALTER TABLE work_schedules ADD COLUMN workdays TEXT;
    """,
    # ------------------------------------------------------------------ 17
    # Überstundenkonto automatisch ab der ersten Zeiteintragung (Wunsch Alexander 23.12.2026).
    # 1 = Beginn ist der Tag der ersten Eintragung; tracking_start bleibt dann nur als Beginn
    # der Programmnutzung fürs Urlaubskonto stehen. Bestehende Personen behalten ihren Stichtag,
    # bis die Verwaltung sie umstellt.
    """
    ALTER TABLE users ADD COLUMN tracking_auto INTEGER NOT NULL DEFAULT 0;
    """,
    # ------------------------------------------------------------------ 18
    # Abwesenheiten einer Gruppe im Kalender der Mitarbeitenden ausblenden (Wunsch Alexander
    # 23.12.2026). Für die Partner, die keine angelegte Gruppe sind, gilt stattdessen die
    # Einstellung kalender_partner_ausblenden.
    """
    ALTER TABLE org_groups ADD COLUMN hide_in_calendar INTEGER NOT NULL DEFAULT 0;
    """,
    # ------------------------------------------------------------------ 19
    # Urlaubsvertretung direkt bei der Person (ohne eigens angelegte Gruppe): Braucht die
    # Person bei jedem Antrag eine Vertretung, und wer darf sie vertreten?
    """
    ALTER TABLE users ADD COLUMN needs_substitute INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE user_substitutes (
        user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        substitute_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        PRIMARY KEY (user_id, substitute_id)
    );
    """,
    # Partner genehmigen trotz offener Vertretungsanfrage (28.12.2026): Wer hat die Vertretung
    # verbindlich festgelegt? NULL = die Person hat selbst zugesagt.
    """
    ALTER TABLE absence_sub_slots ADD COLUMN set_by INTEGER REFERENCES users(id);
    """,
    # ------------------------------------------------------------------ 21
    # Arbeitszeitplan der Auszubildenden (Wunsch Alexander 29.12.2026), siehe ausbildung.py und
    # langtag.py. times/long_days/days sind JSON.
    """
    CREATE TABLE azubi_group_plans (
        id             INTEGER PRIMARY KEY,
        group_id       INTEGER NOT NULL REFERENCES org_groups(id),
        valid_from     TEXT NOT NULL,
        weekly_minutes INTEGER NOT NULL,
        times          TEXT NOT NULL,
        long_days      TEXT NOT NULL,
        UNIQUE (group_id, valid_from)
    );
    CREATE TABLE azubi_person_plans (
        id             INTEGER PRIMARY KEY,
        user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        group_id       INTEGER NOT NULL REFERENCES org_groups(id),
        valid_from     TEXT NOT NULL,
        weekly_minutes INTEGER,
        days           TEXT NOT NULL,
        UNIQUE (user_id, valid_from)
    );
    CREATE TABLE school_holidays (
        id         INTEGER PRIMARY KEY,
        name       TEXT NOT NULL,
        start_date TEXT NOT NULL,
        end_date   TEXT NOT NULL
    );
    -- Wer an diesem einen Tag statt der eingeteilten Person lange bleibt (Tausch oder Ersatz)
    CREATE TABLE long_day_overrides (
        group_id INTEGER NOT NULL REFERENCES org_groups(id),
        day      TEXT NOT NULL,
        user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        PRIMARY KEY (group_id, day)
    );
    -- give_day: langer Tag der anfragenden Person; take_day: langer Tag der angefragten Person,
    -- den sie im Gegenzug abgibt (NULL = Übernahme ohne Gegenleistung)
    CREATE TABLE long_day_swaps (
        id           INTEGER PRIMARY KEY,
        group_id     INTEGER NOT NULL REFERENCES org_groups(id),
        requester_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        partner_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        give_day     TEXT NOT NULL,
        take_day     TEXT,
        status       TEXT NOT NULL DEFAULT 'offen'
                     CHECK (status IN ('offen','bestaetigt','abgelehnt','zurueckgezogen','hinfaellig')),
        note         TEXT,
        created_at   TEXT NOT NULL,
        decided_at   TEXT
    );
    -- Schon gemeldete unbesetzte lange Tage (damit dieselbe Lücke nicht zweimal gemeldet wird)
    CREATE TABLE long_day_gap_notices (
        group_id INTEGER NOT NULL REFERENCES org_groups(id),
        day      TEXT NOT NULL,
        PRIMARY KEY (group_id, day)
    );
    """,
    # ------------------------------------------------------------------ 22
    # Langer Tag mit bis zu zwei Personen (Wunsch Alexander 29.12.2026): auch einzelne Tage
    # können zwei Personen haben. long_days in azubi_group_plans enthält seither Listen; ältere
    # Pläne mit einer einzelnen Person liest ausbildung.group_plan_dict weiterhin.
    """
    CREATE TABLE long_day_overrides_neu (
        group_id INTEGER NOT NULL REFERENCES org_groups(id),
        day      TEXT NOT NULL,
        user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        PRIMARY KEY (group_id, day, user_id)
    );
    INSERT INTO long_day_overrides_neu (group_id, day, user_id)
        SELECT group_id, day, user_id FROM long_day_overrides;
    DROP TABLE long_day_overrides;
    ALTER TABLE long_day_overrides_neu RENAME TO long_day_overrides;
    """,
    # ------------------------------------------------------------------ 23
    # NRW-Schulferien automatisch (schulferien.py) und einzelne Schultage für eine ganze Gruppe
    # (Wünsche Alexander 29.12.2026). school_holidays_auto merkt sich, welche Ferien schon
    # eingetragen wurden, damit entfernte nicht wiederkommen.
    """
    ALTER TABLE school_holidays ADD COLUMN source TEXT;
    CREATE TABLE school_holidays_auto (
        name TEXT PRIMARY KEY
    );
    CREATE TABLE extra_school_days (
        id       INTEGER PRIMARY KEY,
        group_id INTEGER NOT NULL REFERENCES org_groups(id),
        day      TEXT NOT NULL,
        name     TEXT,
        von      TEXT NOT NULL,
        bis      TEXT NOT NULL,
        minutes  INTEGER NOT NULL,               -- zählt als Arbeitszeit
        UNIQUE (group_id, day)
    );
    """,
    # ------------------------------------------------------------------ 21
    # E-Mail an Partner (29.12.2026): je Partner und Ereignis aus/sofort/täglich gesammelt.
    # Ohne Zeile in mail_prefs gibt es keine E-Mails. notifications.mail_pending = 1 heißt:
    # wartet auf den Versand; emailed_at = verschickt am.
    """
    CREATE TABLE mail_prefs (
        user_id     INTEGER PRIMARY KEY REFERENCES users(id),
        modes       TEXT NOT NULL DEFAULT '{}',    -- JSON: Ereignis -> aus | sofort | taeglich
        daily_time  TEXT NOT NULL DEFAULT '08:00', -- Ortszeit der Sammelmail
        with_names  INTEGER NOT NULL DEFAULT 0,    -- 1 = Mail nennt Namen und Zeitraum
        last_digest TEXT                           -- Ortsdatum der letzten Sammelmail
    );
    ALTER TABLE notifications ADD COLUMN mail_pending INTEGER NOT NULL DEFAULT 0;
    CREATE INDEX notifications_mail ON notifications(mail_pending) WHERE mail_pending = 1;
    """,
    # Wochenstunden = Summe der Tage, sobald feste Zeiten eingetragen sind (30.12.2026).
    # 0 = vor 0.2.77 gespeichert: Der Rest der Wochenstunden kann automatisch auf Tage ohne feste
    # Zeit verteilt sein; solche Modelle werden zur Prüfung angezeigt, aber nicht geändert.
    """
    ALTER TABLE work_schedules ADD COLUMN hours_from_days INTEGER NOT NULL DEFAULT 0;
    """,
]

# Schutz des Änderungsprotokolls (aus Migration 1). Nur „Testdaten löschen“ (api/admin.py)
# hebt ihn innerhalb einer Transaktion kurz auf und setzt ihn sofort wieder.
AUDIT_TRIGGERS = [
    """CREATE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log
        BEGIN SELECT RAISE(ABORT, 'Das Protokoll ist unveränderlich'); END""",
    """CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log
        BEGIN SELECT RAISE(ABORT, 'Das Protokoll ist unveränderlich'); END""",
]

DEFAULT_SETTINGS = {
    "kanzlei_name": "Kanzlei",
    # Vorbelegung beim Nachtragen (Annahme: kanzleiweit, noch nicht je Person)
    "standard_arbeitsbeginn": "08:00",
    # Zuschlag für Hochfahren/Herunterfahren des Rechners beim Stempeln (Minuten)
    "rechner_minuten_start": "1",
    "rechner_minuten_ende": "1",
    # Annahme: fehlende Mindestpause wird nicht automatisch abgezogen.
    "pausen_automatisch_abziehen": "0",
    # Annahme: Resturlaub aus dem Vorjahr verfällt am 31.03. (MM-TT). Leer = verfällt nicht.
    "urlaub_verfall_stichtag": "03-31",
    # Mitarbeitende korrigieren eigene Zeiten nur so viele Werktage rückwirkend (0 = unbegrenzt)
    "korrektur_werktage": "3",
    # 1 = Abwesenheiten der Partner stehen nicht im Kalender der Mitarbeitenden
    "kalender_partner_ausblenden": "0",
    # Krankmeldung per E-Mail (IMAP-Abruf); Zugangsdaten setzt die Verwaltung
    "krankmail_aktiv": "0",
    "krankmail_server": "",
    "krankmail_port": "993",
    "krankmail_benutzer": "",
    "krankmail_passwort": "",
    "krankmail_ordner": "INBOX",
    "krankmail_minuten": "5",
    "krankmail_aktiv_seit": "",
    # Meldung an die Lohnbuchhaltung (SMTP-Versand); leerer Benutzer = Zugang vom Abruf-Postfach
    "lohn_empfaenger": "",
    "lohn_cc": "",
    "smtp_server": "",
    "smtp_port": "587",
    "smtp_benutzer": "",
    "smtp_passwort": "",
    "smtp_absender": "",
    # Letzter Fehler beim Versand an Partner (Zeit UTC, Leerzeichen, Text); leer = in Ordnung
    "partnermail_fehler": "",
}


def username_key(name: str | None) -> str | None:
    """Vergleichsschlüssel für Benutzernamen: Unicode-NFC und Kleinschreibung.

    SQLites COLLATE NOCASE kennt nur A–Z; damit „Müller“ und „MÜLLER“ als gleich
    gelten, vergleichen Anmeldung und Doppelprüfung über diese Funktion
    (in SQL als ``username_key(...)``). ß bleibt ß (kein „ss“).
    """
    if name is None:
        return None
    return unicodedata.normalize("NFC", name).lower()


def connect(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=15, isolation_level=None,
                           check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.create_function("username_key", 1, username_key, deterministic=True)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


_migrate_lock = threading.Lock()


def migrate(path: Path | str) -> None:
    with _migrate_lock:
        conn = connect(path)
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            for i, sql in enumerate(MIGRATIONS[version:], start=version + 1):
                conn.execute("BEGIN")
                for stmt in _split_sql(sql):
                    conn.execute(stmt)
                conn.execute(f"PRAGMA user_version = {i}")
                conn.execute("COMMIT")
            for k, v in DEFAULT_SETTINGS.items():
                conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
            _remove_vacation_rounding(conn)
        finally:
            conn.close()


def _remove_vacation_rounding(conn: sqlite3.Connection) -> None:
    """Einmalige Umrechnung (0.2.79). Braucht die Urlaubsberechnung und damit das fertige Schema,
    läuft deshalb nach allen SQL-Migrationen; auch nach dem Einspielen einer alten Sicherung."""
    key = "urlaub_ohne_rundung"
    if get_setting(conn, key):
        return
    from .urlaub_start import remove_rounding
    conn.execute("BEGIN IMMEDIATE")
    try:
        remove_rounding(conn)
        conn.execute("INSERT INTO settings(key, value) VALUES (?, '1')", (key,))
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _split_sql(script: str) -> list[str]:
    """Teilt ein SQL-Skript in Einzelanweisungen (Trigger-Blöcke bleiben zusammen)."""
    stmts, buf = [], ""
    for line in script.splitlines():
        buf += line + "\n"
        if sqlite3.complete_statement(buf):
            if buf.strip():
                stmts.append(buf.strip())
            buf = ""
    if buf.strip():
        stmts.append(buf.strip())
    return stmts


class Database:
    def __init__(self, path: Path | str):
        self.path = path
        migrate(path)

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        c = connect(self.path)
        try:
            yield c
        finally:
            c.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """Schreibtransaktion: alles oder nichts."""
        c = connect(self.path)
        try:
            c.execute("BEGIN IMMEDIATE")
            try:
                yield c
            except BaseException:
                c.execute("ROLLBACK")
                raise
            else:
                c.execute("COMMIT")
        finally:
            c.close()


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None
