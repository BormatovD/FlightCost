"""Build the collector's compact accepted snapshot from the current Arena export."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flightcostapp.arena_collection_contract import MAX_COLLECTION_INPUT_BYTES  # noqa: E402

COLLECTION = ROOT / "data/industry-arena"
PUBLIC = ROOT / "flightcostapp/web/arena-data.json"


def build_known(queue, arena):
    targets = {org["slug"] for batch in queue["batches"] for org in batch["organizations"]}
    cutoff = queue["as_of"]
    organizations = []
    for org in arena["organizations"]:
        if org["id"] not in targets:
            continue
        observations = [
            {key: row[key] for key in ("metric", "period", "start", "end", "family", "source") if key in row}
            for row in org["observations"] if row["end"] <= cutoff
        ]
        plans = [
            {key: row[key] for key in ("metric", "issued", "end", "family", "source") if key in row}
            for row in org["plans"] if row["issued"] <= cutoff
        ]
        for row in observations + plans:
            row["source"] = {"url": row["source"]["url"]}
        organizations.append({"id": org["id"], "observations": observations, "plans": plans})
    def encode(item):
        return json.dumps(item, ensure_ascii=False, allow_nan=False, separators=(",", ":"))

    rows = ",\n".join(f"  {encode(org)}" for org in organizations)
    return f'{{"schema":1,"asOf":{encode(cutoff)},"organizations":[\n{rows}\n]}}\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare with the tracked snapshot")
    args = parser.parse_args()
    queue = json.loads((COLLECTION / "collection-queue.json").read_text(encoding="utf-8"))
    arena = json.loads(PUBLIC.read_text(encoding="utf-8"))
    content = build_known(queue, arena)
    output = COLLECTION / "collection-known.json"
    if len(content.encode("utf-8")) > MAX_COLLECTION_INPUT_BYTES:
        raise SystemExit("The accepted snapshot exceeds the Arena admin panel's read limit")
    if args.check:
        if output.read_text(encoding="utf-8") != content:
            raise SystemExit("Run python tools/export_arena_collection_known.py after updating the Arena data")
    else:
        output.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    main()
