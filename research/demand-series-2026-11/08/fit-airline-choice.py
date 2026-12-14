"""Reproduce the two-seller tariff sensitivity from the public 2025 ANAC panel.

FlightCost panel preparation uses sales reported in Brazil, scheduled operations,
and one-way and symmetric return economy tickets. The public CSV is that panel.
Run with Python, NumPy and pandas from any working directory.
"""

import json
from pathlib import Path

import numpy as np
import pandas as pd


MARKET = ['month', 'origin', 'dest', 'kind']
LINE = ['origin', 'dest', 'kind', 'carrier']


def paired_changes(sample):
    # One row per two-airline choice. Reporting the reverse choice twice would
    # give the same log-odds change twice. Annual supply cannot explain monthly changes.
    groups = sample.groupby(MARKET)
    sample = sample.loc[groups.carrier.transform('size').eq(2) & groups.sold.transform('min').ge(20)].copy()
    sample['operators'] = sample.groupby(MARKET).carrier.transform(lambda s: '+'.join(sorted(s)))
    first = sample.sort_values('carrier').drop_duplicates(MARKET).sort_values('month').copy()
    first['month_num'] = first.month.str[-2:].astype(int)
    first['log_odds'] = np.log(first.sold / first.rival_sold)
    first['log_price'] = np.log(first.price_ratio)
    lag = first.groupby(LINE + ['operators'])[['month_num','log_odds','log_price']].shift()
    delta = first.loc[first.month_num.sub(lag.month_num).eq(1)].copy()
    delta['d_price'] = delta.log_price - lag.log_price
    delta['d_odds'] = delta.log_odds - lag.log_odds
    delta['previous_odds'] = lag.log_odds
    train = delta.loc[delta.month_num.le(8)]
    test = delta.loc[delta.month_num.gt(8)]
    beta = -float((train.d_price * train.d_odds).sum() / train.d_price.pow(2).sum())
    # Resample whole airport pairs, keeping all their cabins/products and months together.
    terms = train.assign(xy=train.d_price*train.d_odds, xx=train.d_price**2).groupby(['origin','dest'])[['xy','xx']].sum().to_numpy()
    rng = np.random.default_rng(20251122)
    sample_terms = terms[rng.integers(len(terms),size=(2000,len(terms)))].sum(axis=1)
    beta_interval = np.quantile(-sample_terms[:,0]/sample_terms[:,1],[.025,.975]).tolist()
    def mae(b):
        prediction = 1/(1+np.exp(-test.previous_odds+b*test.d_price))
        return float(100*(prediction-test.share).abs().mean())
    return dict(train_transitions=len(train), test_transitions=len(test),
                test_airport_pairs=test[['origin','dest']].drop_duplicates().shape[0],
                train_beta=beta, train_airport_pairs=len(terms), route_bootstrap_beta_interval=beta_interval,
                holdout_mae_share_pp={str(b):mae(b) for b in (0,.5,1,2)},
                holdout_fitted_mae_pp=mae(beta))


if __name__ == "__main__":
    panel = pd.read_csv(Path(__file__).with_name("anac-monthly-international-sales-2025.csv"), keep_default_na=False)
    print(json.dumps({"within_carrier_check": paired_changes(panel)}, indent=2))
