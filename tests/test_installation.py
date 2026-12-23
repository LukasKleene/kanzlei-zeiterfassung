"""Installation und Update auf dem Server per Doppelklick (deploy/windows)."""

from pathlib import Path

WURZEL = Path(__file__).resolve().parent.parent
WINDOWS = WURZEL / "deploy" / "windows"
BOM = b"\xef\xbb\xbf"


def test_skripte_mit_genau_einer_bom():
    # PowerShell 5.1 braucht UTF-8 mit BOM für Umlaute; eine doppelte macht das Skript unlesbar
    for name in ("installieren.ps1", "aktualisieren.ps1"):
        daten = (WINDOWS / name).read_bytes()
        assert daten.startswith(BOM) and not daten.startswith(BOM * 2), name


def test_doppelklick_datei_ruft_vorhandenes_skript():
    cmd = (WURZEL / "Zeiterfassung installieren.cmd").read_bytes().decode("ascii")
    assert "deploy\\windows\\aktualisieren.ps1" in cmd
    assert '-Quelle "%~dp0."' in cmd


def test_installation_legt_update_symbol_an():
    skript = (WINDOWS / "installieren.ps1").read_text(encoding="utf-8-sig")
    assert "deploy\\windows\\aktualisieren.ps1" in skript
    assert "Zeiterfassung aktualisieren.lnk" in skript


def test_textdatei_mit_installationsbefehl():
    text = (WURZEL / "Installationsbefehl.txt").read_text(encoding="utf-8-sig")
    befehle = [z for z in text.splitlines() if z.startswith("$z=")]
    assert len(befehle) == 1  # eine Zeile, damit sich der Befehl am Stück kopieren lässt
    assert befehle[0] in (WURZEL / "docs" / "INSTALLATION.md").read_text(encoding="utf-8")
    skript = (WINDOWS / "installieren.ps1").read_text(encoding="utf-8-sig")
    assert "Zeiterfassung Installationsbefehl.txt" in skript
