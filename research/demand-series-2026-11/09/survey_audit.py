"""Reproduce the survey totals for FlightCost Research article 9."""

import argparse
import csv
from pathlib import Path

from survey_fares import UF, read_survey


def resident_totals(rows):
    travelled = rows.personal.gt(0)
    residents = rows.w.sum()
    travellers = rows.loc[travelled, "w"].sum()
    trips = (rows.w * rows.personal).sum()
    return {
        "sample_residents_16plus_with_income": len(rows),
        "sample_travellers": int(travelled.sum()),
        "sample_person_trips": int(rows.personal.sum()),
        "weighted_residents": residents,
        "weighted_travellers": travellers,
        "weighted_person_trips": trips,
        "travellers_pct": 100 * travellers / residents,
        "person_trips_per_100": 100 * trips / residents,
    }


def write_rows(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True,
                        help="Directory holding the saved IBGE files and historical subdirectory.")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    waves, states = [], []
    for year in (2019, 2020, 2021, 2023, 2024):
        residents, checks = read_survey(args.cache, year=year)
        waves.append({
            "year": year,
            "interview_period": "Q3" if year == 2019 else "annual",
            "weight_field": "V1028" if year == 2019 else "V1032",
            "recall_months": 3,
            "sample_residents_16plus_before_income_filter": checks["records16plus"],
            **resident_totals(residents),
            "sample_households": checks["households"],
            "sample_households_with_more_than_three_trips": checks["censored_households"],
            "weighted_households": checks["weighted_hh"],
            "weighted_households_with_any_trip": checks["weighted_travelling_hh"],
            "weighted_household_trips_described": checks["weighted_detailed_trips"],
            "weighted_household_trips_by_air": checks["weighted_detailed_air"],
        })
        if year == 2024:
            states = [{"year": year, "state": UF[code], **resident_totals(rows)}
                      for code, rows in residents.groupby("uf")]
            assert len(states) == 27

    args.out.mkdir(parents=True, exist_ok=True)
    write_rows(args.out / "pnad-survey-waves.csv", waves)
    write_rows(args.out / "pnad-survey-states-2024.csv", sorted(states, key=lambda row: row["state"]))


if __name__ == "__main__":
    main()
