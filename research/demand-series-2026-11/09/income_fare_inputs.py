"""Match one PNAD wave to the fare reference for each territory of residence.

``annual_ipca`` reads SIDRA series 1737. Pass the PNAD directory from
pnad-survey-sources.json and the fare rows from anac-fares-by-state-year.csv to
``match_wave``. The person-level frame stays in memory.
"""

import json

import pandas as pd

from survey_fares import UF, read_survey


def annual_ipca(path):
    monthly = pd.DataFrame(json.loads(path.read_text(encoding="utf-8"))[1:])
    assert set(monthly["D2C"]) == {"2266"} and monthly["D3C"].is_unique
    years = monthly["D3C"].str[:4].astype(int)
    assert years.value_counts().eq(12).all()
    return monthly["V"].astype(float).groupby(years).mean()


def match_wave(cache, state_fares, ipca, year):
    residents, _ = read_survey(cache, year=year)
    state = residents["uf"].map(UF)
    fares = state_fares.loc[state_fares["year"].eq(year)].set_index("state")["round_trip_brl"]
    fare = state.map(fares)
    assert fare.notna().all() and fare.gt(0).all()
    annual_income = 12 * residents["monthly_income"]
    adjustment = ipca[2023] / ipca[year]
    return residents.assign(year=year, state=state, income=annual_income * adjustment,
                            ratio=annual_income / fare, real_fare=fare * adjustment)
