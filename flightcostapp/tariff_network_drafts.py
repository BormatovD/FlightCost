"""Expand evidence-backed network tariff groups into individual drafts."""

from collections import Counter
from copy import deepcopy
from decimal import Decimal
import json
import re
from unicodedata import normalize

from .tariff_provenance import MONTHS, SOURCE_ERRORS
from .tariff_sources import canonical_url, quote_matches


MAX_QUOTE = 300
NUMBER = re.compile(
    r"(?<!\d)(?P<prefix>% *|yuzde +)?"
    r"(?P<value>[+−-]?(?:\d{1,3}(?:[ ']\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)*|[.,]\d+))"
    r"(?!\d|[.,]\d)"
    r"(?P<percent> *(?:%|(?:per ?cent|pour cent|po[rs] cent[oa]|per cento|prozent|pro[cs]ent)\b))?",
    re.IGNORECASE,
)
_MONTH = "|".join(sorted(set(" ".join(MONTHS).split())))
_DATE = re.compile(
    rf"\b(?:\d{{1,4}}[-./]\d{{1,2}}[-./]\d{{2,4}}|"
    rf"\d{{1,2}}(?:st|nd|rd|th|er)?\.? +(?:de |of )?(?:{_MONTH})[.,]? +(?:de )?\d{{4}}|"
    rf"(?:{_MONTH})\.? +\d{{1,2}}(?:st|nd|rd|th|er)?,? +\d{{4}})\b",
    re.IGNORECASE,
)
_FREE = re.compile(
    r"\b(?:free of charge|no charge|no fee|без взимания платы|бесплатно|"
    r"gratuite?(?:ment)?|gratuito|gratuita|sin coste|sin cargo|ücretsiz|"
    r"kostnadsfri[tt]?|maksuton|gebührenfrei|kostenlos)\b",
    re.IGNORECASE,
)

_REDUCED_BY = re.compile(
    r"\b(?:se reducirán en un|reduced by) (?P<percent>\d+(?:[.,]\d+)?) *%(?=[.!?\"»)]*$)",
    re.IGNORECASE,
)
_QUALIFIED_REDUCTION = re.compile(r"\b(?:no|not|never|may|might|can|podrá[n]?|hasta|up to)\b", re.IGNORECASE)

def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def _quoted_number(value):
    """Read an unambiguous decimal or grouped number from a citation."""
    value = value.replace("−", "-").replace("'", " ")
    last_dot, last_comma = value.rfind("."), value.rfind(",")
    closing = max(last_dot, last_comma)
    if closing == -1:
        return Decimal(value.replace(" ", ""))
    separator = value[closing]
    integer, fraction = value[:closing], value[closing + 1:]
    if last_dot == -1 or last_comma == -1:
        groups = value.lstrip("+-").split(separator)
        if len(groups) > 2:
            if all(len(group) == 3 for group in groups[1:]) and 1 <= len(groups[0]) <= 3:
                return Decimal(value.replace(separator, ""))
            return None
        # A lone separator in "1,234" could mean a decimal or thousands.
        if len(fraction) == 3 and 1 <= len(integer.lstrip("+-")) <= 3 and int(integer) != 0:
            return None
    thousands = "," if separator == "." else "."
    if thousands in integer and not re.fullmatch(r"[+-]?\d{1,3}(?:" + re.escape(thousands) + r"\d{3})+", integer):
        return None
    return Decimal(integer.replace(thousands, "").replace(" ", "") + "." + fraction)


def _rule_amounts(rule):
    value = rule.get("rate")
    if type(value) not in (int, float):
        return []
    rate = Decimal(str(value))
    if not rate.is_finite():
        return []
    if rule.get("pct_of") is not None or rule.get("pct_of_codes") is not None:
        return [(rate * 100, True)]
    amounts = [(rate, False)]
    for field in ("mass_bands", "position_bands"):
        bands = rule.get(field)
        if bands is None:
            continue
        if not isinstance(bands, list) or not bands:
            return []
        values = []
        for band in bands:
            if not isinstance(band, list) or len(band) != 2 or type(band[1]) not in (int, float):
                return []
            value = Decimal(str(band[1]))
            if not value.is_finite():
                return []
            values.append((rate * value if field == "mass_bands" else value, False))
        if field == "mass_bands":
            # The monetary rates are the products, which also handles rate=1.
            amounts = values
        else:
            amounts.extend(values)
    return amounts


def _supports_rate(rule, quote):
    amounts = _rule_amounts(rule)
    if not amounts:
        return False
    text = " ".join(normalize("NFKC", quote).replace("’", "'").split())
    date_text = "".join(char for char in normalize("NFKD", text) if not "\u0300" <= char <= "\u036f")
    tokens = [(number, bool(match["prefix"] or match["percent"]))
              for match in NUMBER.finditer(_DATE.sub(" ", date_text))
              if (number := _quoted_number(match["value"])) is not None]
    if _FREE.search(text):
        tokens.append((Decimal(0), False))

    def matches(amount, percent):
        # Converted band coefficients can carry the floating-point error of the source ratio.
        tolerance = abs(amount) * Decimal("1e-12") if rule.get("mass_bands") else Decimal(0)
        return any(is_percent == percent and abs(amount - found) <= tolerance for found, is_percent in tokens)

    return all(matches(amount, percent) for amount, percent in amounts)


def _evidence_key(rule):
    rate = rule.get("rate")
    return (rule.get("code") if isinstance(rule.get("code"), str) else None,
            json.dumps(rule.get("when", {}), sort_keys=True),
            rate if type(rate) in (int, float) else None)


def _rate_document(url, approved, provenance):
    url = canonical_url(url)
    if url in approved:
        return provenance.document(url)
    # The model can see the final URL in the prepared manifest after a redirect.
    for original in approved:
        try:
            document = provenance.document(original)
        except SOURCE_ERRORS:
            continue
        if canonical_url(document.url) == url:
            return document
    raise ValueError("адрес ставки отсутствует в утверждённом списке")


def _scope_evidence(scope, provenance):
    if (not isinstance(scope, dict) or not all(_nonempty(scope.get(key)) for key in ("where", "quote"))
            or len(scope["quote"]) > MAX_QUOTE):
        raise ValueError("для группы нужны место и цитата о применимости тарифа")
    document = provenance.document(scope.get("url"))
    if not quote_matches(document.text, scope["quote"]):
        raise ValueError("цитата о применимости группы отсутствует в источнике")
    return {"code": "applicability", "when": {}, "url": document.url, "where": scope["where"],
            "quote": scope["quote"], "confidence": "exact"}


def _period(rule, tariff):
    return tuple(rule.get(field, tariff.get(field)) for field in ("valid_from", "valid_to"))


def _evidence_proof(rule, row, document):
    proof = {"code": rule["code"], "when": rule.get("when", {}), "url": document.url, "where": row["where"],
             "quote": row["quote"], "confidence": "derived" if row.get("confidence") == "derived" else "exact"}
    proof.update({key: row[key] for key in ("valid_from", "valid_to") if key in row})
    if proof["confidence"] == "derived" and _nonempty(row.get("basis")):
        proof["basis"] = row["basis"]
    return proof


def _flat_passenger_rate(rule):
    return (rule.get("base") == "per_departing_pax" and rule.get("code") in ("passenger", "security")
            and all(rule.get(field) is None for field in (
                "pct_of", "pct_of_codes", "minimum", "mass_bands", "position_bands", "noise_time_rate",
            ))
            and bool(_rule_amounts(rule)))


def _local_basis(rule, document, tariff, prepared):
    local_when = {**rule["when"], "pax_type": "local"}
    local_rates = [
        (other, literal) for other, source, _, literal in prepared
        if _flat_passenger_rate(other) and other["code"] == rule["code"] and other.get("when") == local_when
        and other.get("currency", "EUR") == rule.get("currency", "EUR")
        and other.get("events", "movement") == rule.get("events", "movement")
        and _period(other, tariff) == _period(rule, tariff) and source.url == document.url
    ]
    if len(local_rates) == 1 and local_rates[0][1] is not None:
        return local_rates[0]
    return None


def _transfer_proof(rule, document, tariff, candidates, prepared):
    when = rule.get("when")
    if not _flat_passenger_rate(rule) or not isinstance(when, dict) or when.get("pax_type") != "transfer":
        return None
    local = _local_basis(rule, document, tariff, prepared)
    if local is None:
        return None
    base, base_proof = local
    base_rate, transfer_rate = (Decimal(str(item["rate"])) for item in (base, rule))
    if base_rate <= 0 or base_proof["confidence"] != "exact":
        return None

    reductions = []
    for row in candidates:
        quote = " ".join(normalize("NFKC", row["quote"]).split())
        if quote == " ".join(normalize("NFKC", base_proof["quote"]).split()):
            continue
        match = _REDUCED_BY.search(quote)
        if match and not _QUALIFIED_REDUCTION.search(quote):
            percent = Decimal(match["percent"].replace(",", "."))
            if 0 < percent <= 100:
                reductions.append((percent, row))
    if len({percent for percent, _ in reductions}) != 1:
        return None
    percent, row = reductions[0]
    if base_rate * (1 - percent / 100) != transfer_rate:
        return None
    return {**_evidence_proof(rule, row, document), "confidence": "derived",
            "base_rate": base["rate"], "reduction_percent": float(percent), "base_evidence": base_proof}


def _group_tariff(group, provenance, approved):
    scope = _scope_evidence(group.get("scope"), provenance)
    tariff = group.get("tariff")
    if not isinstance(tariff, dict) or not isinstance(tariff.get("rules"), list) or not tariff["rules"]:
        raise ValueError("для группы нужен тариф с непустым массивом rules")
    evidence = tariff.get("evidence")
    if not isinstance(evidence, list):
        raise ValueError("для каждой статьи нужны дословная цитата и её место в источнике")

    selectors = Counter(_evidence_key(rule) for rule in tariff["rules"] if isinstance(rule, dict))
    prepared = []
    for rule in tariff["rules"]:
        if not isinstance(rule, dict) or not _nonempty(rule.get("code")):
            raise ValueError("ожидается объект правила с кодом статьи")
        code, when = rule["code"], rule.get("when", {})
        if not _nonempty(rule.get("source_note")):
            raise ValueError(f"{code} — нужен раздел официального источника ставки")
        try:
            document = _rate_document(rule.get("source_url"), approved, provenance)
        except SOURCE_ERRORS as error:
            raise ValueError(f"{code} — не удалось проверить источник ставки ({error})") from error
        if not _nonempty(document.text):
            raise ValueError(f"{code} — в источнике ставки нет читаемого текста")
        start, end = _period(rule, tariff)
        repeated = selectors[_evidence_key(rule)] > 1
        candidates = [
            row for row in evidence
            if isinstance(row, dict) and row.get("code") == code and row.get("when") == when
            and ((not repeated and "valid_from" not in row)
                 or ("valid_from" in row and row["valid_from"] == start))
            and ("valid_to" not in row or row["valid_to"] == end)
            and _nonempty(row.get("where")) and _nonempty(row.get("quote"))
            and len(row["quote"]) <= MAX_QUOTE and quote_matches(document.text, row["quote"])
        ]
        match = next((row for row in candidates if _supports_rate(rule, row["quote"])), None)
        literal = _evidence_proof(rule, match, document) if match is not None else None
        prepared.append((rule, document, candidates, literal))

    verified = [scope]
    rules = []
    for rule, document, candidates, literal in prepared:
        proof = literal or _transfer_proof(rule, document, tariff, candidates, prepared)
        if proof is None:
            raise ValueError(f"{rule['code']} — нет дословной цитаты со ставкой для этих условий и периода")
        if proof not in verified:
            verified.append(proof)
        rules.append({**rule, "source_url": document.url})
    return {key: value for key, value in tariff.items() if key not in {"icao", "filename", "state"}} | {
        "rules": rules, "evidence": verified,
    }


def network_drafts(payload, eligible, provenance, rate_urls) -> tuple[dict[str, dict], dict[str, str]]:
    """Return individual tariffs and group errors keyed by eligible ICAO code.

    The caller still validates dates and checks each tariff with the normal parser.
    """
    if (not isinstance(payload, dict) or not isinstance(payload.get("groups"), list)
            or not isinstance(payload.get("doubts", []), list)):
        raise ValueError("ответ для сети должен содержать массив groups и, при наличии, массив doubts")
    eligible = set(eligible)
    groups = []
    counts = Counter()
    for group in payload["groups"]:
        if not isinstance(group, dict) or not isinstance(group.get("airports"), list):
            continue
        airports = [code for code in group["airports"] if isinstance(code, str) and code in eligible]
        if airports:
            groups.append((group, airports))
            counts.update(airports)

    approved = tuple(dict.fromkeys(canonical_url(url) for url in rate_urls))
    doubts = [item for item in payload.get("doubts", []) if _nonempty(item)]
    drafts = {}
    errors = {code: "ИКАО указан в нескольких местах сетевой разметки"
              for code, count in counts.items() if count > 1}
    for group, airports in groups:
        unique = [code for code in airports if code not in errors]
        if not unique:
            continue
        try:
            tariff = _group_tariff(group, provenance, approved)
        except SOURCE_ERRORS as error:
            errors.update({code: str(error) for code in unique})
            continue
        if doubts and isinstance(tariff.get("doubts", []), list):
            tariff["doubts"] = [*tariff.get("doubts", []), *doubts]
        for code in unique:
            drafts[code] = deepcopy({**tariff, "icao": code})
    return drafts, errors
