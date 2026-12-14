"""Install a forecast delta twice or reject it without modifying its base edition."""
import gzip
import hashlib
import io
import json
import re
import tarfile
import tempfile
import unittest
from pathlib import Path

from deploy.forecast_edition import install
from flightcostapp import forecast_site, forecast_xlsx
from flightcostapp.forecast_release import BASE, EDITION, RELEASES, published_outputs


REPORT = "forecast-final/report.html"
NETWORK = "forecast-leased-network/report.html"
WEB = "forecast-web/forecast.html"
WEB_NETWORK = "forecast-web/network.html"
WEB_MANIFEST = "forecast-web/manifest.json"


def digest(content):
    return hashlib.sha256(content).hexdigest()


def sums(files):
    return "".join(f"{digest(files[path])}  {path}\n" for path in sorted(files)).encode()


def web_manifest(files):
    return json.dumps({
        "base": {p: digest(files[p]) for p in (REPORT, NETWORK)},
        "assets": {p: digest(data) for p, data in files.items()
                   if p.startswith("forecast-web/") and p != WEB_MANIFEST},
    }, sort_keys=True).encode()


class ForecastEditionTest(unittest.TestCase):
    def test_explicit_forecast_paths_survive_a_new_release(self):
        self.assertEqual(published_outputs(RELEASES / BASE), RELEASES / EDITION)
        for path in (RELEASES / EDITION, RELEASES / ("a" * 64), Path("/tmp/review")):
            self.assertEqual(published_outputs(path), path)

    def test_shipped_range_chart_uses_one_cohort_on_web_and_offline(self):
        archive = Path(__file__).resolve().parents[1] / "deploy/forecast/edition.tar.gz"
        with tarfile.open(archive) as bundle:
            paths = []
            for name in (WEB, REPORT):
                page = bundle.extractfile(name).read()
                index = json.loads(re.search(rb"window\.unifiedRelease=(\{[^\r\n]+\});", page)[1])
                paths.append(index["assets"]["world"]["2031"].removeprefix("/outputs/"))
                self.assertIn(b"coverage?.rangePoints || d.traffic || []", page)
                self.assertIn(b"group('mp-range-row',base)", page)
                self.assertIn(b"'mp-rail common'", page)
                self.assertNotIn(b'class="mfc"', page)
            self.assertEqual(paths[0], paths[1])
            data = json.loads(gzip.decompress(bundle.extractfile(paths[0]).read()))

        market = data["fixedPairCoverage"]
        self.assertEqual((market["scope"], market["year"], market["loadPercentage"]), ("world", 2031, 90))
        self.assertEqual((market["minSeats"], market["maxSeats"]), (200, 300))
        self.assertEqual(market["pairs"], 675)
        self.assertAlmostEqual(market["referenceSegments"], 91_706_479.52142857)
        self.assertEqual(set(market["variants"]), {"b752_base", "b752_mod", "t214_base", "t214_mod", "xlr_base"})
        distances = {"b752_base": 5287, "b752_mod": 7994, "t214_base": 4114, "t214_mod": 7572, "xlr_base": 8036}
        self.assertEqual(market["rangePoints"], sorted([distances[key], row["range"]["referenceSegments"]]
                                                      for key, row in market["variants"].items()))
        self.assertEqual(market["routes"]["xlr_positive"], 525)
        for row in market["variants"].values():
            for metric in (row["range"], row["economics"]):
                self.assertLessEqual(metric["pairs"], market["pairs"])
                self.assertLessEqual(metric["referenceSegments"], market["referenceSegments"])

    def test_shipped_route_export_matches_the_published_core(self):
        archive = Path(__file__).resolve().parents[1] / "deploy/forecast/edition.tar.gz"
        with tarfile.open(archive) as bundle:
            manifest = json.loads(bundle.extractfile(WEB_MANIFEST).read())
            core_path = forecast_site._WEB_CORE.search(bundle.extractfile(WEB).read())[1].decode()
            compressed = bundle.extractfile(core_path).read()
            core = json.loads(gzip.decompress(compressed))
            data = gzip.decompress(bundle.extractfile(manifest["route_export"]).read())

        joint = core["jointForecast"]
        series = core["series"]
        regions = frozenset(series["regions"]) - {"world"}
        self.assertEqual(len(regions), 22)
        world = series["regions"]["world"]["forecast"]
        periods = tuple((year, world[str(year)]) for year in series["years"])
        remainder = tuple(joint["horizons"][str(year)]["uncovered"] for year in series["years"])
        panel = forecast_xlsx.route_panel(data, digest(compressed), joint["issued_on"], periods, remainder, regions)
        if joint["issued_on"] == "2026-11-28":
            top = [row for region in panel["regions"].values() for row in region["top"]]
            self.assertEqual(len(top), 304)
            self.assertTrue(all(all(row["codes"]) and row["fare"] for row in top))
            self.assertEqual(len(panel["regions"]["Melanesia"]["top"]), 4)
            row = panel["regions"]["Northern America"]["top"][0]
            self.assertEqual({row["a"], row["b"]}, {"JFK", "LAX"})
            self.assertAlmostEqual(row["segments"][1], 3_355_705.991715, places=5)
            self.assertEqual(row["codes"], [["JFK", "iata"], ["LAX", "iata"]])
            self.assertEqual(row["fare"]["method"], "observed_pair")
            self.assertAlmostEqual(row["fare"]["usd"], 429.805626, places=5)
            city = panel["regions"]["Southern Asia"]["top"][0]
            self.assertEqual(city["codes"], [["LON", "city"], ["DEL", "iata"]])
            self.assertEqual(city["fare"]["scope"], "city")
            self.assertEqual(city["fare"]["method"], "global_scenario")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        work = Path(temp.name).resolve()
        self.editions = work / "releases"
        self.archive = work / "edition.tar.gz"
        self.original = {REPORT: b"Original report", WEB: b"Original web page",
                         NETWORK: b"Network report", WEB_NETWORK: b"Network web page"}
        self.original[WEB_MANIFEST] = web_manifest(self.original)
        previous_sums = sums(self.original)
        self.base_hash = digest(previous_sums)
        self.original["SHA256SUMS"] = previous_sums
        for name, payload in self.original.items():
            path = self.editions / self.base_hash / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)

        payload = gzip.compress(b'{"routes":[]}', mtime=0)
        chunk = f"forecast-web/{digest(payload)}.json.gz"
        self.updated = {name: data for name, data in self.original.items() if name != "SHA256SUMS"}
        self.updated.update({REPORT: b"New report", WEB: b"New web page", chunk: payload})
        self.updated[WEB_MANIFEST] = web_manifest(self.updated)
        self.updated["SHA256SUMS"] = sums(self.updated)
        self.edition_hash = digest(self.updated["SHA256SUMS"])
        self.delta = {name: data for name, data in self.updated.items() if data != self.original.get(name)}
        self.archive_hash = self.write_archive(self.delta)

    def write_archive(self, contents):
        with tarfile.open(self.archive, "w:gz") as archive:
            for name, payload in sorted(contents.items()):
                member = tarfile.TarInfo(name)
                member.size = len(payload)
                archive.addfile(member, io.BytesIO(payload))
        return digest(self.archive.read_bytes())

    def check_files(self, root, expected):
        actual = {path.relative_to(root).as_posix(): path.read_bytes()
                  for path in root.rglob("*") if path.is_file()}
        self.assertDictEqual(actual, expected)

    def install(self, archive_hash):
        return install(self.editions, self.archive, self.base_hash, self.edition_hash, archive_hash)

    def test_installs_and_reuses_verified_edition(self):
        result = self.install(self.archive_hash)
        self.assertEqual(result, self.editions / self.edition_hash)
        self.check_files(result, self.updated)
        base = self.editions / self.base_hash
        self.check_files(base, self.original)
        for name in (REPORT, WEB, WEB_MANIFEST, "SHA256SUMS"):
            self.assertFalse((base / name).samefile(result / name))
        self.assertEqual(self.install(self.archive_hash), result)
        self.check_files(result, self.updated)
        self.check_files(self.editions / self.base_hash, self.original)

    def test_rejects_wrong_archive_checksum(self):
        with self.assertRaises(ValueError):
            self.install("0" * 64)
        self.assertFalse((self.editions / self.edition_hash).exists())
        self.check_files(self.editions / self.base_hash, self.original)

    def test_rejects_member_with_wrong_checksum(self):
        archive_hash = self.write_archive({**self.delta, WEB: b"Unexpected web page"})
        with self.assertRaises(ValueError):
            self.install(archive_hash)
        self.assertFalse((self.editions / self.edition_hash).exists())
        self.check_files(self.editions / self.base_hash, self.original)
