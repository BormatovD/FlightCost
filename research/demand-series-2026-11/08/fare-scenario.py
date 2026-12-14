"""Reproduce the GRU → JFK fare scenario from the adjoining ANAC sales panel."""

import csv
import sys
from collections import Counter
from pathlib import Path


PANEL = Path(__file__).with_name("anac-monthly-international-sales-2025.csv")
CARRIERS = ("TAM", "DAL", "AAL")
ROUTE = ("SBGR", "KJFK", "one_way")

# The fitted two-seller coefficient (1.722) had higher holdout MAE than 1.
CHOICE_BETA = 1.0
MARKET_ELASTICITY = -1.4  # InterVISTAS for IATA (2007), route base, section 5.2.
SCENARIO_MIN_FARE, SCENARIO_MAX_FARE = 400, 1000


def scenario_rows():
    sold, cents = Counter(), Counter()
    with PANEL.open(encoding="utf-8", newline="") as panel:
        for row in csv.DictReader(panel):
            if (row["origin"], row["dest"], row["kind"]) == ROUTE:
                sold[row["carrier"]] += int(row["sold"])
                cents[row["carrier"]] += int(row["cents"])
    if set(sold) != set(CARRIERS):
        raise ValueError(f"Unexpected carriers in the {ROUTE} panel: {tuple(sold)}")

    volume = sum(sold.values())
    base_fares = {carrier: round(cents[carrier] / (100 * sold[carrier])) for carrier in CARRIERS}
    base_shares = {carrier: sold[carrier] / volume for carrier in CARRIERS}
    base_average = sum(base_fares[carrier] * base_shares[carrier] for carrier in CARRIERS)
    target = CARRIERS[0]

    for fare in range(80, 5121, 20):
        fares = {**base_fares, target: fare}
        weights = {
            carrier: base_shares[carrier] * (fares[carrier] / base_fares[carrier]) ** -CHOICE_BETA
            for carrier in CARRIERS
        }
        weight_total = sum(weights.values())
        price_index = sum(fares[carrier] * base_shares[carrier] for carrier in CARRIERS) / base_average
        shares = {carrier: weights[carrier] / weight_total for carrier in CARRIERS}
        market_demand = volume * price_index ** MARKET_ELASTICITY
        in_scenario = SCENARIO_MIN_FARE <= fare <= SCENARIO_MAX_FARE
        yield {
            "latam_fare_usd": fare,
            **{f"{carrier.lower()}_share": share for carrier, share in shares.items()},
            "fixed_weight_fare_index": price_index if in_scenario else None,
            "demand_in_sample_scale": market_demand if in_scenario else None,
            **{f"{carrier.lower()}_demand": market_demand * share if in_scenario else None
               for carrier, share in shares.items()},
        }


if __name__ == "__main__":
    rows = scenario_rows()
    first = next(rows)
    writer = csv.DictWriter(sys.stdout, fieldnames=tuple(first), lineterminator="\n")
    writer.writeheader()
    writer.writerow(first)
    writer.writerows(rows)
