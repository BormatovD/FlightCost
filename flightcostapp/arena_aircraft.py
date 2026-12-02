"""Aircraft comparison and annual scenarios on one route in Industry Arena."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import math
import re

from .econ import _airport, great_circle_nm, load_aircraft


MAX_ANNUAL_HOURS = 8784
MAX_ANNUAL_PAX = 1_000_000_000
MAX_ANNUAL_FLIGHTS = 1_000_000_000
FLIGHT_METRICS = ("cost_total", "cost_per_pax", "fuel_kg", "block_h", "cask")
ANNUAL_METRICS = (
    "annual_flights", "annual_block_h", "annual_idle_hours", "annual_pax", "annual_lf", "annual_last_flight_pax",
    "annual_rpk", "annual_ask", "annual_fuel_kg", "annual_revenue_eur", "annual_cost_eur",
    "annual_profit_eur", "annual_margin", "annual_ownership_cost_eur", "annual_cost_items",
    "annual_distribution_rate",
)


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


def _layouts(raw: str, catalog: dict[str, dict], types: list[str]) -> dict[str, str]:
    layouts = {}
    if not raw.strip():
        return layouts
    for pair in raw.split(","):
        code, sep, layout = pair.partition(":")
        code, layout = code.strip().upper(), layout.strip()
        if not sep or not layout or code not in types or code in layouts:
            raise BadRequest("layouts", "нужна одна компоновка на тип в формате КОД:КОМПОНОВКА для выбранных ВС")
        aircraft = catalog[code]
        if layout == "max":
            available = (aircraft.get("seats_max") or 0) > 0
        else:
            available = layout == "*" or any(l["operator"] == layout and l["seats"] > 0 for l in aircraft["layouts"])
        if not available:
            raise BadRequest("layouts", f"у {code} нет компоновки {layout} в справочнике")
        layouts[code] = layout
    return layouts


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


def _annual_inputs(q: dict[str, str]) -> dict:
    mode = q.get("annual_mode", "").strip()
    if mode and mode not in {"hours", "flights", "passengers"}:
        raise BadRequest("annual_mode", "выберите одинаковое число рейсов или пассажиропоток")
    hours, pax, fare, flights, load = None, None, None, None, None
    raw_load = q.get("load_pct", "").strip()
    if mode == "flights" or (mode == "passengers" and raw_load):
        load = _number(raw_load, "load_pct", "загрузка кресел должна быть от 1 до 100 %", 1, 100)
    if mode == "flights":
        message = f"годовое число рейсов должно быть целым числом от 1 до {MAX_ANNUAL_FLIGHTS}"
        flights = _integer(q.get("annual_flights", "").strip(), "annual_flights", message)
        if not 1 <= flights <= MAX_ANNUAL_FLIGHTS:
            raise BadRequest("annual_flights", message)
    elif mode == "passengers":
        message = f"годовой пассажиропоток должен быть целым числом от 1 до {MAX_ANNUAL_PAX}"
        pax = _integer(q.get("annual_pax", "").strip(), "annual_pax", message)
        if not 1 <= pax <= MAX_ANNUAL_PAX:
            raise BadRequest("annual_pax", message)
    else:
        message = f"годовой налёт одного борта должен быть больше 0 и не выше {MAX_ANNUAL_HOURS} блок-часов"
        hours = _number(q.get("annual_hours", ""), "annual_hours", message, 0, MAX_ANNUAL_HOURS)
        if hours <= 0:
            raise BadRequest("annual_hours", message)
    if mode and q.get("fare_eur", "").strip():
        fare = _number(q["fare_eur"], "fare_eur", "тариф должен быть от 0 до 1 000 000 EUR на пассажира",
                       0, 1_000_000)
    return {"annual_mode": mode or "legacy", "annual_hours": hours, "annual_pax": pax,
            "annual_flights": flights, "load_pct": load, "fare_eur": fare,
            "annual_model": "single_aircraft_route" if mode else None,
            "annual_distribution_basis": ("fare" if fare is not None else "break_even") if mode else None,
            "annual_hours_limit": MAX_ANNUAL_HOURS}


def _flight_ok(result: dict) -> bool:
    return (result["status"] == "ok" and
            all(isinstance(result.get(field), (int, float)) and math.isfinite(result[field])
                for field in FLIGHT_METRICS) and result["block_h"] > 0)


def _annual_costs(flights: list[tuple[dict, int]], revenue: float | None) -> dict:
    reference = flights[0][0]
    lease = reference.get("lease_eur_month")
    if not isinstance(lease, (int, float)) or not math.isfinite(lease) or lease < 0:
        return {}
    items = {}
    for result, count in flights:
        for item in result["items"]:
            key = item["item"]
            total = items.setdefault(key, {**item, "eur": 0.0})
            total["eur"] += item["eur"] * count

    # Annual dedicated aircraft: replace the fleet-average allocation per leg
    # with a single 12-month payment at the very same modeled monthly rate.
    items["ownership"]["eur"] = 12 * lease
    # The route engine's distribution line is based on break-even revenue,
    # which equals its total cost. Use that implied commission rate, not a
    # second hard-coded tariff. Scale it using the scenario's own revenue.
    route_distribution = next(item["eur"] for item in reference["items"] if item["item"] == "distribution")
    rate = route_distribution / reference["cost_total"] if reference["cost_total"] > 0 else 0
    if revenue is None:
        base = math.fsum(item["eur"] for key, item in items.items() if key != "distribution")
        revenue_basis = base / (1 - rate) if any(count for _, count in flights) else 0
    else:
        revenue_basis = revenue
    items["distribution"]["eur"] = revenue_basis * rate
    cost = math.fsum(item["eur"] for item in items.values())
    profit = revenue - cost if revenue is not None else None
    return {"annual_cost_eur": cost, "annual_ownership_cost_eur": items["ownership"]["eur"],
            "annual_cost_items": sorted(items.values(), key=lambda item: -item["eur"]),
            "annual_distribution_rate": rate, "annual_profit_eur": profit,
            "annual_margin": profit / revenue if revenue else None}


def _project_year(ctx, code: str, leg: dict, kwargs: dict, reference: dict, annual: dict,
                  price: float | None, distance_km: float) -> dict:
    result = dict.fromkeys(ANNUAL_METRICS)
    pax_per_flight = leg["pax"]
    if pax_per_flight <= 0:
        status = "infeasible" if reference["status"] == "infeasible" else "failed"
        return {**result, "annual_status": status, "annual_why": reference.get("why") or ""}
    remainder = 0
    if annual["annual_mode"] == "passengers":
        full_flights, remainder = divmod(annual["annual_pax"], pax_per_flight)
    elif annual["annual_mode"] == "flights":
        full_flights = annual["annual_flights"]
    elif _flight_ok(reference):
        full_flights = math.floor(math.nextafter(annual["annual_hours"] / reference["block_h"], math.inf))
    else:
        full_flights = 0

    variants = []
    if full_flights or not remainder:
        variants.append((reference, full_flights))
    if remainder:
        partial_leg = {**leg, "pax": remainder}
        variants.append((ctx._compare_type(code, [partial_leg], kwargs), 1))

    for variant, _ in variants:
        if not _flight_ok(variant):
            status = "infeasible" if variant["status"] in {"too_small", "infeasible"} else "failed"
            return {**result, "annual_status": status, "annual_why": variant.get("why") or ""}

    flights = sum(count for _, count in variants)
    flown_hours = math.fsum(variant["block_h"] * count for variant, count in variants)
    result.update(annual_flights=flights, annual_block_h=flown_hours, annual_last_flight_pax=remainder or None)
    if flown_hours > math.nextafter(MAX_ANNUAL_HOURS, math.inf):
        return {**result, "annual_status": "capacity", "annual_why": ""}

    pax = full_flights * pax_per_flight + remainder
    rpk = pax * distance_km
    fare = annual["fare_eur"]
    revenue = fare * pax if fare is not None else None
    budget = annual["annual_hours"]
    seats = variants[0][0]["seats"]
    result.update(annual_status="ok", annual_why="", annual_pax=pax, annual_rpk=rpk,
                  annual_ask=seats * distance_km * flights,
                  annual_lf=pax / (seats * flights) if flights else None,
                  annual_fuel_kg=math.fsum(variant["fuel_kg"] * count for variant, count in variants),
                  annual_idle_hours=max(0, budget - flown_hours) if budget is not None else None,
                  annual_revenue_eur=revenue,
                  annual_rpk_per_million_eur=rpk / price * 1_000_000 if price is not None else None)
    result.update(_annual_costs(variants, revenue))
    return result


def _reference_flight(ctx, code: str, leg: dict, kwargs: dict, annual: dict) -> tuple[dict, dict, int | None]:
    """Use the route model's cabin to turn a seat-load ceiling into whole passengers."""
    load = annual["load_pct"]
    if load is None:
        return leg, ctx._compare_type(code, [leg], kwargs), leg["pax"]
    try:
        with ctx.lock:
            ac = load_aircraft(ctx.store, code, kwargs["as_of"], kwargs.get("operator", "*"))
    except KeyError as exc:
        return {**leg, "pax": 0}, {"icao": code, "status": "failed", "why": str(exc).strip("'")}, None
    except Exception as exc:  # noqa: BLE001
        return {**leg, "pax": 0}, {"icao": code, "status": "failed", "why": f"{type(exc).__name__}: {exc}"}, None
    seats = kwargs.get("seats", ac.seats)
    target = int(Decimal(str(load)) * seats / 100)
    leg = {**leg, "pax": target}
    if not target:
        return leg, {"icao": code, "name": ac.name, "seats": seats,
                     "seats_source": "задано" if "seats" in kwargs else ac.seats_source,
                     "status": "infeasible", "why": "при заданной загрузке на рейс приходится менее одного пассажира"}, target
    reference = ctx._compare_type(code, [leg], kwargs)
    max_pax = reference.get("max_pax")
    if (annual["annual_mode"] == "passengers" and reference["status"] == "infeasible"
            and isinstance(max_pax, int) and 0 < max_pax < target):
        limited_leg = {**leg, "pax": max_pax}
        limited = ctx._compare_type(code, [limited_leg], kwargs)
        if _flight_ok(limited):
            return limited_leg, limited, target
    return leg, reference, target


def _scenario_row(ctx, code: str, leg: dict, kwargs: dict, aircraft: dict, layout: str,
                  price: float | None, annual: dict, distance_km: float) -> dict:
    if layout == "max":
        kwargs = {**kwargs, "seats": int(aircraft["seats_max"])}
    elif layout != "*":
        kwargs = {**kwargs, "operator": layout}
    leg, result, target_pax = _reference_flight(ctx, code, leg, kwargs, annual)
    fields = ("icao", "seats", "seats_source", "status", "why", "limits", "max_pax", "lf",
              "tier", "tier_note", "default_share")
    row = {field: result.get(field) for field in fields}
    row.update(name=result.get("name") or aircraft.get("name") or code,
               layout=layout, layout_name=layout if layout not in {"*", "max"} else None,
               price_eur=price, price_source="manual" if price is not None else None,
               annual_rpk_per_million_eur=None, pax_per_flight=leg["pax"] if target_pax is not None else None,
               target_pax_per_flight=target_pax)
    row.update(dict.fromkeys((*FLIGHT_METRICS, "ask", "rpk")))
    if _flight_ok(result):
        row.update({field: result[field] for field in FLIGHT_METRICS})
        row.update(cost_items=result["items"], ask=row["seats"] * distance_km, rpk=leg["pax"] * distance_km,
                   lease_eur_month=result.get("lease_eur_month"))
    elif row["status"] == "ok":
        row.update(status="failed", why="расчёт не дал корректных показателей рейса")
    if annual["annual_mode"] != "legacy":
        row.update(_project_year(ctx, code, leg, kwargs, result, annual, price, distance_km))
    elif row["status"] == "ok" and price is not None:
        row["annual_rpk_per_million_eur"] = annual["annual_hours"] / row["block_h"] * row["rpk"] / price * 1_000_000
    return row


def compare_aircraft(ctx, q: dict[str, str]) -> dict:
    """Compare single-aircraft schedules and route economics under common assumptions."""
    types = [code.strip().upper() for code in q.get("types", "").split(",")]
    if not 2 <= len(types) <= 4 or not all(types) or len(set(types)) != len(types):
        raise BadRequest("types", "выберите от двух до четырёх разных типов ВС")
    annual = _annual_inputs(q)
    pax = None
    if annual["load_pct"] is None:
        pax_message = "число пассажиров должно быть целым и положительным"
        pax = _integer(q.get("pax", "").strip(), "pax", pax_message)
        if pax <= 0:
            raise BadRequest("pax", pax_message)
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
    layouts = _layouts(q.get("layouts", ""), catalog, types)

    # Around the great-circle leg, the existing fuel model accounts for the ICAO
    # distance correction. Transport work and CASK use the direct airport distance.
    leg = {"o": origin, "d": destination, "pax": pax}
    kwargs = {"as_of": as_of, "month": month, "aircraft_age": age, "_trade": False}
    return {
        "route": {"origin": origin, "destination": destination, "origin_icao": a["icao"],
                  "destination_icao": b["icao"], "distance_km": distance_km, "distance_basis": "great_circle"},
        "pax": pax, **annual, "month": month, "age": age, "as_of": as_of,
        "rows": [_scenario_row(ctx, code, leg, kwargs, catalog[code], layouts.get(code, "*"),
                               prices.get(code), annual, distance_km)
                 for code in types],
    }
