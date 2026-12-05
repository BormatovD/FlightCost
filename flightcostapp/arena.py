"""FlightCost's public industry catalog and its packaged read-only snapshot."""

from . import seo
from .arena_seo import COPY as GUIDE_COPY, cask_comparison_link, section_links

PATH = "/arena"

COPY = {
    "ru": ("Арена", "Сравнение ВС на маршруте. Карточки авиакомпаний, производителей, лизингодателей и ТОиР с отчётами и трендами.",
           "Каталог", "Сравнение показателей", "Тренд", "Загружаем данные…", "Для каталога требуется JavaScript."),
    "en": ("Arena", "Compare aircraft on a route. Explore reports and trends for airlines, manufacturers, lessors and MRO.",
           "Catalog", "Metric comparison", "Trend", "Loading data…", "The catalog requires JavaScript."),
    "de": ("Arena", "Flugzeuge auf einer Strecke vergleichen. Berichte und Trends für Fluggesellschaften, Hersteller, Leasing und MRO.",
           "Katalog", "Kennzahlenvergleich", "Trend", "Daten werden geladen…", "Der Katalog benötigt JavaScript."),
}


def page(lang: str, *, probe: bool = False) -> str:
    title, desc, catalog, comparison, trend, loading, noscript = COPY[lang]
    query = "?probe=dev" if probe else ""
    head = seo.head(lang, GUIDE_COPY[lang]["hub"], desc, f"{seo.site()}/{lang}{PATH}", seo.alternates(PATH))
    head += f'<link rel="stylesheet" href="/arena.css{query}">'
    head += f'<link rel="stylesheet" href="/arena-comparison.css{query}">'
    head += f'<link rel="stylesheet" href="/arena-profile.css{query}">'
    head += f'<link rel="stylesheet" href="/arena-aircraft.css{query}">'
    body = f"""
<div class="arena" id="arena" data-testid="arena">
  <div class="arena-title"><h1>{title}</h1><span id="arena-as-of"></span></div>
  <p class="arena-context">{cask_comparison_link(lang, probe=probe)}</p>
  <nav id="arena-tabs" class="arena-tabs" aria-label="{title}"></nav>
  <div id="arena-status" class="arena-status" role="status">{loading}</div>
  <div class="arena-layout" id="arena-layout" hidden>
    <section class="arena-panel arena-catalog" aria-labelledby="arena-catalog-title">
      <div class="arena-panel-head"><h2 id="arena-catalog-title">{catalog}</h2><span id="arena-count"></span></div>
      <div id="arena-search"></div>
      <p id="arena-picked" class="arena-context" role="status"></p>
      <div id="arena-roster"></div>
    </section>
    <div class="arena-workbench">
      <section class="arena-panel" aria-labelledby="arena-trend-title">
        <div class="arena-panel-head"><h2 id="arena-trend-title">{trend}</h2><span id="arena-years"></span></div>
        <div id="arena-controls" class="arena-controls"></div>
        <div id="arena-trend" class="arena-chart"></div>
      </section>
      <section class="arena-panel" aria-labelledby="arena-compare-title">
        <div class="arena-panel-head"><h2 id="arena-compare-title">{comparison}</h2><div id="arena-export"></div></div>
        <div id="arena-comparison"></div>
      </section>
    </div>
  </div>
  <div id="arena-aircraft" hidden></div>
  <dialog id="arena-card" class="arena-dialog" aria-labelledby="arena-card-title">
    <div id="arena-card-content"></div>
  </dialog>
  <section>
    <h2>{seo.esc(GUIDE_COPY[lang]["sections"])}</h2>
    {section_links(lang, probe=probe)}
  </section>
  <noscript>{noscript}</noscript>
</div>
<script type="module" src="/arena.js{query}"></script>
"""
    return seo.shell(lang, PATH, head, body, on="arena")
