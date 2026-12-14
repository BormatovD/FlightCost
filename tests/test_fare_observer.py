from contextlib import closing, redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

OBSERVER = Path(__file__).resolve().parents[1] / 'research' / 'demand-2026-11' / 'fare-observer'
sys.path.insert(0, str(OBSERVER))

import observe


def error_body(message, success=False):
    return json.dumps({'success': success, 'error': message}).encode()


def http_error(status, body):
    return HTTPError(observe.API, status, 'API error', None, BytesIO(body))


class TicketRouteRejection(unittest.TestCase):
    def test_exact_signatures_and_only_http_400(self):
        for target, status, body, expected in (
            ('JFK-OPP', 400, error_body('bad request: unknown location code `OPP`'), 'unsupported_route'),
            ('AIN-JFK', 400, error_body('bad request: airport AIN: not flightable'), 'unsupported_route'),
            ('JFK-LGA', 400, error_body(observe.EQUAL_TICKET_CITIES), 'unsupported_route'),
            ('JFK-AIN', 429, error_body('bad request: airport AIN: not flightable'), 'http_429'),
            ('JFK-AIN', 400, error_body('bad request: airport AIN: not flightable.'), 'http_400'),
            ('JFK-DFW', 400, error_body('bad request: airport AIN: not flightable'), 'http_400'),
            ('JFK-AIN', 400, error_body(observe.EQUAL_TICKET_CITIES, success=True), 'http_400'),
            ('JFK-AIN', 400, b'not-json', 'http_400'),
            ('JFK-AIN', 400, b'\xff', 'http_400'),
            ('JFK-AIN', 400, error_body(observe.EQUAL_TICKET_CITIES) + b' ' * 4096, 'http_400'),
        ):
            with self.subTest(target=target, status=status, body=body[:120]):
                failure = http_error(status, body)
                with patch.object(observe, 'fetch', side_effect=failure):
                    self.assertEqual(observe.observed_tickets(target, 'TestCredential'), (expected, [], 0))
                self.assertTrue(failure.fp.closed)

    def test_legacy_queue_excludes_permanent_rejections_until_successful_probe(self):
        with TemporaryDirectory() as temp, redirect_stdout(StringIO()) as output:
            state = Path(temp)
            outbox = state / 'outbox'
            outbox.mkdir()
            (state / 'ticket-token').write_text('TestCredential')
            with closing(observe.connect(state / 'queue.sqlite3')) as db:
                db.execute('''CREATE TABLE targets (target TEXT PRIMARY KEY, metadata TEXT, priority INTEGER,
                            seq INTEGER, due INTEGER DEFAULT 0, status TEXT)''')
                db.executemany('INSERT INTO targets VALUES (?,?,?,?,?,?)', (
                    ('JFK-OPP', 'region', 0, 0, 0, None), ('JFK-LHR', 'region', 0, 1, 0, 'http_400'),
                ))
                db.commit()

                def queued():
                    return dict((target, (status, due)) for target, status, due in
                                db.execute('SELECT target,status,due FROM targets'))

                now = 10_000
                with (patch.dict(observe.os.environ, {'CREDENTIALS_DIRECTORY': temp}),
                      patch.object(observe, 'time', return_value=now), patch.object(observe, 'sleep'),
                      patch.object(observe, 'fetch') as fetch):
                    fetch.side_effect = [http_error(400, error_body('bad request: unknown location code `OPP`')),
                                         http_error(400, error_body('arbitrary TestCredential error'))]
                    observe.queue_run(state, outbox, 'tickets', 2, None)
                    self.assertEqual(queued(), {'JFK-OPP': ('unsupported_route', None),
                                                'JFK-LHR': ('http_400', now + 3 * 3600)})
                    fetch.reset_mock()
                    observe.queue_run(state, outbox, 'tickets', 2, None)
                    fetch.assert_not_called()

                    fetch.side_effect = http_error(400, b'not-json')
                    observe.queue_run(state, outbox, 'tickets', 2, 'JFK-OPP')
                    fetch.assert_called_once()
                    self.assertEqual(queued()['JFK-OPP'], ('unsupported_route', None))

                    fetch.side_effect = None
                    fetch.return_value = (b'{"success": true, "data": []}', observe.API, 'application/json')
                    observe.queue_run(state, outbox, 'tickets', 2, 'JFK-OPP')
                    self.assertEqual(queued()['JFK-OPP'], ('empty', now + observe.DAY))

            snapshots = [path.read_text() for path in outbox.glob('*.json')]
            outcomes = [(row['status'], row['raw_count']) for row in map(json.loads, snapshots)]
            self.assertCountEqual(outcomes, [('unsupported_route', 0), ('http_400', 0),
                                             ('http_400', 0), ('empty', 0)])
            self.assertNotIn('TestCredential', output.getvalue() + ''.join(snapshots))



class StreamingIngest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.spool = self.state / 'spool'
        for stream in observe.STREAMS:
            (self.spool / stream).mkdir(parents=True)
        self.tickets = self.spool / 'tickets'

    def run_import(self):
        with redirect_stdout(StringIO()) as output:
            observe.ingest(self.state, self.spool)
        return json.loads(output.getvalue())['ingested']

    def stats(self):
        with closing(observe.connect(self.state / 'staging.sqlite3')) as db:
            return db.execute('SELECT phase,count(*) FROM handoff GROUP BY phase ORDER BY phase').fetchall()

    def test_ticket_totals_match_live_counts_and_survive_retries(self):
        from flightcostapp.admin_status import _ticket_evidence

        path = self.state / 'staging.sqlite3'
        self.run_import()

        def panel():
            result = _ticket_evidence(path)
            return tuple(result[k] for k in ('checked', 'with_prices', 'observations'))

        with closing(observe.connect(path)) as db:
            def totals():
                return db.execute('SELECT checked,with_prices,observations FROM ticket_totals').fetchone()

            self.assertEqual(totals(), (0, 0, 0))
            with db:
                db.executemany('INSERT INTO handoff(stream,filename,phase,target,rows) VALUES (?,?,?,?,?)', [
                    ('tickets', 'a', 'staged', 'SAT-ORD', 3), ('tickets', 'b', 'staged', 'SAT-ORD', 2),
                    ('tickets', 'c', 'staged', 'ORD-SAT', 0), ('tickets', 'd', 'rejected', '', 0),
                    ('charges', 'e', 'staged', 'other', 2),
                ])
            self.assertIsNone(totals())
            self.assertEqual(panel(), (2, 1, 5))
            self.run_import()
            self.assertEqual(totals(), panel())
            # With a summary present the reader must not scan the history.
            statements = []
            with closing(observe.connect(path)) as reader:
                reader.set_trace_callback(statements.append)
                with patch('flightcostapp.admin_status._readonly', return_value=reader):
                    self.assertEqual(panel(), (2, 1, 5))
            self.assertTrue(any('FROM ticket_totals' in sql for sql in statements))
            self.assertFalse(any('GROUP BY target' in sql for sql in statements))
            with db:
                db.execute("UPDATE handoff SET rows=1 WHERE filename='c'")
            self.assertIsNone(totals())
            self.run_import()
            self.assertEqual(totals(), (2, 2, 6))
            with db:
                db.execute("DELETE FROM handoff WHERE filename='a'")
            self.assertIsNone(totals())
            self.assertEqual(panel(), (2, 2, 3))
            self.run_import()
            self.assertEqual(totals(), (2, 2, 3))

    def test_scans_incrementally_and_preserves_known_and_invalid_entries(self):
        for i in range(7):
            observe.publish(self.tickets, 'tickets', observe.utc_now(), 'SAT-ORD', 'empty', [])
        (self.tickets / '.writing-temp').write_text('unfinished')
        (self.tickets / ('0' * 32 + '.json')).write_text('invalid')
        with patch.object(observe, 'SCAN_BATCH', 3), patch.object(observe, 'COMMIT_ROWS', 2):
            self.assertEqual(self.run_import(), {'tickets:staged': 7, 'tickets:rejected': 1})
            with patch.object(observe, 'read_regular', side_effect=AssertionError('reopened a known file')):
                self.assertEqual(self.run_import(), {})
            observe.publish(self.tickets, 'tickets', observe.utc_now(), 'ORD-SAT', 'empty', [])
            self.assertEqual(self.run_import(), {'tickets:staged': 1})
        self.assertEqual(self.stats(), [('rejected', 1), ('staged', 8)])

    def test_interruption_preserves_committed_progress_and_uses_byte_limit(self):
        for i in range(6):
            observe.publish(self.tickets, 'tickets', observe.utc_now(), 'SAT-ORD', 'empty', [])
        read = observe.read_regular
        seen = []

        def interrupt(path, limit):
            if len(seen) == 3:
                raise InterruptedErrorForTest()
            seen.append(path.name)
            return read(path, limit)

        class InterruptedErrorForTest(RuntimeError):
            pass

        with patch.object(observe, 'COMMIT_BYTES', 1), patch.object(observe, 'read_regular', interrupt):
            with self.assertRaises(InterruptedErrorForTest):
                self.run_import()
        self.assertEqual(self.stats(), [('staged', 3)])
        self.assertEqual(self.run_import(), {'tickets:staged': 3})
        self.assertEqual(self.stats(), [('staged', 6)])

    def test_bounded_scan_does_not_read_ahead_into_later_batches(self):
        class Entries:
            def __enter__(self):
                return iter(self)

            def __exit__(self, *exc):
                pass

            def __iter__(self):
                yield Path('a' * 32 + '.json')
                yield Path('b' * 32 + '.json')
                raise AssertionError('eager directory traversal')

        with closing(observe.connect(':memory:')) as db:
            observe.initialize_staging(db)
            with patch.object(observe.os, 'scandir', return_value=Entries()), patch.object(observe, 'SCAN_BATCH', 2):
                paths = observe.pending_files(db, self.tickets, 'tickets')
                self.assertEqual(next(paths).name, 'a' * 32 + '.json')
                paths.close()
