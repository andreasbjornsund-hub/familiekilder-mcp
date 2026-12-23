"""Daily weather from MET Norway (api.met.no). Free, needs a User-Agent."""

from __future__ import annotations

import time
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

_cache: dict = {"at": 0, "data": {}}


def daily(cfg: dict) -> dict:
    """{'2026-12-18': {'symbol': 'cloudy', 'max': 7, 'min': 3, 'rain': 1.2}}"""
    place = cfg.get("weather")
    if not place:
        return {}
    if time.time() - _cache["at"] < 3600 and _cache["data"]:
        return _cache["data"]
    tz = ZoneInfo(cfg["timezone"])
    resp = requests.get(
        "https://api.met.no/weatherapi/locationforecast/2.0/compact",
        params={"lat": round(place["lat"], 3), "lon": round(place["lon"], 3)},
        headers={"User-Agent": "ukeplan/1.0 (private family dashboard)"},
        timeout=20,
    )
    resp.raise_for_status()
    days: dict = defaultdict(lambda: {"temps": [], "rain": 0.0, "symbols": {}})
    for row in resp.json()["properties"]["timeseries"]:
        when = datetime.fromisoformat(row["time"].replace("Z", "+00:00")).astimezone(tz)
        day = days[when.date().isoformat()]
        data = row["data"]
        temp = data["instant"]["details"].get("air_temperature")
        if 7 <= when.hour <= 20 and temp is not None:
            day["temps"].append(temp)
        block = data.get("next_1_hours") or data.get("next_6_hours")
        if block and 7 <= when.hour <= 20:
            day["rain"] += block.get("details", {}).get("precipitation_amount", 0) or 0
            sym = block.get("summary", {}).get("symbol_code")
            if sym:
                # weight midday hours so the day symbol reflects when kids are outside
                day["symbols"][sym] = day["symbols"].get(sym, 0) + (
                    2 if 9 <= when.hour <= 16 else 1
                )
    out = {}
    for key, day in days.items():
        if not day["temps"]:
            continue
        symbol = max(day["symbols"], key=day["symbols"].get) if day["symbols"] else None
        out[key] = {
            "symbol": symbol.split("_")[0] if symbol else None,
            "max": round(max(day["temps"])),
            "min": round(min(day["temps"])),
            "rain": round(day["rain"], 1),
        }
    _cache.update(at=time.time(), data=out)
    return out
