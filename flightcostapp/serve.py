"""Локальный сервер: ядро за JSON, один процесс, никакого облака.

ПОЧЕМУ СЕРВЕР, А НЕ ПРЕДГЕНЕРАЦИЯ. Витрина интерактивна: любые два
аэропорта, любой тип, ползунки загрузки и чека. Предгенерировать это
нельзя — и не из-за объёма (пар аэропортов полторы тысячи, это полбеды), а
потому что модель кусочно-нелинейна: минимальные сборы, полосы по массе,
ступени стоянки дают изломы. Интерполяция соврала бы ровно на них, то есть
там, где инструмент и нужен. Из-за тех же изломов `solve` пришлось делать
численным.

ПОЧЕМУ ЭТО НЕ ЗАМЕНЯЕТ `fca explain`. Два артефакта отвечают на разные
вопросы: разбор пересылают и прикладывают к письму, витрину крутят руками.
Статический разбор переживает и машину, и версию проекта; интерактивная
страница без процесса за ней мертва. Пытаться сделать один артефакт обоими
— то же самое, что делать один вид карты и показом, и проверкой.

ЗАМЕР, РАДИ КОТОРОГО ЭТО ВОЗМОЖНО. Первый расчёт 4,95 с — холодные
импорты. Повторные 14 мс, дальний маршрут 61 мс. Живой пересчёт по
ползунку возможен при одном условии: процесс живёт и прогрет. При запуске
процесса на каждый запрос пять секунд платились бы каждый раз.

ТРИ ТРЕБОВАНИЯ К ГРАНИЦЕ, которые легко потерять при переходе:

  происхождение доезжает до JSON. Если конечная точка отдаст голые числа,
  штриховка на столбике исчезнет, а с ней главное отличие продукта;

  «нельзя» — ответ, а не код ошибки (решение 93). FRA–SIN на A320
  возвращается со статусом 200 и разбором предела;

  локально. Хранилище остаётся файлом, страницы открываются без сети.
  Сервер этого не меняет и слушает только петлевой адрес.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import sys
import os
from html import escape as html_escape
import re
import shutil
import threading
import time
import traceback
import sqlite3
import urllib.parse
import zlib
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .passenger_fees import exact_ticket_airports
from .probe import PROBE_PARAM, PROBE_VALUE, is_probe

from . import forecast_site, fx

WEB = Path(__file__).resolve().parent / "web"
ARENA_XLSX_MAX_DECODED_BYTES = 4_000_000
SEO_WEB_ASSETS = {
    "/arena.css": "text/css; charset=utf-8",
    "/arena-comparison.css": "text/css; charset=utf-8",
    "/arena.js": "text/javascript; charset=utf-8",
    "/arena-chart.js": "text/javascript; charset=utf-8",
    "/arena-model.js": "text/javascript; charset=utf-8",
    "/arena-copy.js": "text/javascript; charset=utf-8",
    "/arena-export.js": "text/javascript; charset=utf-8",
    "/arena-export-data.js": "text/javascript; charset=utf-8",
    "/arena-profile.js": "text/javascript; charset=utf-8",
    "/arena-profile.css": "text/css; charset=utf-8",
    "/arena-aircraft.js": "text/javascript; charset=utf-8",
    "/arena-aircraft.css": "text/css; charset=utf-8",
    "/arena-data.json": "application/json; charset=utf-8",
    "/research-catalogue.css": "text/css; charset=utf-8",
    "/research-catalogue.js": "text/javascript; charset=utf-8",
}
FORECAST_OUTPUTS = forecast_site.OUTPUTS
FORECAST_INDEX = forecast_site.INDEX
# Files linked from the local forecast and its review report.
FORECAST_ASSETS = frozenset({
    FORECAST_INDEX,
    *forecast_site.SOURCE_ASSETS.values(),
    "forecast-aircraft-market/200-300/manufacturer-market-grid.csv.gz",
    "forecast-aircraft-market/200-300/requirements.json",
    "forecast-aircraft-market/designer-replay.zip",
    "forecast-aircraft-market/designer_deep.json",
    "forecast-aircraft-market/deep_market.json",
    "forecast-aircraft-market/global_route_priority.csv",
    "forecast-aircraft-market/global_route_reconciliation.csv.gz",
    "forecast-aircraft-market/deep-replay.zip",
    "forecast-market-position/bts-2025.csv",
    "forecast-aircraft-market/designer_method.ru.md",
    "forecast-aircraft-market/route-cash-replay.zip",
    "forecast-direct-world/прямые-маршруты-рейтинг.csv",
    "forecast-direct-world/прямые-маршруты-покрытие.csv",
    "forecast-direct-world/direct-route-replay.zip",
    "forecast-direct-world/preview-cn/прямые-маршруты-рейтинг.csv",
    "forecast-direct-world/preview-cn/прямые-маршруты-покрытие.csv",
    "forecast-final/direct-route-country-diagnostics.csv",
    "forecast-world-networks/countries.csv",
    "forecast-world-networks/hubs.json.gz",
    "forecast-world-networks/market-references.csv.gz",
    "forecast-world-networks/reproduce.ru.txt",
    "forecast-world-networks/Экономика сетей.xlsx",
    # Supporting studies linked by the network map, including the four published pilot scenarios.
    *(f"forecast-network-entry/recalculation/networks/{scenario}/{hub}-{year}.json"
      for scenario in ("movement", "full_seats", "fare_demand", "operable_fare_demand")
      for hub in ("DGAA", "EDDF", "EIDW", "FAOR") for year in (2029, 2031, 2036)),
    *(f"forecast-network-entry/recalculation/{scenario}/schedules/{hub}-2036.json.gz"
      for scenario in ("movement", "full_seats", "fare_demand", "operable_fare_demand")
      for hub in ("DGAA", "EDDF")),
    "forecast-local-fares/quote-public-supplement.json",
    "forecast-network-entry/dub.json",
    "forecast-network-entry/europe-fixed-pnl.json",
    "forecast-network-entry/flight-capacity-check.json",
    "forecast-network-entry/price-and-demand.html",
    "forecast-network-entry/price-sensitivity.json",
    "forecast-network-entry/recalculation/operable_fare_demand/results/DGAA-2036.json",
    "forecast-network-entry/ryanair-pnl.json",
    "forecast-network-entry/Цена и продажи.xlsx",
    "forecast-ticket-premium/international-sales.json",
    "forecast-ticket-premium/local-sources.ru.md",
    "forecast-ticket-premium/panel-results.json",
    "forecast-ticket-premium/previous-boundary.json",
    "forecast-ticket-premium/report-verification.json",
    "forecast-ticket-premium/report.html",
    "forecast-ticket-premium/reproduce.ru.md",
    "forecast-ticket-premium/same-carrier-actuals.json",
    "forecast-ticket-premium/search/flight-capacity-check.json",
    "forecast-ticket-premium/share-changes.png",
    "forecast-ticket-premium/Оплаченные тарифы.xlsx",
    "forecast-regional-shocks/FlightCost-shocks-study.zip",
    "forecast-local-fares/report.html",
    "forecast-local-fares/reproduce.ru.txt",
    "forecast-local-fares/fare-audit.json",
    "forecast-local-fares/fare-audit-replicated.json",
    "forecast-local-fares/fare-audit-indicative.json",
    "forecast-local-fares/search/replicated/flight-capacity-check.json",
    "forecast-local-fares/search/indicative/flight-capacity-check.json",
    "forecast-local-fares/Местные тарифы.xlsx",
    "forecast-final/index.html",
    "forecast-leased-network/report.html",
    "forecast-leased-network/lease-study.zip",
    "forecast-leased-network/Проверка экономики сети.xlsx",
    "forecast-leased-network/Региональные результаты.csv",
    "forecast-leased-network/Экономика страновых сетей.xlsx",
    "forecast-leased-network/Сети по странам.csv",
    "forecast-leased-network/Сети по странам.zip",
    "forecast-final/Сценарий потока и парка.zip",
    "forecast-final/traffic.html",
    "forecast-final/industry.html",
    "forecast-final/route-economics-replay.zip",
    "forecast-final/model-network-replay.zip",
    "forecast-final/network-connection-replay.zip",
    "forecast-final/network-connections-world.zip",
    "forecast-final/model-network-world.zip",
    "forecast-final/regional-fares.ru.md",
    "forecast-final/Подбор расписания.xlsx",
    "forecast-final/Пассажиропоток.xlsx",
    "forecast-final/Экономика маршрута.xlsx",
    "forecast-final/pilot/japan-linear.json",
    "forecast-network-audit/map.ru.html",
    "forecast-network-audit/README.ru.md",
    "forecast-network-audit/airspace/README.ru.md",
    "forecast-network-audit/coverage/README.ru.md",
    "forecast-network-audit/coverage/recovered-economics/README.ru.md",
    "forecast-one-hub-v02/inputs/README.ru.md",
    "forecast-one-hub-v03/README.ru.md",
    "forecast-one-hub-v03/FlightCost-hub-transfers.zip",
    "forecast-one-hub-v03/book/Частота и стыковки.xlsx",
    "forecast-one-hub-v03/check-frequency/README.ru.md",
    "forecast-one-hub-v03/frequency/README.ru.md",
    "forecast-all-regions/FlightCost-regions.ru.xlsx",
    "forecast-all-regions/route-atl-method.ru.txt",
    "forecast-hub-correction/method.ru.txt",
    "forecast-gravity-layer/README.ru.md",
    "forecast-gravity-pilot/README.ru.md",
    "forecast-releases/FlightCost-forecast-v0.1.zip",
    "forecast-releases/FlightCost-forecast-v0.1.zip.sha256",
    "forecast-releases/FlightCost-forecast-v0.2.ru.md",
    "forecast-releases/FlightCost-forecast-v0.2.zip",
    "forecast-releases/FlightCost-map-v0.2-2026-11-21.zip",
    "forecast-route-map/regions.json",
    "forecast-route-ranking/method.ru.txt",
    "forecast-v02-trial/book/Проверка прогноза.xlsx",
    "forecast-v02-trial/common-scale-diagnostic.csv",
    "forecast-v02-trial/decision.csv",
    "forecast-v02-trial/europe/README.md",
    "forecast-v02-trial/lines/forward/README.ru.md",
    "forecast-v02-trial/lines/history_regions/README.ru.md",
    "forecast-v02-trial/lines/history_world/README.ru.md",
    "forecast-v02-trial/oem/README.ru.md",
    "forecast-v02-trial/pooled/README.ru.md",
    "forecast-v02-trial/pooled/summary.csv",
    "forecast-v02-trial/regions/README.ru.md",
    "forecast-v02-trial/regions/largest-five.csv",
    "forecast-v02-trial/regions/regular-service.ru.md",
    "forecast-v02-trial/report.ru.html",
    "forecast-v02-trial/routes/README.ru.md",
    "forecast-v02-trial/routes/cases.csv.gz",
    "forecast-v02-trial/routes/full-observed-market.csv",
    "forecast-v02-trial/routes/subregions.csv",
    "forecast-v02-trial/world/inputs.csv",
    "forecast-v02-trial/world/protocol.ru.txt",
    "world-airline-study/unserved-method.md",
})
# Геометрия — ДАННЫЕ, а не ресурс пакета: лежит рядом с базой,
# собирается рецептом, в репозиторий не идёт (решение 1). Путь объявлен
# в `inventory.py`, потому что витрина данных должна показывать состояние
# того же файла, который отдаёт глобус; второе объявление разошлось бы с
# первым молча (решение 87).
from .inventory import GEO
from .guest import DOC_KINDS, GuestDB, GuestStore, valid_key
from . import seo

try:
    from .econ import COST_RU as _COST_RU
    from .econ import pax_count as _pax_count
except ImportError:            # подписей нет — показываем ключи как есть
    _COST_RU = {}

    def _pax_count(seats, lf):
        return int(seats * lf + 0.5 + 1e-9)


def _jsonable(x):
    if isinstance(x, set):
        return sorted(x)
    if hasattr(x, "__dict__") and not isinstance(x, type):
        return {k: _jsonable(v) for k, v in vars(x).items()}
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if isinstance(x, date):
        return x.isoformat()
    return x


_EUROPE_COUNTRIES = frozenset("AD AL AT BA BE BG BY CH CY CZ DE DK EE ES FI FR GB GR HR HU IE IS IT LI LT LU LV MC MD ME MK MT NL NO PL PT RO RS RU SE SI SK SM TR UA VA XK".split())


def network_pair_hints(rating: dict, airport_rows: list[dict], airport_codes: list[str],
                       base: str | None = None) -> list[dict]:
    """Look up unordered pairs in the published rating rows, retaining their bucket."""
    aliases = {}
    for item in airport_rows:
        icao = str(item.get("icao", "")).upper()
        if not icao:
            continue
        aliases[icao] = icao
        key = str(item.get("key", "")).upper()
        if key:
            aliases[key] = icao
    codes = list(dict.fromkeys(aliases.get(str(code).strip().upper(), str(code).strip().upper())
                               for code in airport_codes if code))
    if base:
        base = aliases.get(base.strip().upper(), base.strip().upper())
        codes = [base, *(code for code in codes if code != base)]
    eu = rating.get("europe", {})
    india = rating.get("india", {})
    eu_rows = eu.get("pairs", [])
    eu_long = eu.get("long_haul", [])
    in_rows = india.get("pairs", [])
    eu_short_idx = {r.get("pair"): r for r in eu_rows}
    eu_long_idx = {r.get("pair"): r for r in eu_long}
    in_idx = {"-".join(sorted(x for x in (r.get("icao") or []) if x)): r
              for r in in_rows if len([x for x in (r.get("icao") or []) if x]) == 2}
    out = []
    for i, first in enumerate(codes[:1] if base else codes):
        for second in codes[i + 1:]:
            key = "-".join(sorted((first, second)))
            candidates = []
            if key in eu_short_idx:
                candidates.append(("europe_short_haul", eu_short_idx[key], len(eu_rows), eu.get("last_month")))
            if key in eu_long_idx:
                candidates.append(("europe_long_haul", eu_long_idx[key], len(eu_long), eu.get("last_month")))
            if key in in_idx:
                candidates.append(("india", in_idx[key], len(in_rows), india.get("last_month")))
            market, row, total, period = candidates[0] if candidates else (None, None, None, None)
            out.append({
                "key": key, "from": first, "to": second, "found": row is not None,
                "market": market, "period": period,
                "rank": row.get("rank") if row else None, "rank_of": total,
                "pax": row.get("pax") if row else None,
                "growth": row.get("growth") if row else None,
                "load_factor": row.get("lf") if row and market in {"europe_short_haul", "europe_long_haul"} else None,
                "slot3": [x for x in row.get("slot3", []) if x in {first, second}] if row else [],
            })
    return out


def _route_revision(result):
    """Tie a download to the displayed inputs, costs and charge coverage."""
    payload = {key: result.get(key) for key in
               ("route", "inputs", "cost", "answer", "charge_lines", "charge_estimates", "charge_gaps")}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def result_json(res) -> dict:
    """Единственный сериализатор `Result`. Им пользуются и CLI, и сервер.

    Не «добавить --json к выводу»: второй формат разойдётся с первым так
    же молча, как разошлись два отпечатка состава. Поля перечислены явно,
    а не через `vars()`, потому что добавленное в модель поле должно
    попадать сюда осознанно — иначе фронт однажды получит величину, о
    которой никто не думал, что она уедет наружу.
    """
    return {
        "route": {"origin": res.origin, "destination": res.destination,
                  "aircraft": res.aircraft, "distance_nm": res.distance_nm,
                  "block_h": res.block_h, "fuel_kg": res.fuel_kg,
                  # Кресла — решение перевозчика, а не свойство типа
                  # (решение 44). Фронт делил на 170, зашитые в двух
                  # местах: CASK у E195 считался на креслах A320.
                  "seats": int(res.inputs.get("seats") or 0),
                  # То же целое, что считало ядро (решение 229): round()
                  # Питона банковский и на 144,5 дал бы 144, а ядро — 145.
                  "pax": _pax_count(res.inputs.get("seats") or 0,
                                    float(res.inputs.get("load_factor") or 0))},
        "answer": {
            "breakeven_fare_eur": res.breakeven_fare_eur,
            "breakeven_lf": res.breakeven_lf,
            "cost_total": sum(res.cost.values()),
            "max_pax": res.max_pax,
            # Решение 93: «нельзя» доходит до интерфейса ответом, а не
            # отсутствием ответа и не кодом ошибки.
            "feasible": res.feasible,
            "feasibility": res.feasibility,
        },
        # Происхождение идёт РЯДОМ с величиной, а не отдельной таблицей:
        # разъехаться они могут только если лежат порознь.
        # Ключ и подпись — разные вещи (решение 27): ключ остаётся
        # английским и годится в идентификатор поля формы, подпись берётся
        # из `COST_RU` в `econ.py`. Свой словарь подписей здесь разошёлся
        # бы с тем так же молча, как два отпечатка состава.
        "cost": [{"item": k, "label": _COST_RU.get(k, k), "eur": v,
                  "prov": res.cost_prov.get(k, "?")}
                 for k, v in sorted(res.cost.items(), key=lambda x: -x[1])],
        "default_share": res.default_share(),
        "override_share": res.override_share(),
        "trace": [{"n": s.n, "group": s.group, "label": s.label,
                   "formula": s.formula, "subst": s.subst, "value": s.value,
                   "unit": s.unit, "prov": s.prov, "node": s.node,
                   "src": s.src,
                   # Адрес факта: по нему открывается сама запись. `None`
                   # означает «шаг не стоит на факте» — это ответ, а не
                   # пробел (решение 67).
                   "ref": s.ref, **({"links": s.links} if s.links else {})} for s in res.trace],
        "charge_lines": res.charge_lines,
        "charge_estimates": res.charge_estimates,
        "ticket_fees": res.ticket_fees,
        # `None` и `{}` здесь значат разное, и сериализатор обязан это
        # сохранить: «не считалось» против «считалось, пропусков нет».
        "charge_gaps": res.charge_gaps,
        "caveats": res.caveats,
        "warnings": list(res.warnings),
        "degraded": res.degraded,
        "sources": list(res.sources),
        "currencies_seen": sorted(res.currencies_seen or []),
        "inputs": _jsonable(res.inputs),
        "trade": _jsonable(res.trade),
    }


class _Handler(BaseHTTPRequestHandler):
    server_version = "fca"

    @staticmethod
    def _icons(body: bytes, ctype: str) -> bytes:
        """Значок в каждую страницу: витрина, данные, карта, отчёт и Impressum
        собираются разными путями, и у части из них значка не было — Safari
        тогда ставил букву «F»."""
        if ctype.startswith("text/html") and b'rel="icon"' not in body and b"</head>" in body:
            body = body.replace(b"</head>", seo.ICON_LINKS.encode() + b"</head>", 1)
        return body

    def _send(self, code: int, body: bytes, ctype: str, *, headers=()) -> None:
        body = self._icons(body, ctype)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _client_ip(self) -> str:
        # За обратным прокси адрес клиента — в X-Forwarded-For; доверяем
        # ему, потому что витрина слушает только петлю, и заголовок ставит
        # наш же Caddy.
        fwd = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        return fwd or self.client_address[0]

    def _json(self, obj, code: int = 200, *, headers=()) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False,
                                    default=str).encode("utf-8"),
                   "application/json; charset=utf-8", headers=headers)

    def _public(self, body: bytes, ctype: str, code: int = 200, revalidate: bool = False) -> None:
        """Страница для поисковика: кэш на час вместо no-store.

        `revalidate` — для страниц, которые меняются без перезапуска сервера
        (исследования: пересобрали статью или добавили перевод): браузер
        переспрашивает каждый раз, а по ETag получает 304 без тела. Иначе
        час после правки человек видел старую версию."""
        import hashlib
        body = self._icons(body, ctype)
        tag = '"' + hashlib.sha1(body).hexdigest()[:20] + '"'
        if revalidate and code == 200 and self.headers.get("If-None-Match") == tag:
            self.send_response(304)
            self.send_header("ETag", tag)
            self.end_headers()
            return
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "public, max-age=0, must-revalidate" if revalidate
                         else "public, max-age=3600")
        if revalidate:
            self.send_header("ETag", tag)
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, to: str, code: int = 301) -> None:
        self.send_response(code)
        self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _pref_lang(self) -> str:
        """Язык для перехода с адреса без языка: первый из Accept-Language, иначе en."""
        for part in (self.headers.get("Accept-Language") or "").split(","):
            lg = part.strip()[:2].lower()
            if lg in seo.LANGS:
                return lg
        return "en"

    @staticmethod
    def _calc_query(query: str) -> bool:
        """Адрес с параметрами расчёта: такие ссылки ведут прямо в калькулятор."""
        q = urllib.parse.parse_qs(query or "")
        return any(k in q for k in ("o", "d", "ac", "mode", "origin", "destination"))

    def _forecast_asset(self, relative: str, *, site_lang: str | None = None,
                        indexable: bool = False) -> None:
        root = FORECAST_OUTPUTS.resolve()
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        original = root / relative
        web_name = (forecast_site.WEB_INDEX if site_lang and relative == forecast_site.INDEX else
                    forecast_site.WEB_NETWORK if relative == forecast_site.NETWORK and
                    query.get("download") != ["1"] else None)
        chunk_name = forecast_site.WEB_CHUNK.fullmatch(relative)
        overlay = forecast_site.overlay_assets(root) if web_name or chunk_name else frozenset()
        candidate = root / web_name if web_name in overlay else None
        web_page = candidate is not None and candidate.resolve() == candidate and candidate.is_file()
        asset = candidate if web_page else original
        web_chunk = bool(chunk_name) and relative in overlay
        map_chunk = forecast_site.MAP_CHUNK.fullmatch(relative)
        allowed = relative in FORECAST_ASSETS or web_chunk or map_chunk
        if not allowed or asset.resolve() != asset or not asset.is_file():
            self._send(404, b"Preview asset not found", "text/plain; charset=utf-8")
            return
        if web_page or web_chunk or map_chunk:
            stat = asset.stat()
            if web_page:
                default_page = (site_lang is not None and asset == forecast_site.OUTPUTS / forecast_site.WEB_INDEX
                                and all(key == PROBE_PARAM or key.startswith("utm_") for key in query))
                search = forecast_site.search_edition(indexable and default_page)
                workbook = None
                if site_lang and relative == FORECAST_INDEX:
                    workbook = forecast_site.workbook_link(site_lang, probe=PROBE_VALUE in query.get(PROBE_PARAM, ()))
                try:
                    body, etag = forecast_site.web_page(asset, site_lang, forecast_site._version(asset), search, workbook)
                except (OSError, ValueError):
                    if site_lang is None:
                        raise
                    return self._forecast_report(original, site_lang)
                ctype = "text/html; charset=utf-8"
                caching = "public, no-cache"
            else:
                body = None
                etag = '"' + (asset.name.split(".")[0] if web_chunk else asset.name.split(".")[-2]) + '"'
                ctype = "application/gzip" if web_chunk else "application/javascript; charset=utf-8"
                caching = "public, max-age=31536000, immutable"
            matched = forecast_site.matches_etag(self.headers.get("If-None-Match", ""), etag)
            self.send_response(304 if matched else 200)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", caching)
            if not matched:
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body) if body is not None else stat.st_size))
            self.end_headers()
            if not matched and self.command != "HEAD":
                if body is not None:
                    self.wfile.write(body)
                else:
                    with asset.open("rb") as source:
                        shutil.copyfileobj(source, self.wfile, length=256 * 1024)
            return
        if asset.suffix == ".html":
            return self._forecast_report(asset, site_lang)
        if asset.suffix in {".md", ".txt", ".sha256"}:
            ctype = "text/plain; charset=utf-8"
        elif asset.name.endswith((".csv.gz", ".json.gz")):
            ctype = "application/gzip"
        else:
            ctype = mimetypes.guess_type(asset.name)[0] or "application/octet-stream"
        if asset.stat().st_size < 1024 * 1024:
            self._send(200, asset.read_bytes(), ctype)
            return
        # The downloadable research archives can be hundreds of megabytes.
        with asset.open("rb") as source:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(os.fstat(source.fileno()).st_size))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if self.command != "HEAD":
                shutil.copyfileobj(source, self.wfile, length=256 * 1024)

    def _forecast_report(self, asset: Path, lang: str | None) -> None:
        try:
            if asset.resolve() != asset:
                raise OSError("Forecast report is not a regular release asset")
            body = asset.read_bytes()
            if lang:
                body = forecast_site.site_page(body, lang)
        except (OSError, ValueError):
            self._send(503, b"Forecast report could not be loaded", "text/plain; charset=utf-8")
        else:
            self._send(200, forecast_site.noindex_page(body), "text/html; charset=utf-8")

    def _seo(self, u) -> bool:
        """Языковые адреса и служебные файлы. True — ответ отправлен."""
        ctx = self.server.ctx
        local_preview = (not ctx.public
                         and self.server.server_address[0] in ("127.0.0.1", "::1")
                         and self.client_address[0] in ("127.0.0.1", "::1")
                         and not any(self.headers.get(k) for k in ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host"))
                         and urllib.parse.urlsplit("//" + self.headers.get("Host", "")).hostname in ("127.0.0.1", "localhost", "::1"))
        forecast_site.local_review.set(local_preview)
        # These three public source tables/notes are packaged with the release.
        source_asset = forecast_site.SOURCE_ASSETS.get(u.path)
        if source_asset and (local_preview or forecast_site.forecast_available()):
            self._forecast_asset(source_asset)
            return True
        if u.path.startswith("/outputs/") and (local_preview or forecast_site.forecast_available()):
            self._forecast_asset(urllib.parse.unquote(u.path.removeprefix("/outputs/")))
            return True
        if u.path == "/robots.txt":
            self._public(seo.robots().encode(), "text/plain; charset=utf-8")
            return True
        if u.path == f"/{seo.INDEXNOW_KEY}.txt":
            self._public(seo.INDEXNOW_KEY.encode(), "text/plain; charset=utf-8")
            return True
        if u.path == "/flightcost-embed.nomodule.js":
            # A normal script, not an ES module. Served only from our own package.
            self._public((WEB / "flightcost-embed.nomodule.js").read_bytes(),
                         "application/javascript; charset=utf-8")
            return True
        if u.path in ("/flightcost-aircraft-designer.js", "/aircraft-preview.js"):
            self._public((WEB / u.path[1:]).read_bytes(),
                         "application/javascript; charset=utf-8")
            return True
        if u.path in forecast_site.MAP_ASSETS:
            asset = WEB / u.path[1:]
            if forecast_site.forecast_map_available() and asset.is_file() and asset.resolve() == asset:
                self._public(asset.read_bytes(), forecast_site.MAP_ASSETS[u.path], revalidate=True)
            else:
                self._send(404, b"", "text/plain; charset=utf-8")
            return True
        if re.fullmatch(r"/airline-emblems/(?:[a-z0-9-]+\.svg|manifest\.json)", u.path):
            emblem = WEB / u.path.lstrip("/")
            if emblem.is_file():
                self._public(emblem.read_bytes(), "image/svg+xml" if emblem.suffix == ".svg" else "application/json",
                             revalidate=emblem.suffix == ".json")
            else:
                self._send(404, b"", "text/plain")
            return True
        if re.fullmatch(r"/aircraft-previews/[a-z0-9-]+--[a-z0-9-]+\.webp", u.path):
            poster = WEB / u.path[1:]
            if poster.is_file():
                self._public(poster.read_bytes(), "image/webp")
            else:
                self._send(404, b"", "image/webp")
            return True
        if u.path in ("/sitemap.xml", "/llms.txt"):
            types = ctx.seo_types()
            if u.path == "/sitemap.xml":
                self._public(seo.sitemap(types, public=ctx.public).encode(),
                             "application/xml; charset=utf-8", revalidate=True)
            else:
                self._public(seo.llms(types).encode(), "text/plain; charset=utf-8")
            return True
        # Значок — в трёх видах: SVG понимают Chrome и Firefox, Safari его не
        # берёт и спрашивает /favicon.ico или PNG; iOS на главный экран —
        # apple-touch-icon. Без ICO вкладка Safari показывала букву «F».
        ICONS = {"/og.png": "image/png", "/favicon.svg": "image/svg+xml",
                 "/favicon.ico": "image/x-icon", "/favicon-32.png": "image/png",
                 "/apple-touch-icon.png": "image/png", "/apple-touch-icon-precomposed.png": "image/png"}
        if u.path in ICONS:
            f = WEB / u.path.lstrip("/").replace("-precomposed", "")
            if not f.is_file():
                return False
            self._public(f.read_bytes(), ICONS[u.path])
            return True
        if u.path == "/research/feed.xml":
            from .research import feed
            self._public(feed().encode("utf-8"), "application/atom+xml; charset=utf-8")
            return True
        if u.path.startswith("/research/assets/"):
            from .research import asset_file
            slug, _, filename = u.path[len("/research/assets/"):].partition("/")
            asset = asset_file(slug, filename)
            if asset is None:
                self._send(404, b"", "text/plain")
            else:
                path, content_type = asset
                self._public(path.read_bytes(), content_type, revalidate=True)
            return True
        if u.path in SEO_WEB_ASSETS:
            self._public((WEB / u.path[1:]).read_bytes(), SEO_WEB_ASSETS[u.path], revalidate=True)
            return True
        if u.path in ("/about", "/types", "/calc", seo.NETWORK_PATH, "/arena", "/research",
                      "/monitor", "/forecast", forecast_site.MAP_PATH):
            self._redirect(f"/{self._pref_lang()}{u.path}" + (f"?{u.query}" if u.query else ""), 302)
            return True
        if u.path.startswith("/arena/"):
            from .arena_seo import PATHS
            path = u.path.removesuffix("/")
            if path in PATHS:
                self._redirect(f"/{self._pref_lang()}{path}" + (f"?{u.query}" if u.query else ""), 302)
                return True
        m = seo.LANG_PATH.match(u.path)
        if not m:
            return False
        lang, tail = m.group(1), m.group(2) or ""
        if tail == "":
            self._redirect(f"/{lang}/" + (f"?{u.query}" if u.query else ""))
            return True
        html_t = "text/html; charset=utf-8"
        if tail == "/":
            if self._calc_query(u.query):              # старые ссылки /ru/?ac=… — в калькулятор
                self._redirect(f"/{lang}/calc?{u.query}")
                return True
            self._public(seo.landing(lang, ctx.seo_sample()).encode("utf-8"), html_t)
            return True
        if tail == "/arena/":
            self._redirect(f"/{lang}/arena" + (f"?{u.query}" if u.query else ""))
            return True
        if tail == "/arena":
            from .arena import page
            probe = PROBE_VALUE in urllib.parse.parse_qs(u.query).get(PROBE_PARAM, ())
            self._public(page(lang, probe=probe).encode("utf-8"), html_t, revalidate=True)
            return True
        if tail.startswith("/arena/"):
            from .arena_seo import PATHS, page
            path = tail.removesuffix("/")
            if path not in PATHS:
                self._send(404, b"Not found", "text/plain; charset=utf-8")
            elif tail != path:
                self._redirect(f"/{lang}{path}" + (f"?{u.query}" if u.query else ""))
            else:
                probe = PROBE_VALUE in urllib.parse.parse_qs(u.query).get(PROBE_PARAM, ())
                self._public(page(lang, path.rsplit("/", 1)[-1], probe=probe).encode("utf-8"), html_t, revalidate=True)
            return True
        if tail in ("/forecast", "/forecast/"):
            if forecast_site.forecast_available():
                self._forecast_asset(FORECAST_INDEX, site_lang=lang, indexable=ctx.public)
            else:
                self._send(404, b"Forecast edition is not installed", "text/plain; charset=utf-8")
            return True
        guide_book = re.fullmatch(rf"/research/{seo.NETWORK_GUIDE}/plan-([12])\.xlsx", tail)
        if guide_book:
            from . import network_guide_xlsx, research
            article = research.find(seo.NETWORK_GUIDE)
            if not article or article.get("planned_release") or lang not in article["langs"]:
                self._send(404, b"", "text/plain")
                return True
            plan = int(guide_book[1])
            sheet_lang = "ru" if lang == "ru" else "en"
            name = f"FlightCost-FRA-A320-plan-{plan}-{sheet_lang}.xlsx"
            self._send(200, network_guide_xlsx.build(plan, sheet_lang), network_guide_xlsx.CONTENT_TYPE,
                       headers=(("Content-Disposition", f'attachment; filename="{name}"'),
                                ("X-Robots-Tag", "noindex")))
            return True
        if tail == forecast_site.WORKBOOK_PATH:
            from .forecast_xlsx import CONTENT_TYPE, build_xlsx

            workbook = forecast_site.workbook_edition()
            if workbook is None:
                self._send(404, b"Forecast dataset is not available", "text/plain; charset=utf-8")
            else:
                demand, routes = workbook
                source = f"{seo.site()}/{lang}/forecast#scenario-methods"
                name = f"flightcost-passenger-forecast-{demand.issued}-{lang}.xlsx"
                self._send(200, build_xlsx(demand, routes, lang, source), CONTENT_TYPE, headers=(
                    ("Content-Disposition", f'attachment; filename="{name}"'),
                    ("X-Robots-Tag", "noindex"),
                ))
            return True
        if tail in (forecast_site.MAP_PATH, forecast_site.MAP_PATH + "/"):
            if not forecast_site.forecast_map_available():
                self._send(404, b"Forecast map is not available", "text/plain; charset=utf-8")
                return True
            probe = PROBE_VALUE in urllib.parse.parse_qs(u.query).get(PROBE_PARAM, ())
            try:
                page = forecast_site.forecast_map_page(lang, probe=probe)
            except (OSError, ValueError, KeyError, EOFError):
                self._send(503, b"Forecast model could not be loaded", "text/plain; charset=utf-8")
            else:
                self._public(page, html_t, revalidate=True)
            return True
        if tail in ("/calc", "/calc/"):
            page = seo.calc_page(lang, _page().decode("utf-8"), probe=is_probe(u.query))
            self._send(200, page.encode("utf-8"), html_t)
            return True
        if tail.startswith(seo.ROUTES_PATH + "/"):
            from .route_pages import CASES, page
            path = tail.removesuffix("/")
            slug = path.removeprefix(seo.ROUTES_PATH + "/")
            if slug not in CASES:
                self._send(404, b"Not found", "text/plain; charset=utf-8")
            elif tail != path:
                self._redirect(f"/{lang}{path}" + (f"?{u.query}" if u.query else ""))
            else:
                query = urllib.parse.parse_qs(u.query)
                currency = query.get("cur", ("",))[0]
                probe = PROBE_VALUE in query.get(PROBE_PARAM, ())
                self._public(page(lang, slug, currency, probe=probe).encode("utf-8"), html_t, revalidate=True)
            return True
        if tail == seo.NETWORK_PATH + "/":
            self._redirect(f"/{lang}{seo.NETWORK_PATH}" + (f"?{u.query}" if u.query else ""))
            return True
        if tail == seo.NETWORK_PATH:
            from .network_page import page
            self._public(page(lang, probe=is_probe(u.query)).encode("utf-8"), html_t)
            return True
        if tail in ("/about", "/about/"):
            email = _legal_values().get("email")
            self._public(seo.about_page(lang, email=email).encode("utf-8"), html_t)
            return True
        if tail in ("/types", "/types/"):
            self._public(seo.types_index(lang, ctx.seo_types()).encode("utf-8"), html_t)
            return True
        if tail in ("/monitor", "/monitor/"):
            from . import monitor
            tab = "series" if "tab=series" in (u.query or "") else "plan"
            try:
                plan = monitor.load_plan()
            except (OSError, ValueError) as e:              # план битый — страница говорит, а не молчит
                print(f"monitor: {e}", file=sys.stderr)
                plan = []
            data = ctx.monitor_data() if tab == "series" else None
            self._public(monitor.page(lang, plan, data, tab, os.environ.get("FCA_BOT_URL", "https://t.me/flightcost_bot")).encode("utf-8"),
                         html_t, revalidate=True)
            return True
        if tail in ("/research", "/research/"):
            from .research import index_page
            self._public(index_page(lang).encode("utf-8"), html_t, revalidate=True)
            return True
        mr = re.match(r"^/research/([a-z0-9-]{1,61})/?$", tail)
        if mr:
            from .research import find, report_page
            it = find(mr.group(1))
            if it is not None:
                markets = []
                if it.get("show_current_leases"):
                    from . import prices
                    types = {t["icao"]: t for t in ctx.seo_types()}
                    for icao in prices.lease_types():
                        market = ctx.current_lease(icao)
                        if market:
                            name = seo.name_of(types.get(icao, {"icao": icao}), lang)
                            markets.append((name, market))
                self._public(report_page(lang, it, lease_markets=markets).encode("utf-8"), html_t, revalidate=True)
                return True
        # Full-page 3D workbench: non-indexed, off by default and isolated
        # from the canonical type card and its legacy edit form.
        md = re.fullmatch(r"/type/([A-Za-z0-9]{2,4})/3d/?", tail)
        if md and os.environ.get("FCA_AIRCRAFT_DESIGNER", "0") == "1":
            icao = md.group(1).upper()
            if md.group(1) != icao or tail.endswith("/"):
                self._redirect(f"/{lang}/type/{icao}/3d" + (f"?{u.query}" if u.query else ""))
                return True
            types = ctx.seo_types()
            entry = next((x for x in seo.public_types(types) if x["icao"] == icao and x.get("usable")), None)
            if entry is not None:
                from . import aircraft_designer as ad
                options = ad.choices(icao)
                if options:
                    info = ctx.aircraft_type({"icao": icao})
                    _, default_choice, _ = seo.designer_choices(icao, info)
                    parsed = urllib.parse.parse_qs(u.query, keep_blank_values=True)
                    raw_choice = parsed.get("choice", [str(default_choice)])
                    if len(raw_choice) == 1 and re.fullmatch(r"[0-9]{1,3}", raw_choice[0]):
                        selected = int(raw_choice[0])
                        if 0 <= selected < len(options):
                            cls = seo.cls_of(entry)
                            route_nm = None
                            from .designer_route import ROUTE_MODELS
                            choice = options[selected]
                            variant = (icao, choice["aircraftId"], choice["engine"])
                            if variant in ROUTE_MODELS and seo.ROUTES[cls] == ("EDDF", "LEBL"):
                                from .econ import great_circle_nm
                                from .fuel import icao_distance_nm
                                ends = {ap["icao"]: ap for ap in ctx.airports()
                                        if ap["icao"] in seo.ROUTES[cls] and ap["lat"] is not None}
                                if len(ends) == 2:
                                    a, b = (ends[code] for code in seo.ROUTES[cls])
                                    route_nm = icao_distance_nm(great_circle_nm(a["lat"], a["lon"], b["lat"], b["lon"]))[0]
                            designer_origin = None if ctx.public else os.environ.get("FCA_DESIGNER_ORIGIN")
                            page = seo.designer_page(lang, icao, info, entry, cls, selected, route_nm, designer_origin)
                            self._send(200, page.encode("utf-8"), html_t)
                            return True
            self._send(404, seo.not_found(lang).encode("utf-8"), html_t)
            return True
        mt = re.match(r"^/type/([A-Za-z0-9]{2,4})/?$", tail)
        if mt:
            icao = mt.group(1).upper()
            if mt.group(1) != icao:
                self._redirect(f"/{lang}/type/{icao}")
                return True
            types = ctx.seo_types()
            entry = next((x for x in seo.public_types(types) if x["icao"] == icao), None)
            if entry is not None:
                info = ctx.aircraft_type({"icao": icao})
                econ = ctx.seo_econ(seo.cls_of(entry)) if entry.get("usable") else None
                enabled = os.environ.get("FCA_AIRCRAFT_DESIGNER", "0") == "1"
                origin = None if ctx.public else os.environ.get("FCA_DESIGNER_ORIGIN")
                self._public(seo.type_page(lang, info, entry, types, econ, designer_enabled=enabled,
                                           designer_origin=origin, lease_market=ctx.current_lease(icao),
                                           probe=is_probe(u.query)).encode("utf-8"), html_t, revalidate=True)
                return True
        self._send(404, seo.not_found(lang).encode("utf-8"), html_t)
        return True

    def log_message(self, fmt, *args):        # тише: страница делает много запросов
        if "200" not in (fmt % args):
            super().log_message(fmt, *args)

    # ── рабочее место гостя (решение 148) ──────────────────────────────
    COOKIE = "fca_ws"

    def _ws_key(self) -> str | None:
        """Ключ места из cookie. Валидность — по форме; существование
        проверяет `GuestDB.touch`."""
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == self.COOKIE and valid_key(v):
                return v.strip().lower()
        return None

    def _cookie(self, key: str | None) -> str:
        """Set-Cookie: год жизни, только свой сайт. Скрипту страницы cookie
        видна нарочно: ссылку на место надо показывать и после создания,
        а сервер её не хранит — только хеш. `Secure` — на домене;
        локальная витрина ходит по http. Политика конфиденциальности
        называет эти же сроки и флаги — меняете здесь, меняйте там."""
        base = f"{self.COOKIE}={key or ''}; Path=/; SameSite=Lax"
        if key is None:
            base += "; Max-Age=0"
        else:
            base += "; Max-Age=31536000"
        if self.server.ctx.public:
            base += "; Secure"
        return base

    def _ctx(self):
        """Контекст запроса: общий — или с наложенным слоем гостя."""
        return self.server.ctx.for_request(self._ws_key())

    def _json_cookie(self, obj, cookie: str, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):                                    # noqa: N802
        """Запись — только своих типов ВС, и только через тот же парсер и
        гейт, что у файла в каталоге. У владельца сервер пишет файл сам:
        каталог остаётся источником (решение 1), база — производной от
        него. У гостя то же разбор ложится в его слой (решение 148).
        """
        u = urllib.parse.urlparse(self.path)
        arena_export = u.path == "/api/arena.xlsx"
        try:
            if arena_export:
                if self.headers.get_content_type() != "application/json":
                    return self._json({"error": "JSON required"}, 415)
                if not self.server.ctx.allow(self._client_ip()):
                    return self._json({"error": "Too many calculation or export requests"}, 429)
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0:
                return self._json({"error": "Invalid content length"}, 400)
            if n > 1_000_000:
                return self._json({"error": "тело запроса больше 1 МБ"}, 413)
            request = self.rfile.read(n)
            if arena_export:
                if len(request) != n:
                    return self._json({"error": "Incomplete request body"}, 400)
                return self._arena_xlsx(request)
            body = json.loads(request or b"{}")
            ctx = self._ctx()
            if u.path in ("/api/network", "/api/netcompare", "/api/netpick"):
                if self.headers.get_content_type() != "application/json":
                    return self._json({"error": "JSON required"}, 415)
                if not isinstance(body, dict) or any(not isinstance(v, str) for v in body.values()):
                    return self._json({"error": "Parameters must be strings"}, 400)
                if u.path == "/api/netpick":
                    try:
                        return self._json(ctx.picker.request(ctx, body, self._client_ip()))
                    except (ValueError, KeyError) as exc:
                        return self._json({"error": str(exc)}, 400)
                calculate = ctx.network if u.path == "/api/network" else ctx.net_compare
                return self._json(calculate(body, ip=self._client_ip()))
            if u.path == "/api/aircraft/designer-save":
                # Feature-flagged; never alter the legacy save endpoint.
                if os.environ.get("FCA_AIRCRAFT_DESIGNER", "0") != "1":
                    return self._json({"error": "3D integration disabled"}, 404)
                origin = self.headers.get("Origin") or ""
                local = "http://" + (self.headers.get("Host") or "")
                expected = seo.site() if self.server.ctx.public else local
                if origin != expected:
                    return self._json({"error": "Wrong request origin"}, 403)
                if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
                    return self._json({"error": "JSON required"}, 415)
                try:
                    result = ctx.aircraft_designer_save(body)
                except (ValueError, TypeError, KeyError) as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._json(result, 200 if result.get("ok") else 400)
            if u.path == "/api/aircraft/save":
                return self._json(ctx.aircraft_save(body))
            if u.path == "/api/aircraft/delete":
                return self._json(ctx.aircraft_delete(body))
            if u.path.startswith("/api/ws"):
                return self._ws_post(u.path, body, ctx)
            return self._send(404, b"not found", "text/plain")
        except Exception as exc:                          # noqa: BLE001
            if arena_export:
                if isinstance(exc, (ValueError, RecursionError)):
                    return self._json({"error": "Invalid JSON request"}, 400)
                self.log_error("Arena workbook could not be generated: %s", type(exc).__name__)
                return self._json({"error": "Workbook generation failed"}, 500)
            return self._json({"error": f"{type(exc).__name__}: {exc}",
                               "trace": traceback.format_exc()}, 400)

    def _arena_xlsx(self, request: bytes) -> None:
        from .arena_xlsx import CONTENT_TYPE, InvalidExport, build_xlsx

        encoding = self.headers.get("Content-Encoding", "").strip().lower()
        if encoding == "gzip":
            decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
            try:
                request = decoder.decompress(request, ARENA_XLSX_MAX_DECODED_BYTES + 1)
            except zlib.error:
                return self._json({"error": "Invalid gzip request"}, 400)
            if len(request) > ARENA_XLSX_MAX_DECODED_BYTES:
                return self._json({"error": "Export request exceeds 4 MB after decompression"}, 413)
            if not decoder.eof or decoder.unused_data:
                return self._json({"error": "Invalid gzip request"}, 400)
        elif encoding not in ("", "identity"):
            return self._json({"error": "Unsupported content encoding"}, 415)

        try:
            name, xlsx = build_xlsx(json.loads(request))
        except InvalidExport as exc:
            return self._json({"error": str(exc)}, 400)
        return self._send(200, xlsx, CONTENT_TYPE, headers=(
            ("Content-Disposition", f'attachment; filename="{name}"'),
        ))

    def _ws_post(self, path: str, body: dict, ctx):
        gdb = self.server.ctx.gdb
        if gdb is None:
            return self._json({"error": "рабочие места на этой витрине выключены"}, 404)
        if path == "/api/ws/new":
            try:
                key = gdb.create(self._client_ip())
            except PermissionError as exc:
                return self._json({"error": str(exc)}, 429)
            w = gdb.touch(key)
            return self._json_cookie({"ok": True, "key": key, **gdb.info(w)},
                                     self._cookie(key))
        if path == "/api/ws/open":
            # Вход по ссылке /w#<ключ>: ключ приходит телом POST, а не
            # адресом — в журналах запросов (Caddy, витрина) его нет.
            key = str(body.get("key") or "").strip().lower()
            w = gdb.touch(key) if valid_key(key) else None
            if w is None:
                return self._json({"error": "такого места нет: ссылка устарела, место "
                                            "удалено или не открывалось больше года",
                                   "code": "missing"}, 404)
            return self._json_cookie({"ok": True, **gdb.info(w)}, self._cookie(key))
        if path == "/api/ws/forget":
            return self._json_cookie({"ok": True}, self._cookie(None))
        if not ctx.ws:
            return self._json({"error": "нет рабочего места: откройте ссылку или "
                                        "создайте место"}, 404)
        if path == "/api/ws/rotate":
            key = gdb.rotate(ctx.ws)
            return self._json_cookie({"ok": True, "key": key}, self._cookie(key))
        if path == "/api/ws/delete":
            gdb.delete(ctx.ws)
            return self._json_cookie({"ok": True}, self._cookie(None))
        if path == "/api/ws/import":
            st = gdb.import_(ctx.ws, body.get("data") or body,
                             merge=bool(body.get("merge", True)))
            return self._json({"ok": True, **st, **gdb.info(ctx.ws)})
        if path == "/api/ws/doc":
            try:
                gdb.put_doc(ctx.ws, body.get("kind", ""), body.get("name", ""), body.get("body"),
                            create_only=body.get("create_only") is True)
            except FileExistsError as exc:
                return self._json({"error": str(exc), "code": "name_exists"}, 409)
            return self._json({"ok": True, "docs": gdb.list_docs(ctx.ws)})
        if path == "/api/ws/doc/delete":
            ok = gdb.delete_doc(ctx.ws, body.get("kind", ""), body.get("name", ""))
            return self._json({"ok": ok, "docs": gdb.list_docs(ctx.ws)})
        return self._json({"error": "нет такого адреса", "path": path}, 404)

    def _ws_get(self, u, q: dict, ctx):
        gdb = self.server.ctx.gdb
        if u.path == "/w" or u.path.startswith("/w/"):
            # Ссылка на место — /w#<ключ>. Часть после «#» до сервера не
            # доходит, поэтому здесь просто витрина: ключ прочитает её
            # скрипт и отдаст телом POST /api/ws/open.
            return self._send(200, _page(), "text/html; charset=utf-8")
        if gdb is None:
            return self._json({"enabled": False})
        if u.path == "/api/ws":
            info = gdb.info(ctx.ws) if ctx.ws else {"exists": False}
            return self._json({"enabled": True, **info})
        if not ctx.ws:
            return self._json({"error": "нет рабочего места"}, 404)
        if u.path == "/api/ws/export":
            body = json.dumps(gdb.export(ctx.ws), ensure_ascii=False, indent=1).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Disposition",
                             f'attachment; filename="fca-workspace-{date.today()}.json"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == "/api/ws/docs":
            return self._json({"docs": gdb.list_docs(ctx.ws, q.get("kind") or None)})
        if u.path == "/api/ws/doc":
            doc = gdb.get_doc(ctx.ws, q.get("kind", ""), q.get("name", ""))
            return self._json({"body": doc} if doc is not None else {"error": "нет такого документа"})
        return self._json({"error": "нет такого адреса", "path": u.path}, 404)

    # Страницы, просмотры которых считаются (не API и не файлы оформления).
    PAGES = {"/": "/", "/index.html": "/", "/map": "/map", "/data": "/data", "/report": "/report",
             "/impressum": "/impressum", "/datenschutz": "/datenschutz", "/w": "/w"}

    def _count(self, path: str) -> None:
        page = self.PAGES.get(path) or ("/w" if path.startswith("/w/") else None)
        m = seo.LANG_PATH.match(path)
        if page is None and m:
            # Языковые страницы — по виду, а не по адресу: страница типа одна
            # строка «/en/type», чтобы перебор адресов не раздувал таблицу.
            tail = (m.group(2) or "/").rstrip("/")
            kind = {"": "/", "/calc": "/calc", "/about": "/about", "/types": "/types",
                    "/research": "/research", "/monitor": "/monitor", "/forecast": "/forecast",
                    "/arena": "/arena"}.get(tail)
            if kind is None and tail.startswith("/type/"):
                kind = "/type"
            if kind is None and tail.startswith("/research/"):
                kind = "/research/item"
            if kind is None and tail.startswith("/arena/"):
                from .arena_seo import PATHS
                if tail in PATHS:
                    kind = tail
            page = f"/{m.group(1)}{kind}".replace("//", "/") if kind else None
        v = getattr(self.server.ctx, "visits", None)
        if page and v is not None:
            try:
                v.hit(page, self._client_ip(), self.headers.get("User-Agent") or "")
            except sqlite3.Error:                   # счётчик не должен ронять страницу
                pass

    def end_headers(self):
        super().end_headers()
        self._headers_sent = True

    def do_HEAD(self):                                    # noqa: N802
        """HEAD — тот же ответ, что GET, без тела.

        Без него сервер отвечал 501, а часть роботов превью ссылок и
        проверки доступности сначала спрашивает HEAD и, получив ошибку,
        страницу не читает. Счётчик посещений HEAD не считает.
        """
        real, handler = self.wfile, self

        class _Sink:
            def write(self, b):
                return real.write(b) if not getattr(handler, "_headers_sent", False) else len(b)

            def flush(self):
                return real.flush()

            def __getattr__(self, name):
                return getattr(real, name)

        self.wfile = _Sink()
        try:
            self.do_GET()
        finally:
            self.wfile = real

    def do_GET(self):                                     # noqa: N802
        u = urllib.parse.urlparse(self.path)
        fields = urllib.parse.parse_qs(u.query)
        is_test = PROBE_VALUE in fields.pop(PROBE_PARAM, ())
        q = {k: v[0] for k, v in fields.items()}
        if self.command == "GET" and not is_test:
            self._count(u.path)
        try:
            if u.path == "/w" or u.path.startswith("/w/") or u.path.startswith("/api/ws"):
                return self._ws_get(u, q, self._ctx())
            ctx = self._ctx()
            if u.path == "/healthz":
                # Что сейчас на сервере: версия кода и дата снимка
                # справочника. По ней проверяет себя выкладка и ей
                # проверяете вы — «на домене то, что я думаю».
                return self._json(self.server.ctx.health())
            if self._seo(u):
                return
            if u.path in ("/api/solve", "/api/compare", "/api/arena-aircraft") and not self.server.ctx.allow(
                    self._client_ip()):
                return self._json({"error": "слишком часто: тяжёлые расчёты — не чаще "
                                            f"{self.server.ctx.HEAVY_PER_MIN} в минуту с адреса"},
                                  429)
            if u.path in ("/impressum", "/datenschutz"):
                return self._send(200, _legal_page(u.path.lstrip("/")),
                                  "text/html; charset=utf-8")
            if u.path in ("/", "/index.html"):
                # Корень — главная (обложка) на языке браузера. Ссылки с
                # параметрами расчёта (промо, старые закладки) открывают
                # калькулятор сразу, без лишнего шага.
                if self._calc_query(u.query):
                    return self._send(200, seo.calc_page(None, _page().decode("utf-8")).encode("utf-8"),
                                      "text/html; charset=utf-8")
                q_lang = q.get("lang") if q.get("lang") in seo.LANGS else None
                return self._public(seo.landing(q_lang or self._pref_lang(),
                                                self.server.ctx.seo_sample()).encode("utf-8"),
                                    "text/html; charset=utf-8")
            if u.path == "/api/airports":
                if q.get("include"):
                    return self._json(ctx.airports_by_code(q["include"].split(",")))
                return self._json(ctx.airports())
            if u.path == "/api/network-candidates":
                from .pickmarkets import destinations
                key = ctx.resolve(q.get("base", ""))
                airport = next((a for a in ctx.airports() if a["key"] == key), None)
                if not airport:
                    return self._json({"error": "Unknown base"}, 400)
                with ctx.lock:
                    options = destinations(ctx.store, airport["icao"], limit=20)
                return self._json({"base": key, "destinations": options})
            if u.path == "/api/network-hints":
                return self._json(ctx.network_hints(q))
            if u.path == "/api/fx":
                return self._json(ctx.fx(q))
            if u.path == "/api/fleetbench":
                return self._json(ctx.fleet_bench(q))
            if u.path == "/api/network":
                return self._json(ctx.network(q, ip=self._client_ip()))
            if u.path == "/api/netcompare":
                return self._json(ctx.net_compare(q, ip=self._client_ip()))
            if u.path == "/report":
                code, page = ctx.fleet_report_html(q, ip=self._client_ip(), theme="dark")
                return self._send(code, page.encode("utf-8"), "text/html; charset=utf-8")
            if u.path == "/api/fleetreport.pdf":
                code, page = ctx.fleet_report_html(q, ip=self._client_ip(), theme="light")
                if code != 200:
                    return self._send(code, page.encode("utf-8"), "text/html; charset=utf-8")
                from .fleetreport_pdf import html_to_pdf
                try:
                    body = html_to_pdf(page)
                except RuntimeError as exc:
                    return self._json({"error": str(exc)}, 501)
                base = re.sub(r"[^A-Za-z0-9]", "", str(q.get("base") or ""))
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Disposition", f'attachment; filename="fca-fleet-{base}.pdf"')
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if u.path == "/api/fleetreport":
                return self._json(ctx.fleet_report(q, ip=self._client_ip())[0])
            if u.path == "/api/netpick.xlsx":
                try:
                    body = ctx.picker.export(ctx, q)
                except (ValueError, KeyError) as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._send(200, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                  headers=(("Content-Disposition", 'attachment; filename="flightcost-network.xlsx"'),))
            if u.path == "/api/fleetreport.xlsx":
                rep, results = ctx.fleet_report(q, ip=self._client_ip())
                if results is None or rep.get("error"):
                    return self._json(rep, 202 if rep.get("pending") else 400)
                from .fleetreport_xlsx import build_xlsx
                body = build_xlsx(rep, results)
                base = re.sub(r"[^A-Za-z0-9]", "", str((rep.get("context") or {}).get("base") or ""))
                tys = "-".join(re.sub(r"[^A-Za-z0-9]", "", t["icao"]) for t in rep["types"])[:60]
                name = f"fca-fleet-{base}-{tys}.xlsx"
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.openxmlformats-"
                                 "officedocument.spreadsheetml.sheet")
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if u.path in ("/api/route", "/api/route.xlsx"):
                result = ctx.route(q)
                if "answer" in result:
                    result["route_revision"] = _route_revision(result)
                if u.path == "/api/route.xlsx":
                    if result.get("error"):
                        return self._json(result, 400)
                    if q.get("revision") and q["revision"] != result["route_revision"]:
                        return self._json({"error": "route_changed"}, 409)
                    from .route_xlsx import build_xlsx
                    body = build_xlsx(result, q.get("lang", "ru"))
                    name = "-".join(re.sub(r"[^A-Za-z0-9_-]", "", str(result["route"][key]))[:32]
                                    for key in ("origin", "destination", "aircraft"))
                    return self._send(200, body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                      headers=(("Content-Disposition", f'attachment; filename="flightcost-{name}.xlsx"'),))
                revision = ctx.bench_revision()
                return self._json(result, headers=(
                    ("X-FlightCost-Bench-Revision", revision),) if revision else ())
            if u.path == "/api/fact":
                return self._json(ctx.fact(q))
            if u.path == "/ui.css" or u.path.startswith("/fonts/"):
                # Оформление и шрифты — файлами из web/: один источник с
                # статическими страницами, которые вшивают то же самое.
                # Имя шрифта проверяется по списку файлов, а не склеивается
                # из пути: `..` в адресе не должен выходить из каталога.
                if u.path == "/ui.css":
                    from .ui import css
                    return self._send(200, css(inline_fonts=False).encode("utf-8"),
                                      "text/css; charset=utf-8")
                name = u.path.rsplit("/", 1)[-1]
                f = WEB / "fonts" / name
                if not name.endswith(".woff2") or not f.is_file():
                    return self._json({"error": f"нет {u.path}"}, 404)
                return self._send(200, f.read_bytes(), "font/woff2")
            if u.path in ("/geo.js", "/globe.js"):
                # Модули отдаются как есть, а не вшиваются: у `serve`
                # процесс живой, и правка geo.js видна по обновлению
                # страницы. Вшивание нужно статическому разбору, который
                # открывается без сервера, — там оно и остаётся.
                f = WEB / u.path.lstrip("/")
                if not f.exists():
                    return self._json({"error": f"нет {u.path}"}, 404)
                return self._send(200, f.read_bytes(),
                                  "text/javascript; charset=utf-8")
            if u.path == "/api/geo":
                return self._json(ctx.geo())
            if u.path == "/api/bench":
                return self._json(ctx.bench(q))
            if u.path == "/api/node":
                return self._json(ctx.node(q))
            if u.path == "/api/data":
                return self._json(ctx.data())
            if u.path == "/api/browse":
                return self._json(ctx.browse(q))
            if u.path == "/data":
                page = _page("data.html").decode("utf-8").replace(
                    "<!--SITE_HEADER:data-->", seo.site_header(None, "data"))
                return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
            if u.path == "/map":
                return self._send(200, ctx.map_page(), "text/html; charset=utf-8")
            if u.path == "/api/aircraft":
                return self._json(ctx.aircraft())
            if u.path == "/api/solve":
                return self._json(ctx.solve(q))
            if u.path == "/api/compare":
                return self._json(ctx.compare(q))
            if u.path == "/api/arena-aircraft":
                from .arena_aircraft import BadRequest, compare_aircraft
                try:
                    result = compare_aircraft(ctx, q)
                except BadRequest as exc:
                    return self._json({"error": str(exc), "kind": "bad_request", "field": exc.field}, 400)
                return self._json(result)
            if u.path == "/api/aircraft/type":
                return self._json(ctx.aircraft_type(q))
            if u.path == "/api/aircraft/draft":
                # Заготовка JSON для каталога своих типов: сервер НЕ пишет
                # в хранилище, файл кладёт человек, заводит refresh, принимает
                # review — тот же путь, что у тарифов (решение 4).
                body = json.dumps(ctx.aircraft_draft(q),
                                  ensure_ascii=False, indent=1).encode()
                name = (q.get("as") or "user_type").replace(":", "_") + ".json"
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self._json({"error": "нет такого адреса", "path": u.path}, 404)
        except KeyError as exc:
            # Неизвестный аэропорт — ошибка ЗАПРОСА, а не поломка. Три
            # разных исхода нельзя валить в один: 400 «вы просите то, чего
            # нет», 500 «у нас сломалось» и 200 «нельзя, вот предел»
            # (решение 93). Пятисотка на опечатку в коде аэропорта учит
            # не верить пятисоткам.
            self._json({"error": str(exc).strip("'"), "kind": "bad_request"}, 400)
        except Exception as exc:                          # noqa: BLE001
            # Отказ расчёта — это НЕ «нельзя»: первое дефект, второе ответ.
            # Здесь честная пятисотка с трассировкой, а невыполнимый рейс
            # приходит с 200 и разбором предела.
            self._json({"error": f"{type(exc).__name__}: {exc}",
                        "kind": "server_error",
                        "traceback": traceback.format_exc().splitlines()[-6:]},
                       500)


class Context:
    """Прогретое ядро и единственная точка доступа к хранилищу.

    Замок нужен потому, что соединение SQLite не потокобезопасно, а сервер
    многопоточный: страница шлёт несколько запросов сразу. Расчёт занимает
    14 мс, так что очередь под замком незаметна, а гонка — заметна.
    """

    # Порог и пересчёт `solve` и `compare` — секунды процессора; в публичном
    # режиме цикл в браузере положил бы сервер. Локально ограничения нет.
    HEAVY_PER_MIN = 6

    def allow(self, ip: str) -> bool:
        if not self.public:
            return True
        import collections
        import time
        now = time.monotonic()
        with self._rl_lock:
            q = self._rl.setdefault(ip, collections.deque())
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= self.HEAVY_PER_MIN:
                return False
            q.append(now)
            # Адрес нужен ровно на окно в минуту. Раз в минуту выметаем
            # всех, чьё последнее обращение старше окна: политика
            # конфиденциальности обещает, что полный адрес живёт в памяти
            # не дольше двух минут, и это обещание держит этот код.
            if now - self._rl_swept > 60:
                self._rl_sweep(now)
            return True

    def _rl_sweep(self, now: float) -> None:
        """Забыть адреса, чьё последнее обращение старше окна. Под `_rl_lock`."""
        for k in [k for k, v in self._rl.items() if not v or now - v[-1] > 60]:
            del self._rl[k]
        self._rl_swept = now

    def health(self) -> dict:
        import os
        out = {"ok": True, "public": self.public}
        vf = os.environ.get("FCA_VERSION_FILE")
        if vf and os.path.exists(vf):
            out["version"] = open(vf, encoding="utf-8").read().strip()
        with self.lock:
            db = self.store.db
            has = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                             "AND name='publish_meta'").fetchone()
            if has:
                out["snapshot"] = {k: v for k, v in db.execute(
                    "SELECT key, value FROM publish_meta")}
            sh = getattr(self, "_base", self)
            if sh._facts_n is None:
                sh._facts_n = db.execute(
                    "SELECT COUNT(*) FROM facts WHERE valid_to IS NULL").fetchone()[0]
        out["facts"] = sh._facts_n
        if self.gdb is not None:
            with self.gdb.lock:
                out["workspaces"] = self.gdb.db.execute(
                    "SELECT COUNT(*) FROM workspaces").fetchone()[0]
        missing = [k for k in LEGAL_FIELDS if not _legal_values().get(k)]
        if missing:
            # Не роняет `ok`: выкладка кода не должна ждать юридического
            # текста. Но видно и вам, и тестовому прогону.
            out["legal_missing"] = missing
        return out

    def __init__(self, store, registry, public: bool = False, gdb: GuestDB | None = None):
        self.store, self.registry = store, registry
        self.lock = threading.Lock()
        self._monitor_lock = threading.Lock()
        self._seo_econ_lock = threading.Lock()
        self._seo_econ = {}
        self._apts = None
        # Слой гостя (решение 148): база мест и — у копии контекста на
        # запрос — ключ места. У общего контекста `ws` пуст.
        self.gdb, self.ws = gdb, None
        # Публичная витрина: запись в общее хранилище закрыта. Свои типы
        # гостей — слой сценария (решение 33), ему нужна своя область
        # видимости по автору; пока её нет, сохранение честно отказывает.
        self.public = public
        self._rl, self._rl_lock, self._rl_swept = {}, threading.Lock(), 0.0
        self._pruned = 0.0
        self._facts_n = None
        self._catalog_lock = threading.Lock()
        self._catalog_counts = None
        self._catalog_file = None
        self._bench_iata_index = None
        self._snapshot_id = os.urandom(12).hex()
        if public:
            try:
                current = self.store.path.stat()
                self._catalog_file = (current.st_dev, current.st_ino)
            except OSError:
                pass
        from .pickbase import Picker
        self.picker = Picker()
        self._net_cache: dict = {}
        self._net_jobs: dict = {}
        self._net_lock = threading.Lock()
        # Плечи и обходы — по концам и типу, переживают смену состава.
        self._leg_cache: dict = {}
        self._detour_cache: dict = {}
        if public:
            # Метла по часам, а не только по запросам: на тихом сайте
            # следующего тяжёлого запроса можно ждать часами, а политика
            # обещает «не дольше двух минут» (окно 60 с + шаг 30 с).
            def _sweeper():
                import time
                while True:
                    time.sleep(30)
                    with self._rl_lock:
                        self._rl_sweep(time.monotonic())
                    # Места, не открытые год, — раз в сутки (решение 148)
                    if self.gdb is not None and time.monotonic() - self._pruned > 86400:
                        try:
                            n = self.gdb.prune()
                            self._pruned = time.monotonic()
                            if n:
                                print(f"рабочие места: удалено {n}, не открывали год")
                        except Exception as exc:                 # noqa: BLE001
                            print(f"чистка мест не удалась: {exc}")
            threading.Thread(target=_sweeper, daemon=True, name="rl-sweep").start()

    def for_request(self, key: str | None):
        """Контекст запроса. С ключом существующего места — мелкая копия
        с наложенным хранилищем: замок, кэши и ограничитель общие, своё
        только `store` и `ws`. Без места — сам общий контекст."""
        if self.gdb is None or not key:
            return self
        ws = self.gdb.touch(key)
        if ws is None:
            return self
        import copy
        c = copy.copy(self)
        c.store, c.ws = GuestStore(self.store, self.gdb, ws), ws
        # Ленивые кэши, которые метод ПРИСВАИВАЕТ (`self._apts = …`), у
        # копии оседали в копии и пропадали с концом запроса: с рабочим
        # местом список аэропортов — сорок восемь тысяч строк с названиями
        # на пяти языках — строился заново на КАЖДЫЙ запрос, включая
        # `resolve` внутри расчёта маршрута и сети. Кэш читается и пишется
        # у общего контекста; слоя гостя в нём нет.
        c._base = self
        return c

    def _settings_overrides(self, doc=None) -> list[str]:
        """Ставки флота и прочие переопределения из документа `settings`
        места — строками вида `fleet_economics.A321.lease_eur_month=380000`,
        тем же слоем сценария, что `--set` (решение 10)."""
        if not self.ws:
            return []
        if doc is None:
            doc = self.gdb.get_doc(self.ws, "settings", "default") or {}
        ov = doc.get("overrides") or {}
        return [f"{k}={v}" for k, v in ov.items() if v not in ("", None)]

    # Валюты, в которых витрина ПОКАЗЫВАЕТ деньги. Считается всё в евро;
    # пересчёт — только на экране, курсом с датой и провенансом рядом.
    # Нет курса — валюта остаётся в списке выключенной, а не исчезает:
    # «нет курса» — состояние, а не поломка (решение 70).
    DISPLAY_CURRENCIES = fx.DISPLAY_CURRENCIES

    def fx(self, q: dict) -> dict:
        as_of = q.get("as_of") or date.today().isoformat()
        with self.lock:
            rates = {c: fx.quote(self.store, c, as_of) for c in self.DISPLAY_CURRENCIES}
        return {"base": "EUR", "as_of": as_of, "rates": rates}

    def fleet_bench(self, q: dict) -> dict:
        """Полоса бенчмарка по типу для панели «Флот» (M11), деньги в евро.

        Только то, что показывается рядом с полями ввода: налёт, владение
        по балансу, ТОиР и лётный экипаж на блок-час — медиана и p25–p75,
        число перевозчиков и плечо выборки. Подробности — `fca bench`.
        """
        from . import bench as B
        icao = (q.get("ac") or "").upper()
        if not icao:
            return {"error": "нужен ac"}
        with self.lock:
            b = B.type_bench(self.store, icao)
            rate = B.usd_per_eur(self.store, b["year"])[0] if b else None
        if not b or not b.get("bands") or not rate:
            return {"icao": icao, "available": False}
        k = {"util_h_month": 1.0, "block_per_dep": 1.0}
        out = {}
        for m in ("util_h_month", "own_per_ac_month", "maint_per_bh", "cockpit_per_bh",
                  "block_per_dep"):
            bd = b["bands"].get(m)
            if bd:
                f = k.get(m, 1.0 / rate)
                out[m] = {"p25": bd.p25 * f, "p50": bd.p50 * f, "p75": bd.p75 * f, "n": bd.n}
        return {"icao": icao, "available": True, "source": "BTS Form 41",
                "year": b["year"], "carriers": len(b["carriers"]), "bands": out,
                "usd_per_eur": rate}

    @staticmethod
    def _airport_entry(key, txt, names):
        parts = (txt or "").split("|", 3)
        if len(parts) < 4 or not parts[1]:
            return None
        tr = names.get(parts[1], {})
        try:
            lat, lon = (float(x) for x in parts[0].split(",", 1))
        except (ValueError, IndexError):
            lat = lon = None
        return {"key": key, "icao": parts[1], "iso": parts[2], "lat": lat, "lon": lon,
                "name": tr.get("en") or parts[3], "tr": tr,
                "find": " ".join([key, parts[1], parts[3], *tr.values()]).lower()}

    def airports_by_code(self, requested: list[str]) -> list[dict]:
        """Resolve named forecast airports outside the default map selection."""
        sh = getattr(self, "_base", None)
        if sh is not None:
            return sh.airports_by_code(requested)
        codes = list(dict.fromkeys(c.strip().upper() for c in requested if re.fullmatch(r"[A-Za-z0-9]{3,4}", c.strip())))[:100]
        if not codes:
            return []
        known = {code: airport for airport in self.airports() for code in (airport["key"], airport["icao"])}
        missing = [code for code in codes if code not in known]
        if missing:
            marks = ",".join("?" for _ in missing)
            with self.lock:
                matches = self.store.db.execute(
                    "SELECT key, value_text FROM facts WHERE domain='airport' AND valid_to IS NULL "
                    f"AND (key IN ({marks}) OR substr(value_text, instr(value_text, '|') + 1, 4) IN ({marks}))",
                    missing * 2,
                ).fetchall()
            for key, txt in matches:
                row = self._airport_entry(key, txt, {})
                if row is not None:
                    row.update(tier=3, seen=False, watch=False, flights=0)
                    for code in (row["key"], row["icao"]):
                        known.setdefault(code, row)
        return list({known[code]["key"]: known[code] for code in codes if code in known}.values())

    def airports(self) -> list[dict]:
        sh = getattr(self, "_base", None)
        if sh is not None:
            return sh.airports()
        if self._apts is None:
            with self.lock:
                rows = self.store.db.execute(
                    "SELECT key, value_text FROM facts WHERE domain='airport' "
                    "AND valid_to IS NULL").fetchall()
            # Названия на разных языках: поиск должен находить и по
            # «Франкфурт», и по «法兰克福», а не только по коду.
            with self.lock:
                names: dict[str, dict[str, str]] = {}
                for key, nm in self.store.db.execute(
                        """SELECT key, value_text FROM facts
                           WHERE domain = 'airport_name' AND valid_to IS NULL"""):
                    icao, _, loc = (key or "").partition("/")
                    if icao and nm:
                        names.setdefault(icao, {})[loc] = nm
            out = [entry for key, txt in rows if (entry := self._airport_entry(key, txt, names))]
            # Сорок восемь тысяч в браузер не отдать. Правило отбора
            # ЯВНОЕ: аэропорты, по которым есть разобранный тариф, плюс
            # те, что наблюдались. Не «первые N по алфавиту» — такой
            # список выглядит осмысленным и не является им.
            # ВЕС АЭРОПОРТА для уровней показа на карте. Пассажиропотока
            # у нас пока нет — он приходит на M10, и до тех пор «больше
            # миллиона в год» не величина, а пожелание. Зато есть
            # ИЗМЕРЕННОЕ: число наблюдённых рейсов. Оно не то же самое,
            # но оно наше, у него есть происхождение, и заменить его
            # потоком, когда тот появится, — одна строка.
            # Источник — агрегаты `observed/frequency/<пара>/<дата>` (факты),
            # а не сырая таблица `observations`: `fca publish` её вычищает
            # (в справочнике только агрегаты), и на сервере аэропорты с
            # наблюдениями пропадали из списка и с карты. Сырое читается
            # ДОПОЛНИТЕЛЬНО — у владельца оно свежее последней свёртки.
            with self.lock:
                flights: dict[str, float] = {}
                seen: set[str] = set()
                daily: dict[str, float] = {}
                for key, value in self.store.db.execute(
                        "SELECT key, value FROM facts WHERE domain='observed' "
                        "AND key LIKE 'frequency/%' AND valid_to IS NULL"):
                    daily[key[len("frequency/"):]] = float(value or 0)
                for key, value in self.store.db.execute(
                        "SELECT key, COUNT(*) FROM observations WHERE kind='frequency' "
                        "GROUP BY key"):
                    daily[key] = max(daily.get(key, 0.0), float(value or 0))
                for key, n in daily.items():
                    pair = (key or "").split("/")[0]
                    if "-" not in pair:
                        continue
                    for side in pair.split("-"):
                        flights[side] = flights.get(side, 0) + (n or 1)
                        seen.add(side)
                tariffed = {r[0].split("/")[0] for r in self.store.db.execute(
                    "SELECT DISTINCT key FROM facts WHERE domain='airport_charge'")}
            # Перечень, который ведёт владелец, — третий источник списка.
            # Без него в выборе оставались только те, по кому уже есть
            # тариф или наблюдения, то есть пять аэропортов: человек не мог
            # выбрать то, ради чего список и заводил.
            with self.lock:
                watch = {r[0] for r in self.store.db.execute(
                    "SELECT DISTINCT key FROM facts WHERE domain='airport_watch' "
                    "AND valid_to IS NULL")}
            # Билетный сбор тоже делает аэропорт доступным для расчёта.
            keep = tariffed | seen | watch | exact_ticket_airports()
            for a in out:
                a["tier"] = 1 if a["icao"] in tariffed else 3
                a["seen"] = a["icao"] in seen
                # Откуда аэропорт попал в список — видно в интерфейсе:
                # «ведём» и «есть тариф» это разные состояния, и путать их
                # значит обещать данные, которых нет.
                a["watch"] = a["icao"] in watch
                a["flights"] = round(flights.get(a["icao"], 0))
            self._apts = sorted((a for a in out if a["icao"] in keep),
                                key=lambda a: (a["tier"], a["icao"]))
        return self._apts

    def network_hints(self, q: dict) -> dict:
        """Comparison-only route-market hints for the airports in this network."""
        path = Path(__file__).resolve().parents[1] / "research" / "routes-2026-11" / "out" / "rating.json"
        try:
            rating = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"available": False, "pairs": []}
        codes = [x for x in str(q.get("airports") or "").split(",") if x][:80]
        return {"available": True, "pairs": network_pair_hints(rating, self.airports(), codes, base=q.get("base"))}

    def resolve(self, code: str) -> str:
        """Код аэропорта -> ключ хранилища.

        Домен `airport` ключуется кодом ИАТА, а весь остальной продукт
        говорит на ИКАО: тариф, PCN и зона аэронавигации публикуются по
        нему. Пока нет домена-указателя (решения 103 и 104), перевод
        делается здесь — и делается ФОРГИВИНГ: принимаем и то, и другое,
        потому что пользователь наберёт то, что знает, а не то, чем мы
        ключуем.
        """
        c = (code or "").strip().upper()
        for a in self.airports():
            if c in (a["key"], a["icao"]):
                return a["key"]
        return c

    def _kwargs(self, q: dict, *, manual_lease: bool = False, settings=None) -> dict:
        """Параметры запроса -> аргументы `route_economics`.

        ОДИН разбор на маршрут и порог. Пока `solve` собирал аргументы
        отдельно, месяц и переопределения терялись по дороге — та же
        ловушка, что у `--month` в CLI: ключ принят, в `base_kwargs` не
        попал, расчёт молча пошёл без него.
        """
        from .overrides import parse_set
        kw = dict(
            aircraft=q.get("ac", "A320"),
            load_factor=float(q.get("lf", 0.80)),
            fare_eur=float(q["fare"]) if q.get("fare") else None,
            as_of=q.get("as_of") or None,
            month=int(q["month"]) if q.get("month") else None,
            alternate_nm=float(q["alt"]) if q.get("alt") else None,
            freq_week=float(q["freq"]) if q.get("freq") else None,
            util_mode=q.get("util", "fleet_average"),
            operator=q.get("operator", "*"),
            # Кресла рейсом: положения «по сертификату» и «своя». Пусто —
            # компоновка перевозчика (`operator`), как и раньше.
            seats=int(float(q["seats"])) if q.get("seats") else None,
            # Возраст борта для ТОиР (план toir-calc); пусто — средняя за срок службы.
            aircraft_age=min(max(float(q["age"]), 0.0), 40.0) if q.get("age") not in (None, "") else None,
        )
        sets = [x for x in q.get("set", "").split("~") if x]
        own = self._settings_overrides() if settings is None else self._settings_overrides(settings)
        if sets or own:
            # Своё из места — под явным `set`: заданное в запросе главнее
            # сохранённого, как флаг главнее файла настроек.
            kw["overrides"] = {**parse_set(own), **parse_set(sets)} if own else parse_set(sets)
        if q.get("lease_observation"):
            self._select_lease_observation(kw, str(q["lease_observation"]), manual_lease=manual_lease)
        return kw

    def _select_lease_observation(self, kw: dict, observation_id: str, *, manual_lease: bool = False) -> None:
        """Явный сценарий из принятой публикации; URL и суммы с клиента не читаются."""
        from . import prices
        obs = prices.find_observation(observation_id)
        if obs is None:
            raise ValueError("выбранное наблюдение лизинга не найдено в принятом справочнике")
        icao = str(kw["aircraft"]).upper()
        if obs.get("kind") != "lease" or str(obs.get("icao", "")).upper() != icao:
            raise ValueError(f"выбранное наблюдение не является ставкой лизинга для {icao}")
        when = str(kw.get("as_of") or date.today())
        overrides = kw.setdefault("overrides", {})
        paths = {f"fleet_economics.{op}/{icao}/lease_eur_month"
                 for op in (kw.get("operator") or "*", "*")}
        manual = manual_lease or any(path in overrides for path in paths)
        with self.lock:
            selection = prices.lease_selection(obs, self.store, when)
        eur = selection["lease_eur_month"]
        if eur is None and not manual:
            raise ValueError(f"для выбранного наблюдения лизинга нет курса {selection['currency']}/EUR на {when}")
        kw["lease_observation"] = {**selection, "applied": not manual}
        if not manual:
            overrides[f"fleet_economics.*/{icao}/lease_eur_month"] = eur

    def route(self, q: dict) -> dict:
        from .econ import route_economics
        kw = self._kwargs(q)
        if q.get("ticket_fee_pax") not in (None, ""):
            kw["ticket_fee_pax"] = int(str(q["ticket_fee_pax"]))
        for name in ("ticket_final", "ticket_initial_issue", "ticket_fee_event", "ticket_connection_from"):
            if q.get(name):
                kw[name] = str(q[name]).strip()
        # Разрешение кодов ДО замка. Прежде `resolve` стоял аргументом
        # внутри `with self.lock`, звал `airports`, который берёт тот же
        # замок, — а `Lock` не реентрантный, и сервер вставал намертво,
        # приняв соединение и не ответив. Взять `RLock` было бы проще и
        # хуже: он прячет вложенный захват вместо того, чтобы его не
        # допускать.
        o = self.resolve(q.get("origin", "FRA"))
        d = self.resolve(q.get("destination", "BCN"))
        if o == d:
            return {"error": "Выберите другой аэропорт прилёта", "code": "same_airport"}
        with self.lock:
            res = route_economics(self.store, o, d, **kw)
            out = result_json(res)
            # Поток пары (M10): рядом с ответом, в расчёт не входит —
            # нужен для обращения «какая доля рынка нужна» и подбора типа.
            try:
                from .traffic import nearby, pair_flow
                oi, di = res.inputs.get("origin_icao"), res.inputs.get("dest_icao")
                out["traffic"] = pair_flow(self.store, oi, di, kw.get("as_of"), kw.get("month"))
                # Другой аэропорт того же города с потоком — рядом с ответом:
                # Дели–Нави-Мумбаи легко принять за «весь Мумбаи».
                out["traffic"]["nearby"] = nearby(self.store, oi, di, kw.get("as_of"),
                                                  kw.get("month"))
            except Exception as exc:                       # noqa: BLE001
                out["traffic"] = {"pax_month": None, "src": f"не прочитан: {exc}"}
        return out

    def solve(self, q: dict) -> dict:
        """Порог по каждому параметру, который человек может менять.

        Та же функция, что печатает запас прочности в `fca explain`, —
        `solve.margins`, не второй солвер под витрину. Ответ содержит
        статус каждой строки: `ok`, `unreachable`, `failed` — три разных
        утверждения, и витрина обязана показать их тремя способами.
        """
        from .solve import LEASE_TERMS, margins
        kw = self._kwargs(q)
        o = self.resolve(q.get("origin", "FRA"))
        d = self.resolve(q.get("destination", "BCN"))
        if not kw.get("fare_eur"):
            # Без тарифа нет вопроса «сколько до нуля» (см. `margins`).
            # Пустой список без причины прочтётся как «порогов нет».
            return {"rows": [], "why": "не задан чек: без тарифа порог "
                    "не от чего считать", "lease_terms": LEASE_TERMS}
        with self.lock:
            rows = margins(self.store, o, d, kw, kw["aircraft"])
        return {"rows": rows, "lease_terms": LEASE_TERMS,
                # Что именно передано в ядро — чтобы расхождение с вкладкой
                # «Маршрут» (месяц, --set) было видно, а не угадывалось.
                "inputs": {k: _jsonable(v) for k, v in kw.items()}}

    # ── сеть (решения 154–159) ───────────────────────────────────────────
    # Сложить сеть — вызовы ядра на каждое плечо, секунды; переиграть её с
    # другими ценами, частотами и парком — миллисекунды. Поэтому сложенные
    # пары кэшируются по тому, что их определяет (аэропорты, база, тип,
    # месяц, переопределения), а ввод человека накладывается заново.
    # Сложенных сетей в памяти. Было 6 на весь сервер: сравнение пяти
    # типов у двух человек одновременно вытесняло своё же из кэша, и опрос
    # страницы запускал расчёт заново. Сеть — десятки плеч, сотни КБ.
    NET_CACHE = 64
    # Одновременных сборок сети. Расчёт — чистый Python под одной
    # блокировкой интерпретатора: десять параллельных потоков не быстрее
    # двух, зато каждый ждёт в десять раз дольше. Остальные — в очереди,
    # и страница показывает место в ней.
    #
    # С пулом процессов (flightcostapp/netpool.py) одновременных сборок
    # столько, сколько процессов, — каждая на своём ядре. Без пула
    # (FCA_NET_PROCS=0) — две, потоками, как раньше.
    NET_WORKERS = 2
    _net_sem = None
    _net_pool = None
    _net_pool_lock = threading.Lock()
    _net_queue: list = []
    _net_queue_lock = threading.Lock()
    # Предел очереди: дальше — честный отказ «попробуйте через минуту», а
    # не ожидание на десять минут, которое человек всё равно не дождётся.
    NET_QUEUE_MAX = 30

    @classmethod
    def _net_setup(cls, public: bool = False):
        with cls._net_pool_lock:
            if cls._net_sem is not None:
                return
            from .netpool import Pool, default_procs
            # Пул — только на публичной витрине (`serve --public`) или по
            # явному FCA_NET_PROCS. Локально и в тестах — потоки: процессы
            # spawn заново импортируют запущенный скрипт, а скрипты проверок
            # написаны без `if __name__ == "__main__"`.
            n = default_procs() if (public or os.environ.get("FCA_NET_PROCS")) else 0
            if n > 0:
                try:
                    cls._net_pool = Pool(n)
                    cls.NET_WORKERS = n
                except Exception as exc:                       # noqa: BLE001
                    print(f"пул сборки сети не поднялся ({exc}) — сборка потоками", flush=True)
                    cls._net_pool = None
            cls._net_sem = threading.Semaphore(cls.NET_WORKERS)

    @staticmethod
    def _pairs_q(raw: str, cast=float) -> dict:
        """«ALA-FRA:300,ALA-DME:160» → {"ALA-FRA": 300.0, …}."""
        out = {}
        for part in (raw or "").replace("~", ",").split(","):
            k, _, v = part.strip().partition(":")
            if k and v:
                try:
                    out[k.strip().upper()] = cast(v)
                except ValueError:
                    continue
        return out

    def network(self, q: dict, ip: str = "") -> dict:
        """Сеть: сложить (дорого, в фоне, с ходом) и просимулировать (дёшево).

        Первый запрос с новым составом запускает поток и отвечает
        `pending` с ходом «пар посчитано»; страница опрашивает тот же
        адрес, пока не придёт ответ. Поток работает на СВОЁМ соединении с
        базой, а не под общим замком: иначе минуту расчёта сети не
        отвечала бы вся витрина, включая /healthz. Плечи и обходы
        кэшируются по концам и типу, поэтому седьмой аэропорт к шести
        прежним — это только его плечи.
        """
        from copy import deepcopy
        from . import netutil
        from . import prices
        from .netpool import GuestSnapshot
        from .network import ALPHA, annual_totals, apply_inputs, load_closures, simulate
        NET_ONLY = ("pick_share", "pick_pax", "period", "fares", "freqs", "market", "util_h", "lf", "fleet", "lease", "maint_fh", "maint_fc",
                    "fare_mult", "fare_conv", "alpha", "airports", "base", "net_kind", "window_h", "hub_only")
        guest = None
        if self.ws:
            with self.gdb.lock:
                guest = GuestSnapshot.read(self.gdb, self.ws)
            if guest is None:
                return {"error": "рабочее место недоступно"}
        kw = self._kwargs({k: v for k, v in q.items() if k not in NET_ONLY},
                          manual_lease=q.get("lease") not in (None, ""),
                          settings=guest.settings() if guest is not None else None)
        kw["hub_only"] = q.get("hub_only") == "1"
        kw["annual"] = q.get("period") == "year"
        if kw["annual"]:
            kw["month"] = None
        airports = [self.resolve(c) for c in (q.get("airports") or "").split(",") if c.strip()]
        base = self.resolve(q.get("base") or (airports[0] if airports else "FRA"))
        airport_count = len(set(airports) | {base})
        if airport_count < 2:
            return {"error": "нужны хотя бы два аэропорта"}
        if kw["hub_only"] and airport_count > 1001:
            return {"error": "максимум 1000 направлений от базы"}
        ov = kw.get("overrides") or {}
        as_of = str(kw.get("as_of") or date.today())
        kw["as_of"] = as_of
        with self.lock:
            version = self.store._version()
        lease_revision = prices.lease_revision()
        scope = ((version, lease_revision, guest.ws, guest.revision())
                 if guest is not None else (version, lease_revision, "shared"))
        form_key = (self.ws, scope, tuple(sorted(set(airports) | {base})), base, kw["aircraft"],
                    "year" if kw["annual"] else kw.get("month"), kw.get("operator"),
                    tuple(sorted((k, str(v)) for k, v in ov.items())), as_of, kw.get("seats"),
                    kw.get("aircraft_age"), kw["hub_only"])
        with self._net_lock:
            cached = self._net_cache.get(form_key)
            if cached is None:
                job = self._net_jobs.get(form_key)
                if job is None:
                    if ip and not self.allow(ip):
                        return {"error": f"слишком часто: расчёт состава сети — не чаще "
                                        f"{self.HEAVY_PER_MIN} в минуту с адреса"}
                    job = self._start_net_job(form_key, airports, base, kw, ov, scope, guest)
                if job.get("error"):
                    self._net_jobs.pop(form_key, None)
                    return {"error": job["error"], "pairs": [], "network": None}
                return {"pending": True, "progress": dict(job["progress"])}
        pairs, fleet, formed_ms = deepcopy(cached[0]), deepcopy(cached[1]), cached[2]

        apply_inputs(pairs, self._pairs_q(q.get("fares", "")), self._pairs_q(q.get("market", "")))
        if kw["annual"]:
            import math
            from . import netfares, netfrequency
            routes = [(p.a, p.b, p.a_icao, p.b_icao) for p in pairs if p.status == "ok" and p.legs]
            with self.lock:
                profiles = netfares.profiles(self.store, routes, as_of) if routes else {}
                frequencies = netfrequency.profiles(self.store, routes, as_of) if routes else {}
            for pair in pairs:
                if pair.status == "ok" and pair.legs:
                    pair.comp_kind, pair.comp_src = netfrequency.apply(pair, frequencies)
            try:
                conv = float(q["fare_conv"]) if q.get("fare_conv") not in (None, "") else None
            except (TypeError, ValueError):
                return {"error": "Проверьте множитель среднего чека"}
            if conv is not None and (not math.isfinite(conv) or conv <= 0):
                return {"error": "Проверьте множитель среднего чека"}
            stress_fares = [netfares.apply(p, profiles, conv) for p in pairs]
        carrier = next((p.ca for p in pairs if p.a == base), "") or next((p.cb for p in pairs if p.b == base), "")
        closures = load_closures()
        closed = sorted({z for c in closures if c.active(as_of) and c.applies_to(carrier)
                         for z in c.zones})
        out = {"base": base, "carrier": carrier, "aircraft": kw["aircraft"], "as_of": as_of,
               "closed_zones": closed, "formed_ms": formed_ms, "cached": True,
               "pairs": [_jsonable(p) for p in pairs], "network": None, "error": None}
        if fleet is None:
            out["error"] = "ни одной пары с правом летать — сети нет"
            return out
        selection = kw.get("lease_observation") or fleet.market_lease
        fleet_json = _jsonable(fleet)
        if selection:
            # Кэш хранит числа парка; источник относится к текущему выбору,
            # даже когда у двух публикаций одна и та же середина диапазона.
            fleet_json["lease_observation"] = dict(selection)
        freq = self._pairs_q(q.get("freqs", ""), int) or None
        try:
            net = simulate(pairs, fleet=fleet, fleet_n=int(float(q.get("fleet") or 1)),
                           freq=freq, annual=kw["annual"],
                           demand=(float(q["pick_share"]), float(q["pick_pax"]))
                           if q.get("pick_share") and q.get("pick_pax") else None,
                           util_h_month=float(q["util_h"]) if q.get("util_h") else None,
                           lease_eur_month=float(q["lease"]) if q.get("lease") not in (None, "") else None,
                           maint_fh=float(q["maint_fh"]) if q.get("maint_fh") else None,
                           maint_fc=float(q["maint_fc"]) if q.get("maint_fc") else None,
                           fare_mult=float(q.get("fare_mult") or 1.0),
                           fare_conv=float(q["fare_conv"]) if q.get("fare_conv") not in (None, "") else None,
                           lf_ref=float(q.get("lf") or 0.8),
                           alpha=float(q["alpha"]) if q.get("alpha") else ALPHA,
                           net_kind=q.get("net_kind") if q.get("net_kind") in netutil.ANNUAL else None,
                           window_h=min(max(float(q["window_h"]), 6.0), 24.0) if q.get("window_h")
                           else None, base=base)
        except ValueError as exc:
            out["error"] = str(exc)
            out["pairs"] = [_jsonable(p) for p in pairs]     # с причинами «нет цены»
            out["fleet"] = fleet_json
            return out
        out["network"] = _jsonable(net)
        if q.get("pick_share") and q.get("pick_pax"):
            out["network"]["pick_demand"] = dict(share=float(q["pick_share"]), pax=float(q["pick_pax"]))
        if kw["annual"]:
            out["network"]["annual"] = annual_totals(net)
            for pair in out["network"]["pairs"]:
                pair["seats_year"] = 12 * pair["seats_month"]
                pair["carried_year"] = 12 * pair["carried_month"]
                pair["contribution_year"] = 12 * pair["contribution_month"]
        if selection:
            out["network"]["lease_observation"] = {
                **selection, "applied": selection["applied"] and q.get("lease") in (None, "")}
        out["pairs"] = [_jsonable(p) for p in pairs]
        if kw["annual"]:
            for pair, fares in zip(out["pairs"], stress_fares):
                for leg, fare in zip(pair["legs"], fares):
                    leg["stress_fare_eur"] = fare
        out["fleet"] = fleet_json
        return out

    NET_CMP_MAX = 5

    def net_compare(self, q: dict, ip: str = "") -> dict:
        """Одна сеть на нескольких типах (Ф1 для сети, решение 189).

        Сначала человек выбирает, какие типы сравнить, потом сеть
        считается на каждом — тем же `network`, с тем же парком в бортах,
        ценой, загрузкой и частотами. Лизинг и налёт из полей сети
        относятся к типу, выбранному в шапке; у остальных — их собственные
        ставки, иначе A320 и E195 считались бы с одной арендой. Условия
        начисления, которые задаёт тип (шумовая категория, класс, группа
        стоянки), у чужих типов сняты — как в сравнении на маршруте.

        Одно сравнение — одно «тяжёлое» обращение для ограничителя: типы
        складываются в фоне каждый своим потоком, страница опрашивает
        тот же адрес, пока не придут все.
        """
        chosen = (q.get("ac") or "").upper()
        types = list(dict.fromkeys(t for t in (q.get("types") or "").upper().split(",") if t))
        if not types:
            return {"error": "не выбрано ни одного типа"}
        if len(types) > self.NET_CMP_MAX:
            return {"error": f"типов {len(types)}, предел {self.NET_CMP_MAX} за одно сравнение"}
        key = (self.ws, ip, tuple(types), q.get("airports"), q.get("base"), q.get("month"),
               q.get("period"), q.get("tset"), q.get("seats"))
        seen = self.__dict__.setdefault("_netcmp_seen", {})
        if key not in seen:
            if ip and not self.allow(ip):
                return {"error": f"слишком часто: сравнение сети — не чаще "
                                 f"{self.HEAVY_PER_MIN} в минуту с адреса"}
            if len(seen) > 200:
                seen.clear()
            seen[key] = True
        results, pend, dropped = self._net_by_type(q, chosen, types)
        rows = [{"icao": t, "status": "pending"} if results[t] is None
                else self._net_summary(t, results[t], own=t == chosen) for t in types]
        out = {"rows": rows, "chosen": chosen, "fleet": int(float(q.get("fleet") or 1)),
               "lf_ref": float(q.get("lf") or 0.8), "dropped_ctx": dropped}
        if pend["types_left"]:
            out.update(pending=True, progress=pend)
        return out

    # Что человек задаёт у типа в панели «Типы и парк» (решение 221):
    # бортов, кресел рейсом и ставки. Тип без своего — как в шапке сети
    # (борты) или своими ставками из разбора ядра (остальное).
    TSET_KEYS = ("fleet", "seats", "lease", "util_h", "maint_fh", "maint_fc")

    @classmethod
    def tset(cls, raw: str) -> dict:
        """«A320:fleet=20;seats=186|E195:fleet=24» → {"A320": {"fleet": "20", …}, …}."""
        out: dict[str, dict] = {}
        for part in (raw or "").split("|"):
            t, _, rest = part.partition(":")
            t = t.strip().upper()
            if not t:
                continue
            for kv in rest.split(";"):
                k, _, v = kv.partition("=")
                k, v = k.strip(), v.strip()
                if k in cls.TSET_KEYS and v:
                    try:
                        float(v)
                    except ValueError:
                        continue
                    out.setdefault(t, {})[k] = v
        return out

    @staticmethod
    def _report_schedules(q, types):
        """Decode only schedules. Prices, costs and demand always come from network()."""
        raw = q.get("plans")
        if not raw:
            if q.get("comparison") in ("own", "sized"):
                raise ValueError
            return {}
        base = q.get("base", "")
        if (q.get("period") != "year" or q.get("hub_only") != "1" or not q.get("pick_share")
                or not q.get("pick_pax") or not re.fullmatch("[A-Z0-9]{3,4}", base)
                or q.get("comparison") not in ("own", "fixed", "sized") or q.get("mode", "fleet") != "fleet"):
            raise ValueError
        schedules = {}
        for plan in raw.split("|"):
            ac, n, routes = plan.split(":")
            if ac not in types or ac in schedules or not re.fullmatch("[1-9][0-9]{0,5}", n):
                raise ValueError
            freqs = {}
            for route in routes.split(","):
                dest, f = route.split("=")
                if (not re.fullmatch("[A-Z0-9]{3,4}", dest) or dest in freqs or dest == base
                        or not re.fullmatch("[1-9][0-9]{0,4}", f)):
                    raise ValueError
                freqs[dest] = f
            if len(freqs) > 1000:
                raise ValueError
            schedules[ac] = dict(fleet=n, airports=",".join([base, *freqs]),
                                 freqs=",".join(f"{base}-{k}:{v}" for k, v in freqs.items()))
        if set(schedules) != set(types):
            raise ValueError
        if q["comparison"] == "sized":
            if len({frozenset(s["freqs"].split(",")) for s in schedules.values()}) != 1:
                raise ValueError
        if q["comparison"] == "fixed":
            return dict.fromkeys(types, schedules[types[0]])
        return schedules

    def _net_by_type(self, q: dict, chosen: str, types: list, *, schedules=None) -> tuple[dict, dict, list]:
        """Сеть на каждом типе: {тип: ответ `network` | None, пока считается}."""
        ts = self.tset(q.get("tset", ""))
        own_sets = [x for x in (q.get("set") or "").split("~") if x]
        foreign_sets = [x for x in own_sets
                        if not (x.startswith("charge_context.")
                                and x.split("=")[0].split(".")[-1] in self.TYPE_CTX)]
        results, pend = {}, {"done": 0, "total": 0, "types_left": 0}
        for t in types:
            q2 = dict(q, ac=t)
            q2.pop("types", None)
            q2.pop("tset", None)
            if t != chosen:
                # Кресла шапки — компоновка выбранного типа; чужому типу —
                # его собственная, если в панели не задана своя.
                for k in ("util_h", "lease", "lease_observation", "maint_fh", "maint_fc", "seats"):
                    q2.pop(k, None)
                # A picked plan has a common usable-hours budget after reserve.
                if q.get("pick_share") and q.get("pick_pax") and q.get("util_h"):
                    q2["util_h"] = q["util_h"]
                q2["set"] = "~".join(foreign_sets)
            q2.update(ts.get(t) or {})
            if schedules:
                q2.update(schedules[t])
                q2.pop("plans", None)
                q2.pop("comparison", None)
            r = self.network(q2, ip="")
            if r.get("pending"):
                pr = r.get("progress") or {}
                pend["done"] += pr.get("done", 0)
                pend["total"] += pr.get("total", 0)
                pend["types_left"] += 1
                if pr.get("queue"):
                    pend["queue"] = min(pend.get("queue") or 10 ** 6, pr["queue"])
                results[t] = None
                continue
            results[t] = r
        dropped = sorted({x.split("=")[0].split(".")[-1] for x in own_sets}
                         - {x.split("=")[0].split(".")[-1] for x in foreign_sets})
        return results, pend, dropped

    def fleet_report(self, q: dict, ip: str = "") -> tuple[dict, dict | None]:
        """Отчёт по парку (Ф5) по тем же вводам, что сравнение сети.

        Возвращает (отчёт, ответы сети по типам) — второе нужно выгрузке в
        Excel. Пока какой-то тип считается — `pending`, как у сравнения;
        лимит тяжёлых обращений тот же: отчёт по уже посчитанному
        сравнению берётся из кэша и лимит не тратит.
        """
        from .fleetreport import build
        chosen = (q.get("ac") or "").upper()
        types = list(dict.fromkeys(t for t in (q.get("types") or "").upper().split(",") if t))
        if not types:
            return {"error": "не выбрано ни одного типа"}, None
        if len(types) > self.NET_CMP_MAX:
            return {"error": f"типов {len(types)}, предел {self.NET_CMP_MAX} за один отчёт"}, None
        try:
            schedules = self._report_schedules(q, types)
        except ValueError:
            return {"error": "Проверьте состав парка и расписания сравнения"}, None
        key = (self.ws, ip, tuple(types), q.get("plans"), q.get("comparison"), q.get("airports"), q.get("base"), q.get("month"),
               q.get("period"), q.get("tset"), q.get("seats"))
        seen = self.__dict__.setdefault("_netcmp_seen", {})
        if key not in seen:
            if ip and not self.allow(ip):
                return {"error": f"слишком часто: отчёт по парку — не чаще "
                                 f"{self.HEAVY_PER_MIN} в минуту с адреса"}, None
            if len(seen) > 200:
                seen.clear()
            seen[key] = True
        results, pend, dropped = self._net_by_type(q, chosen, types, schedules=schedules)
        if pend["types_left"]:
            return {"pending": True, "progress": pend}, None
        acs = self.aircraft()
        names = {a["icao"]: a["name"] for a in acs}
        geom = {a["icao"]: a.get("geom") for a in acs}
        any_r = next((r for r in results.values() if r and r.get("network")), {}) or {}
        # Допущения плана — из запроса; цена к рынку по умолчанию та же,
        # что у сети на витрине.
        assume = {k: q.get(k) for k in ("share", "price", "elasticity", "lf_target", "min_freq",
                                         "reserve", "share_cap", "fare_conv", "mode")}
        if not assume["price"] and q.get("fare_mult"):
            assume["price"] = q["fare_mult"]
        # Загрузка сети над глобусом — она же загрузка отчёта, пока в
        # отчёте не задана своя: иначе экран и отчёт считали бы разное.
        if not assume["lf_target"] and q.get("lf"):
            assume["lf_target"] = q["lf"]
        ts = self.tset(q.get("tset", ""))
        inputs = {"mode": assume.get("mode") or "fleet",
                  "fleet": {t: int(float((ts.get(t) or {}).get("fleet") or q.get("fleet") or 1))
                            for t in types},
                  "seats": {t: int(float(v["seats"])) for t, v in ts.items() if v.get("seats")}
                  | ({chosen: int(float(q["seats"]))} if q.get("seats") and chosen
                     and not (ts.get(chosen) or {}).get("seats") else {}),
                  "freqs": self._pairs_q(q.get("freqs", ""), int),
                  "fares": self._pairs_q(q.get("fares", "")),
                  "market": self._pairs_q(q.get("market", "")),
                  "lf": float(q.get("lf") or 0.8)}
        if schedules:
            inputs["fleet"] = {t: int(s["fleet"]) for t, s in schedules.items()}
            inputs["schedules"] = {t: self._pairs_q(s["freqs"], int) for t, s in schedules.items()}
            inputs["freqs"] = {} if q["comparison"] == "own" else inputs["schedules"][types[0]]
        if (any_r.get("network") or {}).get("pick_demand"):
            inputs["comparison"] = q.get("comparison") if schedules else "fixed"
            inputs["reference"] = types[0]
            inputs["robust"] = q.get("scenario") == "robust"
            inputs["pick_demand"] = any_r["network"]["pick_demand"]
        chosen_result = results.get(chosen) or {}
        selection = (chosen_result.get("network") or chosen_result.get("fleet") or {}).get("lease_observation")
        if selection:
            inputs["lease_observation"] = dict(selection)
        rep = build(results, assume=assume, chosen=chosen, names=names, geom=geom, context={
            "base": any_r.get("base"), "carrier": any_r.get("carrier"),
            "airports": sorted({p[k] for r in results.values() if r for p in r.get("pairs") or []
                                for k in ("a", "b") if p.get(k)}),
            "month": int(q["month"]) if q.get("month") else None,
            "as_of": any_r.get("as_of"), "dropped_ctx": dropped,
            "market_given": bool(q.get("market")), "fares_given": bool(q.get("fares")),
            "freqs_given": bool(q.get("freqs")), "inputs": inputs})
        # Decompose the reference-vs-rival gap only with the same fleet size.
        # This is one extra network calculation, using the existing cost cache.
        if inputs.get("comparison") == "own" and not rep.get("error"):
            from .fleetreport import TypePlan
            anchor = next(t for t in rep["types"] if t["icao"] == types[0])
            rivals = [t for t in rep["types"] if t is not anchor and t["status"] == "ok"]
            if rivals and anchor["status"] == "ok":
                rival = min(rivals, key=lambda t: t["rank"])
                ac = rival["icao"]
                if (schedules[ac]["fleet"] == schedules[types[0]]["fleet"]
                        and inputs["schedules"][ac] != inputs["schedules"][types[0]]):
                    check, wait, _ = self._net_by_type(q, chosen, [ac], schedules={ac: schedules[types[0]]})
                    if wait["types_left"]:
                        return {"pending": True, "progress": wait}, None
                    if check[ac].get("network"):
                        tp = TypePlan(ac, check[ac])
                        shared = tp.plan_fleet(rep["assume"])
                        actual = {p["key"]: p["freq"] for p in shared["pairs"]}
                        if not tp.cut and not shared["overbooked"] and actual == inputs["schedules"][types[0]]:
                            rep["schedule_effect"] = dict(aircraft=ac, reference=types[0],
                                shared_gap=anchor["plan"]["result"] - shared["result"],
                                own_gain=rival["plan"]["result"] - shared["result"])
        return rep, results

    def fleet_report_html(self, q: dict, ip: str = "", *, theme="dark") -> tuple[int, str]:
        """Документ отчёта: тёмный — страница сайта, светлый — для PDF."""
        from .fleetreport_doc import Doc, back_to_fleet, render, share_line, toolbar
        from .ui import css
        lang = q.get("lang") if q.get("lang") in ("ru", "en", "de") else "ru"
        cur, rate = (q.get("cur") or "EUR").upper(), 1.0
        if cur != "EUR":
            try:
                rate = float(((self.fx({}) or {}).get("rates") or {}).get(cur, {}).get("rate") or 0)
            except Exception:                              # noqa: BLE001
                rate = 0.0
            if not rate:
                cur, rate = "EUR", 1.0
        rep, _ = self.fleet_report(q, ip)
        D = Doc(lang, cur, rate)
        if rep.get("error"):
            return (400, f'<!doctype html><html><head><meta charset="utf-8">'
                         f'<meta name="viewport" content="width=device-width,initial-scale=1">'
                         f'<style>{css(inline_fonts=False)}</style></head><body class="doc" '
                         f'style="padding:40px 24px"><p>{D.T("Не собрать.")} {html_escape(rep["error"])}</p>'
                         + (f'<p><a href="/report?{html_escape(urllib.parse.urlencode(dict(q, mode="fleet")))}">'
                            f'{back_to_fleet(D)}</a></p>' if q.get("mode") == "share" else "")
                         + '</body></html>')
        if rep.get("pending"):
            # Та же зона ожидания, что на витрине: страница перезагружается
            # раз в две секунды, фраза эфира — новая на каждой загрузке.
            import random
            pr = rep.get("progress") or {}
            ph = D.T(random.choice(LOADER_PHRASES))
            if pr.get("total"):
                sub = f'{pr.get("done", 0)} / {pr["total"]} {D.T("пар посчитано")}'
            elif pr.get("queue"):
                sub = f'{D.T("в очереди на взлёт:")} {pr["queue"]}'
            else:
                sub = D.T("ядро считает каждое плечо сети")
            return (202, f'<!doctype html><html><head><meta charset="utf-8">'
                         f'<meta http-equiv="refresh" content="2">'
                         f'<meta name="viewport" content="width=device-width,initial-scale=1">'
                         f'<style>{css(inline_fonts=False)}{LOADER_CSS}</style></head>'
                         f'<body style="margin:0;min-height:100vh;background:var(--bg)">'
                         f'{LOADER_SVG.format(ph=html_escape(ph), sub=html_escape(sub))}</body></html>')
        types = [t["icao"] for t in rep.get("types") or [] if t.get("status") == "ok"]
        tb = toolbar(D, q, rep["assume"], types, share_line(D, rep)) if theme == "dark" else ""
        return 200, render(rep, theme=theme, lang=lang, cur=cur, rate=rate, toolbar=tb,
                           css_text=css(inline_fonts=(theme == "light")), hl=q.get("hl"))

    @staticmethod
    def _net_summary(t: str, r: dict, own: bool) -> dict:
        """Строка сравнения: те же пять чисел, что над глобусом, и состав."""
        n, fl = r.get("network"), r.get("fleet") or {}
        pairs = r.get("pairs") or []
        cut: dict[str, int] = {}
        for p in pairs:
            if p.get("status") != "ok":
                cut[p.get("status") or "?"] = cut.get(p.get("status") or "?", 0) + 1
        row = {"icao": t, "status": "ok" if n else "failed", "why": r.get("error") or "",
               "own_rates": own, "pairs_total": len(pairs), "cut": cut,
               "lease_eur_month": (n or fl).get("lease_eur_month"),
               "lease_prov": (n or fl).get("lease_prov"),
               "lease_observation": (n or fl).get("lease_observation"),
               "util_h_month": (n or fl).get("util_h_month"),
               "util_prov": (n or fl).get("util_prov"),
               "maint_fh": (n or fl).get("maint_fh"), "maint_fc": (n or fl).get("maint_fc"),
               "maint_prov": (n or fl).get("maint_prov")}
        if not n:
            return row
        if "annual" in n:
            row["annual"] = n["annual"]
        np_ = n.get("pairs") or []
        row.update(
            pairs_in=len(np_),
            excluded=len(n.get("excluded") or []),
            freq_week=sum(x.get("freq_week", 0) for x in np_),
            seats_month=sum(x.get("seats_month", 0) for x in np_),
            pax_month=sum(x.get("pax_month", 0) for x in np_),
            revenue_month=sum(x.get("revenue_month", 0) for x in np_),
            # Сколько нынешнего потока нужно — единственное, что в сети
            # держит большой борт от «везёт больше, потому что больше»:
            # загрузка у всех одна, и без потока сравнение льстит размеру.
            need_max=max((x["need_share"] for x in np_ if x.get("need_share") is not None),
                         default=None),
            need_known=sum(1 for x in np_ if x.get("need_share") is not None),
            need_over=sum(1 for x in np_ if (x.get("need_share") or 0) > 1),
            hours_used=n.get("hours_used"), fleet=n.get("fleet"),
            breakeven_lf=n.get("breakeven_lf"), profit_at_ref=n.get("profit_at_ref"),
            fare_mult_breakeven=n.get("fare_mult_breakeven"),
            lease_breakeven=n.get("lease_breakeven"),
            fuel_price_breakeven=n.get("fuel_price_breakeven"),
            fuel_price_now=n.get("fuel_price_now"),
            seats_per_ac=next((l.get("seats") for p in pairs for l in (p.get("legs") or [])
                               if l.get("seats")), None),
            warnings=len(n.get("warnings") or []) + len(n.get("core_warnings") or []))
        return row

    def _start_net_job(self, form_key, airports, base, kw, ov, scope, guest) -> dict:
        """Поток формирования сети на отдельном соединении с базой."""
        from contextlib import nullcontext
        from .econ import route_economics
        from .netpool import GuestSnapshot, network_store
        from .network import fleet_from_core, form_network
        from .store import Store
        job = {"error": None, "progress": {"done": 0, "total": 0, "last": "", "queue": 0}}
        cls = type(self)
        cls._net_setup(public=bool(getattr(self, "public", False)))
        with cls._net_queue_lock:
            if sum(1 for j in cls._net_queue if not j.get("started")) >= cls.NET_QUEUE_MAX:
                job["error"] = (f"сейчас сеть собирают {len(cls._net_queue)} человек — "
                                "очередь полна, попробуйте через минуту")
                return job
            cls._net_queue.append(job)
        self._net_jobs[form_key] = job

        def progress(done, total, key):
            job["progress"].update(done=done, total=total, last=key)

        def queue_pos():
            with cls._net_queue_lock:
                waiting = [j for j in cls._net_queue if not j.get("started")]
                for i, j in enumerate(waiting):
                    j["progress"]["queue"] = i + 1

        def store_result(pairs, fleet, ms, legs, detours):
            with (self.gdb.lock if guest is not None else nullcontext()):
                current = guest is None or GuestSnapshot.read(self.gdb, guest.ws) == guest
                with self._net_lock:
                    self._net_jobs.pop(form_key, None)
                    if not current:
                        return
                    self._leg_cache.setdefault(scope, {}).update(legs)
                    self._detour_cache.update(detours)
                    if sum(len(v) for v in self._leg_cache.values()) > 4000:
                        self._leg_cache.clear()
                    if len(self._detour_cache) > 2000:
                        self._detour_cache.clear()
                    if len(self._net_cache) >= self.NET_CACHE:
                        self._net_cache.pop(next(iter(self._net_cache)))
                    self._net_cache[form_key] = (pairs, fleet, ms)

        def run():
            queue_pos()
            cls._net_sem.acquire()
            job["started"] = True
            job["progress"]["queue"] = 0
            queue_pos()
            t0 = time.monotonic()
            codes = {str(c).upper() for c in airports} | {base}
            with self._net_lock:
                previous = self._leg_cache.get(scope, {})
                seed = {k: v for k, v in previous.items() if k[0] in codes and k[1] in codes}
                detours = dict(self._detour_cache)
            if cls._net_pool is not None:
                jid = f"{id(job)}-{t0}"
                try:
                    path = str(self.store.path)
                    fut = cls._net_pool.submit(jid, job, path, guest, scope, list(airports), base,
                                               dict(kw), dict(ov or {}), seed, detours)
                    pairs, fleet, ms, new_legs, new_det = fut.result()
                    store_result(pairs, fleet, ms, new_legs, new_det)
                except Exception as exc:                       # noqa: BLE001
                    job["error"] = f"{type(exc).__name__}: {exc}"
                finally:
                    cls._net_pool.forget(jid)
                    cls._net_sem.release()
                    with cls._net_queue_lock:
                        if job in cls._net_queue:
                            cls._net_queue.remove(job)
                    queue_pos()
                return
            try:
                base_store = Store(self.store.path, shared=True)
                try:
                    with network_store(base_store, guest) as store:
                        pairs = form_network(store, airports, base=base, aircraft=kw["aircraft"],
                                             as_of=kw.get("as_of"), month=kw.get("month"),
                                             overrides=ov or None, operator=kw.get("operator", "*"),
                                             leg_cache=seed, detour_cache=detours,
                                             progress=progress, seats=kw.get("seats"),
                                             aircraft_age=kw.get("aircraft_age"), hub_only=kw["hub_only"],
                                             annual=kw.get("annual", False))
                        ok = [p for p in pairs if p.status == "ok"]
                        fleet = None
                        if ok:
                            fleet = fleet_from_core(route_economics, store, ok[0].a, ok[0].b,
                                                    aircraft=kw["aircraft"], as_of=kw.get("as_of"),
                                                    month=kw.get("month"), overrides=ov or None,
                                                    operator=kw.get("operator", "*"),
                                                    seats=kw.get("seats"), aircraft_age=kw.get("aircraft_age"))
                finally:
                    base_store.db.close()
                store_result(pairs, fleet, round((time.monotonic() - t0) * 1000), seed, detours)
            except Exception as exc:                           # noqa: BLE001
                job["error"] = f"{type(exc).__name__}: {exc}"
            finally:
                cls._net_sem.release()
                with cls._net_queue_lock:
                    if job in cls._net_queue:
                        cls._net_queue.remove(job)
                queue_pos()

        threading.Thread(target=run, daemon=True, name="net-form").start()
        return job

    # Условия начисления, которые определяет ТИП (решение 78). В сравнении
    # они сняты у всех: заданные пользователем для A320, они переехали бы
    # на E195 и дали бы ему шумовой сбор A320. Что снято — в ответе.
    TYPE_CTX = ("noise_cat", "ac_class", "stand_group", "body_class")

    def compare(self, q: dict) -> dict:
        """Типы при ЗАДАННЫХ пассажирах, а не при одинаковой загрузке.

        Решение 91: одинаковая загрузка у всех типов молча предполагает,
        что большой борт находит больше пассажиров, то есть протаскивает
        модель спроса. Спрос здесь — вход: пассажиров на рейс. У каждого
        типа своя загрузка при них, а кому кресел не хватает — «нельзя».
        """
        kw = self._kwargs(q)
        kw.pop("seats", None)                    # кресла — из компоновки каждого типа
        # Снять условия типа из --set до разбора: они приходят строками
        # charge_context.<ап>.<ключ>=…
        sets = [x for x in q.get("set", "").split("~") if x]
        dropped = sorted({x.split("=")[0].split(".")[-1] for x in sets
                          if x.startswith("charge_context.")
                          and x.split("=")[0].split(".")[-1] in self.TYPE_CTX})
        # Снять только условия типа: _kwargs уже объединил ручные ставки,
        # настройки места и явно выбранную публикацию лизинга.
        kw["overrides"] = {k: v for k, v in (kw.get("overrides") or {}).items()
                           if not (k.startswith("charge_context.")
                                   and k.split(".")[-1] in self.TYPE_CTX)}
        pax = float(q.get("pax") or 0)
        try:
            legs = self._legs(q, pax)
        except ValueError as exc:
            return {"error": str(exc)}
        want = [t for t in (q.get("types") or "").upper().split(",") if t]
        if not want:
            want = [t["icao"] for t in self.aircraft() if t["usable"]]
        rows = [self._compare_type(t, legs, kw) for t in want]
        # Порядок: выполнимые по себестоимости на пассажира, потом
        # невыполнимые, потом маленькие, потом сбои.
        rank = {"ok": 0, "infeasible": 1, "too_small": 2, "failed": 3}
        rows.sort(key=lambda r: (rank[r["status"]], r.get("cost_per_pax") or 0))
        return {"pax": pax if len(legs) == 1 else max(lg["pax"] for lg in legs),
                "rows": rows, "dropped_ctx": dropped,
                "legs": [{"origin": lg["o"], "destination": lg["d"], "pax": lg["pax"]} for lg in legs],
                "route": {"origin": legs[0]["o"], "destination": legs[0]["d"]},
                "note": ("условия типа сняты у всех типов: " + ", ".join(dropped)
                         if dropped else "")}

    MAX_LEGS = 8

    def _legs(self, q: dict, pax: float) -> list[dict]:
        """Участки для подбора типа (Ф1, решение 188).

        Без `legs` — один участок, текущий маршрут. С `legs` — строка
        `FRA-BCN:150~FRA-LIS:120`: тип подходит, только если выполним на
        каждом, — так выбирают борт под несколько линий сразу. Пассажиры
        участка не указаны — берутся общие `pax`.
        """
        raw = [x.strip() for x in (q.get("legs") or "").split("~") if x.strip()]
        if not raw:
            return [{"o": self.resolve(q.get("origin", "FRA")),
                     "d": self.resolve(q.get("destination", "BCN")), "pax": pax}]
        if len(raw) > self.MAX_LEGS:
            raise ValueError(f"участков {len(raw)}, предел {self.MAX_LEGS}: подбор типа под "
                             f"всю сеть — отчёт по парку (Ф5)")
        out = []
        for x in raw:
            route, _, n = x.partition(":")
            parts = [p for p in re.split(r"[\s\-–—>→]+", route) if p]
            if len(parts) != 2:
                raise ValueError(f"участок {x!r}: нужно «откуда-куда» или «откуда-куда:пассажиров»")
            try:
                lp = float(n) if n.strip() else pax
            except ValueError:
                raise ValueError(f"участок {x!r}: пассажиры не число") from None
            o, d = self.resolve(parts[0]), self.resolve(parts[1])
            # Аэропорт без записи — ошибка ввода, а не свойство типа: один
            # ответ сразу, а не тридцать семь одинаковых «сбоев».
            known = {a["key"] for a in self.airports()}
            for c in (o, d):
                if c not in known:
                    raise ValueError(f"аэропорта {c} нет в справочнике ({x})")
            out.append({"o": o, "d": d, "pax": lp})
        return out

    def _compare_type(self, t: str, legs: list[dict], kw: dict) -> dict:
        """Один тип на всех участках; сумма — по рейсам, по одному на участок."""
        from .econ import load_aircraft, route_economics
        row = {"icao": t, "status": "failed", "why": ""}
        try:
            with self.lock:
                ac = load_aircraft(self.store, t, kw.get("as_of"), kw.get("operator", "*"))
            if kw.get("seats") is not None:
                ac.seats, ac.seats_source = int(kw["seats"]), "задано"
            row.update(name=ac.name, seats=ac.seats, seats_source=ac.seats_source)
            if any(lg["pax"] <= 0 for lg in legs):
                row.update(why="не задано число пассажиров")
                return row
            big = max(legs, key=lambda lg: lg["pax"])
            if big["pax"] > ac.seats:
                # Не «нельзя» модели, а нехватка кресел: отдельный статус,
                # чтобы не смешивать с перегрузом и баками.
                row.update(status="too_small",
                           why=f"{int(big['pax'])} пассажиров при {ac.seats} креслах"
                               + (f" ({big['o']}–{big['d']})" if len(legs) > 1 else ""))
                return row
            per, cost = [], 0.0
            for lg in legs:
                k = dict(kw, aircraft=t, load_factor=lg["pax"] / ac.seats)
                if (k.get("lease_observation") or {}).get("icao") != t:
                    other = k.pop("lease_observation", None)
                    if other and other.get("applied"):
                        path = f"fleet_economics.*/{other['icao']}/lease_eur_month"
                        k["overrides"] = {key: value for key, value in (k.get("overrides") or {}).items()
                                          if key != path}
                with self.lock:
                    res = route_economics(self.store, lg["o"], lg["d"], **k)
                tier = next((st for st in res.trace if st.label == "Ярус расхода"), None)
                c = sum(res.cost.values())
                cost += c
                per.append({"o": lg["o"], "d": lg["d"], "pax": lg["pax"], "res": res,
                            "cost": c, "tier": tier,
                            "km": (res.distance_nm or 0) * 1.852,
                            # Запас: сколько ещё пассажиров влезет — по креслам
                            # и по массе на этой дальности, что меньше.
                            "head": min(ac.seats, res.max_pax or 0) - lg["pax"]
                                    if res.max_pax is not None else None})
            bad = next((p for p in per if not p["res"].feasible), None)
            # Статьи по всем участкам (замечание 9): выбор типа делается не по
            # итогу, а по тому, из чего он сложен — топливо против владения.
            items: dict[str, float] = {}
            iprov: dict[str, str] = {}
            for p in per:
                for k, v in p["res"].cost.items():
                    items[k] = items.get(k, 0.0) + v
                    iprov[k] = p["res"].cost_prov.get(k, "?")
            row["items"] = [{"item": k, "label": _COST_RU.get(k, k), "eur": v, "prov": iprov[k]}
                            for k, v in sorted(items.items(), key=lambda kv: -kv[1])]
            pax_sum = sum(p["pax"] for p in per)
            seat_km = sum(ac.seats * p["km"] for p in per)
            fuel = sum(p["res"].fuel_kg for p in per)
            heads = [p for p in per if p["head"] is not None]
            tight = min(heads, key=lambda p: p["head"]) if heads else None
            first = per[0]
            why = ""
            if bad:
                why = "; ".join(l.get("text", "") for l in (bad["res"].feasibility or {}).get("limits", []))
                if len(legs) > 1:
                    why = f"{bad['o']}–{bad['d']}: {why}"
            row.update(
                status="infeasible" if bad else "ok", why=why,
                limits=[l.get("key") for l in ((bad or first)["res"].feasibility or {}).get("limits", [])]
                       if bad else [],
                lf=pax_sum / (ac.seats * len(per)), cost_total=cost, cost_per_pax=cost / pax_sum,
                # Распространение уже внутри себестоимости, поэтому средний
                # тариф в ноль по участкам — та же сумма на тех же пассажиров.
                breakeven_fare_eur=first["res"].breakeven_fare_eur if len(per) == 1
                                   else cost / pax_sum,
                cask=cost / seat_km * 100 if seat_km else None,
                fuel_kg=fuel, fuel_per_pax=fuel / pax_sum,
                block_h=sum(p["res"].block_h for p in per),
                lease_eur_month=first["res"].inputs.get("fleet", {}).get("lease_eur_month"),
                max_pax=first["res"].max_pax if len(per) == 1 else (
                    tight["res"].max_pax if tight else None),
                headroom=tight["head"] if tight else None,
                headroom_leg=f"{tight['o']}–{tight['d']}" if tight and len(per) > 1 else "",
                tier=first["tier"].value if first["tier"] else None,
                tier_note=first["tier"].subst if first["tier"] else "",
                default_share=sum(p["res"].default_share() * p["cost"] for p in per) / cost if cost else 0,
                unused=sorted({w for p in per for w in p["res"].warnings if "не используется" in w}),
                legs=[{"leg": f"{p['o']}–{p['d']}", "cost": p["cost"], "pax": p["pax"],
                       "ok": p["res"].feasible, "head": p["head"]} for p in per] if len(per) > 1 else [])
        except KeyError as exc:
            row.update(status="failed", why=str(exc).strip("'"))
        except Exception as exc:                          # noqa: BLE001
            row.update(status="failed", why=f"{type(exc).__name__}: {exc}")
        return row

    USER_SRC = "aircraft_user"

    def _user_dir(self) -> Path:
        reg = (self.registry.get("sources", {}) if isinstance(self.registry, dict)
               else getattr(self.registry, "sources", {}))
        return Path((reg.get(self.USER_SRC) or {}).get("path") or "data/aircraft/user")

    def aircraft_designer_save(self, body: dict) -> dict:
        """3D -> our EXISTING aircraft parser and guest-only storage.

        A rejected engine variant cannot silently inherit the parent type's
        fuel model. Save is acknowledged only after reading the committed doc
        AND the numeric facts back from the workspace overlay.
        """
        from . import aircraft_designer as ad
        if self.public and not self.ws:
            return {"error": "Create a workspace on FlightCost before saving a 3D aircraft",
                    "need_workspace": True}
        if not self.ws or not self.gdb:
            return {"error": "3D integration saves only to a guest workspace"}
        if not isinstance(body, dict):
            raise ValueError("Expected JSON object")
        design = ad.validate_design(body.get("design"))
        ac = design["aircraft"]
        from .designer_route import saved_model
        model = saved_model(design)
        key = ad.new_user_key(ac["icao"], body.get("requestId"))
        old = self.gdb.get_doc(self.ws, "aircraft", key)
        if old is not None and (old.get("aircraft_designer") or {}).get("design") != design:
            raise ValueError("Design request ID already used for another design")
        def verified() -> bool:
            stored = self.gdb.get_doc(self.ws, "aircraft", key)
            if not stored or (stored.get("aircraft_designer") or {}).get("design") != design:
                return False
            expected = {"oew_t": design["weights"]["oew_kg"] / 1000,
                        "mtow_t": design["weights"]["mtow_kg"] / 1000,
                        "mlw_t": design["weights"]["mlw_kg"] / 1000,
                        "fuel_capacity_t": design["weights"]["fuel_capacity_kg"] / 1000,
                        "seats_typical": design["aircraft"]["seats"]}
            return all((v := self.store.value("aircraft", f"{key}/{field}")) is not None
                       and abs(v - expected_value) < 0.000001
                       for field, expected_value in expected.items())
        if old is not None:
            if not verified():
                raise ValueError("Replayed design exists but workspace facts differ")
            return {"ok": True, "icao": key, "id": key, "workspace": True,
                    "engine_match": old.get("aircraft_designer", {}).get("engine_match", False),
                    "burn_inherited": bool(old.get("burn")),
                    "seats": design["aircraft"]["seats"],
                    "route_model": model, "mzfw_stored_not_enforced": model is None, "replayed": True}
        ref = self.aircraft_type({"icao": ac["icao"]})
        if ref.get("error"):
            raise ValueError("Base FlightCost aircraft type not found")
        ref_engine = next((str(f.get("text") or "") for f in ref["fields"] if f["field"] == "engine"), "")
        draft = self.aircraft_draft({"icao": ac["icao"], "as": key})
        if draft.get("error"):
            return {"error": draft["error"]}
        doc, matches = ad.make_workspace_doc(draft, design, user_icao=key,
                                             reference_engine=ref_engine)
        doc["aircraft_designer"]["engine_match"] = matches
        doc["aircraft_designer"]["reference_engine"] = ref_engine
        # Other models may still be previewed, but their fuel estimate
        # cannot be stamped 'same engine' by a design imported from 3D.
        # Existing guest writer is multi-step, so clean up any partially
        # created *new* key on failure. Never touch pre-existing user types.
        try:
            result = self.aircraft_save(doc)
            if not result.get("ok") or result.get("icao") != key:
                raise ValueError(result.get("error", "3D workspace write failed"))
            if not verified():
                raise ValueError("Workspace did not persist the full 3D cabin and masses")
        except Exception:
            self.aircraft_delete({"icao": key})
            raise
        return {"ok": True, "icao": key, "id": key, "workspace": True,
                "seats": design["aircraft"]["seats"], "engine_match": matches,
                "burn_inherited": bool(doc.get("burn")),
                "route_model": model, "mzfw_stored_not_enforced": model is None}

    def aircraft_save(self, doc: dict) -> dict:
        """Форма -> тот же разбор, что у файла -> файл каталога -> факты.

        Здесь нет отдельной приёмки: автор формы и есть тот человек,
        который принимал бы предложение (решение 4 говорит «человек
        принимает», и он принимает — нажатием). Проверки те же, что у
        файла: словарь полей, обязательные поля, издатель, якорь с
        источником, цена ошибки у неточности.
        """
        from .parsers.aircraft_user import _one
        if self.public and not self.ws:
            return {"error": "публичная витрина: чтобы сохранить свой тип, создайте "
                             "рабочее место — оно ваше по секретной ссылке",
                    "need_workspace": True}
        today = date.today().isoformat()
        doc = dict(doc)
        doc.setdefault("valid_from", today)
        doc["checked_at"] = today
        for k in ("fields", "burn", "fleet"):
            if isinstance(doc.get(k), dict):
                doc[k] = {a: b for a, b in doc[k].items() if b not in ("", None)}
        if not (doc.get("burn") or {}).get("analog"):
            doc.pop("burn", None)
        if not doc.get("fleet"):
            doc.pop("fleet", None)
            doc.pop("fleet_source", None)
        ctx = {"source_id": self.USER_SRC, "sha": None,
               "extracted_by": "form:aircraft_user@1", "node": "src_aircraft_user"}
        facts = _one(doc, ctx)                      # отказ — ValueError словами
        key = facts[0].key.split("/")[0]
        if self.ws:
            # Гость: тот же разбор, но в свой слой; файла нет, каталог —
            # экспорт места. Чужой код (A320) переопределить нельзя — только
            # USER:… — иначе своё значение молча подменило бы справочник.
            if not key.startswith("USER:"):
                return {"error": f"{key} — код справочника; свой тип заводится под "
                                 f"ключом USER:…"}
            by_domain: dict[str, list] = {}
            for f in facts:
                by_domain.setdefault(f.domain, []).append(f)
            st = {}
            for dom, fs in by_domain.items():
                st[dom] = self.gdb.replace_facts(self.ws, dom, key, fs, today)
            doc["icao"] = key
            self.gdb.put_doc(self.ws, "aircraft", key, doc)
            return {"ok": True, "icao": key, "workspace": True, "stats": st}
        with self.lock:
            other = self.store.db.execute(
                """SELECT DISTINCT source_id FROM facts WHERE domain='aircraft'
                   AND valid_to IS NULL AND key LIKE ? AND source_id != ?""",
                (key + "/%", self.USER_SRC)).fetchall()
        if other:
            return {"error": f"{key} заведён источником {other[0][0]} и здесь не "
                             f"редактируется — создайте свой тип на его основе под "
                             f"ключом USER:…"}
        # Файл — прежде фактов: если запись в базу упадёт, каталог уже
        # верен, и `fca refresh --only aircraft_user` восстановит базу.
        d = self._user_dir(); d.mkdir(parents=True, exist_ok=True)
        path = d / (key.replace(":", "_") + ".json")
        doc["icao"] = key
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        with self.lock:
            st = self.store.commit_facts(facts)
            gone = self.store.retire_missing("aircraft", self.USER_SRC, prefixes=[key],
                                             keep=[f.key for f in facts], as_of=today)
            self.store.mark_source(self.USER_SRC, status="ok",
                                   message=f"{key} сохранён с формы: {st}")
        return {"ok": True, "icao": key, "file": str(path), "stats": st, "retired": gone}

    def aircraft_delete(self, body: dict) -> dict:
        """Снятие своего типа с учёта: факты закрываются сегодняшним днём,
        файл каталога убирается. История остаётся (append-only)."""
        key = (body.get("icao") or "").upper()
        if self.ws:
            if not key.startswith("USER:"):
                return {"error": "удалить можно только свой тип USER:…"}
            n = sum(self.gdb.retire_facts(self.ws, d, key) for d in ("aircraft", "aircraft_layout"))
            self.gdb.delete_doc(self.ws, "aircraft", key)
            if not n:
                return {"error": f"у {key} нет действующих фактов в вашем месте"}
            return {"ok": True, "icao": key, "retired": n, "workspace": True}
        if self.public:
            return {"error": "публичная витрина: удаление закрыто без рабочего места"}
        if not key.startswith("USER:"):
            # Обозначатель ИКАО могут делить два источника; удалять
            # разрешено только то, что заведено с формы или из каталога.
            with self.lock:
                other = self.store.db.execute(
                    """SELECT 1 FROM facts WHERE domain='aircraft' AND valid_to IS NULL
                       AND key LIKE ? AND source_id != ?""",
                    (key + "/%", self.USER_SRC)).fetchone()
            if other:
                return {"error": f"{key} заведён не из каталога своих типов"}
        today = date.today().isoformat()
        with self.lock:
            gone = self.store.retire_missing("aircraft", self.USER_SRC, prefixes=[key],
                                             keep=[], as_of=today)
        path = self._user_dir() / (key.replace(":", "_") + ".json")
        if path.exists():
            path.unlink()
        if not gone:
            return {"error": f"у {key} нет действующих фактов из каталога — снимать нечего"}
        return {"ok": True, "icao": key, "retired": gone}

    def aircraft_type(self, q: dict) -> dict:
        """Все факты одного типа с происхождением — страница типа.

        Что показывается: поле, значение, единица, источник, достоверность,
        примечание, дата. Тип не редактируется здесь — редактируется его
        копия в каталоге (см. `aircraft_draft`).
        """
        icao = (q.get("icao") or "").upper()
        with self.lock:
            rows = self.store.db.execute(
                """SELECT key, value, value_text, unit, source_id, confidence,
                          certainty, valid_from, note, source_note, confirm_by
                   FROM facts WHERE domain = 'aircraft' AND valid_to IS NULL
                   AND key LIKE ? ORDER BY key""", (icao + "/%",)).fetchall()
            layouts = self.store.db.execute(
                """SELECT key, value, source_id, confidence FROM facts
                   WHERE domain = 'aircraft_layout' AND valid_to IS NULL
                   AND key LIKE ?""", ("%/" + icao,)).fetchall()
            fleet = self.store.db.execute(
                """SELECT key, value, unit, source_id, confidence FROM facts
                   WHERE domain = 'fleet_economics' AND valid_to IS NULL
                   AND key LIKE ?""", ("%/" + icao + "/%",)).fetchall()
        own = False
        if self.ws and icao.startswith("USER:"):
            g = [r for r in self.gdb.facts(self.ws, "aircraft") if r["key"].startswith(icao + "/")]
            if g:
                own = True
                rows = [(r["key"], r["value"], r["value_text"], r["unit"], r["source_id"],
                         r["confidence"], r["certainty"], r["valid_from"], r["note"],
                         r["source_note"], r["confirm_by"]) for r in g]
                layouts = [(r["key"], r["value"], r["source_id"], r["confidence"])
                           for r in self.gdb.facts(self.ws, "aircraft_layout")
                           if r["key"].endswith("/" + icao)]
        if not rows:
            return {"icao": icao, "error": f"типа {icao} в домене aircraft нет"}
        fields = [{"field": k.split("/", 1)[1], "value": v, "text": t, "unit": u,
                   "source": src, "prov": conf, "certainty": cert, "from": vf,
                   "note": note, "source_note": sn, "confirm_by": cb}
                  for k, v, t, u, src, conf, cert, vf, note, sn, cb in rows]
        try:
            from openap import prop
            physics = icao.lower() in {a.lower() for a in prop.available_aircraft()}
        except Exception:                                  # noqa: BLE001
            physics = None
        try:
            from openap import prop
            analogs = sorted(a.upper() for a in prop.available_aircraft())
        except Exception:                                  # noqa: BLE001
            analogs = []
        # Что работает, если поле ставки пусто: заготовка от массы и кресел
        # (решение 190) — числом в поле, а не словами «из справочника».
        fleet_default = {}
        try:
            from .fleet import parametric
            num = {f["field"]: f["value"] for f in fields if isinstance(f["value"], (int, float))}
            if num.get("mtow_t"):
                pe = parametric(icao, num["mtow_t"], num.get("seats_typical") or num.get("seats_max") or 150)
                from . import toir
                toir.apply(pe, icao, year=date.today().year,
                           usd_per_eur=self.store.value("fx", "USD", date.today().isoformat()))
                fleet_default = {k: getattr(pe, k) for k in (
                    "lease_eur_month", "monthly_hours", "maint_eur_per_fh", "maint_eur_per_fc",
                    "crew_eur_per_fh", "crew_eur_per_fc")}
        except Exception:                                  # noqa: BLE001
            fleet_default = {}
        return {"icao": icao, "fleet_default": fleet_default,
                "name": next((f["note"] for f in fields if f["field"] == "mtow_t"), ""),
                "fields": fields, "physics": physics, "analogs": analogs,
                "editable": (own or not self.public) and all(f["source"] == self.USER_SRC for f in fields),
                "public": self.public, "workspace": own, "has_workspace": bool(self.ws),
                "user": any(f["source"] == "aircraft_user" for f in fields),
                "layouts": [{"operator": k.split("/")[0], "seats": v, "source": s_, "prov": c}
                            for k, v, s_, c in layouts],
                "fleet": [{"operator": k.split("/")[0], "field": k.split("/")[-1],
                           "value": v, "unit": u, "source": s_, "prov": c}
                          for k, v, u, s_, c in fleet]}

    def aircraft_draft(self, q: dict) -> dict:
        """Копия типа как заготовка файла `data/aircraft/user/<код>.json`.

        Паспортные поля переносятся из хранилища; расход — как вариант с
        тем же двигателем (`same_engine`), если у исходного типа есть
        физика, иначе аналог исходного типа с его же якорем. Поля
        источника заполняются подсказками, а не выдумкой: «источник»
        у копии — тот, кто её меняет, и это надо написать.
        """
        from .parsers.aircraft_user import FIELDS
        src = (q.get("icao") or "").upper()
        as_key = (q.get("as") or f"USER:{src}-MY").upper()
        if not q.get("as"):
            # Второй свой вариант того же типа не должен молча перезаписать
            # первый: ключ по умолчанию — свободный.
            have = {a["icao"] for a in self.aircraft()}
            base, n = as_key, 2
            while as_key in have:
                as_key, n = f"{base}-{n}", n + 1
        t = self.aircraft_type({"icao": src})
        if t.get("error"):
            return t
        by = {f["field"]: f for f in t["fields"]}
        fields = {k: by[k]["value"] for k in FIELDS if k in by and by[k]["value"] is not None}
        analog = by["burn_analog"]["text"] if "burn_analog" in by else (src if t["physics"] else None)
        burn = {"analog": analog}
        if analog is None:
            # Ни своей физики, ни аналога: копия считаться не будет — так и
            # сказано, а не подставлен «аналог самого себя».
            burn = None
        elif t["physics"] or by.get("burn_same_engine"):
            burn["same_engine"] = True
            burn["note"] = (f"вариант {src} с тем же двигателем: вычислитель {analog}, "
                            f"множитель 1. Если двигатель другой — снять same_engine и "
                            f"назвать якорь с источником")
        else:
            for k_src, k_dst in (("burn_anchor_kg_per_h", "anchor_kg_per_h"),
                                 ("burn_anchor_mass_t", "anchor_mass_t")):
                if k_src in by and by[k_src]["value"] is not None:
                    burn[k_dst] = by[k_src]["value"]
            # Якорь рейсом (решение 224) — тремя числами; без него копия типа
            # каталога теряла калибровку и считалась бы аналогом «как есть».
            for k in ("kg", "nm", "pax"):
                f = by.get(f"burn_anchor_trip_{k}")
                if f and f["value"] is not None:
                    burn[f"anchor_trip_{k}"] = f["value"]
            burn["anchor_source"] = by["burn_anchor_note"]["text"] if "burn_anchor_note" in by else ""
            burn["note"] = f"скопировано из {src}; якорь и аналог унаследованы — проверить"
        return {
            "icao": as_key,
            "name": f"{t['name'] or src} (свой вариант)",
            "valid_from": date.today().isoformat(),
            "source": f"копия {src} из хранилища ({', '.join(sorted({f['source'] for f in t['fields']}))}) "
                      f"с изменениями — ОПИСАТЬ, что и почему изменено",
            "source_url": "адрес публикации изменённых величин, или «собственное допущение»",
            "publisher": "кто отвечает за изменённые числа",
            "checked_at": date.today().isoformat(),
            # exact, а не reading_unconfirmed: достоверность описывает
            # прочтение документа, а у своих чисел документа нет — есть
            # утверждение автора, и оно точно такое, какое он записал.
            # Неточность требует цены ошибки числом и адресата (75, 76).
            "certainty": "exact",
            "fields": fields,
            "engine": by["engine"]["text"] if "engine" in by else "",
            **({"engine_mount": by["engine_mount"]["text"]} if "engine_mount" in by else {}),
            **({"fleet": fl, "fleet_source": next((by[k]["note"] for k in by if k.startswith("fleet_")), "")
                .removeprefix("ставка автора типа: ")} if (fl := {k[6:]: by[k]["value"] for k in by
                                                                if k.startswith("fleet_")}) else {}),
            "burn": burn,
        }

    # Расчёты страниц типов на типовом маршруте (seo.ROUTES): класс целиком,
    # раз в шесть часов. Считает фоновый поток (`start_seo_econ`), чтобы
    # первый заход робота не ждал десятки расчётов; до готовности страница
    # пишет «готовится».
    SEO_ECON_TTL = 6 * 3600

    def seo_econ(self, cls: str) -> dict | None:
        from . import prices
        cached = self._seo_econ.get(cls)
        if cached is None:  # Initial warm-up is handled by the background thread.
            return None
        if cached[0] == (date.today(), prices.lease_revision()):
            return cached[1]
        return self._refresh_seo_class(cls)

    def _refresh_seo_class(self, cls: str, *, force=False) -> dict:
        from . import prices
        with self._seo_econ_lock:
            stamp = (date.today(), prices.lease_revision())
            cached = self._seo_econ.get(cls)
            if force or cached is None or cached[0] != stamp:
                self._seo_econ[cls] = stamp, self._seo_econ_build(cls)
            return self._seo_econ[cls][1]

    def _seo_econ_build(self, cls: str) -> dict:
        from .econ import route_economics
        o, d = (self.resolve(x) for x in seo.ROUTES[cls])
        out = {}
        for t in seo.public_types(self.seo_types()):
            if not t.get("usable") or seo.cls_of(t) != cls:
                continue
            try:
                with self.lock:                     # по одному типу: запросы людей идут между ними
                    # Кресла — максимум по сертификату (решение владельца, 29.10.2026):
                    # компоновки перевозчиков разные, предел типа — один.
                    smax = t.get("seats_max")
                    res = route_economics(self.store, o, d, aircraft=t["icao"], load_factor=seo.ECON_LF,
                                          month=seo.ECON_MONTH,
                                          seats=int(smax) if isinstance(smax, (int, float)) and smax else None)
                    out[t["icao"]] = seo.econ_summary(result_json(res))
            except Exception as exc:                # noqa: BLE001 — тип без расчёта не валит класс
                out[t["icao"]] = {"error": f"{type(exc).__name__}: {exc}"}
        return out

    def seo_refresh(self) -> None:
        """Пересчитать все классы (синхронно)."""
        for cls in seo.ROUTES:
            self._refresh_seo_class(cls, force=True)

    def start_seo_econ(self, log=print) -> None:
        def loop():
            while True:
                t0 = time.time()
                try:
                    self.seo_refresh()
                    log(f"страницы типов: расчёты на типовых маршрутах готовы за {time.time() - t0:.0f} с")
                except Exception as exc:            # noqa: BLE001
                    log(f"страницы типов: расчёт не удался: {type(exc).__name__}: {exc}")
                time.sleep(self.SEO_ECON_TTL)
        threading.Thread(target=loop, name="seo-econ", daemon=True).start()

    def seo_sample(self) -> dict | None:
        """Пример на главной: A320, Франкфурт — Барселона, из тех же расчётов."""
        e = (self.seo_econ("narrow") or {}).get("A320")
        return {"icao": "A320", "name": "Airbus A320", "cls": "narrow", "e": e} if e else None

    def monitor_data(self) -> dict:
        """Ряды страницы «План и показатели» — до смены базы (подмена
        снимка меняет файл) и не дольше суток. Считается под своим замком:
        Form 41 за все годы — секунды, второй запрос ждёт первый."""
        from . import monitor
        lk = self._monitor_lock
        path = getattr(self.store, "path", None)
        try:
            stamp = os.stat(path).st_mtime_ns if path else 0
        except OSError:
            stamp = 0
        with lk:
            c = getattr(self, "_monitor_cache", None)
            if c and c[0] == stamp and time.time() - c[1] < 86400:
                return c[2]
            with self.lock:
                data = monitor.build(self.store)
            self._monitor_cache = (stamp, time.time(), data)
            return data

    def current_lease(self, icao: str) -> dict | None:
        from . import prices
        with self.lock:
            return prices.annual_lease(icao, date.today(), store=self.store)

    def seo_types(self) -> list[dict]:
        """Типы для страниц поисковика: справочник без слоя гостя, кэш на 10 минут.

        Страницы типов и sitemap спрашивают список на каждый запрос, а
        поисковый робот ходит пачками; список меняется только выкладкой.
        """
        now = time.time()
        c = getattr(self, "_seo_cache", None)
        if c and now - c[0] < 600:
            return c[1]
        types = self.aircraft()         # общий контекст: слоя гостя нет
        self._seo_cache = (now, types)
        return types

    def aircraft(self) -> list[dict]:
        """Типы ВС из хранилища, с тем, что о каждом известно.

        Четыре типа были зашиты в `<option>` при тридцати семи в домене —
        тот же класс дефекта, что 170 кресел в коде (решение 44). Список
        читается из домена `aircraft`; для каждого типа названо, есть ли
        компоновки и есть ли физика `openap`. Тип без физики считается
        ярусом 3/4 (решение 94), и сейчас он падает в параметрику молча
        (M8) — пометка в списке это единственное, что об этом говорит.
        """
        with self.lock:
            rows = self.store.db.execute(
                """SELECT key, value, value_text, source_id, note FROM facts
                   WHERE domain = 'aircraft' AND valid_to IS NULL""").fetchall()
            lay = self.store.db.execute(
                """SELECT key, value, source_id, confidence FROM facts
                   WHERE domain = 'aircraft_layout' AND valid_to IS NULL""").fetchall()
        if self.ws:
            # Свои типы гостя — поверх справочника, как при чтении.
            rows = list(rows) + [(r["key"], r["value"], r["value_text"], r["source_id"],
                                  r["note"] if "note" in r.keys() else None)
                                 for r in self.gdb.facts(self.ws, "aircraft")]
            lay = list(lay) + [(r["key"], r["value"], r["source_id"], r["confidence"])
                               for r in self.gdb.facts(self.ws, "aircraft_layout")]
        types: dict[str, dict] = {}
        for key, value, txt, src, note in rows:
            icao, _, field = (key or "").partition("/")
            if not icao or not field:
                continue
            t = types.setdefault(icao, {"icao": icao, "fields": {}, "sources": set()})
            t["fields"][field] = value if value is not None else txt
            # Имя своего типа и типа каталога парсер кладёт в note массы
            # (как openap): без него в списке стоял один код.
            if field == "mtow_t" and note and "name" not in t["fields"]:
                t["fields"]["name"] = str(note)
            t["sources"].add(src)
        layouts: dict[str, list[dict]] = {}
        for key, seats, src, conf in lay:
            op, _, icao = (key or "").partition("/")
            if icao and seats:
                layouts.setdefault(icao, []).append(
                    {"operator": op, "seats": int(seats), "source": src, "prov": conf})
        # Физика: библиотека спрашивается сама, а не выводится из
        # источника факта. Тип, заведённый руками, может стоять в домене с
        # тем же полем `mtow_t`, и по факту его не отличить.
        try:
            from openap import prop
            phys = {a.upper() for a in prop.available_aircraft()}
            phys_checked = True
        except Exception:                          # noqa: BLE001
            prop, phys, phys_checked = None, set(), False

        def lib_name(icao: str) -> str:
            # Полное имя — «Airbus A320», «Boeing 737-800» — из той же
            # библиотеки, что физика: это её справочная строка, у неё есть
            # издатель и редакция (решение 108). Домен `aircraft` имени
            # не держит, а искать человек будет по нему.
            if prop is None or icao not in phys:
                return ""
            try:
                return str(prop.aircraft(icao.lower()).get("aircraft") or "")
            except Exception:                      # noqa: BLE001
                return ""

        def geom(f: dict) -> dict | None:
            num = lambda k: f.get(k) if isinstance(f.get(k), (int, float)) else None
            if not num("span_m") or not num("length_m"):
                return None
            return {"span": num("span_m"), "length": num("length_m"),
                    "width": num("fuselage_width_m"), "sweep": num("sweep_deg"),
                    "engines": int(num("engine_count") or 2),
                    "mount": f.get("engine_mount") if isinstance(f.get("engine_mount"), str) else None,
                    "mach": num("cruise_mach"), "mtow": num("mtow_t")}

        out = []
        for icao, t in sorted(types.items()):
            f = t["fields"]
            name = (f.get("name") if isinstance(f.get("name"), str) else "") \
                or lib_name(icao)
            ls = sorted(layouts.get(icao, []), key=lambda x: (x["operator"] != "*", x["operator"]))
            out.append({
                "icao": icao,
                "name": name,
                "mtow_t": f.get("mtow_t"),
                "seats_typical": f.get("seats_typical"),
                "seats_max": f.get("seats_max"),
                # Без взлётной массы `load_aircraft` отказывает; такой тип
                # в списке остаётся, но выбрать его нельзя — с причиной.
                # Карточка каталога без полей расчёта (решение 223) видна
                # в списке, но не выбирается — с перечнем того, чего нет.
                "usable": f.get("mtow_t") is not None and not f.get("calc_gaps"),
                "why_not": ("в домене aircraft нет mtow_t" if f.get("mtow_t") is None
                            else f"только карточка: не опубликованы {f['calc_gaps']}"
                            if f.get("calc_gaps") else ""),
                "status": f.get("program_status") if isinstance(f.get("program_status"), str) else None,
                "data_kind": f.get("data_kind") if isinstance(f.get("data_kind"), str) else None,
                "layouts": ls,
                "layout_default": next((x for x in ls if x["operator"] == "*"), None),
                # None — «не проверялось» (библиотеки нет), а не «нет
                # физики»: два разных состояния (решение 67).
                "physics": (icao in phys) if phys_checked else None,
                "tier": 1 if (phys_checked and icao in phys) else (None if not phys_checked else 3),
                "sources": sorted(t["sources"]),
                # Строка поиска: код, имя и имя без разделителей, чтобы
                # «737800» находило «737-800». Совпадение по словам — в
                # браузере: «airbus 320» это два слова, оба должны найтись.
                "find": " ".join([icao, name, re.sub(r"[\s\-]", "", name)]).lower(),
                # Силуэт рисует браузер из этих чисел (решение 188):
                # картинок на сервере нет, лицензий на них не нужно, и
                # свой тип получает рисунок сразу, как только у него
                # есть размах и длина.
                "geom": geom(f),
            })
        return out

    def fact(self, q: dict) -> dict:
        """Один факт со всей его историей — то, во что упирается «прокликать».

        Шаг расчёта называет источник строкой; чтобы дойти до справочника,
        нужен адрес. Здесь он и раскрывается: значение, происхождение,
        достоверность, цена ошибки, адресат подтверждения и все прежние
        редакции с интервалами.
        """
        dom, key = q.get("domain", ""), q.get("key", "")
        # Адрес статьи сбора указывает на КОД, а не на факт: у Франкфурта
        # пассажирский сбор — четыре строки по направлениям, и одна из
        # них не есть статья. Поэтому ключ, под которым записи нет,
        # раскрывается в перечень правил с этим префиксом.
        with self.lock:
            exact = self.store.db.execute(
                "SELECT 1 FROM facts WHERE domain = ? AND key = ? LIMIT 1",
                (dom, key)).fetchone()
        if not exact:
            return self._by_prefix(dom, key)
        with self.lock:
            rows = self.store.db.execute(
                """SELECT value, value_text, unit, currency, valid_from,
                          valid_to, source_id, extracted_by, confidence,
                          certainty, error_cost, confirm_by, source_note, note
                   FROM facts WHERE domain = ? AND key = ?
                   ORDER BY valid_from DESC, id DESC""", (dom, key)).fetchall()
        if not rows:
            return {"domain": dom, "key": key, "found": False,
                    "why": "в хранилище такого ключа нет"}
        cols = ["value", "value_text", "unit", "currency", "valid_from",
                "valid_to", "source_id", "extracted_by", "confidence",
                "certainty", "error_cost", "confirm_by", "source_note", "note"]
        hist = [dict(zip(cols, r)) for r in rows]
        src = self.registry.get("sources", {}).get(hist[0]["source_id"], {})
        # Решение 219: запись закрытого источника на публичной витрине —
        # только действующее значение, которое и так стоит в расчёте;
        # истории и выписок из первоисточника нет.
        from .browse import is_public
        restricted = self.public and not is_public(self.registry, hist[0]["source_id"])
        if restricted:
            hist = [{k: v for k, v in hist[0].items() if k not in ("source_note", "note")}]
        return {"domain": dom, "key": key, "found": True, "restricted": restricted,
                "current": hist[0], "history": hist[1:],
                "source": {"id": hist[0]["source_id"],
                           "title": src.get("title"), "url": src.get("url"),
                           "license": src.get("license"),
                           "cadence_days": src.get("cadence_days"),
                           "sla_days": src.get("sla_days")}}

    def _by_prefix(self, dom: str, prefix: str) -> dict:
        """Правила под общим префиксом — раскрытие адреса статьи."""
        with self.lock:
            rows = self.store.db.execute(
                """SELECT key, value, value_text, unit, currency, valid_from,
                          valid_to, source_id, confidence, certainty,
                          error_cost, confirm_by, source_note, note
                   FROM facts WHERE domain = ? AND key LIKE ?
                     AND valid_to IS NULL ORDER BY key""",
                (dom, prefix + "/%")).fetchall()
        if not rows:
            return {"domain": dom, "key": prefix, "found": False,
                    "why": "ни точного ключа, ни правил с таким префиксом"}
        cols = ["key", "value", "value_text", "unit", "currency", "valid_from",
                "valid_to", "source_id", "confidence", "certainty",
                "error_cost", "confirm_by", "source_note", "note"]
        items = [dict(zip(cols, r)) for r in rows]
        # Документ, из которого взята статья: парсер тарифов кладёт в note
        # «пункт | документ | адрес». Реестр знает только источник-папку
        # («~40 аэропортов вручную»), а пользователю нужен сам тариф.
        doc = {}
        for it in items:
            parts = [x.strip() for x in (it.get("note") or "").split(" | ")]
            it["clause"] = parts[0] if parts else ""
            if len(parts) >= 2 and parts[-1].startswith("http"):
                doc = {"url": parts[-1],
                       "title": parts[-2] if len(parts) >= 3 else ""}
        src = self.registry.get("sources", {}).get(items[0]["source_id"], {})
        return {"domain": dom, "key": prefix, "found": True, "kind": "prefix",
                "rules": items, "count": len(items), "document": doc,
                "source": {"id": items[0]["source_id"], "title": src.get("title"),
                           "url": src.get("url"), "license": src.get("license"),
                           "cadence_days": src.get("cadence_days"),
                           "sla_days": src.get("sla_days")}}

    def geo(self) -> dict:
        """Геометрия для глобуса: зоны, контуры суши, точки аэропортов.

        Питон отдаёт ШИРОТУ И ДОЛГОТУ, проецирует браузер (решение 97).
        Вторая реализация проекции на сервере разошлась бы с первой так
        же молча, как разошлись два отпечатка состава.

        Полигоны лежат рецептом под `data/geo/` и в репозиторий не идут
        (решение 1). Если их нет — это состояние, а не поломка: глобус
        покажет точки без подложки и скажет, чего не хватает.
        """
        out: dict = {"zones": {}, "land": [], "airports": {}, "missing": []}
        for name, key in (("zones.json", "zones"), ("land.json", "land")):
            f = GEO / name
            if f.exists():
                try:
                    out[key] = json.loads(f.read_text(encoding="utf-8"))
                except ValueError as exc:
                    out["missing"].append(f"{name}: не разбирается ({exc})")
            else:
                out["missing"].append(
                    f"{name} нет в data/geo — источник геометрии не заведён")
        for a in self.airports():
            out["airports"][a["icao"]] = {
                "lat": a.get("lat"), "lon": a.get("lon"),
                "name": (a.get("tr") or {}).get("ru") or a["name"],
                "iata": a["key"], "tier": a["tier"], "seen": a["seen"],
                "flights": a.get("flights", 0), "watch": a.get("watch", False)}
        return out

    def bench(self, q: dict) -> dict:
        """Полосы, с которыми сравнивается ответ.

        Три величины и три разных вопроса (решение 123):
          CASK и стоимость блок-часа — правдоподобна ли наша модель;
          доход с пассажира — сходится ли экономика линии;
          видимая цена — можно ли войти на линию ценой.

        Пусто — законный ответ, и он показывается наравне с полосой:
        отсутствие бенчмарка есть состояние, а не пробел (решение 85).
        """
        # Маршрут приводится к ИКАО: домен `market_fare` ключуется им
        # (решение 103), а витрина присылает ключ хранилища, то есть ИАТА.
        # Совпадать они перестали ровно тогда, когда перевод появился, и
        # это лучше, чем совпадать случайно.
        base = getattr(self, "_base", self)
        with self.lock:
            as_of = date.today().isoformat()
            key = (as_of, base.store._version())
            cached = base._bench_iata_index
            if cached is None or cached[0] != key:
                cached = base._bench_iata_index = (key, base.store.icao_of_iata(as_of))
            to_icao = cached[1]
        def _icao(code: str) -> str:
            c = (code or "").strip().upper()
            return to_icao.get(c, c)
        # Без указателя перевод молча не делается, и поиск по ключу в
        # ИКАО не находит ничего — выглядит как «наблюдений нет». Разница
        # между «нет данных» и «не смогли посмотреть» обязана быть видна
        # (решение 67).
        route = f"{_icao(q.get('origin',''))}-{_icao(q.get('destination',''))}"
        out = {"route": route, "cask": None, "yield": None, "fare": None}
        if not to_icao:
            # Сообщение писалось в `out` до того, как `out` создавался:
            # именно в том случае, для которого оно написано, ответ падал
            # с UnboundLocalError. Проверка, чей единственный путь никогда
            # не выполнялся (решение 16).
            out["no_index"] = ("указателя кодов нет: цена ключуется в ИКАО, "
                               "а перевести код маршрута нечем — "
                               "fca refresh --only airport_codes --all")
        with self.lock:
            rows = self.store.db.execute(
                """SELECT key, value, unit, value_text, source_id, currency
                   FROM facts
                   WHERE domain = 'carrier_benchmark' AND valid_to IS NULL""").fetchall()
            fares = self.store.db.execute(
                """SELECT key, value, unit, value_text FROM facts
                   WHERE domain = 'market_fare' AND valid_to IS NULL
                     AND key LIKE ?""", (route + "/%",)).fetchall()
            # Цена направленная: туда и обратно различаются (сборы страны
            # вылета, точка продажи, спрос). Но список сбора часто односторонний,
            # и пустота на FRA–BCN при собранном BCN–FRA — хуже, чем обратная
            # цена с пометкой. Пометка обязательна: без неё число выглядит
            # ценой этого направления.
            if not fares:
                back = "-".join(reversed(route.split("-")))
                fares = self.store.db.execute(
                    """SELECT key, value, unit, value_text FROM facts
                       WHERE domain = 'market_fare' AND valid_to IS NULL
                         AND key LIKE ?""", (back + "/%",)).fetchall()
                if fares:
                    out["fare_reverse"] = back
        # Величины перевозчика собираются по контурам, и ВЫВОДИМЫЕ
        # считаются здесь — там же, где видно слагаемые. Хранить CASK
        # фактом значило бы хранить чей-то выбор границы учёта: считать от
        # операционных расходов или от расходов без топлива, от выручки
        # сегмента или от трафиковой. У Lufthansa разница между последними
        # двумя — 6,4%.
        by_carrier: dict[str, dict] = {}
        for key, value, unit, txt, src, currency in rows:
            car, _, rest = key.partition("/")
            year, _, metric = rest.partition("/")
            try:
                meta = json.loads(txt or "{}")
            except ValueError:
                meta = {}
            slot = by_carrier.setdefault(f"{car}/{year}", {"vals": {}, "meta": {}})
            slot["vals"][metric] = value
            # Валюта — КОЛОНКА факта, а не поле в тексте. Искал её в
            # `value_text` и не находил: пересчёт молча не делался, и
            # рублёвый CASK 4,47 встал в полосу рядом с евровым 9,40,
            # дав «9,4 – 446,9». Ошибка была видна только потому, что
            # рубль отличается от евро на два порядка; при валюте
            # поближе — скажем, франке — прошла бы незамеченной.
            slot["meta"][metric] = dict(meta, currency=currency or "")

        from . import bench as _bench
        with self.lock:
            rep_by = {(r["carrier"], r["year"]): r for r in _bench.reports(self.store)}
        derived = []
        for who, d in sorted(by_carrier.items()):
            v = d["vals"]
            meta0 = (list(d["meta"].values()) or [{}])[0]
            car, _, year = who.partition("/")
            item = {"carrier": who, "code": car, "year": year,
                    # Название — из выписки (там оно из отчёта, решение 108);
                    # у старых фактов его нет, и тогда показывается код,
                    # а не выдуманная расшифровка.
                    "name": meta0.get("name") or car,
                    "scope": meta0.get("scope", ""),
                    "entity_id": meta0.get("entity_id") or car,
                    "period_start": meta0.get("period_start"),
                    "period_end": meta0.get("period_end")}
            ask, opex = v.get("ask_km"), v.get("opex_eur")
            # Валюта хранится как опубликована (решение 22), пересчёт
            # здесь. Без него рублёвый CASK 4,47 встал бы в один ряд с
            # евровыми 9,40 и выглядел бы вдвое лучше, будучи втрое хуже.
            # Валюта денег контура: расходов, а если их нет — выручки. Брал
            # только расходы, и у Norwegian (выручка в кронах, расходов в
            # выписке нет) доход с пассажира вышел 1 379 «евро».
            cur = next((m.get("currency") for k in ("opex_eur", "revenue_eur",
                                                     "traffic_revenue_eur")
                        if (m := d["meta"].get(k) or {}).get("currency")), "")
            rate = 1.0
            if cur and cur != "EUR":
                # Курс ИЗ ОТЧЁТА имеет приоритет (решение 22): отчёт
                # пересчитывает свои же показатели им, и другой курс дал
                # бы величину, которой в документе нет. Только если его
                # не заведено — общий слой разрешения.
                own = v.get("fx_per_eur")
                if own:
                    rate = own
                    item["fx"] = {"currency": cur, "rate": rate,
                                  "provenance": "курс из того же отчёта, "
                                  + (d["meta"].get("fx_per_eur") or {}).get("basis", "")}
                else:
                    from . import fx as _fx
                    rate, prov = _fx.resolve(self.store, cur, None)
                    item["fx"] = {"currency": cur, "rate": rate,
                                  "provenance": prov}
            if ask and opex and rate:
                item["cask_cents"] = round(opex / rate / ask * 100, 2)
                item["cask_currency"] = cur or "EUR"
            if opex and v.get("block_hours") and rate:
                # Стоимость блок-часа — единственная полоса, которой можно
                # поверить нашу параметрику напрямую: на блок-времени
                # висят владение, ТОиР и экипаж, то есть 39% ответа.
                item["cost_per_block_h"] = round(opex / rate / v["block_hours"])
            if v.get("block_hours") and v.get("flights"):
                item["block_h_per_flight"] = round(
                    v["block_hours"] / v["flights"], 2)
            if ask and v.get("revenue_eur") and rate:
                item["rask_cents"] = round(v["revenue_eur"] / rate / ask * 100, 2)
            # Доход с пассажира — от ТРАФИКОВОЙ выручки, если она названа:
            # прочие доходы к перевозке пассажира отношения не имеют.
            rev = v.get("traffic_revenue_eur") or v.get("revenue_eur")
            if rev and v.get("pax") and rate:
                item["yield_eur_pax"] = round(rev / rate / v["pax"], 1)
                item["yield_basis"] = ("трафиковая выручка"
                                       if v.get("traffic_revenue_eur")
                                       else "вся выручка контура")
            # Среднее плечо. Без него полоса несравнима: на коротком
            # секторе постоянные статьи делятся на меньшее число
            # кресло-километров, и CASK выше при той же эффективности.
            if v.get("rpk_km") and v.get("pax"):
                item["sector_nm"] = round(v["rpk_km"] / v["pax"] / 1.852)
            if ask and v.get("flights") and v.get("pax") and v.get("load_factor"):
                seats = v["pax"] / v["flights"] / v["load_factor"]
                item["seats_per_flight"] = round(seats)
                # Вторая дорога к тому же числу — сверка, а не украшение.
                item["sector_nm_check"] = round(ask / v["flights"] / seats / 1.852)
            # ЗАТРАТЫ НА РЕЙС НЕ СЧИТАЕМ. Арифметика верна — 17 643 млн
            # на 476 842 рейса даёт 37 000 EUR и сходится с CASK до двух
            # евро, — но величина почти бессмысленна: в контур Lufthansa
            # Airlines входят и региональные партнёры, и Discover, то есть
            # часовой рейс CRJ на 90 кресел усредняется с десятичасовым
            # A350 на 300. «Средний рейс 2 382 км на 165 креслах» — рейс,
            # которого не существует.
            #
            # CASK и стоимость блок-часа усреднением не портятся: они
            # нормированы на кресло-километр и на час. Затраты на рейс —
            # нет, и ставить их в ту же колонку значит подсунуть под одной
            # подписью две разные величины.
            if opex and v.get("pax") and rate:
                # Зато затраты НА ПАССАЖИРА сравнимы: это та же сторона,
                # что доход с пассажира, и с ней осмысленно сопоставлять.
                item["cost_per_pax"] = round(opex / rate / v["pax"], 1)
            # Ставки на блок-час из отчётности (решение 183): у большинства
            # новых выписок нет ни выручки, ни операционных расходов, зато
            # есть блок-часы и строки персонала и ТОиР. Считает их
            # `bench.reports` — тот же расчёт, что в `fca bench`.
            rep = rep_by.get((car, int(year) if year.isdigit() else year))
            if rep:
                for f in ("crew_per_bh", "crew_basis", "staff_per_bh", "maint_per_bh",
                          "maint_own_per_bh", "bh_estimated", "unconfirmed"):
                    if rep.get(f) not in (None, [], ""):
                        item[f] = rep[f]
            # Заполненность — сколько сравнимых величин у контура. По ней
            # сортируется список: пустые карточки вверху выглядели так,
            # будто отчётность есть, а сравнить не с чем.
            item["filled"] = sum(1 for f in ("cask_cents", "yield_eur_pax", "sector_nm",
                                             "cost_per_block_h", "cost_per_pax", "crew_per_bh",
                                             "staff_per_bh", "maint_own_per_bh")
                                 if item.get(f) is not None)
            if item["filled"]:
                derived.append(item)
        derived.sort(key=lambda x: (-x["filled"], x["name"]))
        out["carriers"] = derived
        from . import carrier_bands
        from .econ import great_circle_nm
        airports = {a["icao"]: a for a in self.airports()}
        origin, destination = (airports.get(code) for code in route.split("-", 1))
        distance_km = (great_circle_nm(origin["lat"], origin["lon"],
                                      destination["lat"], destination["lon"]) * 1.852
                       if origin and destination and all(
                           airport.get(coordinate) is not None
                           for airport in (origin, destination) for coordinate in ("lat", "lon")) else 0.0)
        with self.lock:
            out["comparison"] = carrier_bands.comparison(
                self.store, distance_km, date.today(),
                include_stale=q.get("include_stale") in ("1", "true"))
        for name, field in (("cask", "cask_cents"), ("yield", "yield_eur_pax")):
            vals = sorted(x[field] for x in derived if field in x)
            if vals:
                out[name] = {"lo": vals[0], "hi": vals[-1], "n": len(vals)}
        out["have"] = sorted({m for d in by_carrier.values() for m in d["vals"]})

        if fares:
            out["fare"] = [{"key": k, "value": v, "unit": u,
                            "meta": json.loads(t or "{}")} for k, v, u, t in fares]
            # Одна цена на линию — по тому же правилу, что в сети (решение 209):
            # прямые, полосы глубины в порядке FARE_BANDS (сначала «за 15–30
            # дней»). Остальные полосы — разложение по глубине и пересадкам,
            # не разброс одной цены; витрина показывает их по нажатию.
            from .network import FARE_BANDS
            rank = {b: i for i, b in enumerate(FARE_BANDS)}

            def _order(i):
                parts = out["fare"][i]["key"].split("/")
                band = parts[1] if len(parts) > 1 else ""
                direct = (parts[2] if len(parts) > 2 else "direct") == "direct"
                return (0 if direct else 1, rank.get(band, len(rank)))
            idx = sorted(range(len(out["fare"])), key=_order)
            out["fare_order"] = idx
            out["fare_main"] = idx[0]
            # Число без валюты рядом с евровыми — приглашение сравнить
            # несравнимое. Пересчёт даётся, ТОЛЬКО если курс есть: без
            # него подпись валюты и всё.
            curs = {(x["unit"] or "").upper() for x in out["fare"]}
            if len(curs) == 1 and (cur := next(iter(curs))) not in ("", "EUR"):
                from . import fx as _fx
                with self.lock:
                    rate, prov = _fx.resolve(self.store, cur, None)
                if rate:
                    # Показываем В ЕВРО, валюта источника уходит в подпись.
                    # Числа в разных деньгах в одной колонке — приглашение
                    # сравнить несравнимое, а подпись рядом с числом это
                    # приглашение лишь смягчает.
                    out["fare_eur"] = [x["value"] / rate for x in out["fare"]]
                    out["fare_fx"] = f"{rate:.4g} {cur}/EUR, {prov}"
                    out["fare_src_cur"] = cur
        else:
            # «Нет данных» без счёта читается как «источник не работает».
            # Сказать, по скольким маршрутам они ЕСТЬ, — значит отличить
            # «не собрано вовсе» от «собрано, но не про этот маршрут».
            with self.lock:
                other = self.store.db.execute(
                    """SELECT COUNT(DISTINCT substr(key, 1, instr(key, '/') - 1))
                       FROM facts WHERE domain = 'market_fare'
                       AND valid_to IS NULL""").fetchone()[0]
            out["fare_elsewhere"] = other
        # Что есть в домене вообще — чтобы витрина могла сказать не просто
        # «нет», а «есть вот это, но не то, что нужно».
        return out

    def bench_revision(self) -> str | None:
        """Кэш браузера только для общего опубликованного снимка."""
        if not self.public or self.ws is not None:
            return None
        with self.lock:
            revision, changes = self.store._version()
        return f"{self._snapshot_id}-{date.today()}-{revision}-{changes}"

    def node(self, q: dict) -> dict:
        """Узел карты и то, откуда он берёт входы.

        Нужен для шагов БЕЗ адреса факта: они вычислены, и продолжать
        трассировку надо не «ключа нет», а перечнем того, из чего
        величина получена. Карта данных это знает — там у каждого узла
        перечислены входы с указанием, что именно берётся и в чём.
        """
        from .graph import N
        nid = q.get("id", "")
        by_id = {x["id"]: x for x in N}
        me = by_id.get(nid)
        if me is None:
            return {"id": nid, "found": False,
                    "why": "узла с таким идентификатором нет на карте данных"}
        # Вход из справочника ведёт к источнику: у узла-справочника подпись
        # — имя домена, а реестр знает, какой источник домен наполняет.
        # Без этого аэронавигация показывала «enroute_rate · store» и
        # ничего, что можно открыть; сборы аэропорта ссылку имели, потому
        # что там адрес лежит в самом факте.
        reg = self.registry.get("sources", {})
        def sources_for(domain: str) -> list[dict]:
            out = []
            for sid, sv in reg.items():
                doms = sv.get("domain")
                doms = doms if isinstance(doms, list) else [doms]
                if domain in doms:
                    out.append({"id": sid, "title": sv.get("title"),
                                "url": sv.get("url") or sv.get("url_template"),
                                "templated": not sv.get("url") and bool(sv.get("url_template")),
                                "license": sv.get("license")})
            return out
        def reachable(start: str, empty: list | None = None) -> dict:
            """Справочники, до которых можно дойти вверх по входам узла.

            `empty` собирает справочники БЕЗ источника в реестре — у
            fleet_economics его нет, и вместо справочника работает
            заготовка. Пустой список источников у ставки ТОиР выглядел как
            «источник не указан», а это ответ: данных нет, есть оценка.
            """
            seen, todo, found = set(), [start], {}
            while todo:
                cur = todo.pop()
                if cur in seen or len(seen) > 60:
                    continue
                seen.add(cur)
                node = by_id.get(cur, {})
                if node.get("role") == "store":
                    got = sources_for(node.get("label", ""))
                    if not got and empty is not None and node.get("label") not in empty:
                        empty.append(node.get("label"))
                    for s_ in got:
                        found.setdefault(s_["id"], dict(s_, domain=node.get("label")))
                todo.extend(i["id"] for i in node.get("inputs") or [])
            return found

        # Источники — ПО ВХОДУ, а не общей кучей. Общий список у ТОиР
        # называл OurAirports: справочник честно достижим через блок-время
        # (координаты → дистанция → время), но под заголовком «Источники»
        # у ставки ТОиР он читался как источник ставки.
        ins = []
        for inp in me.get("inputs") or []:
            src = by_id.get(inp["id"], {})
            empty: list = []
            found = reachable(inp["id"], empty)
            ins.append({"id": inp["id"], "take": inp["take"],
                        "unit": inp["unit"], "label": src.get("label", inp["id"]),
                        "role": src.get("role", ""), "note": src.get("note", ""),
                        "sources": list(found.values()), "unsourced": empty})
        srcs = reachable(nid)
        # Сверка — источники, которые стоят РЯДОМ с величиной: полоса
        # бенчмарка. Собираются по узлу и его входам на один шаг.
        refs = {}
        for x in [me] + [by_id.get(i["id"], {}) for i in me.get("inputs") or []]:
            for sid in x.get("refs") or []:
                sv = reg.get(sid)
                if sv:
                    refs.setdefault(sid, {"id": sid, "title": sv.get("title"),
                                          "url": sv.get("url"), "license": sv.get("license")})
        return {"id": nid, "found": True, "label": me.get("label"),
                "unit": me.get("unit"), "role": me.get("role"),
                "formula": me.get("formula"), "emits": me.get("emits"),
                "note": me.get("note"), "inputs": ins,
                "sources": list(srcs.values()), "refs": list(refs.values()),
                "fields": me.get("fields") or []}

    def data(self) -> dict:
        from . import inventory
        from .browse import is_public
        with self.lock:
            self.store.registry = self.registry
            out = inventory.collect(self.store)
        # Решение 219: на публичной витрине образцы строк — только из
        # открытых источников; закрытые остаются числом в `sources`.
        if self.public:
            for d in out["domains"]:
                d["shown"] = [r for r in d.get("shown") or []
                              if is_public(self.registry, r.get("source"))]
        return out

    def browse(self, q: dict) -> dict:
        """Просмотр хранилища (/data): каталог разделов или страница строк."""
        from . import browse
        if not q.get("domain"):
            # Прямые SELECT каталога всегда читают общий справочник, в том
            # числе у GuestStore. Политика применяется заново к сырым числам.
            base = getattr(self, "_base", self)
            as_of = date.today().isoformat()
            counts = base._browse_catalog_counts(as_of)
            return browse.catalog(base.store, self.registry, as_of=as_of,
                                  open_all=not self.public, counts=counts)
        with self.lock:
            try:
                page = int(q.get("page") or 0)
            except ValueError:
                page = 0
            as_of = date.today().isoformat()
            search = q.get("q", "")
            cached = getattr(self, "_base", self)._catalog_counts
            counts = (cached[2] if (not search or not search.strip()) and cached is not None
                      and cached[:2] == (as_of, self.store._version()) else None)
            return browse.rows(self.store, self.registry, q["domain"], search,
                               page, as_of=as_of, open_all=not self.public, counts=counts)

    def _browse_catalog_counts(self, as_of: str):
        from contextlib import closing
        from sqlite3 import Error, connect
        from .browse import catalog_counts

        with self._catalog_lock:
            with self.lock:
                version = self.store._version()
                cached = self._catalog_counts
                if cached is not None and cached[:2] == (as_of, version):
                    return cached[2]
            if self._catalog_file is not None:
                try:
                    path = self.store.path.resolve()
                    current = path.stat()
                    if (current.st_dev, current.st_ino) == self._catalog_file:
                        with closing(connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                            counts = catalog_counts(db, as_of)
                        current = path.stat()
                        with self.lock:
                            if ((current.st_dev, current.st_ino) == self._catalog_file
                                    and self.store._version() == version):
                                self._catalog_counts = (as_of, version, counts)
                                return counts
                except (OSError, Error):
                    pass
            # Непубличное/временное хранилище и замена файла без рестарта:
            # считаем на том же соединении, из которого выдаются строки.
            with self.lock:
                version = self.store._version()
                counts = catalog_counts(self.store.db, as_of)
                self._catalog_counts = (as_of, version, counts)
                return counts

    def map_page(self) -> bytes:
        """Карта данных на сайте: та же, что `fca map`, плюс форма маршрута."""
        from .graph import to_html
        return _i18n(to_html(self.registry, web=True)).replace(
            "<!--SITE_HEADER:map-->", seo.site_header(None, "map")).encode("utf-8")


LEGAL_FIELDS = ("name", "street", "city", "email", "hoster", "server_location")


def _legal_values() -> dict:
    """Реквизиты для Impressum и политики — из `web/legal.json`.

    Один файл, а не текст страниц: правите реквизиты, не трогая
    юридических формулировок, и наоборот. Файл в репозитории — Impressum
    публичен по определению, секретов в нём нет.
    """
    p = WEB / "legal.json"
    if not p.exists():
        return {}
    return {k: str(v).strip() for k, v in
            json.loads(p.read_text(encoding="utf-8")).items()
            if v is not None and not k.startswith("_")}


def _legal_page(kind: str, values: dict | None = None) -> bytes:
    """Impressum или Datenschutz с подставленными реквизитами.

    Незаполненное поле видно на странице красной пометкой, а не пустым
    местом: пустой Impressum выглядит готовым и потому опаснее
    отсутствующего.
    """
    import html as _html
    vals = _legal_values() if values is None else values
    page = (WEB / f"{kind}.html").read_text(encoding="utf-8")

    def sub(m):
        v = (vals.get(m.group(1)) or "").strip()
        return (_html.escape(v) if v else
                f'<mark class="todo">[{m.group(1)}: не заполнено]</mark>')
    page = page.replace("<!--SITE_HEADER:legal-->", seo.site_header(None))
    return re.sub(r"\{\{(\w+)\}\}", sub, page).encode("utf-8")


# Зона ожидания для страницы отчёта, пока сеть считается (те же фразы и
# рисунок, что у витрины в serve.html).
LOADER_PHRASES = ("Запрашиваю запуск", "Руление к исполнительному старту", "Взлёт разрешён",
                  "Набираю эшелон", "Обхожу закрытое небо", "Сверяю сборы аэропортов",
                  "Считаю топливо до запасного", "Выбираю запасной аэродром",
                  "Связываюсь с подходом", "Вхожу в зону ожидания", "Ухожу на второй круг",
                  "Запрашиваю разрешение на посадку", "Выпускаю шасси")
LOADER_CSS = (
    "#loader{position:fixed;left:50%;top:50%;transform:translate(-50%,-50%);display:flex;"
    "flex-direction:column;align-items:center;gap:10px;padding:22px 28px 18px;border-radius:14px;"
    "background:var(--panel);border:1px solid var(--line);min-width:260px;max-width:86vw}"
    "#loader svg{width:132px;height:132px;overflow:visible}"
    "#loader .orbit{fill:none;stroke:var(--line);stroke-width:1.2;stroke-dasharray:3 5}"
    "#loader .rwy{fill:var(--raise);stroke:var(--line)}"
    "#loader .rwy-c{stroke:var(--dim);stroke-width:.8;stroke-dasharray:3 3}"
    "#loader .hold{animation:o 5.2s linear infinite;transform-origin:0 0}"
    "#loader .plane{fill:var(--doc)}"
    "#loader .trail{fill:none;stroke:var(--doc);stroke-width:1.6;stroke-linecap:round;opacity:.35}"
    "#loader .ph{font:600 14px/1.35 var(--sans);color:var(--ink2);text-align:center}"
    "#loader .sub{font:12px var(--sans);color:var(--dim);text-align:center}"
    "@keyframes o{to{transform:rotate(360deg)}}"
    "@media (prefers-reduced-motion:reduce){#loader .hold{animation:none}}")
LOADER_SVG = (
    '<div id="loader" role="status"><svg viewBox="-66 -66 132 132" aria-hidden="true">'
    '<circle class="orbit" r="46"/><rect class="rwy" x="-5" y="-22" width="10" height="44" rx="2"/>'
    '<line class="rwy-c" x1="0" y1="-18" x2="0" y2="18"/><g class="hold">'
    '<path class="trail" d="M0,-46 A46,46 0 0 0 -32.5,-32.5"/><g transform="translate(0,-46) rotate(90)">'
    '<path class="plane" d="M0,-9 C1.1,-9 1.5,-7.5 1.5,-6 L1.5,-2.2 L9,2 L9,3.6 L1.5,1.4 L1.3,5.6 '
    'L4,7.6 L4,8.8 L0,7.8 L-4,8.8 L-4,7.6 L-1.3,5.6 L-1.5,1.4 L-9,3.6 L-9,2 L-1.5,-2.2 L-1.5,-6 '
    'C-1.5,-7.5 -1.1,-9 0,-9Z"/></g></g></svg>'
    '<div class="ph">{ph}</div><div class="sub">{sub}</div></div>')


def _page(name: str = "serve.html") -> bytes:
    """Страница витрины с вшитым каталогом переводов.

    Каталог вшивается, а не грузится отдельным запросом: страница остаётся
    одним самодостаточным файлом, и подписи готовы до первой отрисовки —
    без мелькания русского текста перед английским.
    """
    page = (WEB / name).read_text(encoding="utf-8")
    if name == "serve.html":
        from .forecast_site import forecast_available
        if not forecast_available():
            page = re.sub(r"<!--if-forecast-->.*?<!--/if-forecast-->", "", page, flags=re.S)
    return _i18n(page).encode("utf-8")


def _i18n(html: str) -> str:
    """Вшить каталог переводов и общие подписи расчёта в страницы."""
    cat_path = WEB / "i18n.json"
    if cat_path.exists():
        cat = json.dumps(json.loads(cat_path.read_text(encoding="utf-8")),
                         ensure_ascii=False, separators=(",", ":"))
        # «</» внутри <script> закрыл бы его раньше времени
        cat = cat.replace("</", "<\\/")
        html = html.replace("/*I18N*/{}/*/I18N*/", "/*I18N*/" + cat + "/*/I18N*/", 1)
    if "/*NETWORK_PICK*/" in html:
        for marker, name in (("/*NETWORK_PICK_CSS*/", "network-pick.css"),
                             ("/*NETWORK_PICK*/", "network-pick.js"),
                             ("/*NETWORK_LINE*/", "network-line.js")):
            html = html.replace(marker, (WEB / name).read_text(encoding="utf-8"), 1)
    if "/*ROUTE_RESULT_TEXT*/" in html:
        script = (WEB / "route-result-text.js").read_text(encoding="utf-8")
        html = html.replace("/*ROUTE_RESULT_TEXT*/", script, 1)
    return html


def serve(store, registry, *, host: str = "127.0.0.1", port: int = 8000,
          warm: bool = True, log=print, public: bool = False,
          guests: bool | None = None) -> None:
    # Соединение приходит из CLI уже снятым с привязки к потоку
    # (`Store(..., shared=True)`). Безопасность держит замок в `Context`,
    # а не отключённая проверка — она только перестаёт мешать.
    # Слой гостя: на публичной витрине всегда, локально — по флагу.
    # Файл лежит рядом со справочником и в снимок `fca publish` не входит.
    gdb = None
    if guests if guests is not None else public:
        gdb = GuestDB(Path(store.path).parent / "user.db")
        n = gdb.prune()                   # сразу, не дожидаясь метлы по часам
        log(f"рабочие места гостей: {gdb.path}" + (f", удалено {n} забытых" if n else ""))
    ctx = Context(store, registry, public=public, gdb=gdb)
    from .visits import Visits, stats_path
    ctx.visits = Visits(stats_path(store.path))
    log(f"статистика посещений: {ctx.visits.path}")
    if warm:
        # Прогрев в явном виде: пять секунд холодных импортов иначе
        # заплатит первый же запрос, и человек решит, что тормозит всё.
        log("прогрев ядра…")
        try:
            ctx.route({"origin": "FRA", "destination": "BCN"})
        except Exception as exc:                          # noqa: BLE001
            log(f"  прогрев не удался: {type(exc).__name__}: {exc}")
        if public:
            def warm_catalog():
                try:
                    ctx._browse_catalog_counts(date.today().isoformat())
                except Exception as exc:                  # noqa: BLE001
                    log(f"  прогрев каталога не удался: {type(exc).__name__}: {exc}")
            threading.Thread(target=warm_catalog, name="browse-catalog", daemon=True).start()
    ctx.start_seo_econ(log)
    httpd = ThreadingHTTPServer((host, port), _Handler)
    httpd.ctx = ctx
    log(f"витрина: http://{host}:{port}/   (Ctrl-C чтобы остановить)")
    log("  хранилище остаётся файлом, наружу сервер не слушает")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log("\nостановлено")
