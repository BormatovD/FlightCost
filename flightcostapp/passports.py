"""Manufacturer data for the exact configurations listed in the local register."""
from dataclasses import replace
from functools import lru_cache
import json
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / "data/aircraft/passports.json"


@lru_cache(maxsize=1)
def _load(stamp):
    records = json.loads(PATH.read_text(encoding="utf-8"))
    for code, spec in records.items():
        mtow = spec["mtow_kg"]
        if not (0 < (spec["mzfw_kg"] or spec["mlw_kg"]) <= spec["mlw_kg"] <= mtow
                and 0 < spec["fuel_kg"] < mtow and spec["page"]
                and spec["url"].startswith("https://")):
            raise ValueError(f"{code}: inconsistent aircraft passport")
        volume = spec.get("fuel_l")
        if volume is not None and not 0.70 < spec["fuel_kg"] / volume < 0.87:
            raise ValueError(f"{code}: check fuel units")
    return records


def verified(code, mtow_kg):
    spec = _load(PATH.stat().st_mtime_ns).get(code)
    # Do not silently use the same ICAO code for a different weight variant.
    if not spec or abs(spec["match_mtow_kg"] - mtow_kg) > 1:
        return {}
    return spec


def apply_verified(facts):
    """Enrich reference imports only. Never apply to user or operator data."""
    specs = {}
    for fact in facts:
        if fact.domain != "aircraft" or not fact.key.endswith("/mtow_t"):
            continue
        code = fact.key.split("/")[0]
        spec = verified(code, fact.value * 1000)
        if spec:
            specs[code] = spec
    result = []
    for fact in facts:
        code, _, field = fact.key.partition("/")
        spec = specs.get(code)
        if fact.domain != "aircraft" or not spec:
            result.append(fact)
            continue
        if (field in ("mlw_t", "fuel_capacity_t")
                or (field == "mzfw_t" and spec.get("mzfw_kg"))
                or (field == "fuel_capacity_l" and spec.get("fuel_l"))):
            continue
        result.append(fact)
        if field != "mtow_t":
            continue
        source = (f"{spec['variant']} · {spec['revision']} · {spec['page']} · "
                  f"{spec['url']} · {spec['note']}")
        values = {"fuel_capacity_t": spec["fuel_kg"] / 1000,
                  "mlw_t": spec["mlw_kg"] / 1000, "mzfw_t": spec["mzfw_kg"] / 1000 if spec["mzfw_kg"] else None,
                  "fuel_capacity_l": spec.get("fuel_l")}
        for name, value in values.items():
            if value is not None:
                derived = name == "fuel_capacity_t" and (spec.get("density") or code == "B772")
                result.append(replace(
                    fact, key=f"{code}/{name}", value=value, source_note=source,
                    unit="l" if name.endswith("_l") else fact.unit,
                    extracted_by="manufacturer_passport@1", artifact_sha=None,
                    confidence="derived" if derived else "exact"))
    return result
