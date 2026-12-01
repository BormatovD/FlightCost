"""Tariff evidence and documented charges that cannot yet be priced."""
import copy
from dataclasses import asdict
import json
from pathlib import Path
import tempfile
import unittest

from flightcostapp import charges
from flightcostapp.parsers import airport_charges
from flightcostapp.store import Store


class TariffMetadataTests(unittest.TestCase):
    def document(self):
        return {
            "icao": "KLAX", "valid_from": "2026-07-01",
            "source": "Airport tariff 2026", "source_url": "https://example.com/tariff.pdf",
            "map_node": "src_airport_tariff", "icao_note": "Airport operator",
            "rules": [{"code": "landing", "base": "per_turnaround", "rate": 25,
                       "currency": "USD", "source_note": "Section 1"}],
        }

    def parse(self, doc, ctx=None):
        return airport_charges.parse(json.dumps(doc).encode(), ctx if ctx is not None else {
            "source_id": "airport_charges_tier1", "sha": "artifact-sha",
            "extracted_by": "parser:test", "node": "src_airport_tariff"})

    def unpriced(self, **changes):
        entry = {"code": "terminal", "when": {"terminal": "A", "carrier_type": "passenger"},
                 "reason": "Requires leased area and operator invoice"}
        entry.update(changes)
        return entry

    def test_rule_source_override_round_trip_and_stable_identity(self):
        doc = self.document()
        original = self.parse(doc)[0]
        doc["rules"][0].update(source="Separate terminal tariff",
                                source_url="http://example.com/terminal.pdf", minimum=30)
        facts = self.parse(doc)
        rule = charges.Rule.from_fact(asdict(facts[0]))
        self.assertEqual(rule.rate, 25)
        self.assertEqual(rule.source_note, "Section 1")
        self.assertEqual(facts[0].key, original.key)
        self.assertEqual(facts[0].note,
                         "Section 1 | Separate terminal tariff | http://example.com/terminal.pdf")
        self.assertEqual(facts[1].note, facts[0].note)
        self.assertNotIn("source", json.loads(facts[0].value_text))
        self.assertNotIn("source_url", json.loads(facts[0].value_text))

    def test_rule_source_default_unchanged_and_individual_fallback(self):
        doc = self.document()
        self.assertEqual(self.parse(doc)[0].note,
                         "Section 1 | Airport tariff 2026 | https://example.com/tariff.pdf")
        doc["rules"][0]["source_url"] = "https://example.com/other.pdf"
        self.assertEqual(self.parse(doc)[0].note,
                         "Section 1 | Airport tariff 2026 | https://example.com/other.pdf")

    def test_invalid_record_evidence_rejects_document(self):
        for field, values in (("source_url", (None, "", "   ", "ftp://example.com/file",
                                               "https:///file", "https://example.com/a b", 42)),
                              ("source", (None, "", "  ", 42))):
            for value in values:
                with self.subTest(field=field, value=value):
                    doc = self.document()
                    doc["rules"][0][field] = value
                    with self.assertRaisesRegex(ValueError, field):
                        self.parse(doc)

    def test_rule_constructor_and_unknown_record_fields_remain_strict(self):
        for field in ("source", "source_url", "evidence"):
            with self.subTest(field=field):
                with self.assertRaises(TypeError):
                    charges.Rule(code="landing", base="per_turnaround", rate=25, **{field: "x"})
        doc = self.document()
        doc["rules"][0]["evidence"] = "unrecognized"
        with self.assertRaisesRegex(ValueError, "evidence"):
            self.parse(doc)

    def test_unknown_document_start_is_reported_without_a_type_error(self):
        bad = self.document()
        bad.update(icao="LEMH", valid_from=None, unpriced=[self.unpriced()])
        for include_unpriced in (True, False):
            with self.subTest(include_unpriced=include_unpriced):
                if not include_unpriced:
                    bad.pop("unpriced")
                ctx = {"source_id": "airport_charges_tier1"}
                blob = (json.dumps(bad) + "\n" + json.dumps(self.document())).encode()
                facts = airport_charges.parse(blob, ctx)
                self.assertEqual(len(facts), 1)
                self.assertTrue(facts[0].key.startswith("KLAX/"))
                self.assertEqual(ctx["parsed_prefixes"], ["KLAX"])
                (rejection,) = ctx["rejected"]
                self.assertIn("LEMH: ValueError: valid_from:", rejection)
                self.assertNotIn("TypeError", rejection)

    def test_tariff_dates_require_iso_strings_and_keep_open_ends(self):
        doc = self.document()
        for field, invalid in (("valid_from", None), ("valid_from", "20260701"),
                               ("valid_to", "2026-01-01"), ("valid_to", 20261201)):
            with self.subTest(field=field, invalid=invalid):
                doc["unpriced"] = [self.unpriced(**{field: invalid})]
                with self.assertRaisesRegex(ValueError, rf"unpriced\.{field}"):
                    self.parse(doc)
        doc["unpriced"] = [self.unpriced(valid_from="2026-08-01", valid_to="2026-09-01")]
        _, meta = self.parse(doc)
        self.assertEqual((meta.valid_from, meta.valid_to), ("2026-08-01", "2026-09-01"))
        doc["rules"][0]["valid_from"] = None
        with self.assertRaisesRegex(ValueError, "rules.valid_from"):
            self.parse(doc)
        doc["rules"][0].update(valid_from="2026-08-01", valid_to=None)
        rule, _ = self.parse(doc)
        self.assertEqual((rule.valid_from, rule.valid_to), ("2026-08-01", None))

    def test_dated_money_and_minimum_end_on_the_same_day(self):
        doc = self.document()
        original_key = self.parse(doc)[0].key
        doc["rules"][0].update(valid_to="2026-12-01", minimum=30)
        facts = self.parse(doc)
        self.assertEqual(facts[0].key, original_key)
        self.assertEqual([f.valid_to for f in facts], ["2026-12-01", "2026-12-01"])
        self.assertNotIn("valid_to", json.loads(facts[0].value_text))
        store = Store(":memory:")
        self.addCleanup(store.db.close)
        store.commit_facts(facts)
        self.assertTrue(charges.load_rules(store, "KLAX", "2026-11-30"))
        self.assertFalse(charges.load_rules(store, "KLAX", "2026-12-01"))
        for invalid in ("2026-07-01", "2026-06-30", "20261201", 20261201):
            with self.subTest(invalid=invalid):
                doc["rules"][0]["valid_to"] = invalid
                with self.assertRaisesRegex(ValueError, "valid_to"):
                    self.parse(doc)

    def test_adjacent_editions_in_one_document_keep_the_same_key(self):
        doc = self.document()
        older = dict(doc["rules"][0], valid_to="2027-01-01", minimum=30)
        newer = dict(doc["rules"][0], rate=33, valid_from="2027-01-01", valid_to="2028-01-01")
        for editions in ([older, newer], [newer, older]):
            with self.subTest(first=editions[0]["rate"]):
                doc["rules"] = editions
                facts = self.parse(doc)
                rates = [f for f in facts if f.value_text]
                self.assertEqual(len({f.key for f in rates}), 1)
                store = Store(":memory:")
                self.addCleanup(store.db.close)
                self.assertEqual(store.commit_facts(facts)["superseded"], 0)
                before, = charges.load_rules(store, "KLAX", "2026-12-31")
                after, = charges.load_rules(store, "KLAX", "2027-01-01")
                self.assertEqual((before.rate, before.minimum), (25, 30))
                self.assertEqual((after.rate, after.minimum), (33, None))
                self.assertFalse(charges.load_rules(store, "KLAX", "2028-01-01"))

    def test_same_rule_with_overlapping_or_duplicate_dates_is_rejected(self):
        doc = self.document()
        rule = doc["rules"][0]
        for earlier_end, later_start in ((None, "2027-01-01"), ("2027-02-01", "2027-01-01"),
                                         ("2027-01-01", "2026-07-01")):
            with self.subTest(earlier_end=earlier_end, later_start=later_start):
                doc["rules"] = [dict(rule, valid_to=earlier_end), dict(rule, valid_from=later_start)]
                with self.assertRaisesRegex(ValueError, "действуют одновременно"):
                    self.parse(doc)

    def test_unpriced_round_trip_provenance_and_date_without_zero_rule(self):
        doc = self.document()
        doc["unpriced"] = [self.unpriced()]
        facts = self.parse(doc)
        meta = next(f for f in facts if f.unit == "unpriced_charge")
        self.assertTrue(meta.key.startswith("KLAX/_unpriced/"))
        self.assertEqual((meta.value, meta.value_text, meta.currency), (0.0, "", None))
        self.assertEqual(json.loads(meta.note), {
            **self.unpriced(), "source": doc["source"], "source_url": doc["source_url"]})
        self.assertEqual((meta.source_id, meta.artifact_sha, meta.extracted_by,
                          meta.node, meta.source_note),
                         ("airport_charges_tier1", "artifact-sha", "parser:test",
                          "src_airport_tariff", "Airport operator"))
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / "facts.db")
            try:
                store.commit_facts(facts)
                self.assertIsNone(store.get("airport_charge", meta.key, "2026-06-30"))
                row = store.get("airport_charge", meta.key, "2026-07-01")
                self.assertEqual(json.loads(row["note"]), json.loads(meta.note))
                self.assertEqual(row["valid_from"], doc["valid_from"])
                self.assertEqual([r.code for r in charges.load_rules(store, "KLAX", "2026-07-01")],
                                 ["landing"])
            finally:
                store.db.close()

    def test_unpriced_source_override_and_identity_ignore_order_or_reason(self):
        doc = self.document()
        doc["unpriced"] = [self.unpriced(source="Lease schedule",
                                         source_url="https://example.com/lease.pdf")]
        original = self.parse(doc)[1]
        self.assertEqual(json.loads(original.note)["source"], "Lease schedule")
        self.assertEqual(json.loads(original.note)["source_url"], "https://example.com/lease.pdf")
        entry = doc["unpriced"][0]
        entry["when"] = dict(reversed(list(entry["when"].items())))
        entry["reason"] = "Updated explanation"
        self.assertEqual(self.parse(doc)[1].key, original.key)
        entry["when"]["terminal"] = "B"
        self.assertNotEqual(self.parse(doc)[1].key, original.key)
        entry["code"] = "other_terminal"
        self.assertNotEqual(self.parse(doc)[1].key, original.key)

    def test_unpriced_invalid_fields_conditions_or_reason_reject_document(self):
        for changes in ({"reason": ""}, {"reason": "  "}, {"code": ""},
                        {"when": {"unknown": "A"}}, {"when": {"carrier_type": "holiday"}},
                        {"when": []}, {"rate": 0}, {"source_url": "file:///tmp/tariff"}):
            with self.subTest(changes=changes):
                doc = self.document()
                doc["unpriced"] = [self.unpriced(**changes)]
                with self.assertRaises(ValueError):
                    self.parse(doc)

    def test_unpriced_only_document_does_not_count_as_priced(self):
        doc = self.document()
        doc["rules"] = []
        doc["unpriced"] = [self.unpriced()]
        with self.assertRaisesRegex(ValueError, "правил 0"):
            self.parse(doc)

    def test_invalid_unpriced_document_does_not_leak_facts_to_other_document(self):
        valid = self.document()
        invalid = copy.deepcopy(valid)
        invalid["icao"] = "KLAS"
        invalid["unpriced"] = [self.unpriced(reason="")]
        ctx = {"source_id": "airport_charges_tier1", "node": "src_airport_tariff"}
        facts = airport_charges.parse(
            (json.dumps(invalid) + "\n" + json.dumps(valid)).encode(), ctx)
        self.assertTrue(all(f.key.startswith("KLAX/") for f in facts))
        self.assertEqual(ctx["parsed_docs"], 1)
        self.assertEqual(ctx["parsed_prefixes"], ["KLAX"])
        self.assertIn("KLAS", ctx["rejected"][0])


if __name__ == "__main__":
    unittest.main()
