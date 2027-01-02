"""Public holidays of the country he lives in, for what they mean to him: the shops may be closed. Only where the time zone tells the
country and the days are known here; elsewhere there are none."""
import datetime

from . import config

FIXED = {"Europe/Rome": {
    (1, 1): "New Year's Day", (1, 6): "Epiphany", (4, 25): "Liberation Day", (5, 1): "Labour Day", (6, 2): "Republic Day", (8,
            15): "Ferragosto",
    (11, 1): "All Saints", (12, 8): "the Immaculate Conception", (12, 25): "Christmas", (12, 26): "Santo Stefano"}}


def _easter(year):
    """Easter Sunday (the rule of Gauss, as Meeus wrote it down)."""
    a, b, c = year % 19, year // 100, year % 100
    d = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    e = (32 + 2 * (b % 4) + 2 * (c // 4) - d - c % 4) % 7
    f = d + e - 7 * ((a + 11 * d + 22 * e) // 451) + 114
    return datetime.date(year, f // 31, f % 31 + 1)


def holiday(day):
    """The name of the public holiday on that date, or ""."""
    days = FIXED.get(getattr(config.TZ, "key", ""))
    if not days:
        return ""
    easter = _easter(day.year)
    return days.get((day.month, day.day)) or {0: "Easter", 1: "Easter Monday"}.get((day - easter).days, "")


def soon(now, days=2):
    """[(in how many days, date, name)] of the public holidays from today on."""
    today = datetime.datetime.fromtimestamp(now, config.TZ).date()
    ahead = [(n, today + datetime.timedelta(days=n)) for n in range(days)]
    return [(n, d, holiday(d)) for n, d in ahead if holiday(d)]
