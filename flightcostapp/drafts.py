"""Быстрая приёмка черновиков тарифов агента (решение владельца 09.11.2026).

Агент «тарифы» кладёт черновик в /srv/fca/agent/out, бот пересылает его в
Телеграм и копирует в /srv/fca/master/export/drafts — оттуда его забирает
домой `fca master drafts`. Дома каждый черновик проходит те же две проверки,
что владелец делал руками:

1. парсер `airport_charges` — тот же, что `fca refresh`: схема, отвергнутые
   правила, предупреждения;
2. контрольный оборот A320: рейс из узла того же региона, 148 пассажиров,
   июль — сумма сборов аэропорта против коридора его региона
   (data/charges/_regional.yaml). Вылет за коридор почти всегда — ошибка в
   признаке начисления или в разряде числа.

«Чистый» черновик: парсер принял без отвергнутых правил, оборот в коридоре,
у агента нет сомнений (`doubts` пуст). Чистые принимаются одним ключом
`--accept-clean`, остальные — только поимённо, после просмотра. Решение
принять остаётся за человеком: программа только сужает, что смотреть.

Расчёт оборота идёт по ДОМАШНЕЙ базе без записи в неё: строки черновика
подставляются вместо заведённых строк этого аэропорта через обёртку
хранилища (`DraftStore`), сама база не меняется.
"""

from __future__ import annotations

import dataclasses
from datetime import date
import json
from pathlib import Path

CHECK_AC, CHECK_PAX, CHECK_SEATS, CHECK_MONTH = "A320", 148, 170, 7
# Откуда контрольный рейс: так же, как собирался коридор региона (research/charges-2026-10:
# Россия и СНГ — внутренний рейс из Шереметьева, остальные — из Франкфурта).
HUB = {"north_america": ("KDEN", "KORD"), "russia_cis": ("UUEE", "ULLI")}
DEFAULT_HUB = ("EDDF", "LEMD")


class DraftStore:
    """Читает тариф аэропорта с учётом черновика."""

    def __init__(self, inner, icao: str, facts: list, *, partial: bool = False):
        self._inner, self._icao = inner, icao.upper()
        self._partial = partial
        self._rows = {}
        for f in facts:
            d = dataclasses.asdict(f) if dataclasses.is_dataclass(f) else dict(f)
            if d.get("domain") == "airport_charge":
                self._rows[d["key"]] = d

    def __getattr__(self, name):
        return getattr(self._inner, name)

    @staticmethod
    def _active(row, day: str) -> bool:
        start, end = row.get("valid_from"), row.get("valid_to")
        return (not start or start <= day) and (not end or end > day)

    def get(self, domain, key, as_of=None):
        if domain == "airport_charge" and key.startswith(self._icao + "/"):
            row = self._rows.get(key)
            if row is not None and self._active(row, str(as_of or date.today())):
                return row
            if not self._partial:
                return None
        return self._inner.get(domain, key, as_of)

    def current(self, domain, as_of=None, prefixes=None):
        try:
            out = self._inner.current(domain, as_of, prefixes=prefixes)
        except TypeError:
            out = self._inner.current(domain, as_of)
        if domain != "airport_charge":
            return out
        day = str(as_of or date.today())
        result = dict(out) if self._partial else {
            k: v for k, v in out.items() if not k.startswith(self._icao + "/")}
        for k, row in self._rows.items():
            if prefixes and not any(k.startswith(p) for p in prefixes):
                continue
            if self._active(row, day):
                result[k] = row
        return result


def band_of(icao: str) -> tuple[str, str, float | None, float | None]:
    """(код региона, название, низ, верх) коридора оборота A320, EUR."""
    from .econ import regional_charge_k
    _, code, r = regional_charge_k(icao)
    rng = r.get("range_eur")
    if rng:
        return code, r.get("name", code), float(rng[0]), float(rng[1])
    med = r.get("median_eur")
    if med:
        # Регион без набора тарифов (сверен по отчётам): «в разы» — коридор ×0,5…×2.
        return code, r.get("name", code), med * 0.5, med * 2.0
    return code, r.get("name", code), None, None


def check(blob: bytes, store) -> dict:
    from .parsers import airport_charges
    out: dict = {"icao": None, "verdict": "look", "reasons": []}
    try:
        doc = json.loads(blob)
        out["icao"] = str(doc.get("icao") or "").upper() or None
        doubts = [str(x) for x in (doc.get("doubts") or [])]
    except ValueError as e:
        out.update(verdict="reject", reasons=[f"не JSON: {e}"])
        return out
    out["doubts"] = doubts
    ctx = {"source_id": "airport_charges_tier1", "extracted_by": "drafts", "node": "src_airport_tariff"}
    try:
        facts = airport_charges.parse(blob, ctx)
    except Exception as e:                                         # noqa: BLE001
        out.update(verdict="reject", reasons=[f"парсер отверг: {str(e)[:300]}"])
        return out
    out["facts"] = len(facts)
    # Служебные факты (_cat, _next, _na) не составляют начисляемый тариф.
    # Считаем только правила со значением rate и с описанием в value_text.
    priced = sum(1 for f in facts
                 if getattr(f, "domain", None) == "airport_charge"
                 and getattr(f, "value_text", None)
                 and "/_cat/" not in getattr(f, "key", ""))
    out["priced_rules"] = priced
    rejected = list(ctx.get("rejected") or [])
    out["warnings"] = list(ctx.get("warnings") or [])
    if priced == 0:
        out.update(verdict="reject", reasons=[
            "ноль расчётных правил: найденный документ или служебные факты "
            "не образуют тариф; нельзя принимать как нулевой сбор"
        ])
        if rejected:
            out["reasons"].append(f"отвергнуто правил: {len(rejected)}")
        return out
    if rejected:
        out["reasons"].append(f"отвергнуто правил: {len(rejected)}")
    if doubts:
        out["reasons"].append(f"сомнений агента: {len(doubts)}")
    partial = doc.get("partial", False)
    if partial:
        out["reasons"].append("частичное дополнение тарифа")
    icao = out["icao"]
    code, name, lo, hi = band_of(icao)
    out["region"], out["band"] = name, (lo, hi)
    hubs = HUB.get(code, DEFAULT_HUB)
    orig = hubs[1] if hubs[0] == icao else hubs[0]
    try:
        from . import econ
        preview = DraftStore(store, icao, facts, partial=partial)
        check_on = max(date.today().isoformat(), doc["valid_from"])
        res = econ.route_economics(preview, orig, icao, aircraft=CHECK_AC, as_of=check_on,
                                   load_factor=CHECK_PAX / CHECK_SEATS, seats=CHECK_SEATS, month=CHECK_MONTH)
        lines = {k: v for k, v in (res.charge_lines or {}).items() if k.startswith(icao + "/")}
        estimates = (getattr(res, "charge_estimates", None) or {}).get(icao, {})
        out["turnaround_eur"] = round(sum(lines.values()) + sum(estimates.values())) if lines or estimates else None
        if estimates:
            out["estimated_components_eur"] = estimates
            out["reasons"].append(f"оценены статьи: {', '.join(estimates)}")
        gaps = (getattr(res, "charge_gaps", None) or {}).get(icao, {})
        out["charge_gaps"] = gaps
        if gaps.get("missing_input"):
            out["reasons"].append("не заданы условия расчёта: "
                                  + ", ".join(gaps["missing_input"]))
        if gaps.get("missing_data"):
            out["reasons"].append("нет справочных данных: "
                                  + ", ".join(gaps["missing_data"]))
    except Exception as e:                                         # noqa: BLE001
        out["reasons"].append(f"оборот не посчитан: {type(e).__name__}: {str(e)[:200]}")
        out["turnaround_eur"] = None
    t = out.get("turnaround_eur")
    if t is not None and lo is not None and not (lo <= t <= hi):
        out["reasons"].append(f"оборот {t:,.0f} EUR вне коридора региона {lo:,.0f}–{hi:,.0f}".replace(",", " "))
    if t is None and not any(r.startswith("оборот") for r in out["reasons"]):
        out["reasons"].append("оборот не посчитан")
    out["verdict"] = "clean" if not out["reasons"] else "look"
    return out
