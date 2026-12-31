"""The weather of the next nine days, from the Norwegian Meteorological Institute: the whole world, free for a business too, for
whoever says who is asking and names them (CC BY 4.0). Not asked again before an hour is over."""
import datetime
import json
import math

from django.core.cache import cache
from django.utils import timezone

from apps.buddy import news

WHO = {"User-Agent": "EasyHotSpot/1 +https://github.com/bfoon/EasyHotSpot_Network"}
CREDIT = "Weather: MET Norway"


def days(lat, lon):
    """→ [{"d", "min", "max", "rain", "wind", "hum", "sky", "et"}]"""
    lat, lon = round(lat, 2), round(lon, 2)                        # one kilometre is near enough, and neighbours share it
    key = f"insight:sky:{lat}:{lon}"
    got = cache.get(key)
    if got is None:
        try:
            raw = json.loads(news.fetch(f"https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={lat}&lon={lon}", 3_000_000, headers=WHO)[0])
            got = _days(raw["properties"]["timeseries"], lat)
        except (ValueError, KeyError, TypeError):
            raise news.NoNews("the weather service answered something else") from None
        cache.set(key, got, 5400)
    return got


def _days(rows, lat):
    tz, out, last = timezone.get_current_timezone(), {}, None
    for r in rows:
        t = datetime.datetime.fromisoformat(r["time"].replace("Z", "+00:00"))
        x, d = r["data"]["instant"]["details"], t.astimezone(tz).date().isoformat()
        o = out.setdefault(d, {"d": d, "t": [], "rain": 0.0, "wind": [], "hum": [], "sky": []})
        o["t"].append(x["air_temperature"])
        o["wind"].append(x.get("wind_speed", 0))
        o["hum"].append(x.get("relative_humidity", 0))
        for span, hours in (("next_1_hours", 1), ("next_6_hours", 6)):
            if span in r["data"]:
                if last is None or t >= last:                      # hours that were counted are not counted twice
                    o["rain"] += r["data"][span].get("details", {}).get("precipitation_amount", 0)
                    last = t + datetime.timedelta(hours=hours)
                h = t.astimezone(tz).hour
                if 7 <= h <= 19:
                    o["sky"].append(r["data"][span].get("summary", {}).get("symbol_code", "").split("_")[0])
                break
    res = []
    for o in list(out.values())[:9]:
        lo, hi, n = min(o["t"]), max(o["t"]), datetime.date.fromisoformat(o["d"]).timetuple().tm_yday
        sky = max(o["sky"], key=lambda s: ("thunder" in s, "rain" in s and o["rain"] >= 1, o["sky"].count(s))) if o["sky"] else "cloudy"
        res.append({"d": o["d"], "min": round(lo), "max": round(hi), "rain": round(o["rain"], 1), "wind": round(sorted(o["wind"])[len(o["wind"]) // 2], 1), "gust": round(max(o["wind"]), 1),
                    "hum": round(sum(o["hum"]) / len(o["hum"])), "sky": sky, "et": round(thirst(lo, hi, lat, n), 1), "part": len(o["t"]) < 4})
    return res


def thirst(lo, hi, lat, day):
    """Water a green field gives to the air in a day, mm (Hargreaves: only needs the temperatures and the sun's height)."""
    f = math.radians(max(-66.0, min(66.0, lat)))
    dr, dec = 1 + .033 * math.cos(2 * math.pi * day / 365), .409 * math.sin(2 * math.pi * day / 365 - 1.39)
    ws = math.acos(max(-1, min(1, -math.tan(f) * math.tan(dec))))
    ra = 24 * 60 / math.pi * .082 * dr * (ws * math.sin(f) * math.sin(dec) + math.cos(f) * math.cos(dec) * math.sin(ws))
    return max(0.0, .0023 * .408 * ra * ((lo + hi) / 2 + 17.8) * math.sqrt(max(0.5, hi - lo)))


def icon(s):
    return ("bi-cloud-lightning-rain" if "thunder" in s else "bi-cloud-snow" if "snow" in s or "sleet" in s else "bi-cloud-rain-heavy" if "heavyrain" in s else "bi-cloud-drizzle" if "rain" in s else "bi-cloud-fog" if "fog" in s
            else "bi-sun" if s in ("clearsky", "fair") else "bi-cloud-sun" if s == "partlycloudy" else "bi-cloud")
