"""Synthetic service quantities and unresolved tariff articles, without live calls."""
from dataclasses import asdict, replace
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flightcostapp import charges, passenger_fees, serve
from flightcostapp.parsers import airport_charges, openap_aircraft
from flightcostapp.store import Fact, Store


class ServiceChargeTests(unittest.TestCase):
    def context(self, **changes):
        return {**{k: None for k in charges.CONDITION_KEYS}, **charges.EVENT_COUNTS,
                "mtow_t": 78.0, "pax": 148.0, "cargo_kg": 0.0, "park_h": 2.0,
                **changes}

    def rule(self, **changes):
        args = dict(code="flowage", base="per_quantity", rate=0.1, currency="USD",
                    events="turnaround", quantity_key="fuel_us_gal", quantity_unit=1.0)
        args.update(changes)
        return charges.Rule(**args)

    def document(self):
        return {"icao": "KLAX", "valid_from": "2026-07-01",
                "source": "Synthetic tariff", "source_url": "https://example.com/tariff",
                "map_node": "src_airport_tariff", "rules": [
                    {"code": "landing", "base": "per_turnaround", "rate": 50.0}],
                "unpriced": [{"code": "terminal", "reason": "Requires billed area",
                              "when": {"common_use_counter": True,
                                       "terminal_facility": "TBIT"}}]}

    def parse(self, doc):
        return airport_charges.parse(json.dumps(doc).encode(), {
            "source_id": "test", "node": "src_airport_tariff"})

    def test_quantity_fractional_units_event_count_and_fx(self):
        # 12.5 gallons, $0.10 per gallon, two movements, USD 2 per EUR.
        rule = self.rule(events="movement")
        result = charges.evaluate([rule], self.context(fuel_us_gal=12.5), fx=lambda _: 2.0)
        self.assertAlmostEqual(result["flowage"], 1.25)
        self.assertFalse(charges.self_check([rule]))

    def test_missing_quantity_is_reported_while_known_zero_is_not_missing(self):
        report = {}
        result = charges.evaluate([self.rule()], self.context(), fx=lambda _: 1, report=report)
        self.assertNotIn("flowage", result)
        self.assertEqual(report["lost_codes"], ["flowage"])
        self.assertEqual(report["missing_input"], ["fuel_us_gal"])
        self.assertFalse(report["missing_data"])
        result = charges.evaluate([self.rule()], self.context(fuel_us_gal=0),
                                  fx=lambda _: 1, report=report)
        self.assertEqual(result.get("flowage", 0), 0)
        self.assertFalse(report["lost_codes"])
        self.assertFalse(report["missing_input"])
        self.assertFalse(any(k.startswith("_") for k in result))

    def test_no_departure_does_not_require_pfc_passenger_quantity(self):
        rule = self.rule(code="pfc", events="takeoff", quantity_key="pfc_pax",
                         when={"carrier_type": "passenger"})
        for carrier in (None, "passenger"):
            report = {}
            result = charges.evaluate([rule], self.context(departures=0,
                movements=1, carrier_type=carrier), fx=lambda _: 1, report=report)
            self.assertNotIn("pfc", result)
            self.assertFalse(report["lost_codes"])
            self.assertFalse(report["missing_input"])

    def test_quantity_grace_and_started_quarter_hours(self):
        rule = self.rule(code="cleanup", rate=20, quantity_key="spill_cleanup_min",
                         quantity_unit=15, threshold=15, round_quantity="ceil_unit")
        for minutes, expected in ((0, 0), (14.9, 0), (15, 0), (15.01, 20),
                                  (30, 20), (30.01, 40), (45, 40)):
            with self.subTest(minutes=minutes):
                result = charges.evaluate([rule], self.context(spill_cleanup_min=minutes),
                                          fx=lambda _: 1)
                self.assertEqual(result.get("cleanup", 0), expected)

    def test_daily_parking_rounds_mass_and_elapsed_days_separately(self):
        rule = charges.Rule(code="parking", base="per_tonne_day_above", rate=.20,
                            round_mtow="ceil_tonne", threshold=2)
        for hours, expected in ((2, 0), (2.01, 15.8), (26, 15.8), (26.01, 31.6)):
            with self.subTest(hours=hours):
                result = charges.evaluate([rule], self.context(mtow_t=78.01, park_h=hours))
                self.assertAlmostEqual(result.get("parking", 0), expected)

    def test_published_parking_requires_known_duration_in_route_calculator(self):
        day = "2026-12-05"
        store = Store(":memory:")
        self.addCleanup(store.db.close)
        store.commit_facts(fact for fact in openap_aircraft.parse(b"", {"source_id": "test", "today": day})
                           if fact.key.startswith("A320/") and fact.key != "A320/mtow_t")
        store.commit_facts([
            Fact("airport", "RKV", day, value_text="64.1287,-21.9376|BIRK|IS|Reykjavík"),
            Fact("airport", "AEY", day, value_text="65.66,-18.07|BIAR|IS|Akureyri"),
            Fact("aircraft", "A320/mtow_t", day, value=78, unit="t"),
            Fact("fx", "ISK", day, value=150),
        ])
        path = Path(__file__).resolve().parents[1] / "data/charges/BIRK-2026-04-01-isavia.json"
        store.commit_facts(self.parse(json.loads(path.read_text(encoding="utf-8"))))
        calculator = serve.Context(store, {"sources": {}})
        scenario = {"origin": "BIRK", "destination": "BIAR", "ac": "A320",
                    "seats": 170, "lf": 148 / 170, "month": 12, "as_of": day}
        for duration in (None, 6, 8, 24.01):
            with self.subTest(duration=duration):
                inputs = {} if duration is None else {"set": f"charge_context.BIRK.park_h={duration}"}
                route = calculator.route({**scenario, **inputs})
                self.assertAlmostEqual(route["charge_lines"]["BIRK/landing"], 78 * 1800 / 150)
                estimates = route["charge_estimates"]["BIRK"]
                self.assertEqual("parking" in estimates, duration in (None, 24.01))
                if duration in (6, 8):
                    self.assertAlmostEqual(route["charge_lines"]["BIRK/parking"],
                                           78 * 2090 / 150 if duration == 8 else 0)

    def test_published_airport_rate_uses_official_currency_peg(self):
        day = "2026-12-05"
        store = Store(":memory:")
        self.addCleanup(store.db.close)
        store.commit_facts(fact for fact in openap_aircraft.parse(b"", {"source_id": "test", "today": day})
                           if fact.key.startswith("A320/") and fact.key != "A320/mtow_t")
        store.commit_facts([
            Fact("airport", "OUA", day, value_text="12.3532,-1.5124|DFFD|BF|Ouagadougou"),
            Fact("airport", "BOY", day, value_text="11.1601,-4.3310|DFOO|BF|Bobo-Dioulasso"),
            Fact("aircraft", "A320/mtow_t", day, value=78, unit="t"),
        ])
        path = Path(__file__).resolve().parents[1] / "data/charges/DFFD-2026-09-03-asecna-gen43.json"
        store.commit_facts(self.parse(json.loads(path.read_text(encoding="utf-8"))))
        calculator = serve.Context(store, {"sources": {}})
        scenario = {"origin": "DFFD", "destination": "DFOO", "ac": "A320",
                    "seats": 170, "lf": 148 / 170, "month": 12, "as_of": day}
        route = serve.Context(store, {"sources": {}}).route(scenario)
        self.assertAlmostEqual(route["charge_lines"]["DFFD/landing"], 221458 / 655.957)
        self.assertEqual(next(row["value"] for row in route["trace"] if row["unit"] == "XOF/EUR"), 655.957)
        store.commit_facts([Fact("fx", "XOF", day, value=660)])
        route = calculator.route(scenario)
        self.assertAlmostEqual(route["charge_lines"]["DFFD/landing"], 221458 / 660)

    def test_quantity_rounding_is_applied_to_units(self):
        for rounding, quantity, expected in ((None, 2.5, 25), ("nearest_unit", 2.5, 30),
                                              ("floor_unit", 2.9, 20), ("ceil_unit", 2.1, 30)):
            with self.subTest(rounding=rounding):
                result = charges.evaluate([self.rule(rate=10, quantity_unit=10,
                                                       round_quantity=rounding)],
                                          self.context(fuel_us_gal=quantity * 10), fx=lambda _: 1)
                self.assertEqual(result["flowage"], expected)

    def test_invalid_quantity_input_and_rule_parameters_are_rejected(self):
        for value in (-1, True, "10", float("nan"), float("inf")):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    charges.evaluate([self.rule()], self.context(fuel_us_gal=value), fx=lambda _: 1)
        for changes in ({"quantity_key": "mtow_t"}, {"quantity_unit": 0},
                        {"quantity_unit": True}, {"quantity_unit": float("inf")},
                        {"quantity_unit": None}, {"round_quantity": "ceil_hour"},
                        {"pct_of": "landing"}, {"round_mtow": "ceil_tonne"},
                        {"base": "per_turnaround"}):
            with self.subTest(changes=changes):
                self.assertTrue(charges.self_check([self.rule(**changes)]))

    def test_known_condition_mismatch_excludes_missing_quantity(self):
        rule = self.rule(when={"fuel_flowage_separate": True})
        report = {}
        result = charges.evaluate([rule], self.context(fuel_flowage_separate=False),
                                  fx=lambda _: 1, report=report)
        self.assertFalse(result)
        self.assertFalse(report["lost_codes"])
        self.assertFalse(report["missing_input"])

    def test_arriving_pax_uses_landings_and_departing_pax_uses_departures(self):
        rules = [charges.Rule(code="arrival", base="per_arriving_pax", rate=3),
                 charges.Rule(code="departure", base="per_departing_pax", rate=3)]
        result = charges.evaluate(rules, self.context(pax=10, landings=2, departures=0))
        self.assertEqual(result["arrival"], 60)
        self.assertEqual(result.get("departure", 0), 0)

    def test_gate_turn_full_published_fee_and_half_turn(self):
        rule = charges.Rule(code="gate", base="per_gate_turn", rate=120,
                            events="movement")
        self.assertFalse(charges.self_check([rule]))
        for movements, expected in ((2, 120), (1, 60), (0, 0)):
            with self.subTest(movements=movements):
                result = charges.evaluate([rule], self.context(movements=movements))
                self.assertEqual(result.get("gate", 0), expected)
        self.assertTrue(charges.self_check([replace(rule, events="turnaround")]))

    def test_quantity_parser_round_trip_and_distinct_identity(self):
        doc = self.document()
        raw = asdict(self.rule())
        raw = {k: v for k, v in raw.items() if v is not None}
        for field in ("key", "certainty", "error_cost", "confirm_by", "node"):
            raw.pop(field, None)
        doc["rules"] = [dict(raw, source="Fuel contract", source_url="https://example.com/fuel")]
        fact = self.parse(doc)[0]
        rule = charges.Rule.from_fact(asdict(fact))
        self.assertEqual((rule.quantity_key, rule.quantity_unit, rule.round_quantity),
                         ("fuel_us_gal", 1.0, None))
        self.assertEqual(fact.note, " | Fuel contract | https://example.com/fuel")
        self.assertNotEqual(fact.key, airport_charges._rule_key(
            "KLAX", replace(rule, quantity_key="pfc_pax")))
        self.assertNotEqual(fact.key, airport_charges._rule_key(
            "KLAX", replace(rule, quantity_unit=100)))
        self.assertNotEqual(fact.key, airport_charges._rule_key(
            "KLAX", replace(rule, round_quantity="ceil_unit")))
        doc["rules"][0]["source"] = "Corrected source title"
        self.assertEqual(self.parse(doc)[0].key, fact.key)

    def test_existing_rule_hash_and_serialization_do_not_gain_quantity_fields(self):
        rule = charges.Rule(code="landing", base="per_tonne_mtow", rate=6)
        original = {"base": rule.base, "events": rule.events, "when": rule.when,
                    "currency": rule.currency, "threshold": rule.threshold,
                    "exponent": rule.exponent, "pct_of": rule.pct_of,
                    "round_mtow": rule.round_mtow, "variant": ""}
        digest = hashlib.sha256(json.dumps(original, sort_keys=True,
                                           ensure_ascii=False).encode()).hexdigest()[:8]
        self.assertEqual(airport_charges._rule_key("KLAX", rule), f"KLAX/landing/{digest}")
        self.assertTrue({"quantity_key", "quantity_unit", "round_quantity"}.isdisjoint(
            json.loads(rule.to_json())))

    def test_unpriced_store_load_evaluate_and_known_mismatch(self):
        doc = self.document()
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / "facts.db")
            try:
                store.commit_facts(self.parse(doc))
                loading = {}
                rules = charges.load_rules(store, "KLAX", "2026-07-01", report=loading)
                self.assertEqual([r.code for r in rules], ["landing"])
                self.assertFalse(loading["broken"])
                self.assertEqual(loading["unpriced"][0]["reason"], "Requires billed area")
                for terminal, used, missing, lost in (
                        ("TBIT", None, ["common_use_counter"], ["terminal"]),
                        ("TBIT", True, [], ["terminal"]),
                        ("T5", None, [], []), ("TBIT", False, [], [])):
                    with self.subTest(terminal=terminal, used=used):
                        report = {}
                        result = charges.evaluate(
                            rules, self.context(terminal_facility=terminal, common_use_counter=used),
                            report=report, unpriced=loading["unpriced"])
                        self.assertEqual(result["landing"], 50)
                        self.assertNotIn("terminal", result)
                        self.assertEqual(report["missing_input"], missing)
                        self.assertEqual(report["lost_codes"], lost)
                        self.assertEqual([e["code"] for e in report["unpriced"]], lost)
            finally:
                store.db.close()

    def test_unpriced_same_article_as_priced_rule_reports_partial(self):
        report = {}
        rules = [charges.Rule(code="terminal", base="per_turnaround", rate=40)]
        entry = {"code": "terminal", "when": {}, "reason": "Additional leased area"}
        result = charges.evaluate(rules, self.context(), unpriced=[entry], report=report)
        self.assertEqual(result["terminal"], 40)
        self.assertEqual(report["partial_codes"], ["terminal"])
        self.assertFalse(report["lost_codes"])

    def test_partial_draft_preserves_old_articles_and_respects_dates(self):
        from flightcostapp.drafts import DraftStore

        doc = self.document()
        doc["partial"] = True
        doc["rules"] = [{"code": "security", "base": "per_departing_pax", "rate": 3,
                         "valid_from": "2026-07-03"}]
        doc["unpriced"] = [{"code": "security", "estimate": True, "reason": "Pending rate",
                            "valid_to": "2026-07-03"}]
        ctx = {"source_id": "test", "node": "src_airport_tariff"}
        draft = airport_charges.parse(json.dumps(doc).encode(), ctx)
        self.assertEqual(ctx.get("parsed_prefixes", []), [])
        self.assertEqual({f.valid_to for f in draft if f.unit == "unpriced_charge"}, {"2026-07-03"})
        store = Store(":memory:")
        self.addCleanup(store.db.close)
        store.commit_facts(self.parse(self.document()))
        preview = DraftStore(store, "KLAX", draft, partial=True)
        for day, known, estimates in (
            ("2026-07-02", {"landing": 50}, ["security"]),
            ("2026-07-03", {"landing": 50, "security": 444}, []),
        ):
            with self.subTest(day=day):
                info, report = {}, {}
                rules = charges.load_rules(preview, "KLAX", day, report=info)
                result = charges.evaluate(rules, self.context(), report=report, unpriced=info["unpriced"])
                self.assertEqual({k: v for k, v in result.items() if not k.startswith("_")}, known)
                self.assertEqual([r["code"] for r in report["unpriced"] if r.get("estimate")], estimates)

    def test_confirmed_zero_blocks_only_its_estimate(self):
        entries = [{"code": code, "estimate": True, "reason": "Pending rate"}
                   for code in ("passenger", "security", "parking")]
        rule = self.rule(code="passenger", base="per_quantity", events="takeoff",
                         currency="EUR", quantity_key="pfc_pax", quantity_fallback="pax", rate=15.84)
        for eligible, expected, estimated in ((None, 148 * 15.84, True), (138, 138 * 15.84, False),
                                               (0, 0, False)):
            with self.subTest(eligible=eligible):
                report = {}
                lines = charges.evaluate([rule], self.context(pfc_pax=eligible), report=report,
                                         unpriced=entries, not_applicable=("parking",))
                self.assertAlmostEqual(lines.get("passenger", 0), expected)
                self.assertEqual(report["calculated_codes"], ["passenger"])
                self.assertEqual(report["lost_codes"], ["security"])
                self.assertEqual(bool(report["pax_from_load"]), estimated)

    def test_aai_rcs_waives_only_covered_landing_and_parking(self):
        charges_dir = Path(__file__).resolve().parents[1] / "data" / "charges"
        store = Store(":memory:")
        self.addCleanup(store.db.close)
        store.commit_facts(self.parse(json.loads(
            (charges_dir / "VIBR-2026-10-27-aai-rcs.json").read_text())))
        expected = {"landing", "parking", "passenger", "security", "prm"}
        cases = [
            ("2026-12-03", "VIJP", 23, True, True),
            ("2026-12-03", "VIJP", 23, None, False),
            ("2026-12-03", "VIJP", 78, True, False),
            ("2026-12-03", "VIDP", 23, True, False),
            ("2026-10-28", "VIJP", 23, True, False),
            ("2027-03-24", "VIDN", 23, True, False),
        ]
        for day, other, mass, eligible, waived in cases:
            with self.subTest(day=day, other=other, mass=mass, eligible=eligible):
                loaded, report = {}, {}
                rules = charges.load_rules(store, "VIBR", day, report=loaded)
                result = charges.evaluate(
                    rules, self.context(flight="domestic", other=other, mtow_t=mass, rcs_eligible=eligible),
                    fx=lambda _: 1, report=report, unpriced=loaded["unpriced"],
                )
                priced = {"landing", "parking"} if waived else set()
                self.assertEqual(set(report["calculated_codes"]), priced)
                self.assertEqual({row["code"] for row in report["unpriced"]}, expected - priced)
                self.assertEqual(result.get("landing", 0), 0)
                self.assertEqual(result.get("parking", 0), 0)

    def test_browse_shows_unpriced_reason_without_zero_price(self):
        from flightcostapp import browse

        doc = self.document()
        registry = {"sources": {"test": {"public": "full", "title": "Test source"}}}
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / "facts.db")
            try:
                store.commit_facts(self.parse(doc))
                rows = browse.rows(store, registry, "airport_charge", as_of="2026-07-01")["rows"]
                row = next(r for r in rows if r["unit"] == "unpriced_charge")
                self.assertIsNone(row["value"])
                self.assertIn("Requires billed area", row["text"])
                self.assertIn("Synthetic tariff", row["text"])
                self.assertIn("https://example.com/tariff", row["text"])
                self.assertEqual(next(r for r in rows if r["unit"] == "per_turnaround")["value"], 50)
            finally:
                store.db.close()

    def test_type_comparison_drops_body_class_and_preserves_service_settings(self):
        from flightcostapp.serve import Context

        context = object.__new__(Context)
        overrides = {"charge_context.KLAX.body_class": "wide",
                     "charge_context.KLAX.noise_cat": 2,
                     "charge_context.KLAX.fee_status": "signatory"}
        context._kwargs = lambda _: {"overrides": overrides}
        context._legs = lambda _q, pax: [{"o": "LAX", "d": "LAS", "pax": pax}]
        seen = []

        def compare_type(aircraft, legs, kwargs):
            seen.append(dict(kwargs["overrides"]))
            return {"icao": aircraft, "status": "ok", "cost_per_pax": 10}

        context._compare_type = compare_type
        result = context.compare({"types": "A320,B788", "pax": 100,
                                  "set": "~".join(f"{key}={value}" for key, value in overrides.items())})
        self.assertEqual(result["dropped_ctx"], ["body_class", "noise_cat"])
        self.assertEqual(seen, [{"charge_context.KLAX.fee_status": "signatory"}] * 2)



class RouteChargeTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.db.close)
        day = "2024-01-01"
        self.store.commit_facts([
            Fact("airport", "MCO", day, value_text="28.429,-81.309|KMCO|US|Orlando"),
            Fact("airport", "LAS", day, value_text="36.080,-115.152|KLAS|US|Las Vegas"),
            Fact("airport", "FRA", day, value_text="50.026,8.558|EDDF|DE|Frankfurt"),
            Fact("airport", "MLA", day, value_text="35.857,14.477|LMML|MT|Malta"),
            Fact("aircraft", "A320/mtow_t", day, value=78),
            Fact("aircraft", "A320/seats_typical", day, value=170),
        ])

    def route(self, start, end, *, store=None, as_of="2026-11-29", **fields):
        from flightcostapp.serve import Context

        context = Context(self.store if store is None else store, {"sources": {}})
        return context.route({"origin": start, "destination": end, "as_of": as_of,
                              "seats": "170", "lf": "0.85", "fare": "100", **fields})

    def test_russia_cis_calibration_applies_to_airports_without_a_tariff(self):
        from flightcostapp.econ import regional_charge_k, regional_no_tariff_k

        self.store.commit_facts([
            Fact("airport", "KEJ", "2024-01-01", value_text="55.280,86.107|UNEE|RU|Kemerovo"),
        ])
        early = "2026-12-04"
        effective = "2026-12-05"
        load_factor = str(148 / 170)
        base_turnaround = 9.5 * 78 + 11 * 148
        old_k, _, _ = regional_charge_k("UNEE")
        new_k, _, calibration = regional_no_tariff_k("UNEE", effective)
        unrelated_k, _, _ = regional_charge_k("KMCO")

        def airport_cost(response):
            return next(row["eur"] for row in response["cost"] if row["item"] == "airport_charges")

        old = self.route("KEJ", "MCO", as_of=early, lf=load_factor)
        new = self.route("KEJ", "MCO", as_of=effective, lf=load_factor)
        self.assertAlmostEqual(old["route"]["pax"], 148)
        self.assertAlmostEqual(airport_cost(old), (old_k + unrelated_k) * base_turnaround / 2)
        self.assertAlmostEqual(airport_cost(new), (new_k + unrelated_k) * base_turnaround / 2)
        self.assertAlmostEqual(new_k * base_turnaround, calibration["median_eur"])
        self.assertGreater(new_k, old_k)

        raw = dict(icao="UNEE", source_url="https://example.com/tariff", valid_from=early,
                   rules=[dict(code="landing", base="per_turnaround", rate=0)],
                   unpriced=[dict(code="parking", estimate=True, reason="Условия стоянки уточняются")])
        self.store.commit_facts(airport_charges.parse(json.dumps(raw).encode(),
                                                      {"source_id": "test", "node": "src_airport_tariff"}))
        old = self.route("KEJ", "MCO", as_of=early, lf=load_factor)
        new = self.route("KEJ", "MCO", as_of=effective, lf=load_factor)
        self.assertIn("landing", new["charge_gaps"]["UNEE"]["calculated_codes"])
        self.assertEqual(new["charge_lines"], old["charge_lines"])
        self.assertEqual(new["charge_estimates"], old["charge_estimates"])
        self.assertGreater(new["charge_estimates"]["UNEE"]["parking"], 0)
        self.assertAlmostEqual(airport_cost(new), airport_cost(old))

    def test_ticket_estimate_and_exact_amount_do_not_change_operating_cost(self):
        raw = dict(icao="KLAS", source_url="https://example.com/tariff",
                   valid_from="2026-01-01", rules=[
                       dict(code="landing", base="per_turnaround", rate=50),
                       dict(code="pfc", base="per_quantity", rate=4.5, currency="USD",
                            quantity_key="pfc_pax", quantity_unit=1, events="takeoff"),
                   ])
        self.store.commit_facts(airport_charges.parse(json.dumps(raw).encode(),
                                {"source_id": "test", "node": "src_airport_tariff"}))
        estimate = self.route("LAS", "MCO")
        exact = self.route("LAS", "MCO", ticket_fee_pax="148")
        zero = self.route("LAS", "MCO", **{"set": "charge_context.KLAS.pfc_pax=0"})
        self.assertEqual(estimate["ticket_fees"]["lines"][0]["amount"], 652.5)
        self.assertTrue(estimate["ticket_fees"]["estimated"])
        self.assertEqual(exact["ticket_fees"]["lines"][0]["amount"], 666)
        self.assertEqual(zero["ticket_fees"]["amount_eur"], 0)
        self.assertFalse(exact["ticket_fees"]["estimated"])
        for response in (estimate, exact, zero):
            self.assertEqual(response["cost"], estimate["cost"])
            self.assertEqual(response["answer"], estimate["answer"])
            self.assertEqual(response["charge_lines"], {"KLAS/landing": 50})
        self.assertIsNone(self.route("LAS", "FRA")["ticket_fees"])
        self.assertIsNone(self.route("LAS", "MCO", **{
            "set": "charge_context.KLAS.pax_type=transfer"})["ticket_fees"])
        self.assertIsNone(self.route("LAS", "MCO", **{
            "set": "charge_context.KLAS.carrier_type=cargo"})["ticket_fees"])
        self.assertEqual(self.route("MCO", "LAS")["ticket_fees"]["airport"], "KMCO")

    def test_arlanda_state_security_waits_for_explicit_return_and_count(self):
        self.store.commit_facts([
            Fact("airport", "ARN", "2024-01-01", value_text="59.652,17.919|ESSA|SE|Arlanda"),
            Fact("fx", "SEK", "2026-11-30", value=10),
        ])
        catalog = Path(__file__).resolve().parents[1] / "data" / "charges"
        for name in ("ESSA-2026.json", "ESSA-2027-03-01-security-state.json"):
            self.store.commit_facts(airport_charges.parse((catalog / name).read_bytes(),
                                                         {"source_id": "test", "node": "src_airport_tariff"}))

        prefix = "charge_context.ESSA."
        article = "ESSA/security_state"

        def example(day, **conditions):
            branch = {"carrier_type": "passenger", "pax_type": "local", **conditions}
            fields = "~".join(f"{prefix}{k}={v}" for k, v in branch.items())
            return self.route("ARN", "FRA", as_of=day, **{"set": fields})

        self.assertEqual(example("2027-02-28")["charge_lines"][article], 145 * 46 / 10)
        first_day = "2027-03-01"
        estimate = example(first_day, pfc_pax=100)
        self.assertNotIn(article, estimate["charge_lines"])
        self.assertIn("return_technical", estimate["charge_gaps"]["ESSA"]["missing_input"])
        exact = example(first_day, pfc_pax=100, return_technical="false")
        self.assertEqual(exact["charge_lines"][article], 100 * 77 / 10)
        for alternatives in ({"return_technical": "true"}, {"pax_type": "transfer"}):
            exempt = example(first_day, **alternatives)
            self.assertNotIn(article, exempt["charge_lines"])
            self.assertNotIn("security_state", exempt["charge_gaps"]["ESSA"]["lost_codes"])

    def test_malta_retains_only_applicable_regional_components(self):
        from flightcostapp.econ import regional_charge_k
        from flightcostapp.charge_components import component_estimates
        from flightcostapp.drafts import DraftStore

        k, region, _ = regional_charge_k("LMML")
        expected = component_estimates(region, k * 9.5 * 78, k * 11 * 145)
        path = Path(__file__).resolve().parents[1] / "data" / "charges" / "LMML-2026.json"
        facts = airport_charges.parse(path.read_bytes(),
                                     {"source_id": "test", "node": "src_airport_tariff"})
        preview = self.route("MLA", "FRA", store=DraftStore(self.store, "LMML", facts, partial=True))
        self.store.commit_facts(facts)
        mixed = self.route("MLA", "FRA")
        self.assertEqual(preview["charge_lines"], mixed["charge_lines"])
        self.assertEqual(preview["charge_estimates"], mixed["charge_estimates"])
        free = self.route("MLA", "FRA", **{"set": "charge_context.LMML.park_h=6"})
        exact_zero = self.route("MLA", "FRA", **{"set": "charge_context.LMML.pfc_pax=0"})
        self.assertEqual(mixed["charge_estimates"]["LMML"], {"parking": expected["parking"]})
        self.assertNotIn("LMML", free["charge_estimates"])
        self.assertEqual(exact_zero["charge_estimates"], mixed["charge_estimates"])
        self.assertAlmostEqual(mixed["charge_lines"]["LMML/landing"], 280.46)
        self.assertAlmostEqual(mixed["charge_lines"]["LMML/passenger"], 145 * 15.84)
        self.assertAlmostEqual(mixed["charge_lines"]["LMML/security"], 145 * 3.24)
        self.assertAlmostEqual(mixed["charge_lines"]["LMML/prm"], 145 * 0.4)
        self.assertEqual(exact_zero["charge_lines"].keys(), {"LMML/prm", "LMML/landing"})
        self.assertAlmostEqual(exact_zero["charge_lines"]["LMML/prm"], 145 * 0.4)
        self.assertAlmostEqual(exact_zero["charge_lines"]["LMML/landing"], 280.46)
        unknown_group = self.route("MLA", "FRA", **{"set": "charge_context.LMML.ac_group=2"})
        self.assertEqual(unknown_group["charge_estimates"]["LMML"],
                         {code: expected[code] for code in ("landing", "parking")})
        historical = self.route("MLA", "FRA", as_of="2026-08-04")
        self.assertNotIn("LMML/landing", historical["charge_lines"])
        self.assertEqual(historical["charge_estimates"]["LMML"]["landing"], expected["landing"])

    def test_hindon_ticket_only_keeps_the_other_operating_estimates(self):
        self.store.commit_facts([
            Fact("airport", "HDO", "2024-01-01", value_text="28.697,77.359|VIDX|IN|Hindon"),
            Fact("airport", "BOM", "2024-01-01", value_text="19.090,72.866|VABB|IN|Mumbai"),
        ])
        expected = {"landing", "parking", "security", "prm"}
        active = self.route("HDO", "BOM", as_of="2026-12-02")
        self.assertEqual(set(active["charge_estimates"]["VIDX"]), expected)
        self.assertIsNone(active["ticket_fees"])
        historical = self.route("HDO", "BOM", as_of="2026-05-31")
        self.assertNotIn("VIDX", historical["charge_estimates"])
        self.store.commit_facts(airport_charges.parse(json.dumps({
            "icao": "VIDX", "source_url": "https://example.com/tariff",
            "valid_from": "2026-12-01",
            "rules": [{"code": "passenger", "base": "per_departing_pax", "rate": 12}],
        }).encode(), {"source_id": "test", "node": "src_airport_tariff"}))
        existing_operating_fee = self.route("HDO", "BOM", as_of="2026-12-02")
        self.assertEqual(existing_operating_fee["charge_lines"]["VIDX/passenger"], 145 * 12)

    def test_malta_first_paid_parking_period_uses_catalog_dimensions(self):
        path = Path(__file__).resolve().parents[1] / "data" / "charges" / "LMML-2026.json"
        self.store.commit_facts(airport_charges.parse(path.read_bytes(),
                                {"source_id": "test", "node": "src_airport_tariff"}))
        paid = "charge_context.LMML.park_h=6.01"
        missing = self.route("MLA", "FRA", **{"set": paid})
        self.assertNotIn("LMML/parking", missing["charge_lines"])
        self.assertIn("parking", missing["charge_estimates"]["LMML"])
        self.store.commit_facts([
            Fact("aircraft", "A320/span_m", "2024-01-01", value=35.8),
            Fact("aircraft", "A320/length_m", "2024-01-01", value=37.57),
        ])
        for hours in (6.01, 24):
            with self.subTest(hours=hours):
                priced = self.route("MLA", "FRA", **{"set": f"charge_context.LMML.park_h={hours}"})
                self.assertAlmostEqual(priced["charge_lines"]["LMML/parking"], 13.50)
                self.assertNotIn("LMML", priced["charge_estimates"])
        later = self.route("MLA", "FRA", **{"set": "charge_context.LMML.park_h=24.01"})
        self.assertNotIn("LMML/parking", later["charge_lines"])
        self.assertIn("parking", later["charge_estimates"]["LMML"])

    def test_public_regular_australian_routes_use_scoped_published_charges(self):
        day = "2024-01-01"
        self.store.commit_facts([
            Fact("airport", "BNE", day, value_text="-27.384,153.117|YBBN|AU|Brisbane"),
            Fact("airport", "MEL", day, value_text="-37.673,144.843|YMML|AU|Melbourne"),
            Fact("airport", "AKL", day, value_text="-37.008,174.792|NZAA|NZ|Auckland"),
            Fact("fx", "AUD", day, value=2),
        ])
        catalog = Path(__file__).resolve().parents[1] / "data" / "charges"
        for name in ("YBBN-2026-07-01.json", "YBBN-2026-07-01-passenger.json",
                     "YMML-2026-07-01-passenger.json"):
            self.store.commit_facts(airport_charges.parse((catalog / name).read_bytes(),
                                    {"source_id": "test", "node": "src_airport_tariff"}))

        def quote(start, end="AKL", *, pax=148, as_of="2026-12-01", conditions=""):
            return self.route(start, end, as_of=as_of, lf=str(pax / 170), **{"set": conditions})

        bne = quote("BNE")
        self.assertEqual(bne["route"]["pax"], 148)
        self.assertAlmostEqual(bne["charge_lines"]["YBBN/passenger"], 31.79 * 148)
        self.assertAlmostEqual(bne["charge_lines"]["YBBN/landing"], 22.48 * 148)
        self.assertAlmostEqual(bne["charge_lines"]["YBBN/security"], (4.17 + 6.33) * 148)
        self.assertEqual(set(bne["charge_estimates"]["YBBN"]), {"parking", "prm"})
        self.assertEqual(quote("YBBN", "NZAA")["charge_lines"], bne["charge_lines"])
        self.assertEqual(quote("AKL", "BNE")["charge_lines"], bne["charge_lines"])

        mel = quote("MEL")
        self.assertEqual(set(mel["charge_lines"]), {"YMML/passenger", "YMML/security"})
        self.assertAlmostEqual(mel["charge_lines"]["YMML/passenger"], 37.98 * 148)
        self.assertAlmostEqual(mel["charge_lines"]["YMML/security"], (1.30 + 9.20) * 148 / 2)
        self.assertNotIn("YMML", mel["charge_estimates"])
        self.assertEqual(set(mel["charge_gaps"]["YMML"]["calculated_codes"]),
                         {"landing", "parking", "passenger", "security", "prm"})

        all_estimates = {"landing", "parking", "passenger", "security", "prm"}
        cases = (("MEL", "YMML", "terminal=3"), ("MEL", "YMML", "fee_status=signatory"),
                 ("BNE", "YBBN", "ferry=true"), ("BNE", "YBBN", "fee_status=signatory"))
        for start, icao, value in cases:
            with self.subTest(start=start, condition=value):
                result = quote(start, conditions=f"charge_context.{icao}.{value}")
                self.assertEqual(result["charge_lines"], {})
                self.assertEqual(set(result["charge_estimates"][icao]), all_estimates)
        domestic = quote("BNE", "MEL")
        self.assertFalse(domestic["charge_lines"])
        for airport in ("YBBN", "YMML"):
            self.assertEqual(set(domestic["charge_estimates"][airport]), all_estimates)

        freight = quote("BNE", pax=0, conditions=(
            "charge_context.YBBN.carrier_type=cargo~charge_context.YBBN.fee_status=non_signatory~"
            "charge_context.YBBN.revenue_landing=true"))
        self.assertEqual(set(freight["charge_lines"]), {"YBBN/landing"})
        self.assertAlmostEqual(freight["charge_lines"]["YBBN/landing"], 14.01 * 78)

        self.assertEqual(quote("BNE", pax=1, as_of="2026-08-31")["charge_lines"]["YBBN/landing"], 64.50)
        four = quote("BNE", pax=4, as_of="2026-09-01")
        self.assertNotIn("YBBN/landing", four["charge_lines"])
        self.assertIn("landing", four["charge_estimates"]["YBBN"])
        self.assertAlmostEqual(quote("BNE", pax=5, as_of="2026-09-01")["charge_lines"]["YBBN/landing"],
                               22.48 * 5)
        january = quote("BNE", as_of="2027-01-01")
        self.assertNotIn("YBBN/security", january["charge_lines"])
        self.assertEqual(set(january["charge_estimates"]["YBBN"]), {"parking", "prm", "security"})
        self.assertFalse(quote("MEL", as_of="2027-07-01")["charge_lines"])
        self.assertFalse(quote("BNE", as_of="2026-06-30")["charge_lines"])

    def test_uk_drafts_price_regular_passenger_flights_and_keep_partial_estimates(self):
        day = "2024-01-01"
        self.store.commit_facts([
            Fact("airport", "STN", day, value_text="51.885,0.235|EGSS|GB|Stansted"),
            Fact("airport", "EMA", day, value_text="52.831,-1.328|EGNX|GB|East Midlands"),
            Fact("fx", "GBP", day, value=0.8),
        ])
        directory = Path(__file__).resolve().parents[1] / "data" / "charges"
        for icao, amount, estimated in (
            ("EGSS", 3091.68, {"landing", "parking"}),
            ("EGNX", 2043.08, {"passenger", "parking", "prm"}),
        ):
            with self.subTest(icao=icao):
                document = (directory / f"{icao}-2026.json").read_bytes()
                self.store.commit_facts(airport_charges.parse(document,
                                        {"source_id": "test", "node": "src_airport_tariff"}))
                result = self.route(icao, "FRA", lf=str(148 / 170))
                lines = [value for key, value in result["charge_lines"].items() if key.startswith(f"{icao}/")]
                self.assertAlmostEqual(sum(lines) * 0.8, amount)
                self.assertEqual(set(result["charge_estimates"][icao]), estimated)
                for outside_term in ("2026-03-31", "2027-04-01"):
                    historical = self.route(icao, "FRA", as_of=outside_term, lf=str(148 / 170))
                    self.assertFalse(any(key.startswith(f"{icao}/") for key in historical["charge_lines"]))

    def test_male_uses_published_passenger_landing_for_regular_route(self):
        day = "2024-01-01"
        self.store.commit_facts([
            Fact("airport", "MLE", day, value_text="4.192,73.529|VRMM|MV|Malé"),
            Fact("airport", "CMB", day, value_text="7.181,79.885|VCBI|LK|Colombo"),
            Fact("fx", "USD", day, value=2),
        ])
        path = Path(__file__).resolve().parents[1] / "data" / "charges" / "VRMM-2025-07-10.json"
        self.store.commit_facts(airport_charges.parse(path.read_bytes(),
                                {"source_id": "test", "node": "src_airport_tariff"}))

        regular = self.route("MLE", "CMB")
        self.assertAlmostEqual(regular["charge_lines"]["VRMM/landing"], 477.88 / 2)
        self.assertEqual(set(regular["charge_estimates"]["VRMM"]), {"parking", "prm"})
        exempt = self.route("MLE", "CMB", **{"set": "charge_context.VRMM.revenue_landing=false"})
        self.assertNotIn("VRMM/landing", exempt["charge_lines"])
        self.assertEqual(set(exempt["charge_estimates"]["VRMM"]), {"landing", "parking", "prm"})


TICKET_AIRPORTS = {
    "MMMX": "MX", "MMUN": "MX", "MMGL": "MX", "KLAX": "US",
    "SAEZ": "AR", "SACO": "AR", "SAAR": "AR", "SCEL": "CL", "SCIE": "CL",
    "SAME": "AR", "SCTL": "CL", "LEMD": "ES", "VHHH": "HK", "RJTT": "JP",
    "SPJC": "PE", "SKBO": "CO", "SPZO": "PE", "VOGA": "IN", "VIDP": "IN", "VABB": "IN",
    "OMDB": "AE", "DTTA": "TN", "VABP": "IN", "VOSM": "IN", "VOMY": "IN",
    "FABL": "ZA", "FAEL": "ZA", "FAGG": "ZA", "FAKM": "ZA", "FAPE": "ZA",
    "FAUP": "ZA", "FAOR": "ZA", "FYWH": "NA",
}


def _ticket_airport(code):
    return {"icao": code, "country": TICKET_AIRPORTS.get(code, "US")}


def _ticket_quote(origin, destination, travel, *, final=None, issue=None, event="local_departure",
          eligible=148, inbound=None, **flags):
    return passenger_fees.estimate_ticket_fees(
        None, _ticket_airport(origin), _ticket_airport(destination), day=travel,
        passengers=148, eligible=eligible, event=event,
        final=_ticket_airport(final) if final else None, issue=issue,
        inbound=_ticket_airport(inbound) if inbound else None, **flags,
    )


def _ticket_line(response):
    return response["lines"][0]


class ConfirmedTicketFees(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.object(passenger_fees, "resolve", side_effect=lambda store, code, day:
                     (None, "FX missing") if code in {"ARS", "CLP"} else (1.25, "FX test")).start()

    def test_mexico_city_uses_ticket_final_not_first_leg(self):
        selection = _ticket_quote("MMMX", "MMUN", "2026-12-31", issue="2026-04-01", final="MMUN")
        self.assertEqual((_ticket_line(selection)["rate"], _ticket_line(selection)["amount"]), (30.59, 4527.32))
        self.assertEqual(_ticket_line(selection)["tax_basis"], "before_iva")
        onward = _ticket_quote("MMMX", "MMUN", "2026-12-31", issue="2026-04-01", final="KLAX")
        self.assertEqual((_ticket_line(onward)["rate"], _ticket_line(onward)["amount"]), (58.09, 8597.32))
        self.assertEqual(_ticket_line(onward)["currency"], "USD")
        self.assertEqual(onward["collection"], "ticket")
        self.assertFalse(onward["estimated"])
        self.assertIsNone(_ticket_quote("MMMX", "KLAX", "2026-12-31", issue="2026-04-01", final="MMUN"))

    def test_acsa_psc_is_confirmed_only_for_eligible_domestic_direct_departures(self):
        for airport in ("FABL", "FAEL", "FAGG", "FAKM", "FAPE", "FAUP"):
            with self.subTest(airport=airport):
                issued = "2026-03-15"
                fee = _ticket_quote(airport, "FAOR", "2026-04-01", final="FAOR", issue=issued)
                self.assertEqual((fee["payer"], fee["collection"], fee["estimated"]),
                                 ("passenger", "ticket", False))
                self.assertEqual((_ticket_line(fee)["code"], _ticket_line(fee)["amount"]),
                                 ("psc", 17879.88))
                self.assertIsNone(_ticket_quote(airport, "FAOR", "2026-03-31", final="FAOR", issue=issued))
                self.assertIsNone(_ticket_quote(airport, "FAOR", "2026-04-01", final="FYWH", issue=issued))
                self.assertIsNone(_ticket_quote(airport, "FAOR", "2026-04-01", final="FAOR",
                                                issue=issued, eligible=None))

    def test_mexico_city_rejects_either_date_outside_the_notice(self):
        for travel, issue in (("2026-03-31", "2026-03-31"), ("2026-04-01", "2026-03-31"),
                              ("2027-01-01", "2026-12-31")):
            self.assertIsNone(_ticket_quote("MMMX", "MMUN", travel, issue=issue, final="MMUN"))
        self.assertIsNotNone(_ticket_quote("MMMX", "MMUN", "2026-04-01", issue="2026-04-01", final="MMUN"))

    def test_cancun_publishes_only_current_verified_domestic(self):
        self.assertIsNone(_ticket_quote("MMUN", "MMMX", "2026-06-01", issue="2026-05-31", final="MMMX"))
        val = _ticket_quote("MMUN", "MMMX", "2026-06-01", issue="2026-06-01", final="MMMX")
        self.assertEqual((_ticket_line(val)["currency"], _ticket_line(val)["amount"]), ("MXN", 48674.24))
        self.assertIsNone(_ticket_quote("MMUN", "KLAX", "2026-11-30", issue="2026-06-01", final="KLAX"))

    def test_ezeiza_no_overlap_and_conservative_gap(self):
        prior = _ticket_quote("SAEZ", "SACO", "2026-12-07", issue="2026-05-29", final="SACO")
        self.assertEqual((_ticket_line(prior)["amount"], _ticket_line(prior)["currency"]), (841380, "ARS"))
        self.assertIsNone(prior["amount_eur"])
        for travel, issue in (("2026-12-08", "2026-12-07"), ("2026-12-08", "2026-12-08"),
                              ("2026-12-09", "2026-12-09"), ("2026-12-10", "2026-12-09"),
                              ("2026-12-11", "2026-05-29")):
            self.assertIsNone(_ticket_quote("SAEZ", "SACO", travel, issue=issue, final="SACO"))
        current = _ticket_quote("SAEZ", "SACO", "2026-12-10", issue="2026-12-10", final="SACO")
        self.assertEqual((_ticket_line(current)["amount"], _ticket_line(current)["currency"]), (1332, "USD"))
        self.assertIsNone(_ticket_quote("SAEZ", "SACO", "2026-12-10", issue="2026-12-10", final="SAAR"))

    def test_chile_all_four_bands_whitelist_and_quarter(self):
        for final, currency, amount in (("SCTL", "CLP", 475080), ("SCIE", "CLP", 1202056),
                                        ("SAME", "CLP", 1202056), ("SAEZ", "USD", 3700)):
            positive = _ticket_quote("SCEL", final, "2027-01-09", issue="2026-10-10", final=final)
            self.assertEqual((_ticket_line(positive)["currency"], _ticket_line(positive)["amount"]), (currency, amount))
            if currency == "CLP":
                self.assertIsNone(positive["amount_eur"])
            self.assertIsNone(_ticket_quote("SCEL", final, "2027-01-10", issue="2026-10-10", final=final))
        self.assertIsNone(_ticket_quote("SCEL", "SAME", "2026-11-30", issue="2026-10-10", final="SAEZ"))
        self.assertIsNone(_ticket_quote("SCEL", "VOGA", "2026-11-30", issue="2026-10-10", final="VOGA"))

    def test_hong_kong_disambiguates_issue_date(self):
        self.assertIsNone(_ticket_quote("VHHH", "RJTT", "2025-02-01", issue="2024-12-31", final="RJTT"))
        charged = _ticket_quote("VHHH", "RJTT", "2027-01-01", issue="2025-01-01", final="RJTT")
        self.assertEqual((_ticket_line(charged)["rate"], _ticket_line(charged)["amount"]), (65, 9620))
        self.assertIsNone(_ticket_quote("VHHH", "RJTT", "2025-02-01", issue="2025-01-01", final="RJTT", transit=True))

    def test_lima_connection_is_a_direct_passenger_payment(self):
        kwargs = dict(event="international_connection", final="SKBO", issue="2026-11-01")
        res = _ticket_quote("SPJC", "SKBO", "2026-12-31", inbound="MMMX", **kwargs)
        self.assertEqual((res["event"], res["collection"], res["payer"]),
                         ("international_connection", "direct_to_airport", "passenger"))
        self.assertEqual((_ticket_line(res)["amount"], _ticket_line(res)["tax_basis"]), (1755.28, "includes_igv"))
        for travel, inbound in (("2027-01-01", "MMMX"), ("2026-12-31", "SPZO"), ("2026-12-31", None)):
            self.assertIsNone(_ticket_quote("SPJC", "SKBO", travel, inbound=inbound, **kwargs))
        self.assertIsNone(_ticket_quote("SPJC", "SPZO", "2026-12-31",
                                inbound="MMMX", **{**kwargs, "final":"SPZO"}))

    def test_goa_both_event_ends_and_travel_date(self):
        for day, amounts in (("2027-03-31", (910, 390, 1270, 530)),
                             ("2027-04-01", (985, 415, 1340, 560))):
            for (origin, destination, event), rate in zip(
                (("VOGA","VIDP","local_departure"), ("VIDP","VOGA","arrival"),
                 ("VOGA","OMDB","local_departure"), ("OMDB","VOGA","arrival")), amounts,
                strict=True,
            ):
                result = _ticket_quote(origin, destination, day, final=destination,
                               issue="2026-03-01", event=event)
                self.assertEqual((result["airport"], result["event"]), ("VOGA", event))
                self.assertEqual((_ticket_line(result)["rate"], _ticket_line(result)["amount"]), (rate, 148 * rate))
        self.assertIsNone(_ticket_quote("VOGA", "VIDP", "2026-03-31", final="VIDP", issue="2026-03-01", event=None))
        self.assertIsNone(_ticket_quote("OMDB", "VOGA", "2028-04-01", final="VOGA", issue="2028-03-01", event="arrival"))
        self.assertIsNone(_ticket_quote("OMDB", "VOGA", "2027-04-01", final="VOGA", issue="2027-03-01",
                                event="arrival", arrival_cargo=True))

    def test_delhi_udf_separates_domestic_departure_and_arrival(self):
        day = "2026-12-02"
        issue = "2026-10-25"
        for origin, destination, event, amount in (
            ("VIDP", "VABB", "local_departure", 19092), ("VABB", "VIDP", "arrival", 8288),
        ):
            with self.subTest(event=event):
                result = _ticket_quote(origin, destination, day, final=destination,
                                       issue=issue, event=event)
                self.assertEqual((result["airport"], result["event"], result["estimated"]),
                                 ("VIDP", event, False))
                line = _ticket_line(result)
                self.assertEqual((line["amount"], line["currency"], line["tax_basis"]),
                                 (amount, "INR", "before_gst"))
                self.assertIsNone(_ticket_quote(origin, destination, day, final=destination,
                                                issue="2025-04-15", event=event))
        self.assertEqual(passenger_fees.legacy_ticket_code("VIDP"), "passenger")
        self.assertIsNone(_ticket_quote("VIDP", "VABB", day, final="VABB", issue=issue, eligible=None))
        self.assertIsNone(_ticket_quote("VIDP", "OMDB", day, final="OMDB", issue=issue))

    def test_aai_udf_uses_travel_year_with_separate_initial_issue_cutoff(self):
        for origin, rate in (("VABP", 782), ("VOSM", 689), ("VOMY", 203)):
            with self.subTest(origin=origin):
                result = _ticket_quote(origin, "VIDP", "2026-12-02",
                                       final="VIDP", issue="2026-03-15")
                self.assertEqual((_ticket_line(result)["rate"], _ticket_line(result)["amount"]),
                                 (rate, 148 * rate))
                for day, issue in (("2026-12-02", "2023-04-28"), ("2026-03-31", "2026-03-15"),
                                   ("2027-04-01", "2026-12-01")):
                    self.assertIsNone(_ticket_quote(origin, "VIDP", day, final="VIDP", issue=issue))
                self.assertIsNone(_ticket_quote(origin, "VIDP", "2026-12-02",
                                                final="OMDB", issue="2026-11-15"))

    def test_exact_zero_missing_inputs_unknown_dates_and_wrong_event(self):
        params = dict(final="MMUN", issue="2026-11-01")
        for overrides in ({"eligible":None},{"event":None},{"final":None},{"issue":None},{"issue":"foo"},
                          {"issue":"2026-12-01"},{"cargo":True},{"transit":True},{"event":"arrival"}):
            self.assertIsNone(_ticket_quote("MMMX", "MMUN", "2026-11-30", **(params | overrides)))
        zero = _ticket_quote("MMMX", "MMUN", "2026-11-30", eligible=0, **params)
        self.assertEqual((_ticket_line(zero)["quantity"], _ticket_line(zero)["amount"], zero["amount_eur"]), (0, 0, 0))
        self.assertIsNone(_ticket_quote("DTTA", "VOGA", "2026-11-30",
                                issue="2026-11-01", eligible=148, final="VOGA"))
        self.assertIsNone(_ticket_quote("SKBO", "MMMX", "2026-11-30", issue="2026-11-01", final="MMMX"))

    def test_all_existing_pfc_forecasts_exact_counts_zero_and_dates(self):
        rows = passenger_fees._catalog()
        self.assertEqual(len(rows), 13)
        self.assertFalse(set(rows) & set(passenger_fees._exact_catalog()))
        for code, row in rows.items():
            seen = _ticket_quote(code, "ZZZZ", row["valid_from"], event=None, eligible=None)
            self.assertEqual((_ticket_line(seen)["amount"], seen["estimated"]), (666, True))
            self.assertNotIn("event", seen)
            self.assertEqual(_ticket_line(_ticket_quote(code, "VHHH", row["valid_from"], event=None,
                                        eligible=140))["amount"], 630)
            self.assertEqual(_ticket_quote(code, "ZZZZ", row["valid_from"], event=None,
                                   eligible=0)["amount_eur"], 0)
            self.assertIsNone(_ticket_quote(code, "ZZZZ", row["collection_expiry"], event=None))
            self.assertIsNone(_ticket_quote(code, "ZZZZ", row["valid_from"]-timedelta(days=1), event=None))
            self.assertIsNone(_ticket_quote(code, "ZZZZ", row["valid_from"], event=None,
                                    eligible=None, transit=True))


if __name__ == "__main__":
    unittest.main()
