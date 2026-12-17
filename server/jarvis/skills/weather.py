"""Weather from Open-Meteo (free, no key)."""
import json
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


TOOLS = [get_weather]
LIVE = live(r"\b(?:weather|temperature|rain|forecast|hava durumu)\b")
