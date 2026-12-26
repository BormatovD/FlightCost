"""Reproduce the two FRA article workbooks without a live search or a job token."""

import json
from functools import lru_cache

from . import pickreport, research, seo

CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@lru_cache(maxsize=4)
def build(plan, lang):
    """Four immutable documents. The German article links to the English workbook."""
    if plan not in (1, 2) or lang not in ("ru", "en"):
        raise ValueError("Invalid article workbook")
    folder = research.ROOT / seo.NETWORK_GUIDE / "out"
    case = json.loads((folder / "case.json").read_text(encoding="utf-8"))
    data = json.loads((folder / "workbook.json").read_text(encoding="utf-8"))

    def selection(key):
        row = dict(case[key])
        props = data["plans"][key]
        lines = [dict(data["inputs"][code], **row["lines"][code], checkV=row["lines"][code]["v"])
                 for code in data["inputs"]]
        return dict(row, **props, checkV=row["v"], lines=lines,
                    F={line["key"]: line["f"] for line in lines})

    best = selection("economic")
    cfg = data["config"]
    if plan == 1:
        original = selection("market")
        rows = [best, original]
        cfg["initial"] = original["F"]
        index = 1
    else:
        rows = [best, *data["alternatives"]]
        index = 0
    reasons = {route: why for why, routes in data["excluded"].items() for route in routes}
    excluded = [dict(ac="A320", key=route, why=reasons[route]) for route in data["excludedOrder"]]
    payload = dict(config=cfg, rows=rows, excluded=excluded, progress=data["progress"],
                   as_of=case["date"], version=case["version"], created=rows[index]["created"],
                   conservative=data["conservative"], leaseSources=data["leaseSources"])
    return pickreport.report(payload, index, lang)
