"""Plan collection around the common publications of airport networks."""

from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from html.parser import HTMLParser
from http.client import HTTPException
import re
from urllib.parse import unquote, urljoin, urlsplit

from .tariff_sources import canonical_url, official_host


MAX_INDEX_PUBLICATIONS = 8
ICAO = re.compile(r"[A-Z0-9]{4}")
NETWORK_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")


@dataclass(frozen=True)
class TariffNetwork:
    id: str
    publisher: str
    airports: tuple[str, ...]
    urls: tuple[str, ...]
    index_url: str | None = None
    link_pattern: str | None = None
    scope_url: str | None = None
    superseded_urls: tuple[str, ...] = ()

    @property
    def hosts(self) -> set[str]:
        urls = (*self.urls, self.index_url) if self.index_url else self.urls
        return {official_host(url) for url in urls}


def _url(value):
    try:
        return canonical_url(value)
    except ValueError:
        return None


def _urls(values):
    if not isinstance(values, (list, tuple)):
        return ()
    return tuple(dict.fromkeys(url for value in values if (url := _url(value))))


def _network(row, urls, *, index_url=None, link_pattern=None):
    id_, publisher, airports = (row.get(key) for key in ("id", "publisher", "airports"))
    if (not isinstance(id_, str) or not NETWORK_ID.fullmatch(id_)
            or not isinstance(publisher, str) or not publisher.strip()
            or not isinstance(airports, (list, tuple)) or not urls):
        return None
    if any(not isinstance(airport, str) or not ICAO.fullmatch(airport) for airport in airports):
        return None
    codes = tuple(sorted(set(airports)))
    if len(codes) < 2:
        return None
    return TariffNetwork(id_, publisher.strip(), codes, urls, index_url, link_pattern,
                         _url(row.get("scope_url")), _urls(row.get("superseded_urls")))


def tariff_networks(todo, registry, supplements, *, today=None) -> tuple[TariffNetwork, ...]:
    """Prefer verified network rosters over airport rows sharing a source URL."""
    registry = registry if isinstance(registry, dict) and registry.get("version") == 1 else {}
    supplements = {_url(url): _urls(values) for url, values in (supplements or {}).items() if _url(url)}
    today = (today or date.today()).isoformat()
    networks = {}
    registered_urls = set()
    for row in registry.get("networks") or ():
        if not isinstance(row, dict) or row.get("status", "verified") != "verified":
            continue
        raw_urls = row.get("urls")
        # A missing baseline cannot silently promote a supporting document.
        if not isinstance(raw_urls, (list, tuple)) or not raw_urls or not _url(raw_urls[0]):
            continue
        network = _network(row, _urls(raw_urls), index_url=_url(row.get("index_url")),
                           link_pattern=row.get("link_pattern"))
        if network and network.id not in networks:
            networks[network.id] = network
            registered_urls.update(network.urls)
            registered_urls.update(network.superseded_urls)

    records = [row for row in registry.get("sources") or () if isinstance(row, dict)]
    for row in records:
        url = _url(row.get("url"))
        if (row.get("role") != "tariff" or row.get("status") != "verified" or row.get("date_only")
                or not url or url in registered_urls
                or (row.get("valid_to") and str(row["valid_to"]) <= today)):
            continue
        network = _network(row, (url, *supplements.get(url, ())))
        if network and network.id not in networks:
            networks[network.id] = network
            registered_urls.update(network.urls)

    # A shared official tariff in the curated TODO supplies a provisional
    # roster. Registry locators and unsupported catalogue/index pages do not.
    unsuitable_urls = {_url(row.get("url")) for row in records
                       if row.get("role") != "tariff" or row.get("status") != "verified"
                       or row.get("date_only")
                       or (row.get("valid_to") and str(row["valid_to"]) <= today)}
    by_url = {}
    for airport, row in ((todo or {}).get("airports") or {}).items():
        if not isinstance(row, dict) or not isinstance(airport, str) or not ICAO.fullmatch(airport):
            continue
        publisher = row.get("publisher")
        url = _url(row.get("url"))
        status = str(row.get("status", "")).casefold()
        if (not isinstance(publisher, str) or not publisher.strip() or not url
                or url in registered_urls or url in unsuitable_urls
                or status.startswith(("historical", "specimen", "locator", "историч", "архив"))
                or not (url in supplements or urlsplit(url).path.lower().endswith(".pdf"))):
            continue
        by_url.setdefault(url, {}).setdefault(publisher.strip(), []).append(airport)
    for url, publishers in by_url.items():
        if len(publishers) != 1:
            continue
        publisher, airports = next(iter(publishers.items()))
        ref = sha256(url.encode("ascii")).hexdigest()[:16]
        row = {"id": f"todo-{ref}", "publisher": publisher, "airports": airports}
        network = _network(row, tuple(dict.fromkeys((url, *supplements.get(url, ())))))
        if network:
            networks.setdefault(network.id, network)
    return tuple(networks.values())


class _PublicationLinks(HTMLParser):
    def __init__(self, base_url, hosts, pattern, seeds, year):
        super().__init__()
        self.base_url = base_url
        self.hosts = hosts
        self.pattern = pattern
        self.seeds = set(seeds)
        self.year = year
        self.urls = {}

    def handle_starttag(self, tag, attrs):
        if tag != "a" or len(self.urls) >= MAX_INDEX_PUBLICATIONS:
            return
        href = dict(attrs).get("href")
        if not href:
            return
        try:
            url = canonical_url(urljoin(self.base_url, href))
        except ValueError:
            return
        path = unquote(urlsplit(url).path)
        years = {int(year) for year in re.findall(r"(?<!\d)20\d{2}(?!\d)", path)}
        if years and max(years) < self.year:
            return
        if url not in self.seeds and official_host(url) in self.hosts and self.pattern.fullmatch(path):
            self.urls.setdefault(url, None)


def network_urls(network: TariffNetwork, cache, *, today=None) -> tuple[str, ...]:
    """Return seed documents and a bounded set of publications linked by the index."""
    if not network.index_url or not isinstance(network.link_pattern, str) or not network.link_pattern:
        return network.urls
    try:
        pattern = re.compile(network.link_pattern, re.IGNORECASE)
        page = cache.get(network.index_url, network.hosts)
        if page.path.suffix.lower() not in {".html", ".htm"}:
            return network.urls
        parser = _PublicationLinks(page.url, network.hosts, pattern,
                                   (*network.urls, *network.superseded_urls), (today or date.today()).year)
        with page.path.open(encoding="utf-8", errors="replace") as stream:
            while len(parser.urls) < MAX_INDEX_PUBLICATIONS and (chunk := stream.read(65536)):
                parser.feed(chunk)
            parser.close()
        return (*network.urls, *parser.urls)
    except (OSError, ValueError, HTTPException, re.error):
        return network.urls
