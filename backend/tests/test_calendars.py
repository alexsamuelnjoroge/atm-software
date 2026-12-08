from datetime import date

from atm_platform.calendars import (
    HOLIDAY,
    HOLIDAY_EVE,
    NORMAL,
    PAYDAY,
    DemandCalendar,
    easter_sunday,
    in_payday_window,
    kenya_public_holidays,
)


def test_easter():
    assert easter_sunday(2024) == date(2024, 3, 31)
    assert easter_sunday(2025) == date(2025, 4, 20)
    assert easter_sunday(2026) == date(2026, 4, 5)


def test_kenya_2026_holidays():
    h = kenya_public_holidays(2026)
    assert h[date(2026, 4, 3)] == "Good Friday"
    assert h[date(2026, 4, 6)] == "Easter Monday"
    assert h[date(2026, 6, 1)] == "Madaraka Day"
    assert h[date(2026, 10, 20)] == "Mashujaa Day"
    assert h[date(2026, 12, 12)] == "Jamhuri Day"
    assert len(h) == 10  # no Sunday holidays in 2026, so no substitutes


def test_sunday_holiday_moves_to_next_free_weekday():
    # 2022: Christmas on a Sunday; Monday is already Boxing Day, so Tuesday is off.
    h = kenya_public_holidays(2022)
    assert h[date(2022, 12, 27)] == "Christmas Day (observed)"
    assert h[date(2022, 5, 2)] == "Labour Day (observed)"
    # A Saturday holiday gets no substitute.
    assert date(2026, 12, 14) not in kenya_public_holidays(2026)


def test_payday_window_wraps_month_end():
    assert in_payday_window(date(2026, 11, 25), 25, 2)
    assert in_payday_window(date(2026, 12, 2), 25, 2)
    assert not in_payday_window(date(2026, 12, 3), 25, 2)
    assert in_payday_window(date(2026, 12, 20), 15, 20)
    assert not in_payday_window(date(2026, 12, 21), 15, 20)


def test_day_kind_precedence_and_extra_holidays():
    cal = DemandCalendar(extra_holidays={date(2026, 3, 20): "Idd-ul-Fitr"})
    assert cal.day_kind(date(2026, 12, 25)) == HOLIDAY
    assert cal.day_kind(date(2026, 12, 24)) == HOLIDAY_EVE  # also a salary day; eve wins
    assert cal.day_kind(date(2026, 11, 27)) == PAYDAY
    assert cal.day_kind(date(2026, 11, 10)) == NORMAL
    assert cal.day_kind(date(2026, 3, 20)) == HOLIDAY
    assert cal.describe(date(2026, 3, 19)) == "Eve of Idd-ul-Fitr"
    assert DemandCalendar(country=None).day_kind(date(2026, 10, 20)) == NORMAL
