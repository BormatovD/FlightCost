"""Freeze only workbook inputs from two completed local pickbase runs.

Each private input contains [selected_index, job.result]. Do not commit the
inputs. The article already stores the annual model outputs in out/case.json.
"""
import json
from pathlib import Path
import sys

OUT = Path(__file__).parent / "out"


def subset(source, fields):
    return {k: source[k] for k in fields.split()}


def extract(source):
    case = json.loads((OUT / 'case.json').read_text())
    first, second = [json.loads((source / name).read_text()) for name in ('market.json', 'strict.json')]
    assert first[0] == 1 and second[0] == 0
    one, two = first[1], second[1]
    assert one['rows'][0] == two['rows'][0]
    assert one['excluded'] == two['excluded']
    assert two['as_of'] == one['as_of'] == case['date']
    assert two['version'] == one['version'] == case['version']
    assert not one['approximate'] and not two['approximate']
    assert not two['config']['initial']
    assert {**one['config'], 'initial': {}} == two['config']
    result = dict(config=two['config'], progress=subset(two['progress'], 'done total'),
                  conservative=two['conservative'], inputs={}, plans={}, alternatives=[],
                  excluded={})
    lease = two['leaseSources']['A320']
    result['leaseSources'] = {'A320': dict(currency=lease['currency'], midpoint=lease['midpoint'],
        fx=subset(lease['fx'], 'rate'), sources=[subset(s, 'publisher month variant currency low high source')
                                               for s in lease['sources']])}
    for item in two['excluded']:
        assert item['ac'] == 'A320'
        result['excluded'].setdefault(item['why'], []).append(item['key'])
    result['excludedOrder'] = [item['key'] for item in two['excluded']]
    for alt in two['rows'][1:]:
        result['alternatives'].append(dict(subset(alt, 'ac n f h lease v risk kind why stressV'),
                                           lines=list(alt['F'])))
    for key, (index, run) in [('economic', second), ('market', first)]:
        row = run['rows'][index]
        model = case[key]
        for field in ('f','h','v','stressV','lease'):
            assert abs(model[field] - row[field]) < 0.0001
        assert row['v'] == row['checkV']
        props = subset(row, 'ac n seats leaseSrc kind risk')
        result['plans'][key] = dict(props, created=run['created'])
        for line in row['lines']:
            code = line['k']
            assert line['v'] == line['checkV']
            assert model['lines'][code] == {k:line[k] for k in model['lines'][code]}
            common = subset(line, 'key k checkConv via detourKm stressFares fares fareKinds estimated conv compKind compSrc marketSrc fareSrc')
            common['legs'] = [subset(leg,'origin destination block_h seats max_pax comp_week fixed_eur per_pax_eur parts')
                              for leg in line['legs']]
            assert result['inputs'].setdefault(code, common) == common
    return result


if __name__ == '__main__':
    data = extract(Path(sys.argv[1]))
    (OUT / 'workbook.json').write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n')
