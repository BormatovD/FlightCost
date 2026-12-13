"""Evidence filters, frequency fallback and local observer import."""
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flightcostapp import market_fare, netfares, netfrequency, network, pickbase, pickcache, picksolve, prepare_fares
from flightcostapp.store import Fact, Store
from tests.test_pickbase import fixture, FLEET, INPUTS


class Evidence(unittest.TestCase):
    def test_config(self):
        self.assertEqual(pickbase.config('{}')['evidence'], 'all')
        self.assertEqual(pickbase.config('{"estimated":false}')['evidence'], 'strict')
        self.assertTrue(pickbase.config('{"evidence":"observed"}')['noFormulaFares'])
        for bad in ['{"evidence":"other"}', '{"evidence":"observed","model":true}']:
            with self.assertRaises(ValueError):
                pickbase.config(bad)

    def test_frequency_dates_are_not_the_calculation_date(self):
        s = Store(':memory:')
        self.addCleanup(s.db.close)
        s.commit_facts([Fact('observed', f'frequency/EDDF-EHAM/{day}', day, value=2)
                        for day in ['2026-09-08','2026-11-03','2027-01-01']])
        profiles = netfrequency.profiles(s, [('FRA','AMS','EDDF','EHAM')], '2026-12-12')
        kind, src = netfrequency.apply(fixture('AMS'), profiles)
        self.assertEqual(kind, 'observed')
        self.assertIn('57 дн.', src)
        self.assertIn('2026-09-08…2026-11-03', src)

    def test_history_window(self):
        months = [f'2025-{m:02}' for m in range(1,13)]
        data = dict(src='T-100: test', pax_month=5000, market={'flights_month': 200}, months=months)

        def get(day='2026-12-12', **kw):
            with patch.object(network, 'observed_frequency', return_value=({}, 57)), patch.object(
                    netfrequency.traffic, 'published', return_value=dict(data, **kw)):
                return netfrequency.profiles(None, [('FRA','AMS','EDDF','EHAM')], day)['FRA-AMS']

        self.assertAlmostEqual(get()['weekly'], 100/network.WEEKS_PER_MONTH)
        self.assertIn('T-100', get()['history'])
        self.assertFalse(get(city=True)['airport'])
        for x in [get('2025-12-20'), get('2028-01-01'), get(months=months[1:]),
                  get(months=['2024-12']+months[1:]), get(market={}), get(city=True)]:
            self.assertNotIn('weekly', x)

    def test_history_fills_only_missing_sides(self):
        p = fixture('AMS')
        profile = {p.key: dict(weekly=20, history='2025', window=57)}
        self.assertEqual(netfrequency.apply(p, profile)[0], 'observed')
        p.legs[0].comp_week = None
        self.assertEqual(netfrequency.apply(p, {})[0], 'partial')
        self.assertEqual(netfrequency.apply(p, profile)[0], 'historical')
        self.assertEqual([x.comp_week for x in p.legs], [20, 14])
        for leg in p.legs:
            leg.comp_week = None
        self.assertEqual(netfrequency.apply(p, {})[0], 'missing')

    def test_filter_and_competition(self):
        p = fixture('AMS', 200)
        for leg in p.legs:
            leg.comp_week = None
        blob = pickcache.pack(p, FLEET)
        def run(mode, history=True, airport=True, fares=None):
            cfg = pickbase.config(json.dumps(dict(evidence=mode, maxFreq=3, conv=1.25)))
            cfg.update(ac="A320", base="FRA")
            profile = dict(airport=airport)
            if history:
                profile.update(weekly=150, history='T-100')
            arg = dict(INPUTS, profiles=fares or {}, frequencies={p.key:profile}, unverified={'AMS'})
            return picksolve.solve('A320',[blob],cfg,arg)[0]
        self.assertFalse(run('strict'))
        self.assertFalse(run('observed', airport=False))
        self.assertFalse(run('observed', fares={'FRA-AMS':dict(price=160, kind='paired', src='test', spread=0)}))
        selected = run('observed')[0]['lines'][0]
        unknown = run('all', False)[0]['lines'][0]
        self.assertLess(selected['pax'], unknown['pax'])
        self.assertEqual(selected['compKind'],'historical')
        self.assertIsNone(unknown['comp'])
        self.assertIsNone(pickcache.unpack(blob)[0].legs[0].comp_week)


class Observer(unittest.TestCase):
    day = '2026-12-12'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.csv = self.path / 'test.csv.gz'
        self.db = self.path / 'source.db'
        self.dest = self.path / 'trial.db'
        self.s = Store(self.db)
        self.addCleanup(self.s.db.close)
        self.s.commit_facts([
            Fact('airport','FRA','2020-01-01',value_text='50,8|EDDF|'),
            Fact('airport','DEL','2020-01-01',value_text='28,77|VIDP|'),
            Fact('fx','USD','2026-12-01',value=1.25,source_id='fx_rates'),
            Fact('fx','USD','2026-12-12',value=2,source_id='fx_rates')])
        with gzip.open(self.csv, 'wt') as f:
            f.write('origin_airport,destination_airport,departure_date,checked_date,price_usd\n')
            for n in range(1,6):
                f.write(f'FRA,DEL,2027-01-0{n},2026-12-10,{500+10*n}\n')
            f.write('FRA,DEL,2027-01-01,2026-12-10,800\nDEL,FRA,2027-01-02,2026-12-10,500\n'
                    'FRA,DEL,2027-01-06,2026-12-14,400\nXXX,DEL,2027-01-01,2026-12-10,500\n')

    def test_snapshot_and_fx(self):
        report = prepare_fares.build(self.db, self.csv, self.dest, self.day)
        self.assertFalse(self.s.current('market_fare', self.day))
        self.assertEqual(report['counts']['thin_bands'], 1)
        self.assertEqual(report['counts']['invalid_or_future'], 1)
        self.assertEqual(report['counts']['unmapped_or_same'], 1)
        self.assertEqual(report['counts']['annual_summaries_written'], 1)
        with self.assertRaises(FileExistsError):
            prepare_fares.build(self.db, self.csv, self.dest, self.day)
        s = Store(self.dest)
        self.addCleanup(s.db.close)
        prices = netfares.profiles(s,[('FRA','DEL','EDDF','VIDP')],self.day)
        self.assertEqual(prices['FRA-DEL']['price'], 530/1.25)
        self.assertEqual(prices['DEL-FRA']['kind'], 'paired')
        self.assertEqual(prepare_fares.prepare(s,self.csv,self.day)['counts']['added_minima'], 0)
        with s.db:
            s.db.execute('DELETE FROM observations')
        self.assertEqual(netfares.profiles(s, [('FRA','DEL','EDDF','VIDP')], self.day), prices)

    def test_release_preserves_annual_quote_and_rejects_stale_summary(self):
        direction = 'EDDF-VIDP'
        route = ('FRA', 'DEL', 'EDDF', 'VIDP')
        for band, months, base in [('d15_30', (1, 4), 400), ('d61_120', (4, 7), 600)]:
            key = f'{direction}/{band}/direct'
            self.s.commit_facts([Fact('market_fare', key, self.day, 'EUR', base+4.5,
                                      '{"n_days": 20, "daily_min": true}', source_id='market_fare')])
            self.s.add_observations([
                dict(kind=market_fare.KIND, key=key, unit='EUR', value=base+i,
                     observed_at=f'2027-{month:02}-{i+1:02}', note=f'2026-12-{i%3+1:02}')
                for month in months for i in range(10)])
        legacy = Fact('market_fare', 'VIDP-EDDF/d15_30/direct', self.day, 'EUR', 510,
                      '{"n_days": 10}', source_id='market_fare')
        self.s.commit_facts([legacy])
        original = netfares.profiles(self.s, [route], self.day)
        self.assertEqual(original['FRA-DEL']['kind'], 'market')
        self.assertIn('30 дат · сборов 3 (2026-12-01…2026-12-03) · кварталов 3', original['FRA-DEL']['src'])

        report = prepare_fares.build_release(self.db, self.dest, self.day)
        self.assertEqual(report['facts'], 3)
        self.assertEqual(report['annual_summaries_written'], 1)
        self.assertNotIn(netfares.ANNUAL, self.s.get('market_fare', f'{direction}/d15_30/direct', self.day)['value_text'])
        with self.assertRaises(FileExistsError):
            prepare_fares.build_release(self.db, self.dest, self.day)

        release = Store(self.dest)
        self.addCleanup(release.db.close)
        self.assertEqual(release.db.execute('SELECT count(*) FROM observations').fetchone()[0], 0)
        self.assertEqual(netfares.profiles(release, [route], self.day), original)
        release.commit_facts([Fact('market_fare', f'{direction}/d61_120/direct', '2026-12-13', 'EUR', 700,
                                  '{"n_days": 20}', source_id='market_fare')])
        changed = netfares.profiles(release, [route], '2026-12-13')['FRA-DEL']
        self.assertEqual(changed['kind'], 'sparse')
        self.assertIn('сборов 0', changed['src'])
        self.assertEqual(changed['price'], (404.5+700)/2)

    def test_release_refuses_future_and_duplicate_active_facts(self):
        key = 'EDDF-VIDP/d15_30/direct'
        self.s.commit_facts([Fact('market_fare', key, '2026-12-13', 'EUR', 510,
                                  '{"n_days": 10}', source_id='market_fare')])
        with self.assertRaisesRegex(ValueError, 'after the release date'):
            prepare_fares.build_release(self.db, self.dest, self.day)
        self.assertFalse(self.dest.exists())
        # A backdated write can leave two rows with open validity intervals.
        self.s.commit_facts([Fact('market_fare', key, self.day, 'EUR', 500,
                                  '{"n_days": 10}', source_id='market_fare')])
        with self.assertRaisesRegex(ValueError, 'Duplicate active'):
            prepare_fares.build_release(self.db, self.dest, '2026-12-13')
        self.assertFalse(self.dest.exists())

    def test_reaggregation_keeps_one_minimum_per_day(self):
        self.s.add_observations([dict(kind=market_fare.KIND,key='EDDF-VIDP/d15_30/direct',
                                      observed_at='2027-01-01',note='2026-12-09',value=600,unit='EUR')])
        prepare_fares.prepare(self.s,self.csv,self.day)
        facts, _ = market_fare.aggregate(self.s, as_of=self.day)
        self.assertEqual(len(facts), 1)
        self.assertEqual(facts[0].value, 530/1.25)
        self.assertEqual(json.loads(facts[0].value_text)['n_days'], 5)
        self.assertTrue(json.loads(facts[0].value_text)['daily_min'])

    def test_missing_rate_does_not_publish(self):
        with patch.object(prepare_fares.fx, '_best', return_value=(None,'test')):
            with self.assertRaises(ValueError):
                prepare_fares.build(self.db,self.csv,self.dest,self.day)
        self.assertFalse(self.dest.exists())
