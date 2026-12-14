"""Persistent annual pair coefficients for base searches. No scenario totals on disk."""
from __future__ import annotations

from functools import lru_cache, partial
import hashlib
import json
import os
import sqlite3
import time
import zlib
from pathlib import Path

from . import network as net
from .netpool import network_store


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def version(path):
    from . import airspace, zones
    from .prices import lease_revision
    from .rights import CLOSURES_PATH
    path = Path(path)
    src = Path(__file__).parent
    files = [path, Path(str(path) + "-wal"), CLOSURES_PATH]
    # The public service reads geometry from the site working directory.
    files.extend(dict.fromkeys((airspace.DEFAULT_PATH, airspace.WORLD_PATH, zones.ZONES_WORLD)))
    stamps = [(p.name, s.st_ino, s.st_size, s.st_mtime_ns) for p in files if p.exists()
              for s in [p.stat()]]
    modules = ("network", "econ", "fuel", "passports", "fleet", "toir", "cycles", "taxi", "charges", "charge_components", "charge_coverage", "passenger_fees", "traffic", "traffic_model", "fare_model",
               "airspace", "zones", "detour", "rights", "pickcache")
    sources = [hashlib.sha256((src / (m + ".py")).read_bytes()).hexdigest() for m in modules]
    for name in ("_component-shares.yaml", "_regional.yaml", "_regional_no_tariff.yaml",
                 "_ticket-fees.yaml", "_ticket-fees-exact.yaml"):
        sources.append(hashlib.sha256((src.parent / "data" / "charges" / name).read_bytes()).hexdigest())
    for rel in ("data/aircraft/passports.json", "data/maintenance/_toir.yaml", "config/pax_mass.yaml"):
        sources.append(hashlib.sha256((src.parent / rel).read_bytes()).hexdigest())
    return digest([stamps, sources, lease_revision()])


def connect(path):
    cache = sqlite3.connect(str(path) + ".pick.db", timeout=30)
    cache.execute("PRAGMA journal_mode=WAL")
    cache.execute("""CREATE TABLE IF NOT EXISTS coeff (
        scope TEXT, dest TEXT, body BLOB NOT NULL, stamp INTEGER,
        PRIMARY KEY(scope,dest)) WITHOUT ROWID""")
    cache.execute("DELETE FROM coeff WHERE stamp < ?", (time.time() - 14 * 86400,))
    cache.commit()
    return cache


def scope(ver, base, kw, guest):
    return digest([ver, base, kw, (guest.ws, guest.revision()) if guest else None])


def read(cache, key, codes):
    wanted = set(codes)
    return {d: blob for d, blob in cache.execute(
        "SELECT dest,body FROM coeff WHERE scope=?", (key,)) if d in wanted}


def save(cache, key, batch):
    stamp = int(time.time())
    with cache:
        cache.executemany("INSERT OR REPLACE INTO coeff VALUES (?,?,?,?)",
                          ((key, d, b, stamp) for d, b in batch.items()))


def unpack(blob):
    rec = json.loads(zlib.decompress(blob))
    p = rec["p"]
    p["via"] = [tuple(point) for point in p.get("via", [])]
    p["legs"] = [net.Leg(**leg) for leg in p.get("legs", [])]
    return net.Pair(**p), rec.get("fleet")


def pack(p, fleet):
    info = dict(a=p.a, b=p.b, status=p.status, reasons=p.reasons)
    if p.status == "ok":
        info.update(via=p.via, detour_km=p.detour_km,
                    market_est_pax=p.market_est_pax, market_est_src=p.market_est_src,
                    market_pub_pax=p.market_pub_pax, market_pub_src=p.market_pub_src,
                    market_model_pax=p.market_model_pax, market_model_src=p.market_model_src,
                    legs=[{k: v for k, v in vars(l).items() if k != "warnings"} for l in p.legs])
    return zlib.compress(json.dumps({"p": info, "fleet": fleet}, ensure_ascii=False,
                                    allow_nan=False).encode(), 1)


def readonly(path):
    from .store import Store
    store = Store.__new__(Store)
    store.path = Path(path).resolve()
    store.db = sqlite3.connect(store.path.as_uri() + "?mode=ro", uri=True)
    store.db.row_factory = sqlite3.Row
    store._cur_cache = {}
    return store


_local = {}


def build(path, ver, guest, base, codes, kw):
    """Run in a spawned worker. One faulty route cannot discard other results."""
    from .econ import route_economics, _crossing_along
    if _local.get("version") != (path, ver):
        if _local:
            from . import airspace
            _local["db"].db.close()
            airspace._load.cache_clear()
            airspace._load_world.cache_clear()
        _local.clear()
        db = readonly(path)
        # One read-only snapshot per process. Guest overrides stay outside this cache.
        db.get = lru_cache(maxsize=16384)(db.get)
        db.latest_before = lru_cache(maxsize=4096)(db.latest_before)
        _local.update(db=db, version=(path, ver), detours={},
                      crossings=lru_cache(maxsize=2048)(_crossing_along))
    economics = partial(route_economics, _picker_crossing=_local["crossings"])
    with network_store(_local["db"], guest) as store:
        def form(ds):
            return net.form_network(store, [base, *ds], base=base, annual=True, hub_only=True,
                                    detour_cache=_local["detours"], econ=economics, **kw)
        try:
            pairs = form(codes)
        except Exception:
            pairs = []
            for d in codes:
                try:
                    pairs.extend(form([d]))
                except Exception as exc:
                    pairs.append(net.Pair(base, d, status="error",
                                          reasons=[{"text": str(exc)[:240]}]))
        fleet = None
        for p in pairs:
            if p.status != "ok":
                continue
            try:
                f = net.fleet_from_core(economics, store, base, p.b, month=None, **kw)
                fleet = {k: getattr(f, k) for k in ("lease_eur_month", "lease_prov", "maint_fh", "maint_fc")}
                break
            except (ArithmeticError, KeyError, TypeError, ValueError, RuntimeError) as exc:
                p.status, p.reasons = "error", [{"text": str(exc)[:240]}]
        return {p.b: pack(p, fleet if p.status == "ok" else None) for p in pairs}
