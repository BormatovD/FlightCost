"""Bounded local search queue. Only a random job handle and plans go to the browser."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, ThreadPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from contextlib import closing
from datetime import date, datetime, timezone
import json
import math
import multiprocessing as mp
import os
import re
import secrets
import threading
import time
import traceback

from . import pickcache as cache, picksolve, pickmarkets, netfares, netfrequency
from .netpool import GuestSnapshot

BATCH = 48
DEFAULT_HOURS = 4000  # Annual block hours per aircraft, before reserve.
DEFAULT_RESERVE = 10


def config(raw):
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise ValueError("Invalid search options")
    out = {}
    for key, default, low, high in [
        ("hours", DEFAULT_HOURS, 1, 8760), ("reserve", DEFAULT_RESERVE, 0, 90), ("lf", 90, 1, 100),
        ("max", 3, 1, 2**53 - 1), ("share", 15, 1, 100), ("pax", 1000, 1, 1000),
        ("min", 3, 1, 35), ("maxFreq", 14, 1, 35), ("mult", 1, 0, 100),
        ("conv", None, .01, 100)]:
        v = obj.get(key, default)
        if key == "conv" and v is None:
            out[key] = None
            continue
        if type(v) not in (float, int) or not low <= v <= high:
            raise ValueError(f"Invalid parameter: {key}")
        if key in ("max", "min", "maxFreq"):
            if v != int(v):
                raise ValueError("Whole aircraft and frequencies required")
            v = int(v)
        out[key] = v
    if out["min"] > out["maxFreq"]:
        raise ValueError("Invalid frequency range")
    types = obj.get("types", [])
    if not isinstance(types, list) or not all(isinstance(t, str) for t in types):
        raise ValueError("Invalid aircraft list")
    out.update(estimated=obj.get("estimated", True) is True, model=obj.get("model") is True,
               types=list(dict.fromkeys(types)), fresh=obj.get("fresh") is True)
    evidence = obj.get("evidence", "all" if out["estimated"] else "strict")
    if evidence not in ("all", "observed", "strict"):
        raise ValueError("Invalid evidence mode")
    out.update(evidence=evidence, estimated=evidence != "strict",
               noFormulaFares=evidence != "all" or obj.get("noFormulaFares") is True)
    if out["model"] and evidence != "all":
        raise ValueError("Modelled markets need estimated data")
    mode = obj.get("mode", "base")
    if mode not in ("base", "fleet", "type"):
        raise ValueError("Invalid search mode")
    out["mode"] = mode
    if mode != "base":
        initial, locks = obj.get("initial", {}), obj.get("locks", [])
        if (not isinstance(initial, dict) or len(initial) > 1000 or
                not all(re.fullmatch(r"[A-Z0-9]{3,4}-[A-Z0-9]{3,4}", k) and
                        type(v) is int and 1 <= v <= 99999 for k, v in initial.items()) or
                not isinstance(locks, list) or not all(isinstance(k, str) and k in initial for k in locks)):
            raise ValueError("Invalid initial schedule")
        if mode == "type" and not initial:
            raise ValueError("Missing schedule")
        if mode == "fleet" and len(out["types"]) != 1:
            raise ValueError("Select exactly one fleet type")
        out.update(initial=initial, locks=list(dict.fromkeys(locks)) if mode == "fleet" else [])
        if mode == "type":
            out.update(evidence="all", estimated=True, noFormulaFares=False, model=False,
                       min=min(initial.values()), maxFreq=max(initial.values()))
    return out


def _plan_order(plan):
    return -plan["v"], plan["n"], plan["ac"]


def _unique_exclusions(items):
    unique = {}
    for item in items:
        key = item["ac"], item["key"]
        if key not in unique or item.get("kind") in ("best", "type"):
            unique[key] = item
    return list(unique.values())


class Job:
    def __init__(self, owner):
        self.owner = owner
        self.id = secrets.token_urlsafe(24)
        self.start = self.touched = time.monotonic()
        self.progress = dict(done=0, total=0, cached=0, types=0, finished=0, markets=0)
        self.result = self.public = self.conservative = None
        self.stop = threading.Event()

    def status(self):
        self.touched = time.monotonic()
        if self.public is not None:
            return self.public
        return dict(job=self.id, pending=True, progress=dict(
            self.progress, elapsed=round(self.touched - self.start, 3)))

    def finish(self, payload):
        self.touched = time.monotonic()
        self.progress["elapsed"] = round(self.touched - self.start, 3)
        payload.update(job=self.id, pending=False, progress=self.progress.copy())
        if "rows" in payload:
            self.result = payload
            # Keep detailed inputs for the selected workbook only on the server.
            rows = [dict(r, lines=[{k:v for k,v in l.items() if k != "legs"} for l in r["lines"]])
                    for r in payload["rows"]]
            payload = dict(payload, rows=rows, excluded=[])
            payload.pop("leaseSources", None)
            if payload.get("config", {}).get("mode", "base") != "base":
                # Report one limiting route per rejected aircraft without sending the full matrix.
                failures = {}
                for err in sorted(self.result["excluded"], key=lambda e: e.get("kind") not in ("best", "type")):
                    if err["ac"] in payload["unavailable"] or err["key"] in payload["config"].get("locks", []):
                        failures.setdefault(err["ac"], {k: err[k] for k in ("key", "code", "why")})
                payload["failures"] = failures
        self.public = payload


class Picker:
    def __init__(self):
        self.lock = threading.Lock()
        # The market index owns a thread-affine, read-only SQLite connection.
        self.queue = ThreadPoolExecutor(max_workers=1, thread_name_prefix="base-picker")
        self.jobs = {}
        self.pool = None
        self.market_store = None
        # Leave capacity for interactive route and network calculations.
        default = min(4, max(1, (os.cpu_count() or 2) // 2))
        try:
            self.workers = min(8, max(1, int(os.environ.get("FCA_PICK_PROCS") or default)))
        except ValueError:
            self.workers = default

    def lookup(self, ctx, job_id):
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None or job.owner != ctx.ws:
                raise ValueError("Расчёт недоступен. Запустите подбор ещё раз.")
            job.touched = time.monotonic()
            return job

    def request(self, ctx, q, ip):
        if q.get("job"):
            job = self.lookup(ctx, q["job"])
            if q.get("cancel") == "1" and not job.public:
                job.stop.set()
                return dict(job=job.id, cancelled=True, pending=False)
            return job.status()
        cfg = config(q.get("config", "{}"))
        job = Job(ctx.ws)
        with self.lock:
            now = job.start
            for key, old in list(self.jobs.items()):
                if old.public and now - old.touched > 3600:
                    del self.jobs[key]
            if sum(j.public is None for j in self.jobs.values()) >= 8:
                return {"error": "Очередь расчётов занята."}
            # Even warm searches run the optimizer. Limit starts, never polling
            # or cancellation, and keep client addresses out of job snapshots.
            if not ctx.allow(ip):
                return {"error": "Слишком много расчётов. Повторите через минуту."}
            while len(self.jobs) >= 16:
                oldest = min((j for j in self.jobs.values() if j.public), key=lambda j:j.touched)
                del self.jobs[oldest.id]
            self.jobs[job.id] = job
        self.queue.submit(self._run, job, ctx, cfg, q)
        return job.status()

    def export(self, ctx, q):
        from .pickreport import report
        job = self.lookup(ctx, q.get("job"))
        data = job.result
        if data is None or job.public is None:
            raise ValueError("Нет готового расчёта")
        i = int(q.get("index", "0"))
        if not 0 <= i < max(1, len(data["rows"])):
            raise ValueError("Нет такого варианта")
        return report(data, i, q.get("lang", "ru"))

    def _run(self, job, ctx, cfg, q):
        try:
            # One scheduler at a time: later requests reuse committed chunks,
            # even if the earlier caller interrupted a search.
            result = None if job.stop.is_set() else self._search(job, ctx, cfg, q)
            job.finish(dict(cancelled=True) if job.stop.is_set() else result)
        except (ValueError, KeyError) as exc:
            job.finish({"error": str(exc)})
        except Exception:
            traceback.print_exc()
            job.finish({"error": "Не удалось завершить подбор сети."})

    def _search(self, job, ctx, cfg, q):
        path = str(getattr(ctx, "_base", ctx).store.path.resolve())
        ver = cache.version(path)
        today = str(date.today())
        base = ctx.resolve(q.get("base", ""))
        cfg.update(base=base, ac=q.get("ac", "A320").upper())
        airports = {a["key"]:a["icao"] for a in ctx.airports()}
        all_types = [a["icao"] for a in ctx.aircraft() if a["usable"] and "," not in a["icao"]]
        types = cfg["types"] or sorted(all_types, key=lambda a:a != cfg["ac"])
        if not types or not set(types).issubset(all_types):
            raise ValueError("Проверьте выбранные типы ВС")
        guest = None
        if ctx.ws:
            with ctx.gdb.lock:
                guest = GuestSnapshot.read(ctx.gdb, ctx.ws)
            if guest is None:
                raise ValueError("Недоступное рабочее место")
            if not guest.facts and not guest.docs:
                guest = None
        if self.market_store is None or self.market_store[0] != ver:
            if self.market_store:
                self.market_store[1].db.close()
            self.market_store = (ver, cache.readonly(path))
        store = self.market_store[1]
        # A copied plan may include destinations absent from the map's shortlist.
        # Resolve only the requested codes against the same catalogue as the search.
        catalogue = store._airport_icao_pairs(today)
        by_icao = {icao:key for key, icao in catalogue}
        requested = {base, *q.get("airports", "").upper().split(",")}
        requested.update(pair.split("-")[1] for pair in cfg.get("initial", {}))
        for key, icao in catalogue:
            if key in requested:
                airports.setdefault(key, icao)
        if base not in airports:
            raise ValueError("Неизвестный базовый аэропорт")
        initial = {}
        for pair in cfg.get("initial", {}):
            origin, dest = pair.split("-")
            if origin != base or dest == base or dest not in airports:
                raise ValueError("Invalid route in schedule")
            initial[dest] = airports[dest]
        markets = [] if cfg["mode"] == "type" else pickmarkets.destinations(store, airports[base], limit=None)
        keys = {by_icao[m["icao"]]:m["icao"] for m in markets}
        unverified = {by_icao[m["icao"]] for m in markets if not m["published"]}
        if cfg["mode"] == "type":
            keys = initial.copy()
        elif cfg["model"]:
            keys.update(airports)
        keys.update(initial)
        inputs = dict(fares=ctx._pairs_q(q.get("fares","")), market=ctx._pairs_q(q.get("market","")),
                      unverified=unverified,
                      costs={k:float(q[k]) for k in ("lease","maint_fh","maint_fc") if q.get(k)})
        for d in (inputs["fares"], inputs["market"], inputs["costs"]):
            if any(not math.isfinite(v) or v < 0 or v > 1e10 for v in d.values()):
                raise ValueError("Проверьте заданные цены, потоки и ставки")
        # Only inherit explicit editor lines at their own base.
        editor = q.get("airports", "").upper().split(",")
        for code in (editor if cfg["mode"] == "base" and base in editor else []):
            if code in airports:
                keys[code] = airports[code]
        keys.pop(base, None)
        # Re-ordering or changing the input market ranking must not change ties.
        keys = dict(sorted(keys.items()))
        if not keys:
            raise ValueError("Для этой базы нет направлений с данными")
        job.progress.update(total=len(types)*len(keys), types=len(types), markets=len(keys))
        def parameters(ac):
            x = dict(q, ac=ac)
            if ac != cfg["ac"]:
                x.pop("seats", None)
                x.pop("lease_observation", None)
                x["set"] = "~".join(s for s in q.get("set","").split("~")
                                    if not (s.startswith("charge_context.") and
                                            s.split("=")[0].split(".")[-1] in ctx.TYPE_CTX))
            kw = ctx._kwargs(x, manual_lease="lease" in inputs["costs"],
                             settings=guest.settings() if guest else {})
            return dict(aircraft=ac, operator=kw["operator"], overrides=kw.get("overrides") or None,
                        as_of=today, seats=kw.get("seats"), aircraft_age=kw.get("aircraft_age"))
        specs = {ac:parameters(ac) for ac in types}
        if job.stop.is_set():
            return {}
        cfg["resilience"] = True
        routes = [(base, d, airports[base], code) for d, code in keys.items()]
        inputs["profiles"] = netfares.profiles(store, routes, today)
        inputs["frequencies"] = netfrequency.profiles(store, routes, today)
        # A known absence of evidence is enough to reject an optional line
        # under strict assumptions. User prices and flows take precedence.
        rejected = []
        if cfg["noFormulaFares"]:
            coverage = {by_icao[m["icao"]]:m for m in markets}
            for d in list(keys):
                if d in initial:
                    continue
                m = coverage.get(d, {})
                pair_keys = {f"{base}-{d}", f"{d}-{base}"}
                measured = (inputs["frequencies"][f"{base}-{d}"]["airport"]
                            if cfg["evidence"] == "observed" else m.get("published"))
                no_flow = not measured and not pair_keys.intersection(inputs["market"])
                no_fare = (m.get("fare_directions") != 2 and not pair_keys.intersection(inputs["fares"])
                           and not all(inputs["profiles"].get(k, {}).get("kind") in ("market", "sparse", "paid")
                                       for k in pair_keys))
                if no_fare or (no_flow and cfg["evidence"] != "all"):
                    rejected.extend(dict(ac=a, key=f"{base}-{d}", code="fare" if no_fare else "estimate",
                                         why="Нет цен прямых рейсов в обе стороны" if no_fare else
                                         "Нет подтверждённого потока") for a in types)
                    del keys[d]
            job.progress["done"] = len(rejected)
        with closing(cache.connect(path)) as db:
            rows, excluded, approximate = self._calculate(
                job, db, path, ver, guest, cfg, specs, keys, inputs)
        if job.stop.is_set():
            return {}
        excluded.extend(rejected)
        # A failed leg can also block the initial and the locked schedules.
        # Count a type–route pair once, retaining the constraint affecting the result.
        if cfg["mode"] != "base":
            excluded = _unique_exclusions(excluded)
        excluded.sort(key=lambda e:(e["ac"], e["key"]))
        if cache.version(path) != ver:
            raise ValueError("Данные обновились. Повторите расчёт.")
        rows.sort(key=lambda x: (x["kind"] == "robust",
                                 -x["stressV"] if x["kind"] == "robust" else -x["v"], x["n"], x["ac"]))
        if cfg["mode"] == "fleet":
            priority = {"best": 0, "one": 1, "existing": 2, "original": 3, "unlocked": 4}
            rows.sort(key=lambda x: priority.get(x["kind"], 5))
            # An unconstrained counterfactual cannot replace an infeasible locked plan.
            if not any(r["kind"] == "best" for r in rows):
                rows = []
        # Archive lease provenance alongside the chosen economics. Export must
        # stay reproducible even after the underlying data is replaced.
        from . import prices
        observations = {}
        for r in rows:
            ac = r["ac"]
            if ac in observations:
                continue
            if r["leaseSrc"] == "source":
                obs = prices.annual_lease(ac, today, specs[ac]["aircraft_age"], store)
            elif ac == cfg["ac"] and q.get("lease_observation") and "lease" not in inputs["costs"]:
                ref = prices.find_observation(q["lease_observation"])
                obs = prices.lease_selection(ref, store, today) if ref else None
            else:
                continue
            if obs and obs["lease_eur_month"] == r["lease"]:
                observations[ac] = obs
        covered = {r["ac"] for r in rows}
        used = sorted({l["k"] for r in rows for l in r["lines"]})
        return dict(config=cfg, as_of=today, version=ver[:16], leaseSources=observations,
                    created=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    rows=rows, excluded=excluded, approximate=approximate,
                    conservative=job.conservative,
                    unavailable=[a for a in types if a not in covered],
                    reasons=dict(Counter(e["code"] for e in excluded)),
                    airports=[dict(key=k,icao=keys[k]) for k in used])

    def _calculate(self, job, db, path, ver, guest, cfg, specs, keys, inputs):
        if not keys:
            job.progress["finished"] = len(specs)
            return [], [], False
        if self.pool is None:
            self.pool = ProcessPoolExecutor(self.workers, mp_context=mp.get_context("spawn"))
        pool = self.pool
        active, loaded, pending = {}, {}, {}
        progress = job.progress
        rows, excluded, approximate = [], [], False
        base = cfg["base"]

        def work():
            for ac, kw in specs.items():
                key = cache.scope(ver, base, kw, guest)
                hits = loaded[ac] = {} if cfg["fresh"] else cache.read(db, key, keys)
                progress["cached"] += len(hits)
                progress["done"] += len(hits)
                missing = [d for d in keys if d not in hits]
                pending[ac] = len(missing)
                if not missing:
                    yield ac, key, None
                for pos in range(0, len(missing), BATCH):
                    yield ac, key, missing[pos:pos+BATCH]

        def schedule_solve(ac):
            found = loaded.pop(ac)
            blobs = [found[k] for k in keys]
            active[pool.submit(picksolve.solve_checked, ac, blobs, cfg, inputs)] = (ac, None)

        tasks = iter(work())
        try:
            while not job.stop.is_set():
                while len(active) < self.workers + 1:
                    item = next(tasks, None)
                    if item is None:
                        break
                    ac, key, batch = item
                    if batch:
                        future = pool.submit(cache.build, path, ver, guest, base, batch, specs[ac])
                        active[future] = (ac, key)
                    else:
                        schedule_solve(ac)
                if not active:
                    break
                for f in wait(active, timeout=.5, return_when=FIRST_COMPLETED).done:
                    ac, key = active.pop(f)
                    if key is not None:
                        batch = f.result()
                        cache.save(db, key, batch)
                        loaded[ac].update(batch)
                        progress["done"] += len(batch)
                        pending[ac] -= len(batch)
                        if not pending[ac]:
                            schedule_solve(ac)
                    else:
                        plans, skips, limited, check = f.result()
                        if check and (not job.conservative or
                                      _plan_order(check) < _plan_order(job.conservative)):
                            job.conservative = check
                        rows.extend(plans)
                        excluded.extend(skips)
                        approximate |= limited
                        progress["finished"] += 1
                        leaders = [r for r in rows if r["kind"] not in ("unlocked", "original")]
                        if leaders:
                            top = max(leaders, key=lambda r:r["v"])
                            progress["leader"] = {k:top[k] for k in ("ac","n","v")}
        except BrokenProcessPool:
            # Recreate a failed worker pool for the next search.
            self.pool = None
            pool.shutdown(wait=False, cancel_futures=True)
            raise
        finally:
            for future in active:
                future.cancel()
        return rows, excluded, approximate
