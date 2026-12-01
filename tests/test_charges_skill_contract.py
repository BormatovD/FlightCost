"""0066: инструктаж тарифного агента проверяется до API-вызова."""
import json
import tempfile
import unittest
from dataclasses import fields
from pathlib import Path
from unittest import mock
from flightcostapp import agent_run, refresh
from flightcostapp.charges import Rule, self_check, CONDITION_KEYS, DOMAINS
from flightcostapp.parsers import airport_charges
from flightcostapp.parsers.airport_charges import RECORD_FIELDS
from flightcostapp.tariff_sources import SourceDocument


class ChargesSkillContract(unittest.TestCase):
    def test_charges_includes_new_contract(self):
        task = agent_run._task_text('charges', 'TEST TASK')
        for phrase in ('TEST TASK', '"base": "per_mass"', '"mass_basis": "mlw"',
                       '"rate_unit": "1000lb"', 'round_mass',
                       'permitted/non-permitted', 'rules: []'):
            self.assertIn(phrase, task)

    def test_unrelated_jobs_unchanged(self):
        text = agent_run._task_text('prices', 'TEST PRICES')
        self.assertIn('TEST PRICES', text)
        self.assertNotIn('permitted/non-permitted', text)

    def test_mass_rule_is_valid(self):
        r = Rule(code='landing', base='per_mass', mass_basis='mlw',
                 rate_unit='1000lb', rate=8.65, events='landing', currency='USD')
        self.assertEqual(self_check([r]), [])

    def test_legacy_rule_is_valid(self):
        r = Rule(code='landing', base='per_tonne_mtow', rate=8.65, events='landing')
        self.assertEqual(self_check([r]), [])

    def test_generated_schema_describes_owning_definitions(self):
        schema = agent_run.charges_schema()
        for field in fields(Rule):
            if field.init:
                self.assertIn(f'- {field.name}:', schema)
        for field in RECORD_FIELDS:
            self.assertIn(field, schema)
        for key in CONDITION_KEYS:
            self.assertIn(f'- {key}:', schema)
            domain = DOMAINS[key]
            if isinstance(domain, set):
                for value in domain:
                    self.assertIn(json.dumps(value, ensure_ascii=False), schema)
        self.assertIn('evidence', schema)
        self.assertIn('"code": "landing", "when": {}', schema)
        self.assertNotIn('rule_index', schema)
        self.assertIn('quote, where, confidence не входят в Rule', schema)
        required = next(line for line in schema.splitlines() if line.startswith('Обязательный верхний уровень'))
        self.assertNotIn('map_node', required)
        self.assertIn('По умолчанию используется узел источника из реестра.', schema)


class ChargesPreflight(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.runner = agent_run.Runner(self.home)
        self.say = mock.patch.object(self.runner, 'say').start()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(agent_run, 'pick_charges', return_value=(
            'TEST', {'city': 'Test', 'url': 'https://example.test/tariff.pdf'}, 'test')).start()
        self.source = 'https://example.test/tariff.pdf'
        self.quote = 'The rates apply from 1 January 2026.'
        document = self.home / 'source.html'
        document.write_text(self.quote)
        mock.patch('flightcostapp.tariff_sources.SourceCache.get', return_value=SourceDocument(
            self.source, 'a' * 64, document, self.quote)).start()
        self.budget = mock.patch.object(self.runner, 'budget_ok', return_value=True).start()
        self.valid = {'icao': 'TEST', 'valid_from': '2026-01-01', 'source': 'Test tariff',
                      'source_url': self.source, 'map_node': 'charges.TEST',
                      'rules': [{'code': 'landing', 'base': 'per_mass', 'mass_basis': 'mlw',
                                 'rate_unit': '1000lb', 'rate': 8.65, 'events': 'landing',
                                 'source_note': 'section 1',
                                 'date_evidence': {'date': '2026-01-01', 'url': self.source,
                                                   'where': 'section 1', 'quote': self.quote}}]}

    def normalized(self):
        expected = json.loads(json.dumps(self.valid))
        rule = expected['rules'][0]
        rule.update(source_url=self.source, valid_from='2026-01-01')
        rule['date_evidence']['sha256'] = 'a' * 64
        return expected

    def execute_drafts(self, drafts):
        calls = []

        def execute(job, ws, task, model, **kwargs):
            calls.append((ws, task, kwargs))
            value = drafts[min(len(calls) - 1, len(drafts) - 1)]
            if isinstance(value, Exception):
                raise value
            if value is None:
                (ws / 'out' / 'TEST-2026.json').unlink()
                return {'status': 'error', 'costUsd': 0.05}
            (ws / 'out' / 'TEST-2026.json').write_text(
                json.dumps(value) if isinstance(value, dict) else value, 'utf-8')
            return {'status': 'ok', 'costUsd': 0.05}

        with mock.patch.object(self.runner, 'exec', side_effect=execute) as run:
            result = self.runner.charges_one(only='TEST')
        return result, calls, run

    def invalid(self):
        doc = json.loads(json.dumps(self.valid))
        doc['rules'][0]['quote'] = 'landing fee'
        return doc

    def test_invalid_rule_gets_one_same_workspace_repair_with_exact_error(self):
        result, calls, run = self.execute_drafts([self.invalid(), self.valid])
        self.assertEqual(result, 1)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(calls[0][0], calls[1][0])
        self.assertEqual(calls[1][2], {'attempt': 'correction'})
        checks = json.loads((calls[0][0] / 'validation.json').read_text())
        self.assertIn(checks[0]['error'], calls[1][1])
        self.assertIn("unexpected keyword argument 'quote'", checks[0]['error'])
        self.assertTrue(checks[1]['accepted'])
        self.assertEqual(self.runner.charges_state()['TEST']['status'], 'draft')
        exported = json.loads((self.runner.out / 'charges-TEST-2026.json').read_text())
        self.assertEqual(exported, self.normalized())
        self.assertTrue((calls[0][0] / 'rejected-original.json').exists())
        self.assertIn('стоимость 0.10 USD', self.say.call_args.args[0])

    def test_persistent_failure_remains_rejected_and_retry_is_bounded(self):
        result, calls, run = self.execute_drafts([self.invalid()])
        self.assertEqual(result, 0)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(self.runner.charges_state()['TEST']['status'], 'rejected')
        self.assertTrue((self.runner.out / 'charges-TEST-2026.json').exists())
        self.assertIn('ОТКЛОНЁННЫЙ', self.say.call_args.args[0])
        self.assertEqual(self.say.call_args.args[1], 'warn')
        result, _, run = self.execute_drafts([self.invalid()])
        self.assertEqual(run.call_count, 2)
        self.assertEqual(self.runner.charges_state()['TEST']['status'], 'not_found')

    def test_valid_draft_needs_no_correction(self):
        result, _, run = self.execute_drafts([self.valid])
        self.assertEqual(result, 1)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(self.budget.call_count, 1)

    def test_registry_node_allows_draft_without_map_node(self):
        self.valid.pop('map_node')
        result, _, run = self.execute_drafts([self.valid])
        self.assertEqual(result, 1)
        self.assertEqual(run.call_count, 1)
        exported = json.loads((self.runner.out / 'charges-TEST-2026.json').read_text())
        self.assertEqual(exported, self.normalized())

    def test_validation_uses_configured_node_and_respects_draft_override(self):
        path = self.home / 'draft.json'
        registry = {'sources': {'airport_charges_tier1': {'node': 'changed.registry.node'}}}
        parse = airport_charges.parse
        parsed = []

        def capture_facts(blob, ctx):
            facts = parse(blob, ctx)
            parsed.extend(facts)
            return facts

        for override in (None, 'charges.TEST'):
            with self.subTest(override=override):
                parsed.clear()
                doc = self.valid.copy()
                doc.pop('map_node')
                if override:
                    doc['map_node'] = override
                path.write_text(json.dumps(doc), 'utf-8')
                with mock.patch.object(refresh, 'load_registry', return_value=registry), \
                        mock.patch.object(airport_charges, 'parse', side_effect=capture_facts):
                    self.assertEqual(agent_run.validate_charges_draft(path, 'TEST'), 1)
                self.assertEqual([fact.node for fact in parsed], [override or 'changed.registry.node'])

    def test_missing_date_is_rejected_even_with_registry_node(self):
        self.valid.pop('map_node')
        self.valid.pop('valid_from')
        result, calls, run = self.execute_drafts([self.valid])
        self.assertEqual(result, 0)
        self.assertEqual(run.call_count, 2)
        checks = json.loads((calls[0][0] / 'validation.json').read_text())
        for check in checks:
            self.assertIn('valid_from: нужна подтверждённая дата', check['error'])
        state = self.runner.charges_state()['TEST']
        self.assertEqual(state['status'], 'not_found')
        self.assertEqual(state['reason'], 'needs_effective_date')

    def test_explicit_report_without_date_does_not_repeat_the_paid_search(self):
        self.valid.update(valid_from=None, rules=[], report_reason='date_unconfirmed')
        result, calls, run = self.execute_drafts([self.valid])
        self.assertEqual((result, run.call_count), (0, 1))
        checks = json.loads((calls[0][0] / 'validation.json').read_text())
        self.assertEqual(checks[0]['reason'], 'needs_effective_date')
        self.assertEqual(self.runner.charges_state()['TEST']['reason'], 'needs_effective_date')

    def test_exhausted_budget_exports_rejection_without_second_call(self):
        self.budget.side_effect = [True, False]
        result, _, run = self.execute_drafts([self.invalid()])
        self.assertEqual(result, 0)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(self.runner.charges_state()['TEST']['status'], 'rejected')
        self.assertIn('в местном лимите агента не хватает суммы', self.say.call_args.args[0])

    def test_empty_rules_is_not_a_successful_draft(self):
        self.valid['rules'] = []
        result, _, run = self.execute_drafts([self.valid])
        self.assertEqual(result, 0)
        self.assertEqual(run.call_count, 2)
        self.assertNotEqual(self.runner.charges_state()['TEST']['status'], 'draft')
        self.assertIn('тарифных правил 0', self.say.call_args.args[0])

    def test_malformed_json_gets_a_correction(self):
        result, _, run = self.execute_drafts(['{broken', self.valid])
        self.assertEqual(result, 1)
        self.assertEqual(run.call_count, 2)

    def test_failed_correction_keeps_rejected_draft_visible(self):
        result, _, run = self.execute_drafts([self.invalid(), RuntimeError('correction failed')])
        self.assertEqual(result, 0)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(self.runner.charges_state()['TEST']['status'], 'rejected')
        self.assertIn('correction failed', self.say.call_args.args[0])
        self.assertTrue((self.runner.out / 'charges-TEST-2026.json').exists())

    def test_deleted_correction_exports_original_as_rejected(self):
        result, _, run = self.execute_drafts([self.invalid(), None])
        self.assertEqual(result, 0)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(self.runner.charges_state()['TEST']['status'], 'rejected')
        exported = json.loads((self.runner.out / 'charges-TEST-2026.json').read_text())
        self.assertEqual(exported, self.invalid())

    def test_stopped_agent_does_not_attempt_a_correction(self):
        def execute(job, ws, task, model):
            (ws / 'out' / 'TEST-2026.json').write_text(json.dumps(self.invalid()))
            self.runner.stop = True
            return {'status': 'ok', 'costUsd': None}

        with mock.patch.object(self.runner, 'exec', side_effect=execute) as run:
            self.assertEqual(self.runner.charges_one(only='TEST'), 0)
        self.assertEqual(run.call_count, 1)
        self.assertIn('полная стоимость неизвестна', self.say.call_args.args[0])

    def test_same_workspace_attempts_preserve_both_costs(self):
        ws = self.runner.workspace('charges', 'TEST')
        responses = [mock.Mock(stdout=json.dumps({'status': 'ok', 'costUsd': cost}), stderr='')
                     for cost in (0.03, 0.04)]
        with mock.patch.object(agent_run, '_api_key', return_value='sk-test'), \
                mock.patch.object(agent_run.subprocess, 'run', side_effect=responses):
            self.runner.exec('charges', ws, 'first')
            self.runner.exec('charges', ws, 'repair', attempt='correction')
        ledger = [json.loads(line) for line in self.runner.ledger.read_text().splitlines()]
        self.assertEqual(len(ledger), 2)
        self.assertNotEqual(ledger[0]['run'], ledger[1]['run'])
        self.assertAlmostEqual(agent_run.month_spent(self.runner.ledger), 0.07)
        self.assertTrue((ws / 'result.json').exists())
        self.assertTrue((ws / 'result-correction.json').exists())
