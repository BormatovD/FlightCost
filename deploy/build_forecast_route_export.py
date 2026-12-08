"""Package the departure-region route panel with an immutable forecast edition."""

import argparse
from collections import defaultdict
import csv
from datetime import date
import gzip
import json
from math import fsum, isfinite
from pathlib import Path
import tarfile

from build_forecast_update import WEB, WEB_CORE, check_close, compact, pack, sha
from forecast_edition import CHUNK, file_hash, unpack
from forecast_route_inputs import RouteInputs
from flightcostapp.forecast_xlsx import ROUTE_GROUPS, route_panel


ROUTES = "route-forecasts.csv.gz"
SUBREGIONS = "subregion-forecasts.csv"
OVERLAY = "forecast-web/manifest.json"
LIMIT = 15
SOURCES = {"BTS": "US BTS", "CAA": "UK CAA", "DE": "Destatis", "ANAC": "ANAC", "MLIT": "MLIT"}


def segment(value):
    number = float(value)
    if not isfinite(number) or number < 0:
        raise ValueError(f"Invalid passenger segment value {value!r}")
    return number


def prior_regions(path, cutoff, years, regions):
    with path.open(encoding="utf-8-sig", newline="") as source:
        rows = [row for row in csv.DictReader(source) if row["cutoff"] == cutoff and int(row["target"]) in years]
    prior = {(row["region"], int(row["target"])): row for row in rows}
    if len(prior) != len(rows) or prior.keys() != {(region, year) for region in regions for year in years}:
        raise ValueError("Route model subregions do not match the edition")
    return prior


def route_rows(source, research, cutoff, core, digest):
    joint = core["jointForecast"]
    issued = joint["issued_on"]
    if date.fromisoformat(cutoff) > date.fromisoformat(issued):
        raise ValueError("Route input postdates the forecast edition")
    world = core["series"]["regions"]["world"]["forecast"]
    regions = frozenset(core["series"]["regions"]) - {"world"}
    years = core["series"]["years"]
    rank_year = min(years, key=lambda year: abs(year - joint["forecast_year"] - 5))
    prior = prior_regions(source / SUBREGIONS, cutoff, years, regions)
    horizons = {year: joint["horizons"][str(year)] for year in years}
    scale = {year: horizons[year]["covered_base"] / fsum(
        segment(prior[region, year]["covered_base"]) for region in regions) for year in years}
    weight = joint["weight"]
    pairs, metadata = defaultdict(dict), {}
    components = defaultdict(list)

    with gzip.open(source / ROUTES, "rt", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["cutoff"] != cutoff or int(row["target"]) not in years:
                continue
            year = int(row["target"])
            pair = row["a"], row["b"]
            names = row["name_a"].strip(), row["name_b"].strip()
            countries = row["country_a"], row["country_b"]
            ends = row["region_a"], row["region_b"]
            provider = row["source"]
            info = names, countries, ends, provider
            if (not all((*pair, *names, *countries, provider)) or pair[0] == pair[1] or set(ends) - regions
                    or metadata.setdefault(pair, info) != info or year in pairs[pair]):
                raise ValueError(f"Invalid or duplicate route pair {pair} in {year}")
            observed = row["base_a_out_segments"]
            direction = segment(observed) / segment(row["base_segments"]) if observed else 0.5
            if not 0 <= direction <= 1:
                raise ValueError(f"Invalid direction share for {pair}")
            base, projected = segment(row["v02_on_pair"]), segment(row["predicted_segments"])
            check_close(float(row["weight"]), weight, "Published route weight")
            volume = (1 - weight) * base * scale[year] + weight * projected
            pairs[pair][year] = volume, direction
            for region, share in zip(ends, (direction, 1 - direction), strict=True):
                components[region, year].append((base * share, projected * share))

    for (region, year), row in prior.items():
        parts = components[region, year]
        for index, key in enumerate(("covered_base", "covered_route")):
            check_close(fsum(part[index] for part in parts), segment(row[key]), f"{region}, {year}, {key}")

    regional_pairs = defaultdict(list)
    for pair, series in pairs.items():
        if series.keys() != set(years):
            raise ValueError(f"Route pair coverage changes by horizon: {pair}")
        names, countries, (region_a, region_b), provider = metadata[pair]
        values = [series[year] for year in years]
        record = {"a": names[0], "b": names[1], "source": SOURCES.get(provider, provider)}
        if region_a == region_b:
            group = "domestic" if countries[0] == countries[1] else "within_region"
            regional_pairs[region_a].append((pair, group, {**record, "segments": [value for value, _ in values]}))
        else:
            outbound = [value * share for value, share in values]
            inbound = [value - amount for (value, _), amount in zip(values, outbound, strict=True)]
            regional_pairs[region_a].append((pair, "between_regions", {**record, "segments": outbound}))
            regional_pairs[region_b].append((pair, "between_regions", {**record, "segments": inbound}))

    result = {}
    rank = years.index(rank_year)
    inputs = RouteInputs(research)
    enrichments = {}
    for region in sorted(regions):
        records = [row for row in regional_pairs[region] if any(row[2]["segments"])]
        records.sort(key=lambda row: (-row[2]["segments"][rank], row[0]))
        top = []
        for pair, _, record in records[:LIMIT]:
            if record["segments"][rank] <= 0:
                break
            if pair not in enrichments:
                names, countries, _, provider = metadata[pair]
                enrichments[pair] = inputs.route(pair, names, countries, provider)
            top.append(record | enrichments[pair])
        other = {}
        for group in ROUTE_GROUPS:
            remaining = [row["segments"] for _, category, row in records[len(top):] if category == group]
            amounts = [fsum(row[i] for row in remaining) for i in range(len(years))]
            other[group] = {"pairs": len(remaining), "segments": amounts}
        uncovered = [segment(prior[region, year]["uncovered"]) * scale[year] for year in years]
        result[region] = {"top": top, "other": other, "uncovered": uncovered}

    payload = compact({"schema": 2, "core_sha256": digest, "issued_on": issued, "cutoff": cutoff,
                       "years": years, "rank_year": rank_year, "limit": LIMIT, "regions": result, "fare_currency": "USD",
                       "inputs": inputs.hashes | {name: file_hash(source / name) for name in (ROUTES, SUBREGIONS)}})
    route_panel(payload, digest, issued, tuple((year, world[str(year)]) for year in years),
                tuple(horizons[year]["uncovered"] for year in years), regions)
    return payload


def build(source, research, cutoff, prior, output):
    with tarfile.open(prior) as bundle:
        previous = sha(bundle.extractfile("SHA256SUMS").read())
    before, shipped = unpack(prior, file_hash(prior), previous)
    with tarfile.open(prior) as bundle:
        entries = {member.name: bundle.extractfile(member).read() for member in bundle if member.name in shipped}
    core_name = WEB_CORE.search(entries[WEB])[1].decode()
    core_hash = before[core_name]
    core = json.loads(gzip.decompress(entries[core_name]))
    payload = gzip.compress(route_rows(source, research, cutoff, core, core_hash), mtime=0)
    route_name = f"forecast-web/{sha(payload)}.json.gz"

    overlay = json.loads(entries[OVERLAY])
    old = overlay.get("route_export")
    if old:
        if old not in shipped or old == core_name or not CHUNK.fullmatch(old):
            raise ValueError("The old route panel is outside this release delta")
        del entries[old], before[old], overlay["assets"][old]
    overlay["route_export"] = route_name
    overlay["assets"][route_name] = sha(payload)
    entries[route_name] = payload
    entries[OVERLAY] = compact(overlay) + b"\n"
    after = before | {name: sha(entries[name]) for name in (OVERLAY, route_name)}
    entries["SHA256SUMS"] = "".join(f"{checksum}  {name}\n" for name, checksum in sorted(after.items())).encode()

    output.mkdir(parents=True, exist_ok=True)
    archive = output / "edition.tar.gz"
    pack(archive, entries)
    edition, archive_digest = sha(entries["SHA256SUMS"]), file_hash(archive)
    if unpack(archive, archive_digest, edition) != (after, entries.keys() - {"SHA256SUMS"}):
        raise ValueError("Forecast route data does not reproduce")
    identity = {"previous": previous, "edition": edition, "archive": archive_digest, "route_export": route_name}
    (output / "identity.json").write_text(json.dumps(identity, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(identity))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "prior", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--research", type=Path, help="Checkout with the regional fare model and its inputs")
    parser.add_argument("--cutoff", required=True, help="Date of the matching frozen route-model input")
    args = parser.parse_args()
    research = args.research or args.source.resolve().parents[1]
    build(args.source, research, args.cutoff, args.prior, args.output)
