"""Verify effective-date quotations and reuse the verified records across airports."""

from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import NamedTemporaryFile
from unicodedata import normalize

from .tariff_sources import MAX_BYTES, canonical_url, official_host, quote_matches


MONTHS = (
    "january jan januar januari tammikuuta enero janeiro janvier ocak gennaio января",
    "february feb februar februari helmikuuta febrero fevereiro fevrier subat febbraio февраля",
    "march mar mars marsu mart maaliskuuta marzo marco marz maart марта",
    "april apr avril abril huhtikuuta nisan aprile апреля",
    "may mai maj toukokuuta mayo maio mayis maggio mei мая",
    "june jun juni juin kesakuuta junio junho haziran giugno июня",
    "july jul juli juillet heinakuuta julio julho temmuz luglio июля",
    "august aug augusti elokuuta agosto aout agustos augustus августа",
    "september sep sept syyskuuta septiembre setiembre setembro eylul settembre сентября",
    "october oct oktober okt lokakuuta octubre outubro octobre ekim ottobre октября",
    "november nov marraskuuta noviembre novembro novembre kasim ноября",
    "december dec desember joulukuuta diciembre dezembro decembre aralik dicembre декабря",
)
EFFECTIVE = re.compile(
    r"\b(?:from|effective|valid|appl(?:y|ies|icable)|in force|enters? into force|takes? effect|"
    r"fra|från|gäller|gyldig|gjelder|trer i kraft|voimassa|voimaan|w\.?\s*e\.?\s*f|"
    r"a partir|desde|vigencia|vigente|entrada en vigor|effet|à compter|"
    r"itibaren|yürürlük|geçerli|gültig ab|in kraft|geldig vanaf|in vigore|"
    r"mise en vigueur|действует|вступает)\b|"
    r"(?:自|从|由)\s*(?:19|20)\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日"
    r"\s*(?:起\s*)?(?:开始\s*)?(?:执行|施行|实施|实行|生效)", re.IGNORECASE,
)
PUBLICATION = re.compile(r"\b(?:published|publication date|issued|released|utgitt|kunngjort|"
                         r"publicado|publicada|publié|publiée)\b|发布日期|发布时间|印发日期", re.IGNORECASE)
EXPIRATION = re.compile(
    r"\b(?:valid|applicable|in force)\s+(?:only\s+)?(?:until|through|to)\b|"
    r"\b(?:expires?|expiration|vigente\s+hasta|gilt\s+bis|valable\s+jusqu)\b|"
    r"(?:действует|действителен)\s+до\b", re.IGNORECASE,
)
YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
SOURCE_ERRORS = (OSError, ValueError, HTTPException)


class EvidenceNeeded(ValueError):
    """The rule needs an explicit effective date."""


class SourceNeeded(ValueError):
    """The rule needs a source for the published rate."""


def _literal_date(value, quote):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    if day.isoformat() != value:
        return False
    clean = "".join(c for c in normalize("NFKD", quote.casefold()) if not "\u0300" <= c <= "\u036f")
    named = "|".join(MONTHS[day.month - 1].split())
    d, m, y = (f"0?{n}" if n < 10 else str(n) for n in (day.day, day.month, day.year))
    ordinal = "(?:st|nd|rd|th|er)?" if day.day == 1 else "(?:st|nd|rd|th)?"
    natural = (rf"{d}{ordinal}\.?[ ]+(?:de |of )?(?:{named})[.,]?[ ]+(?:de )?{y}",
               rf"(?:{named})\.?[ ]+{d}{ordinal},?[ ]+{y}")
    numeric = [rf"{y}[-./]{m}[-./]{d}", rf"{d}\.{m}\.{y}", rf"{d}-{m}-{y}"]
    # A slash alone leaves common US and international dates ambiguous.
    if day.day > 12 or day.month == day.day:
        numeric.append(rf"{d}/{m}/{y}")
    cjk = rf"(?<!\d){y}\s*年\s*{m}\s*月\s*{d}\s*日"
    western = r"\b(?:" + "|".join([*numeric, *natural]) + r")\b"
    return bool(re.search(western + "|" + cjk, " ".join(clean.split())))


@dataclass(frozen=True)
class SourcePlan:
    airports: tuple
    sources: tuple
    shared_sources: tuple
    references: tuple = ()

    @property
    def hosts(self):
        return {official_host(url) for url in self.sources}


def _registry_refs(registry, airport):
    if not isinstance(registry, dict) or registry.get("version") != 1:
        return ()
    records = registry.get("sources")
    if not isinstance(records, list):
        return ()
    refs = []
    for record in records:
        if not isinstance(record, dict):
            continue
        airports, prefixes = record.get("airports", []), record.get("prefixes", [])
        if not isinstance(airports, list) or not isinstance(prefixes, list):
            continue
        if airport not in airports and not any(
                isinstance(p, str) and p and airport.startswith(p) for p in prefixes):
            continue
        try:
            canonical_url(record.get("url"))
        except ValueError:
            continue
        refs.append(record)
    return tuple(refs)


def source_plan(todo, row, airport, supplements, registry=None):
    refs = _registry_refs(registry, airport)
    today = date.today().isoformat()
    ready = [{**ref, "url": canonical_url(ref["url"])} for ref in refs if airport in ref.get("airports", ())
             and ref.get("prefetch") is True
             and ref.get("status") in {"verified", "future"}
             and ref.get("role") in {"tariff", "effective_date"}
             and (not ref.get("valid_to") or str(ref["valid_to"]) > today)]
    try:
        primary = canonical_url(row.get("url"))
    except ValueError:
        primary = next((ref["url"] for ref in ready if ref["role"] == "tariff"
                        and ref["status"] == "verified"
                        and (not ref.get("valid_from") or str(ref["valid_from"]) <= today)), None)
    individual = (*tuple(canonical_url(url) for url in row.get("date_sources") or ()),
                  *(ref["url"] for ref in ready))
    if not primary:
        return SourcePlan((airport,), tuple(dict.fromkeys(individual)), (), refs)
    all_airports = (todo.get("airports") or {}).copy()
    all_airports[airport] = row
    airport_group = []
    for code, item in all_airports.items():
        try:
            if canonical_url(item.get("url")) == primary:
                airport_group.append(code)
        except ValueError:
            continue
    for ref in ready:
        if ref["role"] == "tariff" and ref["url"] == primary:
            airport_group.extend(code for code in ref["airports"]
                                 if isinstance(code, str) and re.fullmatch(r"[A-Z0-9]{4}", code))
    airport_group = tuple(sorted(set(airport_group)))
    shared = (primary, *(canonical_url(url) for url in supplements.get(primary) or ()))
    return SourcePlan(airport_group or (airport,), tuple(dict.fromkeys(shared + individual)),
                      shared if len(airport_group) > 1 else (), refs)


def _read_json(path, limit=2 * 1024 * 1024):
    try:
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        if len(data) <= limit:
            return json.loads(data)
    except (OSError, ValueError, RecursionError):
        pass
    return None


def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            json.dump(data, out, ensure_ascii=False, indent=1)
            out.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


class Provenance:
    def __init__(self, plan, cache, shared, workspace):
        self.plan, self.cache, self.shared = plan, cache, shared
        self.workspace = workspace
        self.trusted_hosts = self.plan.hosts
        self.documents = {}
        self.unavailable = {}
        self.extra_urls = set()
        self.network_path = None
        self.records = None

    def document(self, url, discovered=None):
        url = canonical_url(url)
        host = official_host(url)
        allowed = self.trusted_hosts
        if host not in allowed:
            if discovered is None:
                raise ValueError("Домен первоисточника отсутствует в плане")
            discovered.add(host)
            allowed = allowed | {host}
        if url not in self.plan.sources and url not in self.extra_urls:
            if len(self.extra_urls) >= 8:
                raise ValueError("Найдено больше восьми новых адресов для одного тарифа")
            self.extra_urls.add(url)
        if url in self.unavailable:
            raise self.unavailable[url]
        if url not in self.documents:
            try:
                doc = self.cache.get(url, allowed)
            except SOURCE_ERRORS as error:
                self.unavailable[url] = error
                raise
            self.documents[doc.url] = self.documents[url] = doc
        return self.documents[url]

    def prepare(self):
        from .agent_run import extract_pdf_pages_safe, pdf_sample_pages

        review_pages = {canonical_url(ref["url"]): pdf_sample_pages(ref.get("pdf_pages"))
                        for ref in self.plan.references if ref.get("pdf_pages") is not None}
        sources = []
        for index, url in enumerate(self.plan.sources, 1):
            entry = {"url": url}
            sources.append(entry)
            try:
                cached = self.document(url)
            except SOURCE_ERRORS as error:
                entry["downloaded"] = False
                entry["error"] = str(error)
                continue
            stem = f"charge-source-{index}"
            name = stem + cached.path.suffix
            destination = self.workspace / "in" / name
            size = cached.path.stat().st_size
            entry.update(url=cached.url, downloaded=True, sha256=cached.sha256, bytes=size)
            is_pdf = cached.path.suffix == ".pdf"
            large_pdf = is_pdf and size > MAX_BYTES
            if not large_pdf:
                shutil.copyfile(cached.path, destination)
                entry["file"] = f"in/{name}"
            else:
                pages = review_pages.get(url, ())
                if pages and extract_pdf_pages_safe(cached.path, destination, pages):
                    entry.update(file=f"in/{name}", pdf_pages=pages)
                entry["original_cached"] = True
            text = cached.text
            content = re.sub(r"^=== стр\. \d+ ===[ \t]*$", "", text, flags=re.MULTILINE) if is_pdf else text
            if content.strip():
                (self.workspace / "in" / (stem + ".txt")).write_text(text, "utf-8")
                entry["text"] = f"in/{stem}.txt"
            else:
                entry["text_error"] = (
                    "В PDF нет извлекаемого текста" if is_pdf else "В документе нет извлекаемого текста"
                )
        if self.plan.shared_sources:
            origin = [(url, self.documents[canonical_url(url)].sha256
                       if canonical_url(url) in self.documents else None)
                      for url in self.plan.shared_sources]
            key = sha256(json.dumps([origin, self.plan.airports]).encode()).hexdigest()
            self.network_path = self.shared / (key + ".json")
            stored = _read_json(self.network_path)
            if isinstance(stored, dict):
                try:
                    same = all(self.document(row["url"]).sha256 == row["sha256"]
                               for row in stored.values())
                except (KeyError, TypeError, *SOURCE_ERRORS):
                    same = False
                if same:
                    self.records = stored
        self.manifest = {"sources": sources, "airports": self.plan.airports,
                         "official_hosts": sorted(self.trusted_hosts)}
        if self.plan.references:
            self.manifest["source_registry"] = self.plan.references
        self._write_manifest()

    @property
    def has_prepared_text(self) -> bool:
        """Return whether prepare found readable text in at least one source."""
        return any(source.get("text") for source in self.manifest["sources"])

    def _write_manifest(self):
        self.manifest.update(network_check="ready" if self.records is not None else
                             "requested" if self.network_path else "individual",
                             verified_dates=self.records or {})
        _write_json(self.workspace / "in" / "charge-sources.json", self.manifest)

    def _proof(self, record, expected, discovered=None):
        if not isinstance(record, dict):
            raise EvidenceNeeded("valid_from: нужна ссылка, цитата и точное место в источнике даты")
        quote, where, url = (record.get(name) for name in ("quote", "where", "url"))
        if (record.get("date") != expected or not isinstance(quote, str) or not 1 <= len(quote) <= 300
                or not isinstance(where, str) or not where.strip() or len(where) > 200
                or not EFFECTIVE.search(quote) or not _literal_date(expected, quote)
                or PUBLICATION.search(quote) or EXPIRATION.search(quote) or len(YEAR.findall(quote)) != 1):
            raise EvidenceNeeded("valid_from: цитата должна подтверждать точный день действия статьи")
        try:
            doc = self.document(url, discovered)
        except SOURCE_ERRORS as error:
            raise EvidenceNeeded(f"valid_from: не удалось проверить источник даты ({error})") from error
        if not quote_matches(doc.text, quote):
            raise EvidenceNeeded("valid_from: цитата о дате отсутствует в тексте источника")
        return {"date": expected, "url": doc.url, "where": where.strip(), "quote": quote,
                "sha256": doc.sha256}

    def learn_network(self):
        if not self.network_path:
            return
        proposed = _read_json(self.workspace / "out" / "network-dates.json")
        if not isinstance(proposed, dict) or not isinstance(proposed.get("records"), dict):
            return
        accepted = dict(self.records or {})
        for key, row in list(proposed["records"].items())[:128]:
            if not isinstance(row, dict) or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", key):
                continue
            if key in accepted:
                continue
            scope = row.get("airports")
            code = row.get("code")
            if (not isinstance(scope, list) or not scope or
                    any(not isinstance(icao, str) or icao not in self.plan.airports for icao in scope)
                    or not isinstance(code, str) or not re.fullmatch(r"\*|[a-z][a-z0-9_]{0,40}", code)):
                continue
            try:
                proof = self._proof(row, row.get("date"))
            except EvidenceNeeded:
                continue
            accepted[key] = {**proof, "airports": sorted(set(scope)), "code": code}
        checked_empty = (proposed.get("no_shared_date") is True and not proposed["records"]
                         and self.plan.shared_sources[0] in self.documents)
        if (accepted or checked_empty) and accepted != self.records:
            _write_json(self.network_path, accepted)
            self.records = accepted
            self._write_manifest()

    def verify_draft(self, doc, airport):
        rules = doc.get("rules")
        if not isinstance(rules, list) or not rules:
            if doc.get("report_reason") == "date_unconfirmed":
                raise EvidenceNeeded("valid_from: дата действия не подтверждена источником")
            return doc
        established = set()
        discovered = set()
        for rule in rules:
            if not isinstance(rule, dict):
                raise ValueError("ожидается объект правила")
            code = rule.get("code")
            day = rule.get("valid_from", doc.get("valid_from"))
            if not isinstance(day, str):
                raise EvidenceNeeded("valid_from: нужна подтверждённая дата действия в формате ГГГГ-ММ-ДД")
            if "date_ref" in rule:
                proof = (self.records or {}).get(str(rule.pop("date_ref")))
                if (not proof or proof["date"] != day or airport not in proof["airports"]
                        or proof["code"] not in (code, "*")):
                    raise EvidenceNeeded("valid_from: общая дата не подтверждена для этой статьи и ИКАО")
                proof = {key: proof[key] for key in ("date", "url", "where", "quote", "sha256")}
            else:
                proof = self._proof(rule.get("date_evidence"), day, discovered)
            rate_url = rule.get("source_url", doc.get("source_url"))
            clause = rule.get("source_note")
            if not isinstance(clause, str) or not clause.strip():
                raise SourceNeeded(f"{code}: нужен раздел официального источника ставки")
            try:
                source = self.document(rate_url, discovered)
            except SOURCE_ERRORS as error:
                raise SourceNeeded(f"{code}: не удалось проверить источник ставки ({error})") from error
            rule.update(valid_from=day, date_evidence=proof, source_url=source.url)
            established.add(day)
        if doc.get("valid_from") not in established:
            raise EvidenceNeeded("valid_from: дата документа должна совпасть с подтверждённой датой правила")
        if discovered:
            doubts = doc.get("doubts") or []
            if not isinstance(doubts, list):
                raise ValueError("doubts должен быть списком замечаний")
            doc["doubts"] = [*doubts, "Проверить принадлежность нового домена издателю: "
                             + ", ".join(sorted(discovered))]
        return doc
