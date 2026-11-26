"""Free, local check of the SMN/CONAGUA short-range forecast for Cuajimalpa
de Morelos (Ciudad de México) — grounds the menu generator's seasonal/climate
guidance in a real forecast instead of the model's general knowledge or a
bare "consulta este sitio" instruction it had no way to act on (that's what
the prompt used to say before it was dropped — see git history on
menu_generator.py, commit ce5fb83).

Primary source: Open-Meteo (free, no key, up to 16 days ahead) for the exact
menu week. SMN only forecasts ~4 days from *today*, and the menu is usually
generated Thu–Sun for the following Mon–Sun, so on its own it rarely overlaps
a single menu day — it's kept as the fallback.

SMN source: the public JSON endpoint that backs SMN's own municipio-forecast page
(https://smn.conagua.gob.mx/es/pronosticos/pronostico-del-tiempo-por-municipios,
embedded iframe -> controlador/getDataJson2String.php). Undocumented — found
by reading that page's own JS (public/js/main.js) — so it could change or
disappear without notice. Fails soft: any error (network, non-200, unexpected
shape) returns None/"" and the caller falls back to season-only guidance.
"""
from datetime import date, timedelta

import requests

# Spanish weekday names, keyed by date.weekday() (0=lunes) — the system
# locale isn't set to es_MX anywhere in this project, so strftime('%A') comes
# back in English; every other Spanish-language date label in this codebase
# (site_builder.py's _DAY_SHORT, menu_generator.py's day_names) hand-maps for
# the same reason.
_DOW_ES = ['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo']

BASE_URL = "https://smn.conagua.gob.mx/tools/PHP/pronostico_municipios_grafico/controlador/getDataJson2String.php"
# Cuajimalpa de Morelos, Ciudad de México — id_edo/id_mpo from that same
# tool's controlador/datosMunicipios.php municipio list.
ID_EDO = 9
ID_MPO = 4
TIMEOUT_S = 10

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
# Cuajimalpa de Morelos, CDMX.
LAT, LON = 19.357, -99.299

# WMO weather codes (Open-Meteo's weather_code) → short Spanish description.
_WMO_ES = {
    0: "despejado", 1: "mayormente despejado", 2: "parcialmente nublado", 3: "nublado",
    45: "niebla", 48: "niebla",
    51: "llovizna ligera", 53: "llovizna", 55: "llovizna intensa",
    61: "lluvia ligera", 63: "lluvia", 65: "lluvia fuerte",
    66: "lluvia helada", 67: "lluvia helada",
    71: "nieve ligera", 73: "nieve", 75: "nieve fuerte", 77: "aguanieve",
    80: "chubascos ligeros", 81: "chubascos", 82: "chubascos fuertes",
    95: "tormenta", 96: "tormenta con granizo", 99: "tormenta con granizo",
}


def get_week_forecast(week_start: date) -> list[dict] | None:
    """Open-Meteo daily forecast for week_start..week_start+6 as
    [{date, tmax, tmin, probprec, desciel}]. Days beyond Open-Meteo's 16-day
    horizon are simply missing. None on any failure; never raises."""
    week_end = week_start + timedelta(days=6)
    horizon = date.today() + timedelta(days=15)
    end = min(week_end, horizon)
    if end < week_start:
        return None
    try:
        resp = requests.get(
            OPEN_METEO_URL,
            params={
                "latitude": LAT, "longitude": LON,
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
                "timezone": "America/Mexico_City",
                "start_date": week_start.isoformat(), "end_date": end.isoformat(),
            },
            timeout=TIMEOUT_S,
        )
        resp.raise_for_status()
        daily = resp.json()["daily"]
        days = []
        for i, d in enumerate(daily["time"]):
            tmax, tmin = daily["temperature_2m_max"][i], daily["temperature_2m_min"][i]
            if tmax is None or tmin is None:
                continue
            days.append({
                "date": date.fromisoformat(d),
                "tmax": tmax, "tmin": tmin,
                "probprec": daily["precipitation_probability_max"][i] or 0,
                "desciel": _WMO_ES.get(daily["weather_code"][i], ""),
            })
        return days or None
    except Exception:
        return None


def forecast_block_for_week(week_start: date) -> str:
    """Prompt block covering only the menu week's days: Open-Meteo first,
    SMN (filtered to menu days) as fallback. "" when neither has any menu day."""
    week = {week_start + timedelta(days=i) for i in range(7)}
    days, source = get_week_forecast(week_start), "Open-Meteo"
    if not days:
        smn = get_forecast() or []
        today = date.today()
        days = [dict(day, date=today + timedelta(days=i)) for i, day in enumerate(smn)]
        days = [d for d in days if d["date"] in week]
        source = "SMN/CONAGUA"
    if not days:
        return ""
    lines = [
        f"PRONÓSTICO DEL CLIMA PARA LA SEMANA DEL MENÚ — Cuajimalpa de Morelos, CDMX "
        f"(fuente: {source}, consultado {date.today().isoformat()}; cubre {len(days)} de 7 días"
        + ("" if len(days) == 7 else " — los días faltantes siguen la temporada del mes")
        + "):"
    ]
    for day in days:
        try:
            tmax, tmin = float(day["tmax"]), float(day["tmin"])
            prob = float(day.get("probprec", 0) or 0)
        except (KeyError, ValueError, TypeError):
            continue
        d = day["date"]
        cielo = (day.get("desciel") or "").strip()
        lines.append(
            f"- {_DOW_ES[d.weekday()].capitalize()} {d.strftime('%d/%m')}: {tmin:.0f}–{tmax:.0f}°C"
            + (f", {cielo}" if cielo else "")
            + (f", prob. lluvia {prob:.0f}%" if prob else "")
        )
    return "\n".join(lines) if len(lines) > 1 else ""


def get_forecast() -> list[dict] | None:
    """Return SMN's short-range forecast for Cuajimalpa de Morelos as a list
    of daily dicts (tmax/tmin °C, desciel, probprec %, prec mm, ...), one
    entry per day starting today — typically 4 days out. None on any failure;
    never raises."""
    try:
        resp = requests.get(
            BASE_URL,
            params={"edo": ID_EDO, "mun": ID_MPO},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=TIMEOUT_S,
        )
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, list) and data else None
    except Exception:
        return None

