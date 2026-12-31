"""Weather from Open-Meteo (free, no key)."""
import json
import re
import urllib.parse
import urllib.request

from .. import config
from ..claims import live

WMO = {0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
       71: "light snow", 73: "snow", 75: "heavy snow", 80: "rain showers", 81: "rain showers",
       82: "violent rain showers", 95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with hail"}


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "jarvis/2"})
    with urllib.request.urlopen(req, timeout=12) as r:
        return json.loads(r.read().decode("utf-8"))


def get_weather(city: str = "") -> str:
    """Current weather and today's/tomorrow's forecast for a city (leave city empty for his home city)."""
    city = (city or "").strip() or config.CITY
    try:
        geo = _get("https://geocoding-api.open-meteo.com/v1/search?count=1&name=" + urllib.parse.quote(city))
        if not geo.get("results"):
            return "Could not find that city."
        g = geo["results"][0]
        w = _get("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s"
                 "&current=temperature_2m,apparent_temperature,wind_speed_10m,weather_code"
                 "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max&forecast_days=2"
                 "&timezone=auto" % (g["latitude"], g["longitude"]))
        c, d = w["current"], w["daily"]
        return ("Weather in %s now: %s, %s C (feels like %s C), wind %s km/h. Today: %s to %s C, rain chance %s%%. "
                "Tomorrow: %s to %s C, rain chance %s%%." % (
                    g["name"], WMO.get(c["weather_code"], "unknown"), c["temperature_2m"], c["apparent_temperature"],
                    c["wind_speed_10m"], d["temperature_2m_min"][0], d["temperature_2m_max"][0],
                    d["precipitation_probability_max"][0], d["temperature_2m_min"][1], d["temperature_2m_max"][1],
                    d["precipitation_probability_max"][1]))
    except Exception as e:
        return "WEATHER FAILED: " + str(e)[:120]


def brief():
    """(degrees now, what it looks like, chance of rain today in percent) at his home, or None."""
    m = re.search(r"now: ([^,]+), (-?[\d.]+) C.*?Today: .*?rain chance (\d+)%", get_weather())
    return (round(float(m.group(2))), m.group(1), int(m.group(3))) if m else None


_WEATHER = re.compile(r"\b(?:weather|forecast|(?:will it|is it going to) rain|how (?:cold|warm|hot) is it|hava (?:durumu|nas[ıi]l|ka[çc]|"
                      r"so[ğg]uk|s[ıi]cak)|ya[ğg]mur ya[ğg]\w*|ka[çc] derece)\b", re.I)
_PLACE = re.compile(r"\b(?:in|at|for|near) (?!the\b|my\b|a\b|here\b|today\b|tomorrow\b)(\w+)|"
                    r"\b(\w{3,}?)['’]?[dt][ae]\b(?=.*\b(?:hava|ya[ğg]mur|derece))", re.I)
_HERE = ("bura", "şura", "dışarı", "disari", "saat", "hafta")


def _at_home(text):
    """Does he ask for the weather where he lives? With another place in the question the model has to say which."""
    if not _WEATHER.search(text):
        return False
    places = [(m.group(1) or m.group(2)).lower() for m in _PLACE.finditer(text)]
    return all(p.startswith(config.CITY.lower()[:4]) or p.startswith(_HERE) for p in places)


def _here():
    return get_weather()


_here.__name__ = get_weather.__name__
AHEAD = [(_at_home, _here)]                    # one round less: 30 Dec "bugün hava nasıl?" took five seconds
TOOLS = [get_weather]
LIVE = live(r"\b(?:weather|temperature|rain|forecast|hava durumu)\b")
