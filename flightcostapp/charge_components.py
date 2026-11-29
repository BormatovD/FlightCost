"""Distribute the existing regional airport estimate among selected charge codes."""

from functools import cache
from math import fsum, isfinite
from pathlib import Path

import yaml


SHARES_PATH = Path(__file__).resolve().parents[1] / 'data' / 'charges' / '_component-shares.yaml'
_COMPONENTS = {
    'mass': ('landing', 'parking'),
    'passenger': ('passenger', 'security', 'prm'),
}
ESTIMATABLE_CODES = frozenset(code for codes in _COMPONENTS.values() for code in codes)


@cache
def _profiles() -> dict[str, dict[str, dict[str, float]]]:
    with SHARES_PATH.open(encoding='utf-8') as handle:
        document = yaml.safe_load(handle)
    minimum = document['fallback']['minimum_regional_sample']
    profiles = {}
    for group, components in _COMPONENTS.items():
        regions = {}
        for region, entry in document['groups'][group].items():
            shares = entry.get('shares')
            if shares is None:
                continue
            if region != 'world' and any(entry['sample'][key] < floor for key, floor in minimum.items()):
                continue
            if (set(shares) != set(components)
                    or any(not isfinite(value) or value < 0 for value in shares.values())
                    or abs(fsum(shares.values()) - 1.0) > 1e-9):
                raise ValueError(f'Invalid airport charge component shares for {group}/{region}')
            regions[region] = shares
        if 'world' not in regions:
            raise ValueError(f'Missing world airport charge component shares for {group}')
        profiles[group] = regions
    return profiles


def component_estimates(region: str, mass_eur: float, passenger_eur: float) -> dict[str, float]:
    """Split each EUR turnover budget without changing it.

    A group with insufficient regional observations uses world shares. The
    result is a planning allocation. Applicability and tariff amounts are
    determined by the caller using the airport tariff and its flight context.
    """
    if any(not isfinite(amount) or amount < 0 for amount in (mass_eur, passenger_eur)):
        raise ValueError('Airport charge budgets must be finite and nonnegative')

    profiles = _profiles()
    result = {}
    for group, total in (('mass', mass_eur), ('passenger', passenger_eur)):
        regions = profiles[group]
        shares = regions.get(region, regions['world'])
        *codes, last = _COMPONENTS[group]
        amounts = {code: total * shares[code] for code in codes}
        # Assign the remainder so rounding does not change the original budget.
        amounts[last] = total - fsum(amounts.values())
        result.update(amounts)
    return result
