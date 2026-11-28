"""Reproduce the 675-pair aircraft comparison on a published forecast edition."""

import argparse
from collections import Counter
import gzip
import json
from math import fsum, isclose
from pathlib import Path
import re
import tarfile

from build_forecast_update import compact, pack, script_data, sha
from forecast_edition import PAGES, manifest, unpack
from flightcostapp.forecast_release import BASE


WEB = "forecast-web/forecast.html"
OFFLINE = "forecast-final/report.html"
WEB_MANIFEST = "forecast-web/manifest.json"
INDEX = re.compile(rb"(?<=window\.unifiedRelease=)\{[^\r\n]+\}(?=;)")
VARIANTS = ("b752_base", "b752_mod", "t214_base", "t214_mod", "xlr_base")
DESIGN_KEYS = {
    ("B752", "base"): "b752_base", ("B752", "ten_116"): "b752_mod",
    ("T214", "base"): "t214_base", ("T214", "ten_116"): "t214_mod",
    ("A21N-XLR", "base"): "xlr_base",
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_bytes())


def coverage(report, index, market, engineering):
    data = read(report / "modernization-data.json")
    summary = read(report / "modernization-2031-summary.json")
    cohort = data["long_market_programmes"]
    assumptions = data["assumptions"]
    require(market["scope"] == "world" and int(market["year"]) == cohort["year"] == summary["analysis_year"] == 2031
            and assumptions["edition"] == "world-116000" and index["budgetHash"] == assumptions["budget_sha256"]
            and summary["sources"]["demand_budget"]["sha256"] == index["budgetHash"]
            and summary["sources"]["evidence_db"]["sha256"] == index["registry"]
            and summary["sources"]["ledger"] == data["sources"]["world_ledger_2031"]
            and summary["sources"]["manifest"] == data["sources"]["world_edition"]
            and market["ten116"]["unique_profitable_three"] == cohort["positive_city_pairs_before_seat_filter"],
            "The web and PDF must use the same frozen world-116000 study")
    designs = {DESIGN_KEYS[row["aircraft"], row["scenario"]]: (row["max_passengers"], row["range_km"])
               for row in engineering["modernization"]["aircraft"]["scenarios"]["ten_116"]}
    require(designs == {key: (row["seats"], row["range_km"]) for key, row in data["designs"].items()},
            "The payload-range chart disagrees with the cohort study")

    audit = (report / summary["pair_audit"]["file"]).read_bytes()
    require(sha(audit) == summary["pair_audit"]["sha256"], "The 675-pair evidence differs from its own manifest")
    rows = json.loads(gzip.decompress(audit))
    airports = {tuple(sorted(row["airport_pair"])) for row in rows}
    cities = {tuple(sorted(row["city_pair"])) for row in rows}
    reference = fsum(row["reference_segments"] for row in rows)
    local_journeys = fsum(row["reference_programme"]["local_demand_out"] + row["reference_programme"]["local_demand_back"]
                          for row in rows)
    minimum, maximum = cohort["available_seat_range"]
    near, far = cohort["minimum_distance_km_exclusive"], cohort["maximum_distance_km_inclusive"]
    load = summary["load_percent"]
    lease = market["ten116"]["monthlyLease"]
    require(len(rows) == len(airports) == len(cities) == cohort["selected_airport_pairs"]
            == cohort["selected_city_pairs"] == summary["population_airport_and_city_pairs"] == 675
            and reference == summary["population_reference_segments"]
            == cohort["annual_passenger_segments_on_selected_nonstop_schedules"]
            and local_journeys == cohort["annual_local_journeys_at_selected_airport_pairs"]
            and [minimum, maximum] == summary["available_seats_inclusive"] == [200, 300]
            and (near, far) == (4000, 11000) and load == cohort["load_pct"] == 90
            and lease == assumptions["operating_assumptions"]["monthly_lease_usd"]
            and all(near < row["reference_programme"]["distance_km"] <= far for row in rows)
            and Counter(row["reference_type"] for row in rows) == Counter(cohort["selected_programme_counts"]),
            "The two coverage measures require the same airports, schedules and denominator")
    variants = {}
    for key in VARIANTS:
        within = [row for row in rows if row["reference_programme"]["distance_km"] <= designs[key][1]]
        passing = [row for row in rows if row["variants"][key]["passed"]]
        usable = cohort["reference_segments_within_full_cabin_range"][key]
        economic = summary["variants"][key]
        require(len(within) == usable["city_pairs"] and len(passing) == economic["passing_pairs"]
                and isclose(fsum(row["reference_segments"] for row in within), usable["reference_segments"])
                and isclose(fsum(row["reference_segments"] for row in passing),
                            economic["reference_segments_on_passing_pairs"])
                and isclose(fsum(row["variants"][key]["segments"] for row in passing), economic["own_modeled_segments"])
                and all((option := row["variants"][key]["programme"]) is not None
                        and tuple(sorted((option["hub"], option["port"]))) == tuple(row["airport_pair"])
                        and minimum <= option["available_seats"] <= maximum
                        and option["annual_usd"] > summary["minimum_contribution_usd_exclusive"]
                        for row in passing),
                f"Published coverage must reproduce the pair ledger for {key}")
        variants[key] = {
            "range": {"pairs": len(within), "referenceSegments": usable["reference_segments"]},
            "economics": {"pairs": len(passing), "referenceSegments": economic["reference_segments_on_passing_pairs"],
                          "ownSegments": economic["own_modeled_segments"]},
        }
    aircraft = {}
    for code, baseline, concept in (("B752", "b752_base", "b752_mod"), ("T214", "t214_base", "t214_mod")):
        candidates = [(row["variants"][baseline], row["variants"][concept], row["variants"]["xlr_base"])
                      for row in rows]
        aircraft[code] = {
            "before": variants[baseline]["economics"]["pairs"], "after": variants[concept]["economics"]["pairs"],
            "added": sum(after["passed"] and not before["passed"] for before, after, _ in candidates),
            "lost": sum(before["passed"] and not after["passed"] for before, after, _ in candidates),
            "beats_profitable_xlr": sum(after["passed"] and xlr["passed"]
                                        and after["programme"]["annual_usd"] > xlr["programme"]["annual_usd"]
                                        for _, after, xlr in candidates),
            "positive_without_positive_xlr": sum(after["passed"] and not xlr["passed"] for _, after, xlr in candidates),
            "lists": {},
        }
    comparison = {"B752": "b752_mod", "T214": "t214_mod", "A321XLR": "xlr_base"}
    leaders = dict.fromkeys(comparison, 0)
    for row in rows:
        offers = [(row["variants"][key]["programme"]["annual_usd"], code)
                  for code, key in comparison.items() if row["variants"][key]["passed"]]
        require(offers, "Each pair in the comparison needs a positive programme")
        top = max(amount for amount, _ in offers)
        winners = [code for amount, code in offers if amount == top]
        if len(winners) == 1:
            leaders[winners[0]] += 1
    leaders["ties"] = len(rows) - sum(leaders.values())
    return {"scope": "world", "year": 2031, "loadPercentage": load, "minSeats": minimum, "maxSeats": maximum,
            "minDistanceKm": near, "maxDistanceKm": far, "pairs": len(rows), "referenceSegments": reference,
            "localJourneys": local_journeys, "monthlyLeaseUsd": lease,
            "variants": variants,
            "rangePoints": sorted([designs[key][1], value["range"]["referenceSegments"]]
                                  for key, value in variants.items()),
            "routes": {"city_pairs": len(rows), "unique_profitable_three": len(rows), "aircraft": aircraft,
                       "xlr_positive": variants["xlr_base"]["economics"]["pairs"], "leaders": leaders,
                       "monthlyLease": lease},
            "evidence": {"study": assumptions["edition"], "ledgerSha256": summary["sources"]["ledger"]["sha256"],
                         "pairAuditSha256": summary["pair_audit"]["sha256"]}}


def replace_once(body, old, new):
    old = old.encode() if isinstance(old, str) else old
    new = new.encode() if isinstance(new, str) else new
    require(body.count(old) == 1, f"Unexpected forecast script around {old[:120]!r}")
    return body.replace(old, new, 1)


FIXED_COPY = """  function fixedCoverageCopy(data) {
    const lang = document.documentElement.dataset.siteLang || document.documentElement.lang;
    const amount = new Intl.NumberFormat(lang, {maximumFractionDigits:1});
    const pct = new Intl.NumberFormat(lang, {style:'percent', maximumFractionDigits:1});
    const total = amount.format(data.referenceSegments / 1e6);
    const pairs = amount.format(data.pairs);
    const copy = {
      ru: {
        range: `На отметках показаны годовые пассажирские сегменты на линиях в пределах дальности с полным салоном. Сравнение охватывает ${pairs} пар с одними и теми же аэропортами и ${total} млн сегментов по выбранным расписаниям.`,
        pairsLabel: 'Пар в выборке', million: 'млн',
        economics: `Охват по экономике показывает долю из ${total} млн сегментов на линиях с положительным вкладом. Для двух проектов приведены значения до и после модернизации.`,
      },
      en: {
        range: `The labels show annual passenger segments on routes within full-cabin range. The comparison covers ${pairs} pairs with the same airports and ${total} million segments on the selected schedules.`,
        pairsLabel: 'Pairs in the sample', million: 'million',
        economics: `Economic coverage is the share of ${total} million segments on routes with positive contribution. Both projects show the baseline and the upgraded configuration.`,
      },
      de: {
        range: `Die Markierungen zeigen jährliche Passagiersegmente auf Strecken innerhalb der Reichweite bei voller Kabine. Der Vergleich umfasst ${pairs} Paare mit denselben Flughäfen und ${total} Mio. Segmente in den gewählten Flugplänen.`,
        pairsLabel: 'Paare in der Stichprobe', million: 'Mio.',
        economics: `Die wirtschaftliche Abdeckung ist der Anteil von ${total} Mio. Segmenten auf Strecken mit positivem Deckungsbeitrag. Beide Projekte zeigen die Ausgangsversion und den Entwurf.`,
      },
    };
    const labels = copy[lang] || copy.ru;
    const covered = key => {
      const segments = data.variants[key].economics.referenceSegments;
      return `${amount.format(segments / 1e6)} ${labels.million} (${pct.format(segments / data.referenceSegments)})`;
    };
    const tu = lang === 'ru' ? 'Ту-214' : 'Tu-214';
    return {...labels, economics: labels.economics +
      ` Boeing 757-200 · ${covered('b752_base')} → ${covered('b752_mod')}. ` +
      `${tu} · ${covered('t214_base')} → ${covered('t214_mod')}. A321XLR · ${covered('xlr_base')}.`};
  }
"""


def update_page(page, current_path, next_path):
    marker, = INDEX.finditer(page)
    index = json.loads(marker[0])
    require(index["assets"]["world"]["2031"] == current_path, "Web and offline market indices disagree")
    index["assets"]["world"]["2031"] = next_path
    page = page[:marker.start()] + script_data(index) + page[marker.end():]
    for old, new in (
        ("  function tenTonneRoutes(yearData, code) {",
         FIXED_COPY + "  function tenTonneRoutes(yearData, code, economicsNote) {"),
        ("summary,'Прибыльные городские пары по типам');",
         "summary,'Прибыльные городские пары по типам')+(economicsNote?'<p class=\"mr-note\" translate=\"no\">'+esc(economicsNote)+'</p>':'');"),
        ("const tenData=tenTonne && loadPercent===defaultLoad ? tenScope : null;",
         """const coverage = study==='ten_116' && d.scope==='world' && Number(d.year)===2031 &&
        loadPercent===d.fixedPairCoverage?.loadPercentage ? d.fixedPairCoverage : null;
      const fixedCopy = coverage ? fixedCoverageCopy(coverage) : null;
      const tenData=coverage ? coverage.routes : (tenTonne && loadPercent===defaultLoad ? tenScope : null);"""),
        ("['Городских пар в диапазоне',s.city_pairs]", "[fixedCopy?.pairsLabel || 'Городских пар в диапазоне',s.city_pairs]"),
        ("'<p class=\"mr-note\">Внутренних городских пар — '", "(coverage?'':'<p class=\"mr-note\">Внутренних городских пар — '"),
        ("fmt(s.lost)+'.</p>':", "fmt(s.lost)+'.</p>'):"),
        ("[mrScope]:d.traffic || []", "[mrScope]:coverage?.rangePoints || d.traffic || []"),
        ("scopeLabel:scopeLabel(mrScope)},type=>", "scopeLabel:scopeLabel(mrScope),fixedRangeNote:fixedCopy?.range},type=>"),
        ("if(d.traffic?.length)chart.after(demandNote);", "if(!coverage && d.traffic?.length)chart.after(demandNote);"),
        ("tenTonneRoutes(tenData,aircraft)", "tenTonneRoutes(tenData,aircraft,fixedCopy?.economics)"),
        ("if(before && after)design.insertAdjacentHTML", "if(!coverage && before && after)design.insertAdjacentHTML"),
        ("scopeLabel, floorKm:data.traffic.minimumKm};",
         "scopeLabel, floorKm:data.traffic.minimumKm, fixedRangeNote:selection.fixedRangeNote};"),
        ("const {base, after, rows, study, year}=this.selection;",
         "const {base, after, rows, study, year, fixedRangeNote}=this.selection;"),
        ("this.querySelector('[data-mp=\"capacity-note\"]').textContent=notes.join(' ');",
         """const note = this.querySelector('[data-mp="capacity-note"]');
      if (fixedRangeNote) {
        note.setAttribute('translate','no');
        note.textContent=[fixedRangeNote,...notes.slice(1).map(value=>window.ForecastLanguage?.text(value) || value)].join(' ');
      } else {
        note.removeAttribute('translate');
        note.textContent=notes.join(' ');
      }"""),
        ("'<p>Для каждой городской пары берём кратчайшее из допустимых плеч",
         "(fixedRangeNote ? '' : '<p>Для каждой городской пары берём кратчайшее из допустимых плеч"),
        ("зависит также от тарифа, частоты и предложения конкурентов.</p>'+",
         "зависит также от тарифа, частоты и предложения конкурентов.</p>')+"),
    ):
        page = replace_once(page, old, new)
    return page


def build(report, prior, base_manifest, output):
    existing = manifest(base_manifest.read_bytes(), BASE)
    with tarfile.open(prior) as bundle:
        entries = {name: bundle.extractfile(name).read() for name in bundle.getnames()}
    previous = sha(entries["SHA256SUMS"])
    before, shipped = unpack(prior, sha(prior.read_bytes()), previous)
    require(existing.keys() <= before.keys() and shipped == {name for name, digest in before.items()
                                                            if existing.get(name) != digest}, "Invalid parent forecast delta")

    index = json.loads(INDEX.search(entries[WEB])[0])

    def web_asset(url):
        path = url.removeprefix("/outputs/")
        payload = entries[path] if path in entries else (base_manifest.parent / path).read_bytes()
        require(sha(payload) == before[path], f"Invalid public asset {path}")
        return json.loads(gzip.decompress(payload))

    world_url = index["assets"]["world"]["2031"]
    world = web_asset(world_url)
    require("fixedPairCoverage" not in world, "Build from the previous aircraft comparison")
    world["fixedPairCoverage"] = coverage(report, index, world, web_asset(index["engineering"]))
    resource = gzip.compress(compact(world), mtime=0)
    resource_name = f"forecast-web/{sha(resource)}.json.gz"
    new = json.loads(entries[WEB_MANIFEST])
    for name in (WEB, OFFLINE):
        entries[name] = update_page(entries[name], world_url, "/outputs/" + resource_name)
    entries[resource_name] = resource
    new["base"][OFFLINE] = sha(entries[OFFLINE])
    new["assets"][WEB] = sha(entries[WEB])
    new["assets"][resource_name] = sha(resource)
    entries[WEB_MANIFEST] = compact(new)
    after = {**before, **{name: sha(entries[name]) for name in PAGES | {resource_name}}}
    delta = {name for name, digest in after.items() if existing.get(name) != digest}
    require(delta == shipped | {resource_name} and delta & existing.keys() == PAGES,
            "Unrelated forecast assets would change")
    sums = "".join(f"{digest}  {name}\n" for name, digest in sorted(after.items())).encode()
    entries["SHA256SUMS"] = sums
    output.mkdir(parents=True, exist_ok=True)
    target = output / "edition.tar.gz"
    pack(target, entries)
    edition, digest = sha(sums), sha(target.read_bytes())
    require(unpack(target, digest, edition) == (after, delta), "The production installer rejects the release")
    record = {"base": BASE, "previous": previous, "edition": edition, "archive": digest,
              "fixedMarketAsset": resource_name}
    (output / "identity.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(record))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("report", "prior", "base-manifest", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    build(args.report, args.prior, args.base_manifest, args.output)
