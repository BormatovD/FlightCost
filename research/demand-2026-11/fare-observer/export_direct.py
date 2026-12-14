"""Stream only the fields needed for local airfare aggregation, from validated staging."""
import csv
from datetime import datetime
import json
import sqlite3
import sys
from pathlib import Path


def export(path, until, stream):
    cutoff = datetime.fromisoformat(until)
    if cutoff.tzinfo is None:
        raise ValueError('Specify an offset for the observation cutoff')
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
    db.execute('PRAGMA query_only=ON')
    cap = db.execute('SELECT max(rowid) FROM handoff').fetchone()[0] or 0
    writer = csv.writer(stream, lineterminator='\n')
    writer.writerow(['origin_airport', 'destination_airport', 'departure_date', 'checked_date', 'price_usd'])
    count = 0
    for start in range(0, cap, 10000):
        batches = db.execute(
            "SELECT checked_at,rows,payload FROM handoff WHERE rowid>? AND rowid<=? "
            "AND stream='tickets' AND phase='staged' AND rows>0", (start, min(start + 10000, cap))).fetchall()
        for stamp, size, payload in batches:
            if datetime.fromisoformat(stamp) > cutoff:
                continue
            items = json.loads(payload)['items']
            if size != len(items):
                raise ValueError('Incomplete handoff')
            for item in items:
                writer.writerow([item['origin_airport'], item['destination_airport'],
                                 item['departure_at'][:10], stamp[:10], item['price_usd']])
                count += 1
    db.close()
    print('exported', count, 'cutoff', cutoff.isoformat(), file=sys.stderr)


if __name__ == '__main__':
    export(sys.argv[1], sys.argv[2], sys.stdout)
