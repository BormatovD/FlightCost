"""Prepare a private copy of the calculator DB from a validated observer export.

python -m flightcostapp.prepare_fares SOURCE.db fares.csv.gz NEW.db --as-of YYYY-MM-DD
python -m flightcostapp.prepare_fares release EVIDENCE.db RELEASE.db --as-of YYYY-MM-DD
Only the new file is writable. Existing snapshots and the input database are never replaced.
"""
import argparse
from collections import Counter, defaultdict
from dataclasses import fields
from datetime import date
import csv
import gzip
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from statistics import median, quantiles
import sys
from tempfile import TemporaryDirectory
import os

from . import fare_model, fx, market_fare as fares, netfares
from .store import Fact, Store


def load(store, path, day):
    codes = defaultdict(set)
    for code, icao in store._airport_icao_pairs(day):
        if len(code) == 3 and code.isascii() and code.isalpha():
            codes[code].add(icao)
    airports = {code: next(iter(ids)) for code, ids in codes.items() if len(ids) == 1}
    rates, best, stats = {}, {}, Counter()
    end = date.fromisoformat(day)
    with gzip.open(path, 'rt', encoding='utf-8-sig', newline='') as stream:
        reader = csv.reader(stream)
        if next(reader, None) != ['origin_airport','destination_airport','departure_date','checked_date','price_usd']:
            raise ValueError('Expected validated direct fare export in USD')
        for origin, dest, dep, seen, raw in reader:
            stats['read'] += 1
            a, b = airports.get(origin), airports.get(dest)
            if not a or not b or a == b:
                stats['unmapped_or_same'] += 1
                continue
            observed, departure = date.fromisoformat(seen), date.fromisoformat(dep)
            price = float(raw)
            if not (observed <= end and observed <= departure and 0 < price <= 1000000):
                stats['invalid_or_future'] += 1
                continue
            if seen not in rates:
                row, why = fx._best(store, 'USD', seen)
                if not row or not math.isfinite(row['value']) or row['value'] <= 0:
                    raise ValueError(f'No USD rate for {seen}')
                rates[seen] = dict(rate=row['value'], source=row['source_id'], date=row['valid_from'], note=why)
            band = fares.depth_band((departure-observed).days)
            key = f'{a}-{b}/{band}/direct'
            quote = (price/rates[seen]['rate'], seen)
            old = best.get((key, dep))
            if old is None or quote < old:
                best[key, dep] = quote
    if not best:
        raise ValueError('No valid fares')
    stats['daily_minima'] = len(best)
    return best, rates, stats


def prepare(store, path, day):
    best, rates, stats = load(store, path, day)
    old = defaultdict(dict)
    mixed = set()
    for key, dep, seen, value, unit in store.db.execute(
            "SELECT key,observed_at,note,value,unit FROM observations "
            "WHERE kind=? AND key LIKE '%/direct' AND value>0", (fares.KIND,)):
        if not seen or seen > day:
            continue
        if unit != 'EUR':
            mixed.add(key)
            continue
        prev = old[key].get(dep)
        if prev is None or (value, seen) < prev:
            old[key][dep] = (value, seen)
    fresh = defaultdict(dict)
    for (key, dep), item in best.items():
        fresh[key][dep] = item
    ratios = [median(x[0] for x in group.values()) / median(x[0] for x in old[k].values())
              for k, group in fresh.items() if k not in mixed and len(group)>=3 and len(old[k])>=3]
    if len(ratios) >= fares.DRIFT_MIN_KEYS and not 1/fares.DRIFT_MAX <= median(ratios) <= fares.DRIFT_MAX:
        raise ValueError('Currency drift against existing EUR observations')
    coords = fare_model._coords(store)
    facts, rejected, rows = [], {}, []
    with path.open('rb') as src:
        sha = hashlib.file_digest(src, 'sha256').hexdigest()
    stats['candidate_bands'] = len(fresh)
    for key, group in sorted(fresh.items()):
        a, b = key.split('/')[0].split('-')
        if key in mixed or a not in coords or b not in coords:
            stats['mixed_or_missing_coordinates'] += 1
            continue
        combined = old[key].copy()
        updates = {dep: item for dep,item in group.items() if dep not in combined or item < combined[dep]}
        if not updates:
            stats['unchanged_bands'] += 1
            continue
        combined.update(updates)
        if len(combined) < fares.MIN_OBS:
            stats['thin_bands'] += 1
            continue
        values = sorted(v for v, _ in combined.values())
        center = median(values)
        why = fares.implausible(center, fare_model._km(coords[a], coords[b]))
        if why:
            rejected[key] = why
            continue
        q = quantiles(values, n=4)
        meta = dict(n_days=len(values), min=values[0], max=values[-1], p25=round(q[0],2),
                    p75=round(q[2],2), daily_min=True, fx='USD/EUR@checked_date')
        facts.append(Fact('market_fare', key, day, 'EUR', round(center,2),
                          json.dumps(meta,sort_keys=True), currency='EUR', source_id='market_fare',
                          extracted_by='aviasales_direct@1', confidence='derived', node='src_aggregator',
                          source_note='Aviasales, прямые рейсы. USD в EUR по курсу на дату сбора. '
                                      'Медиана дневных минимумов по датам вылета.',
                          note=f'{len(values)} дат · SHA256 {sha}'))
        for dep,(price,seen) in updates.items():
            rows.append((fares.KIND,key,price,'EUR',dep,'market_fare','observer:'+sha,seen))
    stats['implausible_bands'] = len(rejected)
    stats['accepted_bands'] = len(facts)
    stats['added_minima'] = len(rows)
    with store.db:
        store.db.executemany('INSERT INTO observations '
                             '(kind,key,value,unit,observed_at,source_id,ref,note) VALUES (?,?,?,?,?,?,?,?)',rows)
        changed = store.commit_facts(facts,commit=False)
        metadata = dict(netfares.annual_metadata(store.db, store.current('market_fare', day)))
        store.db.executemany('UPDATE facts SET value_text=? WHERE id=?',
                             ((value, id_) for id_, value in metadata.items()))
    stats['annual_summaries_written'] = len(metadata)
    return dict(as_of=day,sha256=sha,counts=dict(stats),changes=changed,
                matched_bands=len(ratios),median_ratio=median(ratios) if ratios else None,
                rejected=rejected,rates=rates)


def _private_target(output):
    if output.exists():
        raise FileExistsError(output)
    return TemporaryDirectory(dir=output.parent)


def _finish(store, target, output):
    if store.db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
        raise ValueError('Integrity check failed')
    os.chmod(target, 0o600)
    os.link(target, output)


def build(source, export, output, day):
    with _private_target(output) as tmp:
        target = Path(tmp)/'snapshot.db'
        original = sqlite3.connect(source.resolve().as_uri()+'?mode=ro', uri=True)
        copy = sqlite3.connect(target)
        try:
            original.backup(copy)
        finally:
            copy.close()
            original.close()
        store = Store(target)
        try:
            report = prepare(store,export,day)
            _finish(store, target, output)
        finally:
            store.db.close()
        return report


def build_release(source, output, day):
    """Stages only active market_fare facts for the existing master proposal path."""
    day = date.fromisoformat(day).isoformat()
    with _private_target(output) as tmp:
        target = Path(tmp) / 'release.db'
        src = sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)
        src.row_factory = sqlite3.Row
        try:
            src.execute('BEGIN')
            active = src.execute("SELECT * FROM facts WHERE domain='market_fare' AND source_id='market_fare' "
                                 "AND valid_to IS NULL ORDER BY key").fetchall()
            bands = {}
            for row in active:
                key = row['key']
                if row['valid_from'] > day:
                    raise ValueError(f'Active market_fare fact {key} starts after the release date')
                if key in bands:
                    raise ValueError(f'Duplicate active market_fare fact {key}')
                bands[key] = row
            if not bands:
                raise ValueError('No active market_fare facts')
            metadata = dict(netfares.annual_metadata(src, bands))
        finally:
            src.close()
        field_names = {field.name for field in fields(Fact)} & set(active[0].keys())
        store = Store(target)
        try:
            def fact(row):
                data = {key: row[key] for key in field_names}
                data['value_text'] = metadata.get(row['id'], row['value_text'])
                return Fact(**data)

            store.commit_facts(fact(row) for row in active)
            _finish(store, target, output)
        finally:
            store.db.close()
    return dict(as_of=day, facts=len(active), annual_summaries_written=len(metadata))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    release = sys.argv[1:2] == ['release']
    parser.add_argument('source', type=Path)
    if not release:
        parser.add_argument('export', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--as-of', required=True)
    args = parser.parse_args(sys.argv[2:] if release else None)
    report = (build_release(args.source, args.output, args.as_of) if release else
              build(args.source, args.export, args.output, args.as_of))
    print(json.dumps(report, ensure_ascii=False, indent=2))
