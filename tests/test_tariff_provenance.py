from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pypdf import PdfReader, PdfWriter

from flightcostapp import tariff_provenance
from flightcostapp.agent_run import pick_charges, validate_charges_draft
from flightcostapp.parsers import airport_charges
from flightcostapp.tariff_provenance import EvidenceNeeded, Provenance, source_plan
from flightcostapp.tariff_sources import MAX_AGE, SourceCache


RATE = 'https://airport.example/tariffs.html'
DECISION = 'https://regulator.example/amendment.html'
FUTURE = 'https://regulator.example/circular.html'
OTHER = 'https://municipality.example/tariff.html'
JAN = '2026-01-01'
FEB = '2026-02-01'
NEXT = '2027-01-01'
JAN_QUOTE = 'Forskriften trer i kraft 1. januar 2026.'
FEB_QUOTE = 'Fra 1. februar 2026 skal satsen for passasjeravgiften være NOK 99.'
NEXT_QUOTE = 'The security charge will apply from 1. January 2027.'


class TariffProvenanceTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        self.todo = {'airports': {'ENBR': {'url': RATE}, 'ENBO': {'url': RATE + '#page=3'},
                                  'EFHK': {'url': OTHER}}}
        self.supplements = {RATE: [DECISION, FUTURE]}
        self.bodies = {
            RATE: '<h1>Airport charges</h1><p>Passenger charge 99 NOK</p>',
            DECISION: f'<p>{JAN_QUOTE}</p><p>{FEB_QUOTE}</p><p>Published from 1 March 2026.</p>',
            FUTURE: f'<p>{NEXT_QUOTE}</p>',
            OTHER: '<p>Applicable from 1.1.2026.</p>',
        }
        self.calls = []
        self.now = 100_000

        def fetch(url, hosts, destination):
            self.calls.append(url)
            destination.write_bytes(self.bodies[url].encode())
            return url

        self.cache = SourceCache(self.directory / 'cache', fetch=fetch, now=lambda: self.now)

    def workspace(self, icao, name=None, row=None):
        ws = self.directory / (name or icao)
        for folder in ('in', 'out'):
            (ws / folder).mkdir(parents=True)
        plan = source_plan(self.todo, self.todo['airports'][icao] if row is None else row,
                           icao, self.supplements)
        process = Provenance(plan, self.cache, self.directory / 'shared', ws)
        process.prepare()
        return ws, process

    @staticmethod
    def proof(day, url, quote):
        return {'date': day, 'url': url, 'where': '§ 2 or page 1', 'quote': quote}

    def learn(self, ws, process):
        network = {'passenger-feb': {'code': 'passenger', 'airports': ['ENBR', 'ENBO'],
                                     **self.proof(FEB, DECISION, FEB_QUOTE)},
                   'security-2027': {'code': 'security', 'airports': ['ENBR'],
                                     **self.proof(NEXT, FUTURE, NEXT_QUOTE)},
                   'invalid-publication': {'code': '*', 'airports': ['ENBR'],
                                           **self.proof('2026-03-01', DECISION,
                                                        'Published from 1 March 2026.')}}
        (ws / 'out' / 'network-dates.json').write_text(json.dumps({'records': network}))
        process.learn_network()

    @staticmethod
    def draft(icao, day=FEB, code='passenger', **evidence):
        return {'icao': icao, 'valid_from': day, 'source': 'Published tariff', 'source_url': RATE,
                'partial': True, 'rules': [{'code': code, 'base': 'per_departing_pax',
                                           'rate': 99, 'currency': 'NOK', 'events': 'takeoff',
                                           'source_url': RATE, 'source_note': 'p. 7', **evidence}]}

    def test_expiration_date_is_not_the_tariff_start(self):
        quote = "This tariff is valid until 1 January 2027."
        self.bodies[DECISION] = f"<p>{quote}</p>"
        ws, process = self.workspace("ENBR")
        path = ws / "out" / "draft.json"
        path.write_text(json.dumps(self.draft("ENBR", NEXT, date_evidence=self.proof(NEXT, DECISION, quote))))
        with self.assertRaises(EvidenceNeeded):
            validate_charges_draft(path, "ENBR", provenance=process)

    def test_shared_source_verified_once_and_normalized_per_article(self):
        ws, first = self.workspace('ENBR')
        self.assertEqual(first.plan.airports, ('ENBO', 'ENBR'))
        self.assertEqual(first.manifest['network_check'], 'requested')
        self.learn(ws, first)
        self.assertEqual(first.manifest['network_check'], 'ready')
        self.assertNotIn('invalid-publication', first.records)
        ws, second = self.workspace('ENBO')
        self.assertEqual(second.manifest['network_check'], 'ready')
        self.assertEqual(self.calls, [RATE, DECISION, FUTURE])

        path = ws / 'out' / 'ENBO-2026.json'
        path.write_text(json.dumps(self.draft('ENBO', date_ref='passenger-feb')))
        self.assertEqual(validate_charges_draft(path, 'ENBO', provenance=second), 1)
        rule = json.loads(path.read_text())['rules'][0]
        self.assertNotIn('date_ref', rule)
        self.assertEqual(rule['source_url'], RATE)
        self.assertEqual(rule['date_evidence']['url'], DECISION)
        self.assertRegex(rule['date_evidence']['sha256'], r'^[0-9a-f]{64}$')
        context = {'source_id': 'airport_charges_tier1', 'node': 'src_airport_tariff'}
        fact, = airport_charges.parse(path.read_bytes(), context)
        self.assertEqual((fact.valid_from, fact.value), (FEB, 99))
        self.assertIn(DECISION, fact.source_note)
        self.assertTrue(fact.note.endswith(RATE))
        self.assertFalse(context.get('parsed_prefixes'))

    def test_large_scanned_pdf_keeps_original_in_cache_and_exposes_only_selected_pages(self):
        url = 'https://airport.example/tariffs.pdf'
        output = BytesIO()
        writer = PdfWriter()
        for width in (100, 200, 300):
            writer.add_blank_page(width=width, height=400)
        writer.write(output)
        original = output.getvalue()
        digest = sha256(original).hexdigest()

        def fetch(url, hosts, destination):
            destination.write_bytes(original)
            return url

        cache = SourceCache(self.directory / 'pdf-cache', fetch=fetch)
        for page_selection in ([1, 3], None):
            with self.subTest(page_selection=page_selection):
                ws = self.directory / ('selected' if page_selection else 'no-selection')
                (ws / 'in').mkdir(parents=True)
                reference = {'airports': ['ENBR'], 'url': url}
                if page_selection:
                    reference['pdf_pages'] = page_selection
                registry = {'version': 1, 'sources': [reference]}
                plan = source_plan({}, {'url': url}, 'ENBR', {}, registry)
                process = Provenance(plan, cache, self.directory / 'shared', ws)
                with patch.object(tariff_provenance, 'MAX_BYTES', len(original) - 1):
                    process.prepare()

                manifest = json.loads((ws / 'in' / 'charge-sources.json').read_text())
                entry, = manifest['sources']
                self.assertEqual(entry['sha256'], digest)
                self.assertEqual(entry['bytes'], len(original))
                self.assertTrue(entry['original_cached'])
                self.assertNotIn('text', entry)
                self.assertEqual(list((ws / 'in').glob('*.txt')), [])
                cached = process.document(url)
                self.assertEqual((cached.sha256, cached.path.read_bytes()), (digest, original))
                if page_selection:
                    self.assertEqual(entry['pdf_pages'], page_selection)
                    self.assertEqual(manifest['source_registry'][0]['pdf_pages'], page_selection)
                    sample = ws / entry['file']
                    self.assertEqual(list((ws / 'in').glob('*.pdf')), [sample])
                    self.assertEqual([int(page.mediabox.width) for page in PdfReader(sample).pages],
                                     [100, 300])
                else:
                    self.assertNotIn('file', entry)
                    self.assertNotIn('pdf_pages', entry)
                    self.assertEqual(list((ws / 'in').glob('*.pdf')), [])

    def test_small_scanned_pdf_leaves_official_html_available_for_the_same_tariff(self):
        url = 'https://airport.example/tariffs.pdf'
        output = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=400)
        writer.write(output)
        original = output.getvalue()
        digest = sha256(original).hexdigest()

        def fetch(address, hosts, destination):
            self.calls.append(address)
            destination.write_bytes(original if address == url else self.bodies[address].encode())
            return address

        self.bodies[RATE] += f'<p>{FEB_QUOTE}</p>'
        with (patch.object(self.cache, 'fetch', side_effect=fetch),
              patch.object(self.cache, 'extract', wraps=self.cache.extract) as extract):
            _, scan_only = self.workspace('ENBR', 'scan', {'url': url})
            self.assertFalse(scan_only.has_prepared_text)
            ws, with_html = self.workspace('ENBR', 'with-html', {'url': url, 'date_sources': [RATE]})
            self.assertTrue(with_html.has_prepared_text)
            path = ws / 'out' / 'ENBR-2026.json'
            path.write_text(json.dumps(self.draft('ENBR', date_evidence=self.proof(FEB, RATE, FEB_QUOTE))))
            self.assertEqual(validate_charges_draft(path, 'ENBR', provenance=with_html), 1)

        scan, html = with_html.manifest['sources']
        self.assertTrue(scan['downloaded'])
        self.assertEqual(scan['sha256'], digest)
        self.assertEqual((ws / scan['file']).read_bytes(), original)
        self.assertEqual(scan['text_error'], 'В PDF нет извлекаемого текста')
        self.assertNotIn('text', scan)
        self.assertEqual(html['url'], RATE)
        self.assertIn('Passenger charge 99 NOK', (ws / html['text']).read_text('utf-8'))
        self.assertEqual(list((ws / 'in').glob('*.txt')), [ws / html['text']])
        self.assertEqual(self.calls, [url, RATE])
        self.assertEqual([call.args[0].suffix for call in extract.call_args_list], ['.pdf', '.html'])

    def test_network_proof_cannot_cross_article_airport_or_date(self):
        ws, process = self.workspace('ENBR')
        self.learn(ws, process)
        for icao, day, code, name in (
            ('ENBR', FEB, 'security', 'passenger-feb'),
            ('ENBO', NEXT, 'security', 'security-2027'),
            ('ENBR', JAN, 'passenger', 'passenger-feb'),
        ):
            with self.subTest(icao=icao, day=day, code=code), self.assertRaisesRegex(
                    EvidenceNeeded, 'статьи и ИКАО'):
                process.verify_draft(self.draft(icao, day, code, date_ref=name), icao)

    def test_new_source_bytes_invalidate_prior_network_dates(self):
        ws, process = self.workspace('ENBR')
        self.learn(ws, process)
        self.now += MAX_AGE
        self.bodies[DECISION] += '<p>Amended edition.</p>'
        _, refreshed = self.workspace('ENBO')
        self.assertNotEqual(refreshed.network_path, process.network_path)
        self.assertIsNone(refreshed.records)

    def test_explicit_empty_review_is_reused_and_can_be_supplemented(self):
        ws, process = self.workspace('ENBR')
        (ws / 'out' / 'network-dates.json').write_text('{"records": {}, "no_shared_date": true}')
        process.learn_network()
        _, second = self.workspace('ENBO')
        self.assertEqual(second.manifest['network_check'], 'ready')
        self.assertEqual(second.records, {})
        self.learn(ws, process)
        _, final = self.workspace('ENBO', name='follow-up')
        self.assertIn('passenger-feb', final.records)
        self.assertEqual(self.calls, [RATE, DECISION, FUTURE])

    def test_published_date_wrong_day_and_fabricated_quote_are_rejected(self):
        _, process = self.workspace('ENBR')
        for day, quote in (
            (JAN, 'Published from 1 January 2026. Applicable from 2 January 2026.'),
            ('2026-03-01', 'Published from 1 March 2026.'),
            (FEB, JAN_QUOTE),
            (JAN, 'This rate is valid from 1 January 2026.'),
        ):
            with self.subTest(quote=quote), self.assertRaises(EvidenceNeeded):
                process.verify_draft(self.draft('ENBR', day, date_evidence=self.proof(day, DECISION, quote)),
                                     'ENBR')

    def test_local_effective_date_clauses_are_verified_against_source(self):
        accepted = (
            (JAN, '本办法自2026年1月1日起施行。'),
            ('2026-04-16', 'Revised tariff w.e.f. 16.04.2026.'),
            (FEB, 'Les nouveaux tarifs sont applicables à compter du 1er février 2026.'),
        )
        publication = '本办法自2026年1月1日起施行。发布日期见封面。'
        self.bodies[DECISION] = ''.join(f'<p>{quote}</p>' for _, quote in accepted)
        self.bodies[DECISION] += f'<p>{publication}</p>'
        _, process = self.workspace('ENBR')

        for day, quote in accepted:
            with self.subTest(quote=quote):
                result = process.verify_draft(
                    self.draft('ENBR', day, date_evidence=self.proof(day, DECISION, quote)), 'ENBR')
                self.assertEqual(result['rules'][0]['date_evidence']['date'], day)

        with self.assertRaises(EvidenceNeeded):
            process.verify_draft(
                self.draft('ENBR', JAN, date_evidence=self.proof(JAN, DECISION, publication)), 'ENBR')

    def test_registry_preserves_todo_and_prefetches_only_exact_eligible_documents(self):
        registry_rate = 'https://registry.example/rates.pdf'
        registry_date = 'https://registry.example/effective.pdf'
        expired = 'https://registry.example/expired.pdf'
        prefix = 'https://registry.example/prefix.pdf'
        benchmark = 'https://registry.example/benchmark.pdf'
        candidate = 'https://registry.example/candidate.pdf'
        manual = 'https://registry.example/manual.pdf'
        exact = {'airports': ['ENBR'], 'prefetch': True, 'status': 'verified', 'role': 'tariff'}
        registry = {'version': 1, 'sources': [
            {**exact, 'url': registry_rate},
            {**exact, 'url': registry_date, 'role': 'effective_date'},
            {**exact, 'url': expired, 'valid_to': '2000-01-01'},
            {**exact, 'url': prefix, 'airports': [], 'prefixes': ['EN']},
            {**exact, 'url': benchmark, 'role': 'benchmark'},
            {**exact, 'url': candidate, 'status': 'unverified'},
            {**exact, 'url': manual, 'prefetch': False},
        ]}
        row = {**self.todo['airports']['ENBR'], 'date_sources': [OTHER]}
        plan = source_plan(self.todo, row, 'ENBR', self.supplements, registry=registry)
        self.assertEqual(plan.airports, ('ENBO', 'ENBR'))
        self.assertEqual(plan.shared_sources, (RATE, DECISION, FUTURE))
        self.assertEqual(plan.sources, (RATE, DECISION, FUTURE, OTHER, registry_rate, registry_date))
        self.assertEqual({ref['url'] for ref in plan.references},
                         {registry_rate, registry_date, expired, prefix, benchmark, candidate, manual})

    def test_registry_tariff_is_fallback_primary_and_groups_exact_airports(self):
        registry = {'version': 1, 'sources': [
            {'url': OTHER, 'airports': ['EFHK', 'EFTP'], 'prefixes': ['EF'],
             'prefetch': True, 'status': 'verified', 'role': 'tariff'},
        ]}
        supplements = {OTHER: [DECISION]}
        for icao in ('EFHK', 'EFTP'):
            with self.subTest(icao=icao):
                plan = source_plan(self.todo, {}, icao, supplements, registry=registry)
                self.assertEqual(plan.airports, ('EFHK', 'EFTP'))
                self.assertEqual(plan.shared_sources, (OTHER, DECISION))
                self.assertEqual(plan.sources, (OTHER, DECISION))

        prefix_only = source_plan(self.todo, {}, 'EFRO', supplements, registry=registry)
        self.assertEqual(prefix_only.airports, ('EFRO',))
        self.assertEqual(prefix_only.sources, ())
        self.assertEqual(prefix_only.shared_sources, ())
        self.assertEqual([ref['url'] for ref in prefix_only.references], [OTHER])

    def test_discovered_domain_is_flagged_for_manual_review(self):
        _, process = self.workspace('EFHK', row={})
        draft = self.draft('EFHK', JAN, date_evidence=self.proof(JAN, OTHER, 'Applicable from 1.1.2026.'))
        draft['source_url'] = draft['rules'][0]['source_url'] = OTHER
        result = process.verify_draft(draft, 'EFHK')
        self.assertIn('municipality.example', result['doubts'][0])
        self.assertEqual(result['rules'][0]['date_evidence']['url'], OTHER)

    def test_date_failure_remains_out_of_automatic_queue_but_allows_targeted_retry(self):
        state = {'ENBR': {'status': 'not_found', 'reason': 'needs_effective_date'},
                 'ENBO': {'status': 'not_found'}}
        self.assertEqual(pick_charges(self.todo, set(), state)[0], 'EFHK')
        self.assertEqual(pick_charges(self.todo, set(), state, ['ENBR'])[0], 'ENBR')
        self.assertIsNone(pick_charges(self.todo, set(), state, ['ENBO']))
