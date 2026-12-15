"""Negative controls for the independent exit-ledger reader."""
from pathlib import Path
import csv
import tempfile
import unittest

from audit_tables import keyed, verify_ledgers, verify_receiving_trace

ROOT = Path(__file__).resolve().parents[1]


class LedgerTests(unittest.TestCase):
    def test_reject_duplicate_crossing_key(self):
        with tempfile.TemporaryDirectory() as t:
            directory = Path(t)
            (directory/'r2_test.csv').write_text('case_id,sek\none,1\none,2\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'duplicate row key'):
                keyed(directory, 'test', 'case_id')

    def test_removed_crossing_detected_even_if_cumulatives_rebuilt(self):
        """A representable ledger can conserve internally but disagree with snapshots."""
        with tempfile.TemporaryDirectory() as t:
            directory = Path(t)
            source = ROOT / 'results'
            for pinned in source.glob('r2_*.csv'):
                (directory / pinned.name).write_bytes(pinned.read_bytes())
            r = directory/'r2_boundary_trace.csv'
            with r.open(encoding='utf-8', newline='') as f:
                rd = csv.DictReader(f)
                fields, rows = rd.fieldnames, list(rd)
            i = max(j for j, row in enumerate(rows) if (row['case_id'], row['policy']) == ('center-open', 'staff'))
            del rows[i]  # tail removal leaves all precedents cumulative-consistent
            with r.open('w', encoding='utf-8', newline='') as f:
                wr = csv.DictWriter(f, fieldnames=fields, lineterminator='\n')
                wr.writeheader()
                wr.writerows(rows)
            with self.assertRaisesRegex(ValueError, 'increments disagree with snapshots'):
                verify_ledgers(directory)


    def test_boundary_rejects_reusing_space_freed_in_same_tick(self):
        from fractions import Fraction
        summary = {'capacity_slots': '1', 'initial_stock': '0', 'end_stock': '1',
                   'peak_reserved': '1', 'drained': '1', 'shared_receive_person_per_s': '1',
                   'exterior_drain_person_per_s': '1'}
        rows = [{'seconds': str(t), 'newly_exited': '1', 'crossing_arc': 'F0'} for t in (1, 2)]
        arc = {'F0': {'destination': 'extF', 'nominal_rate_person_per_s': '1'}}
        empty = dict(summary, end_stock='0', peak_reserved='0', drained='0')
        with self.assertRaisesRegex(ValueError, 'start-of-tick space'):
            verify_receiving_trace(rows, {'tps': '1'}, Fraction(2),
                                   {'extF': summary, 'extP': empty, 'extD': empty}, arc)

    def test_removed_transfer_detected_by_store_inventory(self):
        with tempfile.TemporaryDirectory() as t:
            directory = Path(t)
            for pinned in (ROOT/'results').glob('r2_*.csv'):
                (directory / pinned.name).write_bytes(pinned.read_bytes())
            file = directory/'r2_links.csv'
            with file.open(encoding='utf-8', newline='') as f:
                rd = csv.DictReader(f)
                fields, rows = rd.fieldnames, list(rd)
            row = next(x for x in rows if (x['case_id'], x['policy'], x['arc']) ==
                       ('center-open', 'staff', 'L_C'))
            row['moved'] = str(int(row['moved']) - 1)
            with file.open('w', encoding='utf-8', newline='') as f:
                wr = csv.DictWriter(f, fieldnames=fields, lineterminator='\n')
                wr.writeheader()
                wr.writerows(rows)
            with self.assertRaisesRegex(ValueError, 'link/store stock accounting'):
                verify_ledgers(directory)


if __name__ == '__main__':
    unittest.main()
