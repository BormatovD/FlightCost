"""PNAD trip parsing and ANAC fare weighting for FlightCost Research.

Provide IBGE files at the relative paths in pnad-survey-sources.json. For
fare_table, place the public ANAC airport and SIROS files at br-airports.csv
and br-siros.csv in the input directory. By default, the 2024 monthly files
are named anac-202401.csv through anac-202412.csv there. Other years can pass
the ordered monthly paths and byte counts in anac-fare-sources.json.
"""

from collections import Counter
import re
from zipfile import ZipFile

import pandas as pd


UF = dict(zip([11,12,13,14,15,16,17,21,22,23,24,25,26,27,28,29,31,32,33,35,41,42,43,50,51,52,53],
              'RO AC AM RR PA AP TO MA PI CE RN PB PE AL SE BA MG ES RJ SP PR SC RS MS MT GO DF'.split(), strict=True))
SIZES = [14962715,14954080,17853597,19344531,19998474,20033673,19086003,24255610,22169620,24425657,24275374,17893279]


def fare_table(cache, year=2024, files=None):
    airport = pd.read_csv(cache/'br-airports.csv', sep=';', encoding='latin1', skiprows=1)
    lookup = dict(zip(airport.iloc[:, 0], airport.CIAD.str[:2]))
    siros = pd.read_csv(cache/'br-siros.csv',sep=';',encoding='utf-8-sig')
    for code,state in zip(siros.iloc[:,0],siros.iloc[:,4]):
        if state in UF.values():lookup.setdefault(code,state)
    months = []
    if files is None:
        assert year == 2024
        files = [(cache/f'anac-2024{m:02}.csv', n) for m,n in enumerate(SIZES,1)]
    assert len(files) == 12
    for m, (path, size) in enumerate(files, start=1):
        assert path.stat().st_size == size, path
        # December 2021 includes an extra, unlabeled row serial before the data.
        d = pd.read_csv(path, sep=';', encoding='latin1',dtype=str,
                        usecols=lambda column:column != 'Unnamed: 0')
        assert len(d.columns) == 7
        d.columns = ['year','month','company','origin','dest','fare','seats']
        d[['year','month','seats']] = d[['year','month','seats']].astype('int64')
        assert (d.year == year).all() and (d.month == m).all()
        # October and November use both decimal marks.
        d['fare'] = pd.to_numeric(d.fare.str.replace(',', '.',regex=False))
        assert (d.seats > 0).all() and (d.fare >= 0).all()
        d['revenue'] = d.fare * d.seats
        months.append(d.groupby(['origin','dest'])[['revenue','seats']].sum())
    pairs = pd.concat(months).groupby(level=[0,1]).sum().reset_index()
    pairs['ow'] = pairs.revenue / pairs.seats
    back = pairs.set_index(['dest','origin']).ow.rename('return_fare')
    pairs = pairs.join(back, on=['origin','dest'])
    pairs['uf'] = pairs.origin.map(lookup)
    unknown = pairs.loc[pairs.uf.isna()].groupby('origin').seats.sum().to_dict()
    valid = pairs.dropna(subset=['uf','return_fare']).copy()
    valid['return_revenue'] = valid.return_fare * valid.seats
    by = valid.groupby('uf')[['revenue','seats','return_revenue']].sum()
    by['round_trip'] = (by.revenue + by.return_revenue) / by.seats
    assert set(by.index) == set(UF.values())
    national = 2 * pairs.revenue.sum() / pairs.seats.sum()
    detail = dict(national_round_trip=national, seats=int(pairs.seats.sum()),
                  matched_seats=int(valid.seats.sum()), unknown_origin_seats=unknown)
    return by, detail


def read_survey(cache, year=2024, *, reference_quarter=None):
    # Read public fixed-width records. Trip blocks repeat on every resident's row.
    if reference_quarter not in (None, 1, 2, 3, 4):
        raise ValueError(f'Invalid reference quarter: {reference_quarter}')
    quarter_filter = str(reference_quarter).encode('ascii') if reference_quarter is not None else None
    stem = cache/'br-visit' if year==2024 else cache/'historical'/f'br-{year}'
    quarter = year==2019
    weight_field = 'V1028' if quarter else 'V1032'
    later_destinations = ('S08044','S08046') if quarter else ('S08043B','S08045A')
    foreign_code = b'3' if quarter else b'2'
    layout = stem.with_suffix('.txt').read_text(encoding='latin1')
    fields = {v: slice(int(start)-1, int(start)+int(width)-1)
              for start,v,width in re.findall(r'^@(\d+)\s+(\w+)\s+\$?(\d+)\.', layout, re.M)}
    groups = [('S08005','S08011','S08016','S0801001','SD08001'),
              ('S08018','S08024','S08029','S0802301','SD08002'),
              ('S08031','S08037','S08042','S0803601','SD08003')]
    blocks = [(fields[g],fields[p],fields[t],fields[a].start,fields[n]) for g,p,t,a,n in groups]
    raw = []
    checks = Counter()
    member = f'PNADC_{year}_' + ('trimestre3.txt' if quarter else 'visita2.txt')
    with ZipFile(stem.with_suffix('.zip')) as archive, archive.open(member) as f:
        for row in f:
            def value(field):
                return row[fields[field]].strip()
            if quarter_filter is not None and value('Trimestre') != quarter_filter:
                continue
            order, size = int(value('V2003')), int(value('V2001'))
            w = float(value(weight_field))
            answer = value('S08001')
            assert answer in (b'1', b'2') and 1 <= order <= size <= 30
            trips = int(value('S08002') or 0)
            assert (answer == b'1') == (trips > 0) and 0 <= trips <= 98
            hh = order == 1
            if hh:
                checks['households'] += 1
                checks['weighted_hh'] += w
                checks['weighted_travelling_hh'] += w * (trips > 0)
                checks['censored_households'] += trips > 3
            # Undetailed trips with international destinations cannot be domestic.
            extra = max(trips-3, 0) - sum(value(k)==foreign_code for k in later_destinations)
            assert 0 <= extra <= max(trips-3,0)
            personal = domestic = 0
            ambiguous = 0
            for geo,purpose,mode,begin,ntrav in blocks[:min(3,trips)]:
                party = row[begin:begin+size]
                participant = party[order-1:order]
                assert participant in (b'1',b'2',b'9') and row[geo] in (b'1',b'2')
                assert row[purpose] in (b'1',b'2')
                mode_known = bool(row[mode].strip())
                assert mode_known or quarter
                if quarter and purpose == fields['S08011']:
                    # Confirm the ambiguous label for the first 2019 trip against
                    # the personal/professional follow-up questions.
                    if value('S08012'):
                        assert row[purpose] == b'1'
                    if value('S08014'):
                        assert row[purpose] == b'2'
                air = row[mode] == b'01'
                if hh:
                    checks['missing_mode_trips'] += not mode_known
                    assert (b'9' in party and int(row[ntrav]) == 99) or party.count(b'1') == int(row[ntrav])
                    checks['weighted_detailed_trips'] += w
                    checks['weighted_detailed_air'] += w*air
                if not mode_known and row[geo] == b'1' and row[purpose] == b'1' and participant != b'2':
                    ambiguous += 1
                if air and row[geo] == b'1':
                    if hh and row[purpose] == b'1':
                        checks['weighted_personal_air_household_trips'] += w
                        checks['weighted_personal_air_participants'] += w*party.count(b'1')
                    if participant == b'9' and row[purpose] == b'1':
                        ambiguous += 1
                    if participant == b'1':
                        domestic += 1
                        personal += row[purpose] == b'1'
            age = int(value('V2009'))
            income = value('VDI5008')
            if age >= 16:
                checks['records16plus'] += 1
                if income in (b'', b'99999999'):continue
                raw.append((int(income),w,int(value('UF')),int(value('UPA')),int(value('Estrato')),
                            personal,domestic,extra+ambiguous))
    d = pd.DataFrame(raw,columns=['monthly_income','w','uf','psu','stratum','personal','domestic','extra'])
    assert set(d.uf) == set(UF)
    if year == 2024 and reference_quarter is None:
        assert round(100*checks['weighted_travelling_hh']/checks['weighted_hh'],1) == 19.3
        assert round(100*checks['weighted_detailed_air']/checks['weighted_detailed_trips'],1) == 14.7
    checks['usable16plus'] = len(d)
    return d, dict(checks)
