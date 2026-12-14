"""Prepare and check bounded, draft-only research assignments for the Arena agent."""

from datetime import date, timedelta
import ipaddress
import json
import math
import re
from urllib.parse import parse_qsl, urlsplit

_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_METRIC = re.compile(r"[a-z][a-z0-9_]*")
_KEY = re.compile(r"[a-zA-Z0-9]+(?:[._-][a-zA-Z0-9]+)*")
_CURRENCY = re.compile(r"[A-Z]{3}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_PRIORITIES = ("P0", "P1", "P2")
_PERIODS = {"year", "half", "quarter", "ytd", "month", "snapshot", "event", "plan"}
MAX_COLLECTION_INPUT_BYTES = 320 * 1024
_KNOWN_METRICS_PER_ORG = 48
_MAX_GAPS_PER_ORG = 160
_MAX_DRAFT_BYTES = 1_000_000
_PRIVATE_SUFFIXES = {"arpa", "example", "internal", "invalid", "lan", "local", "localhost", "onion", "test"}
_AUTH_QUERY_KEYS = {"access_token", "api_key", "apikey", "auth", "authorization", "password",
                    "sig", "signature", "token", "x-amz-credential", "x-amz-security-token",
                    "x-amz-signature", "x-goog-credential", "x-goog-signature"}
_MONEY = {"currency", "currency_per_ask", "currency_per_rpk"}
_COUNT_UNITS = {"aircraft", "count", "checks", "flights", "passengers", "events", "engines", "visits"}
_ADDITIVE_METRICS = {
    "revenue", "external_revenue", "operating_profit", "operating_income", "adjusted_operating_income",
    "operating_expenses", "fuel_expense", "lease_revenue", "revenue_and_other_income", "net_profit",
    "passengers", "deliveries", "capacity_ask", "traffic_rpk", "flights",
}
_UNITS = _MONEY | _COUNT_UNITS | {
    "ASK", "RPK", "aircraft/month", "aircraft_per_month", "hours", "gigajoules", "tonnes",
    "kilometers", "percent", "percentage_points", "years", "months", "ratio", "people",
}
_EXPECTED_UNITS = {
    **{metric: {"currency"} for metric in (
        "revenue", "external_revenue", "operating_profit", "operating_income", "operating_expenses",
        "operating_expense", "fuel_expense", "adjusted_operating_income", "ebitda", "adjusted_ebitda",
        "lease_revenue", "net_profit", "average_lease_assets", "revenue_and_other_income",
        "profit_from_continuing_operations", "mro_service_revenue", "mro_service_gross_profit",
        "line_maintenance_revenue", "base_maintenance_revenue", "component_manufacture_repair_revenue",
    )},
    **{metric: {"percent"} for metric in (
        "operating_margin", "adjusted_operating_margin", "adjusted_ebitda_margin", "load_factor",
    )},
    **{metric: {"currency_per_ask"} for metric in ("rask", "cask", "cask_ex_fuel")},
    **{metric: {"aircraft"} for metric in (
        "deliveries", "backlog", "fleet_size", "owned_aircraft", "managed_aircraft", "aircraft_on_order",
        "new_aircraft_commitments",
    )},
    "capacity_ask": {"ASK"},
    "traffic_rpk": {"RPK"},
    "passengers": {"passengers"},
    "flights": {"flights"},
    "production_rate": {"aircraft/month", "aircraft_per_month"},
    "delivery_guidance": {"aircraft", "percent"},
    "average_age_years": {"years"},
    "remaining_lease_years": {"years"},
    "engine_shop_visits": {"count", "visits"},
    "engines_overhauled": {"count", "engines"},
    "base_maintenance_checks": {"count", "checks"},
    "line_maintenance_events": {"count", "events", "flights"},
}


def _mapping(value, fields, label):
    if not isinstance(value, dict) or not set(fields).issubset(value):
        raise ValueError(f"{label}: expected an object with {', '.join(fields)}")
    return value


def _items(value, limit, label, *, required=False):
    if not isinstance(value, list) or len(value) > limit or (required and not value):
        raise ValueError(f"{label}: expected {'a nonempty' if required else 'a'} list of at most {limit} items")
    return value


def _text(value, label, *, limit=1500, pattern=None):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit or
            (pattern is not None and not pattern.fullmatch(value))):
        raise ValueError(f"{label}: invalid text")
    return value


def _date(value, label):
    _text(value, label, limit=10, pattern=_DATE)
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{label}: invalid date") from exc


def _public_link(value):
    """Check the stored URL itself; the collector's cage controls the actual network."""
    if (not isinstance(value, str) or not 1 <= len(value) <= 2000 or
            any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value) or "\\" in value):
        return False
    try:
        url = urlsplit(value)
        if (url.scheme != "https" or not url.hostname or url.username is not None or
                url.password is not None or url.port not in (443, None) or "%" in url.netloc):
            return False
        if any(key.lower() in _AUTH_QUERY_KEYS for key, _ in parse_qsl(url.query, max_num_fields=100)):
            return False
        host = url.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            labels = host.split(".")
            return (len(host) <= 253 and len(labels) >= 2 and labels[-1][0:1].isalpha()
                    and labels[-1] not in _PRIVATE_SUFFIXES
                    and all(_HOST_LABEL.fullmatch(label) for label in labels))
        return ip.is_global and not ip.is_multicast and not ip.is_reserved
    except (ValueError, UnicodeError):
        return False


def _source_hints(target):
    hints = _items(target.get("source_hints", []), 16, "source_hints")
    for hint in hints:
        _mapping(hint, ("url", "kind"), "source hint")
        if not _public_link(hint["url"]):
            raise ValueError("source hint must be public HTTPS")
        _text(hint["kind"], "source hint kind", limit=60)
        if "pages" in hint:
            pages = _items(hint["pages"], 10, "source pages", required=True)
            if any(type(page) is not int or not 1 <= page <= 420 for page in pages):
                raise ValueError("source pages must be PDF page numbers")


def _canonical_metric(metric):
    return "operating_expenses" if metric == "operating_expense" else metric


def _gap_key(metric, period, end, family):
    return _canonical_metric(metric), period, end, family


def _snapshot_rows(org, as_of):
    if not org:
        return
    for row in org.get("observations", []):
        end = row.get("end")
        if isinstance(end, str) and end <= as_of:
            yield row.get("period"), row
    for row in org.get("plans", []):
        end, issued = row.get("end"), row.get("issued")
        if isinstance(end, str) and isinstance(issued, str) and issued <= as_of:
            yield "plan", row


def _accepted_keys(org, as_of):
    return {_gap_key(row.get("metric"), period, row["end"], row.get("family"))
            for period, row in _snapshot_rows(org, as_of)}


def _known_observations(org, as_of, metrics):
    entries = []
    relevant = {_canonical_metric(metric): metric for metric in metrics}
    for period, row in _snapshot_rows(org, as_of):
        metric = relevant.get(_canonical_metric(row.get("metric")))
        url = (row.get("source") or {}).get("url")
        if metric is None or not _public_link(url):
            continue
        entry = {
            "metric": metric, "start": row.get("start"), "end": row["end"],
            "period_kind": period, "source_url": url,
        }
        if row.get("family"):
            entry["family"] = row["family"]
        if period == "plan" and "issued" in row:
            entry["issued"] = row["issued"]
        if entry not in entries:
            entries.append(entry)
    # Favor supported full annual rows, then show recent interim documents.
    entries.sort(key=lambda row: (row["period_kind"] == "year", row["end"]), reverse=True)
    return entries[:_KNOWN_METRICS_PER_ORG]


def _target_gaps(target, metrics, as_of, org):
    label = f"{target['slug']} gaps"
    accepted = _accepted_keys(org, as_of.isoformat())
    relevant = {_canonical_metric(metric) for metric in metrics}
    pending, seen = [], set()
    for gap in _items(target["gaps"], _MAX_GAPS_PER_ORG, label):
        _mapping(gap, ("metric", "period_kind", "end"), label)
        if gap.keys() - {"metric", "period_kind", "start", "end", "family", "fourth_quarter"}:
            raise ValueError(f"{label}: unexpected fields")
        metric = _text(gap["metric"], "gap metric", limit=85, pattern=_METRIC)
        if _canonical_metric(metric) not in relevant:
            raise ValueError(f"{label}: metric outside the category profile: {metric}")
        period = _text(gap["period_kind"], "gap period kind", limit=20)
        end = _date(gap["end"], "gap end")
        family = gap.get("family")
        if family is not None:
            _text(family, "gap aircraft family", limit=100)
        if (period not in _PERIODS or (period != "plan" and end > as_of)
                or not 1900 <= end.year <= as_of.year + 50):
            raise ValueError(f"{label}: period outside its permitted date bounds")
        if "start" in gap:
            start = _date(gap["start"], "gap start")
            days = (end - start).days + 1
            if days < 1 or (period == "quarter" and not 84 <= days <= 98):
                raise ValueError(f"{label}: invalid period length")
        if "fourth_quarter" in gap and (
                gap["fourth_quarter"] is not True or period != "quarter" or "start" not in gap):
            raise ValueError(f"{label}: fourth quarter requires exact quarter dates")
        key = _gap_key(metric, period, gap["end"], family)
        if key in seen:
            raise ValueError(f"{label}: duplicate gap")
        seen.add(key)
        if key not in accepted:
            pending.append(gap)
    return pending, seen


def prepare_batches(queue, snapshot):
    """Return ready assignments with unresolved gaps and public known evidence."""
    _mapping(queue, ("schema", "as_of", "batches", "profiles", "acceptance", "instructions"), "queue")
    _mapping(snapshot, ("schema", "organizations"), "Arena snapshot")
    if type(queue["schema"]) is not int or queue["schema"] != 1 or snapshot["schema"] != 1:
        raise ValueError("unsupported Arena queue or snapshot schema")
    as_of = queue["as_of"]
    cutoff = _date(as_of, "queue as_of")
    accepted = set()
    for slug in _items(queue.get("accepted_organizations", []), 128, "accepted organizations"):
        slug = _text(slug, "accepted organization", limit=85, pattern=_SLUG)
        if slug in accepted:
            raise ValueError(f"duplicate accepted organization: {slug}")
        accepted.add(slug)
    snapshot_orgs = {}
    for org in _items(snapshot["organizations"], 1000, "Arena snapshot organizations"):
        _mapping(org, ("id",), "snapshot organization")
        snapshot_orgs[org["id"]] = org
    instructions = _items(queue["instructions"], 12, "queue instructions", required=True)
    for line in instructions:
        _text(line, "queue instruction", limit=1200)
    acceptance = _mapping(queue["acceptance"], ("draft_keys", "required_record_fields",
                          "required_observation_fields", "required_source_fields",
                          "required_gap_fields", "gap_reason_codes", "status_values"), "acceptance")
    if not isinstance(queue["profiles"], dict):
        raise ValueError("queue profiles must be an object")
    for label, rules in acceptance.items():
        for rule in _items(rules, 24, f"acceptance {label}"):
            _text(rule, f"acceptance {label}", limit=1200)

    ready, seen_ids, seen_orgs = [], set(), {}
    for batch in _items(queue["batches"], 64, "queue batches"):
        _mapping(batch, ("id", "category", "status", "priority", "organizations", "objective"), "batch")
        batch_id = _text(batch["id"], "batch id", limit=85, pattern=_SLUG)
        if batch_id in seen_ids:
            raise ValueError(f"duplicate batch id: {batch_id}")
        seen_ids.add(batch_id)
        category = _text(batch["category"], "batch category", limit=25, pattern=_SLUG)
        if category not in {"airlines", "manufacturers", "lessors", "mro"}:
            raise ValueError(f"invalid category in {batch_id}: {category}")
        priority = _text(batch["priority"], "batch priority", limit=4)
        if priority not in _PRIORITIES or batch["status"] not in acceptance["status_values"]:
            raise ValueError(f"invalid priority or status in {batch_id}")
        _text(batch["objective"], "batch objective")
        profile = _mapping(queue["profiles"].get(category), ("metrics", "instructions"), "category profile")
        metrics = _items(profile["metrics"], 40, "profile metrics", required=True)
        for metric in metrics:
            _text(metric, "profile metric", limit=80, pattern=_METRIC)
        for line in _items(profile["instructions"], 20, "profile instructions", required=True):
            _text(line, "profile instruction")

        targets = []
        batch_orgs = set()
        for target in _items(batch["organizations"], 12, f"{batch_id} organizations", required=True):
            _mapping(target, ("slug", "name"), "target organization")
            slug = _text(target["slug"], "target slug", limit=85, pattern=_SLUG)
            if slug in batch_orgs:
                raise ValueError(f"duplicate target organization: {slug}")
            batch_orgs.add(slug)
            _text(target["name"], "target name", limit=220)
            _source_hints(target)
            keys = None
            if "gaps" in target:
                pending, keys = _target_gaps(target, metrics, cutoff, snapshot_orgs.get(slug))
                if pending:
                    targets.append({**target, "gaps": pending})
            elif slug not in accepted:
                targets.append(target)
            if slug not in seen_orgs:
                seen_orgs[slug] = keys
            else:
                earlier = seen_orgs[slug]
                if keys is None or earlier is None or keys & earlier:
                    raise ValueError(f"overlapping assignments for target organization: {slug}")
                earlier.update(keys)
        if batch["status"] == "ready" and targets:
            known = {target["slug"]: _known_observations(snapshot_orgs.get(target["slug"]), as_of, metrics)
                     for target in targets}
            assignment = {**batch, "organizations": targets, "as_of": as_of, "instructions": instructions,
                          "profile": profile, "acceptance": acceptance, "known": known,
                          "schema_rules": {
                              "period_kinds": sorted(_PERIODS),
                              "units": sorted(_UNITS),
                              "units_by_metric": {
                                  metric: sorted(_EXPECTED_UNITS[metric])
                                  for metric in metrics if metric in _EXPECTED_UNITS
                              },
                          }}
            serialized = json.dumps(assignment, ensure_ascii=False, indent=2) + "\n"
            if len(serialized.encode("utf-8")) > 65_536:
                raise ValueError(f"assignment is too large: {batch_id}")
            ready.append(assignment)
    return sorted(ready, key=lambda row: (row["priority"], row["id"]))


def _source(evidence, as_of, required):
    _mapping(evidence, required, "observation source")
    if not _public_link(evidence.get("url")):
        raise ValueError("observation source must be public HTTPS")
    for field in ("title", "locator", "evidence"):
        _text(evidence.get(field), f"source {field}", limit=1400)
    published = _date(evidence.get("published_at"), "source publication date")
    if published > as_of:
        raise ValueError("source publication lies after assignment cut-off")
    if "publisher_page" in evidence and not _public_link(evidence["publisher_page"]):
        raise ValueError("publisher page must be public HTTPS")
    return published


def _finite(value):
    return type(value) in (int, float) and abs(value) <= 1e18 and math.isfinite(value)


def _measure(observation, *, plan=False):
    metric = _text(observation.get("metric"), "metric", limit=85, pattern=_METRIC)
    unit = _text(observation.get("unit"), "unit", limit=32)
    if unit not in _UNITS or (metric in _EXPECTED_UNITS and unit not in _EXPECTED_UNITS[metric]):
        raise ValueError(f"invalid unit for {metric}")
    currency = observation.get("currency")
    if unit in _MONEY:
        _text(currency, "currency", limit=3, pattern=_CURRENCY)
    elif currency is not None:
        raise ValueError(f"non-monetary metric has currency: {metric}")
    value = observation.get("value")
    bounds = [observation[name] for name in ("value_low", "value_high") if name in observation]
    numbers = bounds if value is None and plan else [value, *bounds]
    if not numbers or not all(_finite(number) for number in numbers):
        raise ValueError(f"non-finite or missing value for {metric}")
    if len(bounds) == 2 and bounds[0] > bounds[1]:
        raise ValueError(f"reversed range for {metric}")
    if unit in _COUNT_UNITS and any(number < 0 or int(number) != number for number in numbers):
        raise ValueError(f"count must be a nonnegative integer for {metric}")
    if metric == "load_factor" and not 0 <= value <= 100:
        raise ValueError("load_factor must be a percentage from 0 to 100")


def _validate_fourth_quarter(observation, start, end, scope):
    inputs = observation["inputs"]
    if len(inputs) != 2 or [item.get("period_kind") for item in inputs] != ["year", "ytd"]:
        raise ValueError("calculated fourth quarter requires full-year and nine-month inputs in that order")
    annual, interim = inputs
    annual_start = _date(annual.get("start"), "full-year input start")
    if (not 350 <= (end - annual_start).days + 1 <= 380 or annual.get("end") != end.isoformat()
            or not 266 <= (start - annual_start).days <= 287
            or interim.get("start") != annual["start"] or interim.get("end") != (start - timedelta(days=1)).isoformat()):
        raise ValueError("fourth-quarter inputs must cover that fiscal year and its first nine months")
    for item in inputs:
        if (item.get("scope_key") != scope
                or _canonical_metric(item["metric"]) != _canonical_metric(observation["metric"])
                or item.get("family") != observation.get("family")
                or item["unit"] != observation["unit"] or item["currency"] != observation["currency"]):
            raise ValueError("fourth-quarter inputs must share metric, reporting scope, units and currency")
    if _canonical_metric(observation["metric"]) not in _ADDITIVE_METRICS:
        raise ValueError("fourth-quarter subtraction requires an additive metric")
    if not math.isclose(observation["value"], annual["value"] - interim["value"], rel_tol=1e-12, abs_tol=1e-8):
        raise ValueError("fourth-quarter value must equal the full year minus nine months")


def validate_draft(payload, assignment, *, snapshot=None):
    """Keep only assigned observations and check the draft before human review."""
    required = assignment["acceptance"]
    _mapping(payload, required["draft_keys"], "draft")
    try:
        size = len(json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"))
    except (ValueError, TypeError, RecursionError, UnicodeError) as exc:
        raise ValueError("invalid JSON value in draft") from exc
    if size > _MAX_DRAFT_BYTES:
        raise ValueError("draft too large")
    if payload.get("assignment_id") != assignment["id"]:
        raise ValueError("draft assignment id mismatch")
    if "status" in payload and payload["status"] not in required["status_values"]:
        raise ValueError("invalid draft status")
    as_of = _date(assignment["as_of"], "assignment cut-off")
    allowed = {org["slug"]: org for org in assignment["organizations"]}
    pending = {
        slug: {_gap_key(gap["metric"], gap["period_kind"], gap["end"], gap.get("family")): gap
               for gap in org["gaps"]}
        for slug, org in allowed.items() if "gaps" in org
    }
    if snapshot is None:
        accepted = {
            slug: {_gap_key(row["metric"], row["period_kind"], row["end"], row.get("family"))
                   for row in assignment["known"].get(slug, [])}
            for slug in pending
        }
    else:
        # The worker's known list is deliberately capped for source discovery.
        accepted = {org["id"]: _accepted_keys(org, assignment["as_of"])
                    for org in snapshot["organizations"] if org["id"] in pending}
    named = set()
    for org in _items(payload["organizations"], len(allowed), "draft organizations", required=True):
        _mapping(org, ("slug", "name", "category"), "draft organization")
        slug = _text(org["slug"], "organization slug", limit=85, pattern=_SLUG)
        if slug not in allowed or slug in named or org["category"] != assignment["category"]:
            raise ValueError("unassigned, duplicate or wrong-category organization")
        _text(org["name"], "organization name", limit=220)
        if org.get("site") and not _public_link(org["site"]):
            raise ValueError("organization site must be public HTTPS")
        named.add(slug)
    if named != allowed.keys():
        raise ValueError("draft organizations do not match the assignment")

    covered, seen_records, seen_observations = set(), set(), set()
    records, discarded = [], set()
    for row in _items(payload["records"], 96, "draft records"):
        _mapping(row, required["required_record_fields"], "draft record")
        slug = _text(row.get("slug"), "record slug", limit=85, pattern=_SLUG)
        if slug not in allowed:
            raise ValueError("record for an unassigned organization")
        period = _text(row.get("period_kind"), "period kind", limit=20)
        if period not in _PERIODS:
            raise ValueError("invalid period kind")
        end = _date(row.get("end"), "record end")
        start_value = row.get("start")
        start = None if start_value is None else _date(start_value, "record start")
        if ((start is None and period not in {"event", "snapshot"}) or (start is not None and start > end)
                or (period != "plan" and end > as_of) or end.year < 1900
                or end.year > as_of.year + 50):
            raise ValueError("record period outside its permitted date bounds")
        if period == "year" and not 350 <= (end - start).days + 1 <= 380:
            raise ValueError("annual record must cover a full fiscal year")
        if period == "quarter" and not 84 <= (end - start).days + 1 <= 98:
            raise ValueError("quarterly record must cover three months or the issuer's fiscal quarter")
        _text(row.get("scope"), "reporting scope")
        scope = _text(row.get("scope_key"), "scope key", limit=100, pattern=_KEY)
        record_key = (slug, scope, period, start, end)
        if slug not in pending and record_key in seen_records:
            raise ValueError("duplicate records for the same scope and reporting period")
        observations = []
        for observation in _items(row["observations"], 40, "record observations", required=True):
            _mapping(observation, required["required_observation_fields"], "observation")
            metric = _text(observation.get("metric"), "metric", limit=85, pattern=_METRIC)
            family = observation.get("family")
            if family is not None:
                _text(family, "aircraft family", limit=100)
            gap = None
            if slug in pending:
                gap_key = _gap_key(metric, period, row["end"], family)
                if gap_key in accepted.get(slug, ()):
                    discarded.add(slug)
                    continue
                gap = pending[slug].get(gap_key)
                if gap is None:
                    raise ValueError(f"{slug}: observation outside assigned gaps: {gap_key}")
                if "start" in gap and gap["start"] != start_value:
                    raise ValueError(f"{slug}: observation does not match the assigned start date")
                key = (slug, *gap_key)
            else:
                key = (*record_key, metric, family)
            if key in seen_observations:
                raise ValueError("duplicate observation")
            seen_observations.add(key)
            _measure(observation, plan=period == "plan")
            _text(observation.get("definition"), "metric definition")
            group = observation.get("comparability_group")
            if group is not None:
                _text(group, "comparison group", limit=100, pattern=_KEY)
            _source(observation.get("source"), as_of, required["required_source_fields"])
            calculated = observation.get("calculated", False)
            if type(calculated) is not bool:
                raise ValueError("calculated must be a boolean")
            if gap and gap.get("fourth_quarter") and not calculated and {"formula", "inputs"} & observation.keys():
                raise ValueError("fourth-quarter calculations must be marked calculated")
            if calculated:
                _text(observation.get("formula"), "calculation formula")
                for operand in _items(observation.get("inputs"), 12, "calculation inputs", required=True):
                    _mapping(operand, ("metric", "value", "unit", "currency", "source"), "calculation input")
                    _measure(operand)
                    _source(operand["source"], as_of, required["required_source_fields"])
                if gap and gap.get("fourth_quarter"):
                    _validate_fourth_quarter(observation, start, end, scope)
            observations.append(observation)
        if observations:
            if record_key in seen_records:
                raise ValueError("duplicate records for the same scope and reporting period")
            seen_records.add(record_key)
            records.append({**row, "observations": observations})
            covered.add(slug)

    missing = list(_items(payload["missing"], 160, "draft gaps"))
    for gap in missing:
        _mapping(gap, required["required_gap_fields"], "draft gap")
        slug = _text(gap.get("slug"), "gap slug", limit=85, pattern=_SLUG)
        if slug not in allowed or gap.get("reason") not in required["gap_reason_codes"]:
            raise ValueError("unassigned gap or invalid gap reason")
        metric = _text(gap.get("metric"), "gap metric", limit=85, pattern=_METRIC)
        if slug in pending:
            if {"period_kind", "end", "family"} & gap.keys():
                period = _text(gap.get("period_kind"), "gap period kind", limit=20)
                _date(gap.get("end"), "gap end")
                family = gap.get("family")
                if family is not None:
                    _text(family, "gap aircraft family", limit=100)
                matches = _gap_key(metric, period, gap["end"], family) in pending[slug]
            else:
                matches = any(key[0] == _canonical_metric(metric) for key in pending[slug])
            if not matches:
                raise ValueError(f"{slug}: missing entry outside assigned gaps")
        _text(gap.get("detail"), "gap detail")
        for url in _items(gap.get("attempted_sources"), 16, "attempted sources"):
            if not _public_link(url):
                raise ValueError("attempted source must be public HTTPS")
        covered.add(slug)
    _items(payload["search_log"], 120, "draft search log")
    uncovered_duplicates = discarded - covered
    if "scope_mismatch" in required["gap_reason_codes"] and len(missing) + len(uncovered_duplicates) <= 160:
        # Record what the worker returned without claiming whether the requested value exists.
        for slug in sorted(uncovered_duplicates):
            missing.append({
                **allowed[slug]["gaps"][0],
                "slug": slug, "reason": "scope_mismatch", "attempted_sources": [],
                "detail": "Исполнитель вернул только ранее принятые наблюдения. Запрошенный пробел остаётся непроверенным.",
            })
            covered.add(slug)
    if covered != allowed.keys():
        raise ValueError("draft must include records or documented gaps for every assigned organization")
    checked = {**payload, "records": records, "missing": missing}
    if uncovered_duplicates and checked.get("status") == "complete" and "partial" in required["status_values"]:
        checked["status"] = "partial"
    return checked
