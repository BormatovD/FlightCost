"""Extract model outputs only. Run with the directory of the 26 December FRA experiment."""
import json
import sys
from pathlib import Path
from math import isclose

src = Path(sys.argv[1])
raw = json.loads((src / 'frequency_test.json').read_text())
run = json.loads((src / 'strict.json').read_text())
a, b = raw['market'], raw['control']
cfg = run['config']
assert run['as_of'] == '2026-12-26' and run['progress']['markets'] == 468
assert [cfg[k] for k in ('hours','reserve','conv','lf','share','min','maxFreq','evidence')] == [4000,10,1.25,90,15,3,14,'strict']
assert b['F'] == run['rows'][0]['F'] and isclose(b['v'],run['rows'][0]['v'])
assert a['n'] == b['n'] == 3 and a['f'] == b['f'] == 66 and a['lease'] == b['lease']
assert a['seats'] == b['seats'] == 170 and len(a['F']) == 20
assert {k:b['F'][k]-f for k,f in a['F'].items() if b['F'][k]!=f} == {'FRA-HAJ':-1,'FRA-BRU':1}
fields = ('f','h','v','stressV','pax','marketPax','comp','risk')
def snapshot(plan):
    lines = {l['k']:{k:l[k] for k in fields} for l in plan['lines']}
    for k in ('v','stressV'):
        assert abs(sum(l[k] for l in lines.values()) - plan['lease']*36 - plan[k]) < .01
    return dict(lines=lines, **{k:plan[k] for k in ('v','stressV','h','f','lease')})
assert sum('sparse' in l['fareKinds'] for l in b['lines']) == 17
data = dict(date=run['as_of'], version=run['version'], market=snapshot(a), economic=snapshot(b))
target=Path(__file__).parent / 'out' / 'case.json'
target.write_text(json.dumps(data,indent=2,sort_keys=True)+'\n')
