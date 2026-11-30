from datetime import date

from zeiterfassung.holidays import easter_sunday, nrw_holidays


def test_easter():
    assert easter_sunday(2026) == date(2026, 4, 5)
    assert easter_sunday(2027) == date(2027, 3, 28)
    assert easter_sunday(2024) == date(2024, 3, 31)


def test_nrw_2026():
    h = nrw_holidays(2026)
    assert len(h) == 11
    assert h[date(2026, 4, 3)] == "Karfreitag"
    assert h[date(2026, 6, 4)] == "Fronleichnam"
    assert h[date(2026, 5, 14)] == "Christi Himmelfahrt"
    assert h[date(2026, 5, 25)] == "Pfingstmontag"
    assert date(2026, 11, 1) in h
    assert date(2026, 10, 31) not in h   # Reformationstag ist in NRW kein Feiertag
