"""Build departure-region and world scenarios from country growth, without a future world target."""
import csv
import hashlib
import io
import math
import statistics
import zipfile
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "outputs/forecast-bottom-up"
CORE = ROOT / "outputs/forecast-all-regions"
ORIGINS = ROOT / "research/demand-2026-11/atlas/forecast/origin-coverage/country-totals.csv"
WDI = Path(__file__).with_name("hierarchy-wdi-2026-11.zip")
WDI_DIGEST = "304a5c9aef3eb2733d559b76ab8a4187e43f27895d0249d758b27c5181633d0f"
START, END = 2025, 2036
WEIGHT = .5


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def save(name, rows):
    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def local_inputs():
    history, carrier = defaultdict(dict), {}
    for r in read(ORIGINS):
        if r["scope"] == "country":
            year, code = int(r["year"]), r["country"]
            assert year not in history[code]
            history[code][year] = float(r["passengers"])
    assert hashlib.sha256(WDI.read_bytes()).hexdigest() == WDI_DIGEST
    with zipfile.ZipFile(WDI) as archive:
        member, = [name for name in archive.namelist() if name.startswith("API_")]
        with io.TextIOWrapper(archive.open(member), encoding="utf-8-sig", newline="") as stream:
            for _ in range(4):
                next(stream)
            for row in csv.DictReader(stream):
                assert row["Indicator Code"] == "IS.AIR.PSGR"
                carrier[row["Country Code"]] = {int(y): float(v) for y, v in row.items()
                                                 if y and y.isdecimal() and v}
    return history, carrier


def normal_year_changes(series, end):
    return {y: 100 * (series[y] / series[y-1] - 1) for y in range(end-19, end + 1)
            if not 2020 <= y <= 2026 and series.get(y-1, 0) > 0 and series.get(y, 0) > 0}


def country_driver(iso2, iso3, base_year, history_by_iso2, carrier_by_iso3):
    for source, series, end in (("departures", history_by_iso2.get(iso2, {}), base_year),
                                ("carrier_proxy", carrier_by_iso3.get(iso3, {}), base_year - 2)):
        changes = normal_year_changes(series, end)
        last_normal = min(end, 2019) if 2020 <= end <= 2026 else end
        if len(changes) >= 8 and max(changes) >= last_normal - 2:
            median = statistics.median(changes.values())
            return dict(source=source, n_changes=len(changes), through_year=max(changes),
                        raw_median_pct=median, annual_trend_pct=max(-10., min(15., median)))
    return dict(source="gdp_only", n_changes=0, through_year=None,
                raw_median_pct=None, annual_trend_pct=None)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    history, carrier = local_inputs()
    countries = read(CORE / "core-country-basis.csv")
    survey, = [r for r in read(ROOT / "outputs/forecast-business-share/world-share-scenarios.csv")
               if r["scenario"] == "central_2024" and r["year"] == "2026"
               and float(r["relative_segments_per_trip"]) == 1 and float(r["assumed_annual_business_growth"]) == .01]
    business_share = float(survey["boarding_share_2026"])
    business_growth = float(survey["assumed_annual_business_growth"])
    assert len(set(r["iso2"] for r in countries)) == len(countries) == 249
    group = defaultdict(list)
    names = {}
    drivers, observations = [], []
    for row in countries:
        iso2, iso3, region = row["iso2"], row["iso3"], row["region"]
        names[region] = row["region_ru"]
        base = float(row["base_passengers"])
        d = country_driver(iso2, iso3, START, history, carrier)
        drivers.append(dict(iso2=iso2, iso3=iso3, region=region, region_ru=names[region], **d))
        if d["source"] != "gdp_only":
            end, series = ((START, history[iso2]) if d["source"] == "departures"
                           else (START-2, carrier[iso3]))
            for year, change in normal_year_changes(series, end).items():
                observations.append(dict(iso2=iso2, source=d["source"], year=year, previous=series[year-1],
                                         current=series[year], change_pct=change))
        local = gdp = trend_only = base
        for year in range(START, END+1):
            if year > START:
                factor = float(row[f"october_factor_{year}"])
                trend = d["annual_trend_pct"]
                local_factor = factor if trend is None else (1-WEIGHT)*factor + WEIGHT*(1+trend/100)
                gdp *= factor
                local *= local_factor
                trend_only *= factor if trend is None else (1+trend/100)
            group[region, year].append((d["source"], base, local, gdp, trend_only))

    reference = {(r["region"], int(r["year"])): float(r["passengers"])
                 for r in read(CORE / "core-projections.csv")}
    paths = []
    starting_volumes = {}
    for year in range(START, END+1):
        assert len(names) == 22
        totals = []
        for region in [*sorted(names), "world"]:
            group_rows = totals if region == "world" else group[region, year]
            base, local, gdp, trend_only = (math.fsum(r[i] for r in group_rows) for i in range(1, 5))
            assert math.isclose(gdp, reference[region, year], abs_tol=.01, rel_tol=0)
            if year == 2026:
                starting_volumes[region] = local
            if region == "world":
                split = math.fsum(r["local_business"] for r in paths if r["year"] == year)
            elif year <= 2026:
                split = local
            else:
                split = local * (1-business_share) + starting_volumes[region] * business_share * (1+business_growth)**(year-2026)
            paths.append(dict(region=region, region_ru=names.get(region, "Мир"), year=year,
                              base=base, local_trend=local, gdp=gdp, local_weight_100=trend_only,
                              local_business=split, assumed_share_2026=business_share, assumed_business_growth=business_growth,
                              **{src+"_base_pct": 100 * math.fsum(r[1] for r in group_rows if r[0] == src) / base
                                 for src in ("departures", "carrier_proxy", "gdp_only")}))
            if region != "world":
                totals.extend(group_rows)
        assert math.isclose(math.fsum(r["local_trend"] for r in paths if r["year"] == year and r["region"] != "world"),
                            paths[-1]["local_trend"], abs_tol=.001, rel_tol=0)
    save("local-drivers.csv", drivers)
    save("driver-history.csv", observations)
    save("regional-paths.csv", paths)


if __name__ == "__main__":
    main()
