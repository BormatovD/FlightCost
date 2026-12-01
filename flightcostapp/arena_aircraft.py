"""Aircraft comparison for one scheduled passenger leg on Industry Arena."""

from __future__ import annotations

from datetime import date
import math
import re

from .econ import _airport, great_circle_nm


class BadRequest(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


def _integer(raw: str, field: str, message: str) -> int:
    try:
        if raw.isascii() and raw.isdecimal():
            return int(raw)
    except ValueError:
        pass
    raise BadRequest(field, message)


def _number(raw: str, field: str, message: str, low: float, high: float) -> float:
    try:
        value = float(raw)
    except ValueError:
        raise BadRequest(field, message) from None
    if not low <= value <= high:
        raise BadRequest(field, message)
    return value


def _prices(raw: str, types: list[str]) -> dict[str, float]:
    prices = {}
    if not raw.strip():
        return prices
    for pair in raw.split(","):
        code, sep, amount = pair.rpartition(":")
        code = code.strip().upper()
        if not sep or code not in types or code in prices:
            raise BadRequest("prices", "нужна одна цена на тип в формате КОД:EUR для выбранных ВС")
        prices[code] = _number(amount, "prices", f"цена {code} за один борт должна быть от 0,01 до 1 трлн EUR",
                               0.01, 1_000_000_000_000)
    return prices


def _route_airport(ctx, raw: str, field: str, as_of: str) -> tuple[str, dict]:
    code = raw.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{1,9}", code):
        raise BadRequest(field, "нужен код аэропорта")
    key = ctx.resolve(code)
    try:
        with ctx.lock:
            airport = _airport(ctx.store, key, as_of)
    except KeyError:
        raise BadRequest(field, f"аэропорт {code} отсутствует в справочнике") from None
    if not (-90 <= airport["lat"] <= 90 and -180 <= airport["lon"] <= 180):
        raise ValueError(f"ошибка координат {code} в справочнике аэропортов")
    return key, airport


def _scenario_row(ctx, code: str, legs: list[dict], kwargs: dict, aircraft: dict,
                  price: float | None, hours: float, distance_km: float) -> dict:
    result = ctx._compare_type(code, legs, kwargs)
    fields = ("icao", "seats", "seats_source", "status", "why", "limits", "max_pax", "lf",
              "tier", "tier_note", "default_share")
    row = {field: result.get(field) for field in fields}
    row.update(name=result.get("name") or aircraft.get("name") or code,
               price_eur=price, price_source="manual" if price is not None else None,
               annual_rpk_per_million_eur=None)
    metrics = ("cost_total", "cost_per_pax", "fuel_kg", "block_h", "cask")
    row.update(dict.fromkeys((*metrics, "ask", "rpk")))
    if row["status"] != "ok":
        return row
    if not all(math.isfinite(result[field]) for field in metrics) or result["block_h"] <= 0:
        row.update(status="failed", why="расчёт не дал корректных показателей рейса")
        return row
    row.update({field: result[field] for field in metrics})
    row["cost_items"] = result["items"]
    row["ask"] = row["seats"] * distance_km
    row["rpk"] = legs[0]["pax"] * distance_km
    if price is not None:
        row["annual_rpk_per_million_eur"] = hours / row["block_h"] * row["rpk"] / price * 1_000_000
    return row


def compare_aircraft(ctx, q: dict[str, str]) -> dict:
    """Use equal passenger counts, the route model and a separate capital denominator."""
    types = [code.strip().upper() for code in q.get("types", "").split(",")]
    if not 2 <= len(types) <= 4 or not all(types) or len(set(types)) != len(types):
        raise BadRequest("types", "выберите от двух до четырёх разных типов ВС")
    pax_message = "число пассажиров должно быть целым и положительным"
    pax = _integer(q.get("pax", "").strip(), "pax", pax_message)
    if pax <= 0:
        raise BadRequest("pax", pax_message)
    hour_message = "годовой налёт одного борта должен быть больше 0 и не выше 8784 блок-часов"
    hours = _number(q.get("annual_hours", ""), "annual_hours", hour_message, 0, 8784)
    if hours <= 0:
        raise BadRequest("annual_hours", hour_message)
    prices = _prices(q.get("prices", ""), types)
    month = None
    if q.get("month"):
        month_message = "месяц вылета должен быть целым числом от 1 до 12"
        month = _integer(q["month"].strip(), "month", month_message)
        if not 1 <= month <= 12:
            raise BadRequest("month", month_message)
    age = (_number(q["age"], "age", "возраст ВС для ТОиР должен быть от 0 до 40 лет", 0, 40)
           if q.get("age") else None)

    as_of = date.today().isoformat()
    origin, a = _route_airport(ctx, q.get("origin", ""), "origin", as_of)
    destination, b = _route_airport(ctx, q.get("destination", ""), "destination", as_of)
    distance_km = great_circle_nm(a["lat"], a["lon"], b["lat"], b["lon"]) * 1.852
    if a["icao"] == b["icao"] or distance_km <= 0:
        raise BadRequest("destination", "выберите разные аэропорты вылета и прилёта")

    catalog = {aircraft["icao"]: aircraft for aircraft in ctx.aircraft()
               if aircraft["usable"] and ((aircraft.get("layout_default") or {}).get("seats")
                                          or aircraft.get("seats_typical")
                                          or aircraft.get("seats_max") or 0) > 0}
    unknown = [code for code in types if code not in catalog]
    if unknown:
        raise BadRequest("types", "нет в каталоге расчётных пассажирских ВС: " + ", ".join(unknown))

    # Around the great-circle leg, the existing fuel model accounts for the ICAO
    # distance correction. Transport work and CASK use the direct airport distance.
    legs = [{"o": origin, "d": destination, "pax": pax}]
    kwargs = {"as_of": as_of, "month": month, "aircraft_age": age, "_trade": False}
    return {
        "route": {"origin": origin, "destination": destination, "origin_icao": a["icao"],
                  "destination_icao": b["icao"], "distance_km": distance_km, "distance_basis": "great_circle"},
        "pax": pax, "annual_hours": hours, "month": month, "age": age, "as_of": as_of,
        "rows": [_scenario_row(ctx, code, legs, kwargs, catalog[code], prices.get(code), hours, distance_km)
                 for code in types],
    }
