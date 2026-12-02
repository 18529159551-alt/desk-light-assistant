import time

from .rules import Weather


class WeatherClient:
    def __init__(self):
        self.city = ""
        self.location = None
        self.read_at = 0.0
        self.current = None

    def update(self, city):
        import requests  # Deferred to the worker thread; see commands.local_json.

        query = city.strip()
        if not query:
            return None
        if query != self.city:
            self.city, self.location, self.current, self.read_at = query, None, None, 0.0
        now = time.monotonic()
        if self.current and now - self.read_at < 20 * 60:
            return self.current
        if self.location is None:
            result = requests.get("https://geocoding-api.open-meteo.com/v1/search",
                                  params={"name": query, "count": 5, "language": "zh"}, timeout=8)
            result.raise_for_status()
            matches = result.json().get("results", [])
            if not matches:
                raise ValueError("天气服务没有找到城市。可试试城市的英文名或拼音。")
            city_info = matches[0]
            label = " · ".join(dict.fromkeys(city_info.get(key, "") for key in ("name", "admin1", "country")
                                            if city_info.get(key)))
            self.location = (label, city_info["latitude"], city_info["longitude"])
        label, latitude, longitude = self.location
        result = requests.get("https://api.met.no/weatherapi/locationforecast/2.0/compact",
                              params={"lat": f"{latitude:.2f}", "lon": f"{longitude:.2f}"},
                              headers={"User-Agent": "DeskLight/1.0 (local Windows light controller)"}, timeout=8)
        result.raise_for_status()
        current = result.json()["properties"]["timeseries"][0]["data"]
        details = current["instant"]["details"]
        forecast = next((current[period]["summary"] for period in ("next_1_hours", "next_6_hours")
                         if period in current), {})
        symbol = forecast.get("symbol_code", "")
        code = (95 if "thunder" in symbol else 71 if "snow" in symbol or "sleet" in symbol else
                61 if "rain" in symbol else 45 if "fog" in symbol else 0)
        self.current = Weather(label, code, round(details["cloud_area_fraction"]),
                               not symbol.endswith(("_night", "_polartwilight")))
        self.read_at = now
        return self.current
