"""Исследования на сайте (решение 233): лента отчётов и сами отчёты.

Отчёт — самодостаточный HTML из папки `research/<slug>/` (тот же, что
лежит в репозитории рядом с журналами поиска). Сервер публикует его как
есть и добавляет только шапку сайта, канонический адрес, описание и
значок — поэтому отчёт одинаково открывается и с диска, и на сайте.
Список и подписи на трёх языках — `research/index.yaml`.
"""

from __future__ import annotations

import pathlib
import re
from datetime import date
from functools import lru_cache
from html.parser import HTMLParser
from urllib.parse import urljoin

import yaml

from . import seo
from .seo import LANGS, esc, site

ROOT = pathlib.Path(__file__).resolve().parents[1] / "research"
INDEX = ROOT / "index.yaml"
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")
ASSET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
HEAD_CHUNK = 64 * 1024
ASSET_TYPES = {
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json",
}
SERIES_INTRO = "demand-series-intro-2026-11"

TXT = {
    "ru": {"h": "Исследования", "title": "Исследования — FlightCost",
           "lead": ("Что мы выяснили, пока собирали данные для калькулятора: каждая цифра — с источником и "
                    "проверенной цитатой, журналы поиска и данные — в открытом репозитории."),
           "read": "Читать отчёт →", "journal": "журнал и данные", "lang_note": "",
           "sources": "Источники", "empty": "Пока ничего не опубликовано.", "feed": "Лента (Atom)",
           "topics": "Темы исследований"},
    "en": {"h": "Research", "title": "Research — FlightCost",
           "lead": ("What we found while collecting data for the calculator: every number comes with a source and a "
                    "verified quote; search logs and data are in the open repository."),
           "read": "Read the report →", "journal": "log and data", "lang_note": "report in Russian",
           "sources": "Sources", "empty": "Nothing published yet.", "feed": "Feed (Atom)",
           "topics": "Research topics"},
    "de": {"h": "Recherchen", "title": "Recherchen — FlightCost",
           "lead": ("Was wir beim Sammeln der Daten für den Rechner herausgefunden haben: jede Zahl mit Quelle und "
                    "geprüftem Zitat; Suchprotokolle und Daten liegen im offenen Repository."),
           "read": "Bericht lesen →", "journal": "Protokoll und Daten", "lang_note": "Bericht auf Russisch",
           "sources": "Quellen", "empty": "Noch nichts veröffentlicht.", "feed": "Feed (Atom)",
           "topics": "Recherchethemen"},
}
CATEGORIES = {
    "forecast-series": {"ru": "Прогноз пассажирского спроса", "en": "Passenger demand forecast",
                        "de": "Prognose der Passagiernachfrage"},
    "flight-economics": {"ru": "Экономика рейса", "en": "Flight economics", "de": "Flugkosten"},
    "aircraft": {"ru": "Самолёты и эксплуатация", "en": "Aircraft and operations", "de": "Flugzeuge und Betrieb"},
    "routes": {"ru": "Маршруты и сеть", "en": "Routes and networks", "de": "Strecken und Netze"},
    "validation": {"ru": "Проверка модели и бенчмарки", "en": "Model validation and benchmarks",
                   "de": "Modellprüfung und Vergleichswerte"},
    "other": {"ru": "Другие исследования", "en": "Other research", "de": "Weitere Recherchen"},
}
# Маркер связи статьи с расчётом — поле `calc` в index.yaml (те же значки в самих
# статьях, research/_report.py): уже в расчёте / учесть при вводе / в очереди.
CALC = {"in_calc": ("✓", "var(--green)", {"ru": "Уже в расчёте", "en": "Built into the calculator",
                                           "de": "Im Rechner enthalten"}),
        "on_input": ("⚑", "var(--sky)", {"ru": "Учесть при вводе", "en": "Mind when entering data",
                                          "de": "Bei der Eingabe beachten"}),
        "planned": ("◷", "var(--dim)", {"ru": "В очереди на расчёт", "en": "Queued for the calculator",
                                         "de": "Für den Rechner geplant"})}
LEGEND = {"ru": ("уже в расчёте — калькулятор учитывает по умолчанию", "учесть при вводе — расчёт учтёт ваши данные, "
                 "статья подскажет, что держать в голове", "в очереди — выводы ещё не внесены в калькулятор"),
          "en": ("built in — the calculator accounts for it by default", "mind when entering data — the calculation "
                 "uses your inputs, the article says what to keep in mind", "queued — not in the calculator yet"),
          "de": ("im Rechner — standardmäßig berücksichtigt", "bei der Eingabe beachten — die Rechnung nutzt Ihre "
                 "Eingaben, der Artikel sagt, worauf zu achten ist", "geplant — noch nicht im Rechner")}


def calc_mark(it: dict, lang: str) -> str:
    c = CALC.get(str(it.get("calc") or ""))
    if not c:
        return ""
    ic, col, lab = c
    return f'<span class="cm" style="color:{col}">{ic} {esc(lab[lang])}</span>'


MONTHS = {"ru": "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(),
          "en": "January February March April May June July August September October November December".split(),
          "de": "Januar Februar März April Mai Juni Juli August September Oktober November Dezember".split()}


@lru_cache(maxsize=4)
def _read_index(path: pathlib.Path, version: tuple[int, int, int, int]) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _load_items() -> list[dict]:
    try:
        stat = INDEX.stat()
        doc = _read_index(INDEX, (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))
    except FileNotFoundError:
        return []
    out = []
    for it in doc.get("items") or []:
        slug = str(it.get("slug") or "")
        rep = ROOT / str(it.get("report") or "")
        if not SLUG.match(slug) or not rep.is_file() or ROOT not in rep.resolve().parents:
            continue
        if it.get("draft"):           # не прошло моделирование владельцем (PROCESS.md)
            continue
        # Переводы лежат рядом: report.en.html, report.de.html (research/_report.py).
        lang = str(it.get("lang") or "ru")
        langs = [lang] + [lg for lg in LANGS
                          if lg != lang and rep.with_name(f"{rep.stem}.{lg}.html").is_file()]
        out.append({**it, "slug": slug, "path": rep, "date": str(it.get("date") or ""), "lang": lang, "langs": langs})
    from .editorial_article import public_items
    return sorted(public_items(out), key=lambda x: x["date"], reverse=True)


def items() -> list[dict]:
    """Опубликованные исследования для списка и Atom."""
    return [it for it in _load_items() if not it.get("planned_release") and not it.get("hide_from_feed")]


def report_file(it: dict, lang: str):
    """Файл отчёта на языке страницы; перевода нет — оригинал (с пометкой языка)."""
    if lang != it.get("lang") and lang in it.get("langs", []):
        return it["path"].with_name(f"{it['path'].stem}.{lang}.html")
    return it["path"]


class _ReportHead(HTMLParser):
    """Проверяем реальные HTML-теги, сохраняя исходную разметку отчёта."""

    def __init__(self, chunks):
        super().__init__()
        self.language = ""
        self.noindex = False
        self.end = None
        self.has_description = False
        self.replaced_tags = []
        # HTMLParser даёт строку и столбец. Смещения нужны для удаления только самого тега.
        self.line_starts = [0]
        consumed = 0
        for chunk in chunks:
            self.line_starts.extend(consumed + newline.end() for newline in re.finditer("\n", chunk))
            self.feed(chunk)
            if self.end is not None:
                break
            consumed += len(chunk)
        else:
            # HTMLParser может удерживать последние блоки, например после длинного <style>.
            self.close()

    def _offset(self):
        line, column = self.getpos()
        return self.line_starts[line - 1] + column

    def _replace_tag(self):
        start = self._offset()
        self.replaced_tags.append((start, start + len(self.get_starttag_text())))

    def handle_starttag(self, tag, attrs):
        if self.end is not None:
            return
        if tag == "body":
            self.end = self._offset()
        elif tag == "html":
            self.language = (dict(attrs).get("lang") or "").strip().lower().split("-", 1)[0]
        elif tag == "link":
            attr = dict(attrs)
            rel = (attr.get("rel") or "").lower().split()
            if "canonical" in rel or ("alternate" in rel and "hreflang" in attr):
                self._replace_tag()
        elif tag == "meta":
            attr = dict(attrs)
            name = (attr.get("name") or "").strip().lower()
            if name == "description":
                if self.has_description or not (attr.get("content") or "").strip():
                    self._replace_tag()
                else:
                    self.has_description = True
            elif name in {"robots", "googlebot", "bingbot"}:
                directives = re.split(r"[\s,]+", (attr.get("content") or "").lower())
                if "noindex" in directives or "none" in directives:
                    self.noindex = True

    def handle_endtag(self, tag):
        if tag == "head" and self.end is None:
            self.end = self._offset()


@lru_cache(maxsize=256)
def _indexable_language(path: pathlib.Path, version: tuple[int, int, int, int]) -> str:
    """Ключ включает версию файла, чтобы замена перевода сразу меняла карту сайта."""
    with path.open(encoding="utf-8") as stream:
        head = _ReportHead(iter(lambda: stream.read(HEAD_CHUNK), ""))
    return head.language if head.end is not None and not head.noindex else ""


def sitemap_ready(it: dict) -> bool:
    """В sitemap попадает вся языковая группа, только если готовы три настоящих отчёта."""
    if not all(lang in it["langs"] for lang in LANGS):
        return False
    try:
        for lang in LANGS:
            path = report_file(it, lang)
            stat = path.stat()
            version = (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
            if _indexable_language(path, version) != lang:
                return False
    except (OSError, UnicodeError):
        return False
    return True


def find(slug: str) -> dict | None:
    return next((it for it in _load_items() if it["slug"] == slug), None)


def asset_file(slug: str, filename: str) -> tuple[pathlib.Path, str] | None:
    """Публичное вложение, перечисленное в карточке опубликованной статьи."""
    if not SLUG.fullmatch(slug) or not ASSET_NAME.fullmatch(filename):
        return None
    content_type = ASSET_TYPES.get(pathlib.Path(filename).suffix.lower())
    if content_type is None:
        return None
    it = find(slug)
    if it is None or it.get("planned_release"):
        return None
    assets = it.get("assets")
    if not isinstance(assets, list) or filename not in assets:
        return None
    path = it["path"].resolve().with_name(filename)
    if path.is_symlink() or not path.is_file():
        return None
    return path, content_type


def _tr(it: dict, key: str, lang: str):
    v = it.get(key) or {}
    return v.get(lang) or v.get("en") or v.get("ru") if isinstance(v, dict) else v


def human_date(d: str, lang: str) -> str:
    try:
        x = date.fromisoformat(d)
    except ValueError:
        return d
    m = MONTHS[lang][x.month - 1]
    return f"{m} {x.day}, {x.year}" if lang == "en" else f"{x.day}{'.' if lang == 'de' else ''} {m} {x.year}"


STYLE = """<style>
.rtopics{display:flex;flex-wrap:wrap;gap:8px;margin:18px 0}
.rtopics a{display:flex;align-items:center;min-height:36px;border:1px solid var(--line);border-radius:999px;
  padding:4px 12px;color:var(--ink);font-size:13px;text-decoration:none}
.rtopics a:is(:hover,:focus-visible){border-color:var(--accent);color:var(--ink2)}
.rgroup{margin:26px 0;scroll-margin-top:16px}
.rgroup h2{margin:0 0 10px;font-size:22px}
.rlist{display:grid;gap:14px}
.rcard{display:block;border:1px solid var(--line);border-radius:10px;padding:16px 18px;background:var(--panel);
  text-decoration:none;color:var(--ink)}
.rcard:hover{border-color:var(--accent)}
.rcard time{font-size:12.5px;color:var(--dim)}
.rcard h3{margin:4px 0 6px;font-size:19px}
.rcard p{margin:0 0 8px;color:var(--ink)}
.rcard .tg span{display:inline-block;font-size:11.5px;color:var(--dim);border:1px solid var(--line);border-radius:10px;
  padding:1px 8px;margin:0 6px 4px 0}
.rcard .go{font-weight:600;color:var(--ink2)}.rcard .ln{font-size:12px;color:var(--dim);margin-left:8px}
.rfoot{font-size:13px;color:var(--dim)}
.cm{display:inline-block;font-weight:600;font-size:12px;border:1px solid currentColor;border-radius:999px;padding:1px 9px;
  margin-left:8px;vertical-align:1px}
.rleg{font-size:12.5px;color:var(--dim);margin:-6px 0 4px}.rleg span{margin-right:14px}
</style>"""


def index_page(lang: str) -> str:
    x = TXT[lang]
    groups = {}
    for it in items():
        category = str(it.get("category") or "other")
        cards = groups.setdefault(category if category in CATEGORIES else "other", [])
        tags = "".join(f"<span>{esc(g)}</span>" for g in (_tr(it, "tags", lang) or []))
        note = (f'<span class="ln">{esc(x["lang_note"])}</span>'
                if lang not in it.get("langs", [it.get("lang")]) and x["lang_note"] else "")
        cards.append(f'<a class="rcard" href="/{lang}/research/{it["slug"]}">'
                     f'<time datetime="{esc(it["date"])}">{esc(human_date(it["date"], lang))}</time>{calc_mark(it, lang)}'
                     f'<h3>{esc(_tr(it, "title", lang))}</h3><p>{esc(_tr(it, "lede", lang))}</p>'
                     f'<div class="tg">{tags}</div><span class="go">{esc(x["read"])}</span>{note}</a>')
    topics = [f'<a href="#topic-{key}">{esc(CATEGORIES[key][lang])}</a>' for key in groups]
    sections = [f'<section class="rgroup" id="topic-{key}" aria-labelledby="topic-{key}-label">'
                f'<h2 id="topic-{key}-label">{esc(CATEGORIES[key][lang])}</h2>'
                f'<div class="rlist">{"".join(cards)}</div></section>' for key, cards in groups.items()]
    body = [f'<div class="crumbs"><a href="/{lang}/">FlightCost</a> › {esc(x["h"])}</div>',
            f"<h1>{esc(x['h'])}</h1>", f'<p class="lead">{esc(x["lead"])}</p>',
            f'<nav class="rtopics" aria-label="{esc(x["topics"])}">{"".join(topics)}</nav>' if topics else "",
            '<p class="rleg">' + "".join(f'<span style="color:{CALC[k][1]}">{CALC[k][0]} {esc(t)}</span>'
                                        for k, t in zip(CALC, LEGEND[lang])) + "</p>",
            "".join(sections) or f'<p>{esc(x["empty"])}</p>',
            f'<p class="rfoot"><a href="/research/feed.xml">{esc(x["feed"])}</a> · '
            f'<a href="{seo.REPO}/tree/main/research">GitHub — {esc(x["journal"])}</a></p>']
    h = seo.head(lang, x["title"], x["lead"], f"{site()}/{lang}/research", seo.alternates("/research"),
                 [seo.crumbs_ld([("FlightCost", f"{site()}/{lang}/"), (x["h"], f"{site()}/{lang}/research")])])
    return seo.shell(lang, "/research", h + STYLE, "\n".join(body), on="research")


def report_page(lang: str, it: dict, *, lease_markets=()) -> str:
    """Отчёт как есть + шапка сайта, канонический адрес, описание, значок."""
    if it.get("planned_release"):
        return _planned_page(lang, it)
    page = report_file(it, lang).read_text(encoding="utf-8")
    if lease_markets:
        current = "".join(seo.current_lease_block(lang, name, market) for name, market in lease_markets)
        page = page.replace("<!-- current-lease -->", current, 1)
    title = _tr(it, "title", lang)
    desc = _tr(it, "lede", lang) or ""
    canon = f"{site()}/{lang}/research/{it['slug']}"
    image = urljoin(site() + "/", it.get("og_image") or "/og.png")
    meta = (f'<link rel="canonical" href="{esc(canon)}">'
            + "".join(f'<link rel="alternate" hreflang="{h}" href="{esc(u)}">'
                      for h, u in seo.alternates(f"/research/{it['slug']}"))
            + f'<meta property="og:type" content="article"><meta property="og:title" content="{esc(title)}">'
            f'<meta property="og:description" content="{esc(desc[:300])}"><meta property="og:url" content="{esc(canon)}">'
            f'<meta property="og:image" content="{esc(image)}"><meta name="twitter:card" content="summary_large_image">'
            + seo.ICON_LINKS)
    if it.get("site_chrome"):
        title_tag = f"<title>{esc(title)}</title>"
        chrome = '<link rel="stylesheet" href="/ui.css">' + seo.STYLE
        page = re.sub(r"(<head\b[^>]*>(?:\s*<meta\s+charset\s*=[^>]+>)?)",
                      lambda m: m.group(1) + chrome, page, count=1, flags=re.IGNORECASE)
        page = re.sub(r"<title\b[^>]*>.*?</title>", lambda _: title_tag,
                      page, count=1, flags=re.IGNORECASE | re.DOTALL)
    head = _ReportHead(page[i:i + HEAD_CHUNK] for i in range(0, len(page), HEAD_CHUNK))
    if head.end is not None:
        original = page[:head.end]
        for start, end in reversed(head.replaced_tags):
            original = original[:start] + original[end:]
        if not head.has_description:
            meta += f'<meta name="description" content="{esc(desc[:300])}">'
        page = original + meta + page[head.end:]
    # Шапка сайта — та же, что на остальных страницах (её стили — в ui.css,
    # который отчёт вшивает целиком); крошки — над заголовком отчёта.
    x = TXT[lang]
    bar = (seo.site_header(lang, "research", f"/research/{it['slug']}")
           + f'<div style="max-width:1060px;margin:14px auto 0;padding:0 22px;font-size:12.5px;color:var(--dim)">'
           f'<a style="color:var(--dim)" href="/{lang}/">FlightCost</a> › '
           f'<a style="color:var(--dim)" href="/{lang}/research">{esc(x["h"])}</a>'
           + (f' · {esc(x["lang_note"])}' if lang not in it.get("langs", [it.get("lang")]) and x["lang_note"]
              else "") + "</div>")
    return re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + bar, page, count=1)


def _planned_page(lang: str, it: dict) -> str:
    content_lang = lang if lang in it.get("langs", []) else it.get("lang") or "ru"
    title = _tr(it, "title", content_lang)
    tail = f"/research/{it['slug']}"
    intro_url = f"/{lang}/research/{SERIES_INTRO}"
    body = report_file(it, lang).read_text(encoding="utf-8")
    body = body.replace("{{title}}", esc(title)).replace("{{intro_url}}", esc(intro_url))
    head = f'<title>{esc(title)} — FlightCost</title><meta name="robots" content="noindex">' + seo.ICON_LINKS
    return seo.shell(lang, tail, head, f'<div lang="{esc(content_lang)}">{body}</div>', on="research")


def feed() -> str:
    """Atom-лента исследований — «как новости»: читалки и агрегаторы."""
    its = items()
    upd = (its[0]["date"] if its else str(date.today())) + "T00:00:00Z"
    out = ['<?xml version="1.0" encoding="utf-8"?>', '<feed xmlns="http://www.w3.org/2005/Atom">',
           "<title>FlightCost — research</title>", f'<link href="{site()}/en/research"/>',
           f'<link rel="self" href="{site()}/research/feed.xml"/>', f"<id>{site()}/research</id>",
           f"<updated>{upd}</updated>"]
    for it in its:
        for lg in LANGS:
            u = f"{site()}/{lg}/research/{it['slug']}"
            out.append(f"<entry><title>{esc(_tr(it, 'title', lg))}</title><link href=\"{u}\"/><id>{u}</id>"
                       f"<updated>{it['date']}T00:00:00Z</updated><summary>{esc(_tr(it, 'lede', lg))}</summary>"
                       f"<author><name>FlightCost</name></author></entry>")
    out.append("</feed>")
    return "\n".join(out)
