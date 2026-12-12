from pathlib import Path
import unittest

import yaml

from flightcostapp.report_sources import availability_references, lease_references


class ReportSourcesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from flightcostapp.fleetreport import AVAIL
        cls.availability = yaml.safe_load(Path(AVAIL).read_text(encoding="utf-8"))

    def sources(self, icao, name=None):
        from flightcostapp.fleetreport import availability_for
        aircraft = {"icao": icao, "availability": availability_for(icao, name, self.availability)}
        return availability_references(aircraft)

    def test_comparison_sources_follow_exact_variants(self):
        max10 = self.sources("B3XM")
        a332 = self.sources("A332")
        self.assertEqual(len(max10), 1)
        self.assertIn("сертификация и поставки MAX 10", max10[0])
        self.assertFalse(self.sources("B39M"))
        self.assertTrue(any("eplaneAI" in source for source in a332))
        self.assertTrue(any("Aircraft Value News" in source for source in a332))
        self.assertTrue(any("данные по A330-300 для оценки цены и ставки A330-200" in source
                            for source in a332))
        citations = "\n".join(max10 + a332)
        for unrelated in ("Ту-214", "A321", "A350", "A380", "757"):
            self.assertNotIn(unrelated, citations)

    def test_overlapping_reviews_and_custom_aircraft(self):
        a321neo = "\n".join(self.sources("A21N"))
        self.assertIn("Cirium/Ascend", a321neo)
        self.assertIn("IBA", a321neo)
        self.assertNotIn("airmappr", a321neo)
        self.assertIn("«Бизнес Online»", "\n".join(self.sources("USER:RW214", "Ту-214 Red Wings")))
        self.assertEqual(self.sources("USER:X"), [])

    def test_applied_lease_observation_includes_each_publication_once(self):
        first = {"publisher": "Publisher", "source": "https://example.test/one", "month": "2026-03"}
        second = {"publisher": "Other", "source": "https://example.test/two", "month": "2026-05"}
        obs = {"icao": "A332", "applied": True, "sources": [first, first, second]}
        aircraft = {"icao": "A332", "lease_observation": obs}
        self.assertEqual(lease_references(aircraft), [
            {"label": "Publisher (2026-03)", "url": "https://example.test/one"},
            {"label": "Other (2026-05)", "url": "https://example.test/two"},
        ])
        self.assertEqual(lease_references({**aircraft, "icao": "A333"}), [])
        self.assertEqual(lease_references({**aircraft, "lease_observation": {**obs, "applied": False}}), [])
        self.assertEqual(lease_references({"icao": "A332", "lease_observation": {**first, "icao": "A332",
                                                                               "applied": True}}),
                         [{"label": "Publisher (2026-03)", "url": "https://example.test/one"}])


if __name__ == "__main__":
    unittest.main()
