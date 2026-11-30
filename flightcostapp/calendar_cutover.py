"""Приёмка согласованного пакета со сменой тарифных редакций EDDB и ESSA."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

from .store import Fact, Store


SOURCE = 'airport_charges_tier1'
DOMAIN = 'airport_charge'
EDDB_KEYS = {'EDDB/noise_program/5c4bb657', 'EDDB/noise_program/c0c4316b'}
ESSA_OLD = 'ESSA/security_state/b3eca1f1'
ESSA_NEW = {'ESSA/security_state/3598da11', 'ESSA/security_state/f22ac7ac',
            'ESSA/security_state/e293f728'}
ENDS = {**dict.fromkeys(EDDB_KEYS, '2027-01-01'), ESSA_OLD: '2027-03-01'}
YEARS = ('2027-01-01', '2028-01-01', '2029-01-01')
SCHEDULE = {(key, day) for key in EDDB_KEYS for day in YEARS} | {
    (key, '2027-03-01') for key in ESSA_NEW}
VERDICT = 'Согласованный пакет со сменой редакций EDDB и ESSA'


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _history(store):
    return {row['id']: dict(row) for row in store.db.execute(
        'SELECT * FROM facts WHERE domain=? ORDER BY id', (DOMAIN,))}


def _verify_scope(plan):
    old = plan['prior']
    _require(set(old) == set(ENDS), 'unexpected prior keys in EDDB/ESSA plan')
    _require(all(row['key'] == key and row['domain'] == DOMAIN and row['source_id'] == SOURCE
                 and row['valid_to'] is None for key, row in old.items()), 'unexpected prior identity')
    new = {(fact['key'], fact['valid_from']): fact for fact in plan['facts']}
    _require(len(plan['facts']) == len(new) and SCHEDULE <= new.keys(), 'unexpected successor schedule')
    _require({key for key in new if key[0] in EDDB_KEYS or key[0].startswith('ESSA/')} == SCHEDULE,
             'unexpected additional calendar fact')
    _require(all(fact['domain'] == DOMAIN and fact['source_id'] == SOURCE for fact in new.values()),
             'unexpected successor source or domain')
    return old, new


def _verify_successors(history, expected):
    successors = {(row['key'], row['valid_from']): row for row in history}
    for identity, fact in expected.items():
        key, day = identity
        row = successors.get(identity)
        end = YEARS[YEARS.index(day) + 1] if key in EDDB_KEYS and day != YEARS[-1] else fact['valid_to']
        wanted = fact | {'valid_to': end}
        _require(row is not None and all(row[field] == value for field, value in wanted.items()),
                 f'unexpected final successor {key} at {day}')


def accept_calendar(store, proposal_id, payload_sha256, plan, *, dry_run=False):
    """Проверить одобренный payload, цены, три границы и полный diff истории."""
    old, expected = _verify_scope(plan)
    store.db.execute('BEGIN IMMEDIATE')
    try:
        proposal = store.db.execute('SELECT * FROM proposals WHERE id=?', (proposal_id,)).fetchone()
        _require(proposal is not None and proposal['source_id'] == SOURCE,
                 f'expected airport tariff proposal #{proposal_id}')
        _require(sha256(proposal['payload'].encode()).hexdigest() == payload_sha256,
                 f'payload fingerprint changed for proposal #{proposal_id}')
        before = _history(store)
        if proposal['status'] == 'accepted' and proposal['verdict'] == VERDICT:
            _require(all(before.get(row['id']) == row | {'valid_to': ENDS[key]}
                         for key, row in old.items()), 'a previously closed fact has changed')
            _verify_successors(before.values(), expected)
            store.db.rollback()
            return {'status': 'already_accepted', 'proposal': proposal_id, 'closed': ENDS}
        _require(proposal['status'] == 'pending', f'proposal #{proposal_id} is not pending')
        current_hash = sha256(json.dumps(before, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        _require(current_hash == plan['old_history_sha256'], 'airport tariff history changed after preflight')
        _require(all(before.get(row['id']) == row for row in old.values()),
                 'old EDDB/ESSA interval, rate, artifact or provenance changed')
        payload = json.loads(proposal['payload'])
        document_facts = [Fact(**f) for f in payload['facts']]
        target = [f for f in document_facts if (f.key, f.valid_from) in expected]
        _require(len(target) == len(expected) and {(f.key, f.valid_from): asdict(f) for f in target} == expected,
                 'pending proposal does not contain the exact approved successors')

        # Обычная apply-ветвь снимает по префиксу с as_of=None. Такой план
        # запрещаем здесь, чтобы историческая запись не закрылась в дате начала.
        retire = payload.get('retire') or {}
        prefixes = tuple(f'{value}/' for value in retire.get('prefixes', ()))
        keep = {f.key for f in document_facts}
        _require(not any(r['valid_to'] is None and r['source_id'] == SOURCE and
                         r['key'].startswith(prefixes) and r['key'] not in keep for r in before.values()),
                 'proposal requests unrelated retirement; use a separate calendar proposal')

        # Запись тех же ключей с новыми суммами закрывает EDDB штатно.
        # ESSA меняет условия, поэтому её прежний ключ закрывается точно.
        ordered = sorted(document_facts, key=lambda f: (f.domain, f.key, f.valid_from))
        store.commit_facts(ordered, commit=False)
        closed = store.db.execute(
            'UPDATE facts SET valid_to=? WHERE id=? AND domain=? AND key=? AND valid_to IS NULL',
            (ENDS[ESSA_OLD], old[ESSA_OLD]['id'], DOMAIN, ESSA_OLD))
        _require(closed.rowcount == 1, 'expected one exact open ESSA fact')
        after = _history(store)
        want_old = before | {r['id']: r | {'valid_to': ENDS[key]} for key, r in old.items()}
        _require(all(after.get(row_id) == fact for row_id, fact in want_old.items()),
                 'changes beyond the three approved historical intervals')
        added = [after[row_id] for row_id in after.keys() - before.keys()]
        _require(len(added) == len(expected), 'unexpected number of newly inserted facts')
        _verify_successors(added, expected)

        receipt = {'status': 'dry-run' if dry_run else 'accepted', 'proposal': proposal_id,
                   'closed': ENDS, 'added': len(added), 'old_rows_unchanged': len(before) - len(old),
                   'payload_sha256': payload_sha256}
        if dry_run:
            store.db.rollback()
            return receipt
        updated = store.db.execute('UPDATE proposals SET status=?,verdict=? WHERE id=? AND status=?',
                                   ('accepted', VERDICT, proposal_id, 'pending'))
        _require(updated.rowcount == 1, f'proposal #{proposal_id} changed during acceptance')
        store.mark_source(SOURCE, status='ok', changed=True,
                          message=f'принято #{proposal_id}: календарь EDDB и ESSA', commit=False)
        store.db.commit()
        return receipt
    except BaseException:
        store.db.rollback()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--proposal', type=int, required=True)
    parser.add_argument('--payload-sha256', required=True)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    _require(args.db.is_file(), f'expected an existing database: {args.db}')
    plan = json.loads(args.plan.read_text(encoding='utf-8'))
    store = Store(args.db)
    try:
        receipt = accept_calendar(store, args.proposal, args.payload_sha256, plan, dry_run=args.dry_run)
    finally:
        store.db.close()
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
