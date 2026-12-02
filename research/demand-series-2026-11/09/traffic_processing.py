"""Reproduce domestic-segments-by-state.csv from the ANAC file in traffic-sources.json."""

import argparse
from pathlib import Path
import sys

import pandas as pd

from survey_fares import UF


def state_totals(source):
    state = "AEROPORTO_DE_ORIGEM_UF"
    keys = ["ANO", "MES", state]
    countries = ["AEROPORTO_DE_ORIGEM_PAIS", "AEROPORTO_DE_DESTINO_PAIS"]
    passenger_columns = ["PASSAGEIROS_PAGOS", "PASSAGEIROS_GRATIS"]
    fields = [*keys, *countries, "NATUREZA", "GRUPO_DE_VOO", *passenger_columns]
    monthly_parts = []
    for chunk in pd.read_csv(source, skiprows=1, sep=";", encoding="utf-8-sig", usecols=fields,
                             chunksize=85_000, low_memory=False):
        coverage = (chunk["ANO"].between(2000, 2025)
                    & chunk["NATUREZA"].eq("DOMÉSTICA")
                    & chunk["GRUPO_DE_VOO"].eq("REGULAR")
                    & chunk[state].isin(UF.values())
                    & chunk[countries].eq("BRASIL").all(axis=1))
        records = chunk.loc[coverage, [*keys, *passenger_columns]].copy()
        records["pax"] = records[passenger_columns].apply(pd.to_numeric, errors="raise").sum(axis=1, min_count=1)
        monthly_parts.append(records.groupby(keys, as_index=False)["pax"].sum(min_count=1))
    monthly = pd.concat(monthly_parts).groupby(keys, as_index=False)["pax"].sum(min_count=1)
    annual = monthly.groupby(["ANO", state]).agg(months=("pax", "count"), passengers=("pax", "sum")).reset_index()
    return annual.loc[annual["months"].eq(12)].rename(columns={"ANO": "year", state: "state"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Unpacked ANAC Dados_Estatisticos.csv")
    state_totals(parser.parse_args().source).to_csv(sys.stdout, index=False)
