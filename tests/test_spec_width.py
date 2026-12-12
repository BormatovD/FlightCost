"""The specifications compare amounts and keep their provenance in Sources."""

import json
from pathlib import Path
import unittest

from flightcostapp.fleetreport import build
from flightcostapp.fleetreport_doc import Doc, render


class FleetReportSpecifications(unittest.TestCase):
    def test_lease_amounts_and_sources_in_share_report(self):
        fixture = Path(__file__).parent / "fixtures" / "fleetreport_network.json"
        published = {"publisher": "Lease appraiser", "source": "https://example.test/lease",
                     "month": "2026-03"}
        observation = {**published, "icao": "A320", "applied": True, "currency": "USD",
                       "low": 100000, "high": 115000,
                       "fx": {"rate": 1.25, "date": "2026-03-31", "source": "ECB"}}
        for aggregate in (False, True):
            with self.subTest(aggregate=aggregate):
                networks = json.loads(fixture.read_text())
                active = observation.copy()
                if aggregate:
                    active["sources"] = [published, published]
                networks["A320"]["network"].update(lease_eur_month=86000, lease_observation=active)
                networks["B738"]["network"].update(lease_eur_month=0, lease_prov="default")
                report = build({key: networks[key] for key in ("A320", "B738")},
                               assume={"mode": "share", "share": 0.1})
                html = render(report)
                specs = html.split('<table class="specs">', 1)[1].split("</table>", 1)[0]
                sources = html.split('<section class="sources">', 1)[1].split("</section>", 1)[0]
                lease_row = specs.split("Лизинг в расчёте, в месяц</th>", 1)[1].split("</tr>", 1)[0]

                self.assertIn('<colgroup><col class="spec-label"><col span="2"></colgroup>', specs)
                self.assertIn(f'>{Doc().money(86000)}</td>', lease_row)
                self.assertIn(f'>{Doc().money(0)}</td>', lease_row)
                self.assertNotIn("<span", lease_row)
                self.assertNotIn("appraiser", specs)
                self.assertEqual(sources.count('href="https://example.test/lease"'), 1)
                self.assertEqual(sources.count("(2026-03)"), 1)
                self.assertIn("100\u202f000–115\u202f000 USD/мес", sources)
                self.assertIn("1 EUR = 1.25 USD · 2026-03-31 · ECB", sources)
                self.assertIn("Лизинг · заготовка", sources)
