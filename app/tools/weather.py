"""Weather tool — Open-Meteo (§19.2, §25.0: free, no API key needed).

Two calls: geocode the place name to coordinates, then fetch current
conditions for those coordinates. Both are Open-Meteo's own free APIs, no
key required — matches §19.5's "integrate the data, build the tool wrapper".
"""

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.tools.base import SimpleToolSpec, ToolContext, ToolResult

_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# WMO weather interpretation codes (Open-Meteo's documented mapping), the
# common subset — good enough for a spoken one-line summary.
_WEATHER_CODE_TEXT = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "depositing rime fog",
    51: "light drizzle",
    53: "moderate drizzle",
    55: "dense drizzle",
    61: "slight rain",
    63: "moderate rain",
    65: "heavy rain",
    71: "slight snow",
    73: "moderate snow",
    75: "heavy snow",
    80: "slight rain showers",
    81: "moderate rain showers",
    82: "violent rain showers",
    95: "thunderstorm",
    96: "thunderstorm with slight hail",
    99: "thunderstorm with heavy hail",
}


async def _handle(args: dict, context: ToolContext, db: AsyncSession) -> ToolResult:
    location = args.get("location", "").strip()
    if not location:
        return ToolResult(ok=False, data={"error": "missing_location"}, spoken_hint="Which location?")

    async with httpx.AsyncClient(timeout=10.0) as client:
        geo_response = await client.get(_GEOCODE_URL, params={"name": location, "count": 1, "format": "json"})
        if geo_response.status_code != 200:
            return ToolResult(ok=False, data={"error": "geocode_failed"}, spoken_hint="I couldn't look up that place.")

        results = geo_response.json().get("results") or []
        if not results:
            return ToolResult(ok=False, data={"error": "location_not_found"}, spoken_hint=f"I couldn't find {location}.")

        place = results[0]
        forecast_response = await client.get(
            _FORECAST_URL,
            params={
                "latitude": place["latitude"],
                "longitude": place["longitude"],
                "current": "temperature_2m,precipitation,weather_code",
                "timezone": "auto",
            },
        )
        if forecast_response.status_code != 200:
            return ToolResult(ok=False, data={"error": "forecast_failed"}, spoken_hint="I couldn't get the weather.")

    current = forecast_response.json().get("current", {})
    temperature = current.get("temperature_2m")
    precipitation = current.get("precipitation")
    code = current.get("weather_code")
    condition = _WEATHER_CODE_TEXT.get(code, "unknown conditions")

    data = {
        "location": place.get("name", location),
        "country": place.get("country"),
        "temperature_c": temperature,
        "precipitation_mm": precipitation,
        "condition": condition,
        "source": "open-meteo",
    }
    spoken_hint = f"It's {condition} in {data['location']}, {temperature}°C."
    if precipitation is not None and precipitation > 0:
        spoken_hint += f" {precipitation} mm of precipitation right now."

    return ToolResult(ok=True, data=data, spoken_hint=spoken_hint)


WEATHER_TOOL = SimpleToolSpec(
    tool_id="weather",
    description="Get current weather conditions for a place.",
    input_schema={
        "type": "object",
        "properties": {"location": {"type": "string", "description": "City or place name"}},
        "required": ["location"],
    },
    risk_level=0,
    handler=_handle,
)
