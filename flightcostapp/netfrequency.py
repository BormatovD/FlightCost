"""Annual network competition. Keep historical totals separate from live observations."""
import math

from . import network, traffic
from .store import Store


def _month(period):
    year, month = map(int, period[:7].split('-'))
    return 12 * year + month


def _period(store, as_of):
    """Report the global counting window, not the dates of a pair's first/last flight."""
    if not isinstance(store, Store):
        return ''
    key = (str(as_of), store._version())
    cached = getattr(store, '_frequency_period', None)
    if cached and cached[0] == key:
        return cached[1]
    dates = {k.split('/', 2)[2][:10] for k in store.current('observed', as_of, prefixes=('frequency/',))}
    period = f'{min(dates)}…{max(dates)}' if dates else ''
    store._frequency_period = key, period
    return period


def profiles(store, routes, as_of):
    """One lookup per airport pair, reused across aircraft and load scenarios."""
    _, window = network.observed_frequency(store, as_of)
    period = _period(store, as_of) if window else ""
    result = {}
    for a, b, oi, di in routes:
        flow = traffic.published(store, oi, di, as_of)
        profile = result[f'{a}-{b}'] = dict(window=window, period=period, airport=False)
        if not flow or flow.get('city') or not flow['pax_month']:
            continue
        profile['airport'] = True
        months = flow['months']
        flights = flow['market'].get('flights_month')
        # A partial season or old schedule is not an annual competition baseline.
        if (not flights or not math.isfinite(flights) or flights <= 0 or len(months) != 12
                or _month(months[-1]) - _month(months[0]) != 11
                or not 1 <= _month(as_of) - _month(months[-1]) <= 24):
            continue
        profile['weekly'] = flights / (2 * network.WEEKS_PER_MONTH)
        source = flow['src'].split(':', 1)[0]
        profile['history'] = (f"{source} · {months[0]}…{months[-1]} · {flights:g} рейсов/мес. "
                              "в обе стороны, разделено поровну")
    return result


def apply(pair, profiles):
    """Only mutate an unpacked copy. Never use backfilled frequencies to infer flow."""
    profile = profiles.get(pair.key, {})
    window = profile.get('window')
    current = 'Наблюдения' + (f' за {window} дн.' if window else '')
    partial = current + ' только в одну сторону'
    if profile.get('period'):
        period = ' · ' + profile['period']
        current += period
        partial += period
    missing = [leg for leg in pair.legs if leg.comp_week is None]
    if not missing:
        return 'observed', current
    if profile.get('weekly'):
        for leg in missing:
            leg.comp_week = profile['weekly']
        src = profile['history']
        if len(missing) != len(pair.legs):
            leg = missing[0]
            src = f'{current} · для {leg.origin}–{leg.destination} использована история · {src}'
        return 'historical', src
    if len(missing) == len(pair.legs):
        return 'missing', 'Частоты неизвестны. Долю ограничивает только заданный предел.'
    return 'partial', partial
