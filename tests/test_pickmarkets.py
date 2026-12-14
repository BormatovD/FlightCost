import json
import tempfile
import unittest
from pathlib import Path
from datetime import date

from flightcostapp import network
from flightcostapp.pickmarkets import destinations
from flightcostapp.store import Fact, Store


SEEN = "2025-01-01"


def _store(tmp_path, *airports):
    store = Store(tmp_path / "markets.db")
    store.commit_facts(
        Fact("airport", code[1:], SEEN, value_text=f"0,0|{code}|US|{code}") for code in airports
    )
    return store


def _traffic(a, b, pax, reporter="A", *, source="t100"):
    pair = "-".join(sorted((a, b)))
    return Fact("traffic", f"{reporter}/{pair}/2024", SEEN, value=pax * 12,
                value_text=json.dumps({"A": [pax * 12, None, None]}), source_id=source)


def _fare(a, b, *, currency="EUR", kind="direct", start=SEEN, end=None):
    return Fact("market_fare", f"{a}-{b}/d15_30/{kind}", start, value=100,
                currency=currency, valid_to=end, source_id="market_fare")


class TestPickMarkets(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp_path = Path(temp.name)

    def test_two_way_direct_eur_and_published_traffic_take_priority(self):
        base, complete, usd, indirect, expired = "KAAA", "KAAB", "KAAC", "KAAD", "KAAE"
        store = _store(self.tmp_path, base, complete, usd, indirect, expired)
        store.commit_facts([
            _traffic(base, complete, 1_000), _traffic(base, complete, 1_500, "B"),
            _fare(base, complete), _fare(complete, base),
            _traffic(base, usd, 9_000), _fare(base, usd, currency="USD"), _fare(usd, base),
            _traffic(base, indirect, 8_000), _fare(base, indirect), _fare(indirect, base, kind="via"),
            _traffic(base, expired, 7_000), _fare(base, expired),
            _fare(expired, base, end=date.today().isoformat()),
            _traffic(base, "KZZZ", 100_000), _fare(base, "KZZZ"), _fare("KZZZ", base),
        ])

        rows = destinations(store, " kaaa ")
        assert [r["icao"] for r in rows] == [complete, usd, indirect, expired]
        assert [r["fare_directions"] for r in rows] == [2, 1, 1, 1]
        assert rows[0]["pax"] == 15_000
        assert rows[0]["published"]
        assert destinations(store, base, 1) == rows[:1]
        assert destinations(store, "KZZZ") == []


    def test_schedule_fallback_uses_both_directions_and_whole_observation_window(self):
        base, actual, fallback, fare_only = "KAAA", "KAAB", "KAAC", "KAAD"
        store = _store(self.tmp_path, base, actual, fallback, fare_only)
        store.commit_facts([
            _traffic(base, actual, 500),
            Fact("observed", f"frequency/{base}-{fallback}/2025-01-02", SEEN, value=4),
            Fact("observed", f"frequency/{fallback}-{base}/2025-01-08", SEEN, value=6),
            Fact("observed", f"frequency/{actual}-{fare_only}/2025-01-15", SEEN, value=1),
            Fact("observed", f"seats/{base}-{fallback}", SEEN, value=200,
                 value_text='{"n": 2}'),
            Fact("observed", f"seats/{fallback}-{base}", SEEN, value=100,
                 value_text='{"n": 1}'),
            _fare(base, fare_only),
        ])

        rows = destinations(store, base)
        assert [r["icao"] for r in rows] == [fallback, actual, fare_only]
        assert rows[0]["pax"] == 5 * network.WEEKS_PER_MONTH * (500 / 3) * network.MARKET_LF * 12
        assert rows[0]["estimate"]
        assert rows[1]["published"] and not rows[1]["estimate"]
        assert rows[2]["pax"] is None


    def test_fare_cache_updates_after_new_store_facts(self):
        base, candidate = "KAAA", "KAAB"
        store = _store(self.tmp_path, base, candidate)
        store.commit_facts([_traffic(base, candidate, 1_000), _fare(base, candidate)])
        assert destinations(store, base)[0]["fare_directions"] == 1
        store.commit_facts([_fare(candidate, base)])
        assert destinations(store, base)[0]["fare_directions"] == 2
