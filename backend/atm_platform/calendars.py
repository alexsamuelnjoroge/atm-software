"""Calendar effects on cash demand: public holidays and salary days.

Cash withdrawals in Kenya rise sharply around month-end salary payments and
change on public holidays (office districts go quiet; malls, bus stations
and upcountry towns get busier). The forecaster classifies each local
calendar day into a "day kind" and learns a demand multiplier per kind
from each ATM's own history.

Holiday rules follow the Public Holidays Act (Cap. 110): fixed-date
holidays, Easter, and a substitute Monday when a holiday falls on a Sunday
(a Saturday holiday gets no substitute). Idd-ul-Fitr and any one-off
holidays are gazetted shortly beforehand, so they are passed in as extra
dates (ATM_EXTRA_HOLIDAYS) rather than computed. Verify the list against
the Kenya Gazette each year.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache

# Day kinds, in order of precedence when a day matches more than one.
HOLIDAY = "holiday"
HOLIDAY_EVE = "holiday_eve"
PAYDAY = "payday"
NORMAL = "normal"
DAY_KINDS = (HOLIDAY, HOLIDAY_EVE, PAYDAY, NORMAL)

DAY_KIND_LABEL = {
    HOLIDAY: "Public holiday",
    HOLIDAY_EVE: "Day before a holiday",
    PAYDAY: "Salary days",
    NORMAL: "Normal day",
}

DayKindFn = Callable[[date], str]


def easter_sunday(year: int) -> date:
    """Western Easter Sunday (anonymous Gregorian algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


@lru_cache(maxsize=64)
def kenya_public_holidays(year: int) -> dict[date, str]:
    """Statutory Kenyan public holidays for a year, with Sunday substitutes."""
    easter = easter_sunday(year)
    fixed = {
        date(year, 1, 1): "New Year's Day",
        easter - timedelta(days=2): "Good Friday",
        easter + timedelta(days=1): "Easter Monday",
        date(year, 5, 1): "Labour Day",
        date(year, 6, 1): "Madaraka Day",
        date(year, 10, 10): "Mazingira Day",
        date(year, 10, 20): "Mashujaa Day",
        date(year, 12, 12): "Jamhuri Day",
        date(year, 12, 25): "Christmas Day",
        date(year, 12, 26): "Boxing Day",
    }
    holidays = dict(fixed)
    for d, name in sorted(fixed.items()):
        if d.weekday() == 6:  # Sunday: the next free weekday is a holiday
            sub = d + timedelta(days=1)
            while sub in holidays:
                sub += timedelta(days=1)
            holidays[sub] = f"{name} (observed)"
    return holidays


def in_payday_window(d: date, start_day: int, end_day: int) -> bool:
    """True from `start_day` of a month to `end_day` of the next (wrapping),
    or within [start_day, end_day] when start_day <= end_day."""
    if start_day <= end_day:
        return start_day <= d.day <= end_day
    return d.day >= start_day or d.day <= end_day


@dataclass(frozen=True)
class DemandCalendar:
    """Classifies local calendar days for the forecaster."""

    country: str | None = "KE"
    extra_holidays: dict[date, str] = field(default_factory=dict)
    payday_start_day: int = 25
    payday_end_day: int = 2

    def holidays(self, year: int) -> dict[date, str]:
        base = kenya_public_holidays(year) if self.country == "KE" else {}
        extra = {d: n for d, n in self.extra_holidays.items() if d.year == year}
        return {**base, **extra}

    def holiday_name(self, d: date) -> str | None:
        name = self.extra_holidays.get(d)
        if name is None and self.country == "KE":
            name = kenya_public_holidays(d.year).get(d)
        return name

    def day_kind(self, d: date) -> str:
        if self.holiday_name(d):
            return HOLIDAY
        if self.holiday_name(d + timedelta(days=1)):
            return HOLIDAY_EVE
        if in_payday_window(d, self.payday_start_day, self.payday_end_day):
            return PAYDAY
        return NORMAL

    def describe(self, d: date) -> str:
        kind = self.day_kind(d)
        if kind == HOLIDAY:
            return self.holiday_name(d) or DAY_KIND_LABEL[HOLIDAY]
        if kind == HOLIDAY_EVE:
            return f"Eve of {self.holiday_name(d + timedelta(days=1))}"
        return DAY_KIND_LABEL[kind]


def calendar_from_settings(
    country: str | None, extra_holidays: Iterable[date], payday_start_day: int, payday_end_day: int
) -> DemandCalendar:
    return DemandCalendar(
        country=country or None,
        extra_holidays={d: "Gazetted holiday" for d in extra_holidays},
        payday_start_day=payday_start_day,
        payday_end_day=payday_end_day,
    )
