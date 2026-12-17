"""Negative controls on copies of published summaries, without the generator."""
import csv
from pathlib import Path
import tempfile
import unittest

from audit_scenarios import verify_scenarios

RESULTS = Path(__file__).resolve().parents[1] / 'results'


class ScenarioAuditTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        for table in ('cases', 'runs', 'q4_pairs', 'stores', 'q3_mechanisms',
                      'clock_sensitivity', 'door_scope', 'supplement_access_check'):
            file = RESULTS / f'r2_{table}.csv'
            (self.directory / file.name).write_bytes(file.read_bytes())

    def change(self, table, target, **changes):
        path = self.directory / f'r2_{table}.csv'
        with path.open(encoding='utf-8', newline='') as f:
            rows = list(csv.DictReader(f))
        row = next(r for r in rows if target(r))
        if changes:
            row.update(changes)
        else:
            rows.remove(row)
        with path.open('w', encoding='utf-8', newline='') as f:
            out = csv.DictWriter(f, fieldnames=list(row))
            out.writeheader()
            out.writerows(rows)

    def test_missing_clock_pair(self):
        self.change('clock_sensitivity', lambda r: r['side_phase'] == 'staggered')
        with self.assertRaisesRegex(ValueError, 'clock grid'):
            verify_scenarios(self.directory)

    def test_clock_delta_sign(self):
        self.change('clock_sensitivity', lambda r: r['delta_clearance_s'] == '-11', delta_clearance_s='11')
        with self.assertRaisesRegex(ValueError, 'clock delta clearance_s'):
            verify_scenarios(self.directory)

    def test_q3_wrong_baseline(self):
        self.change('q3_mechanisms', lambda r: r['earlier_by_s'] == '5', delta_queue_person_s='999')
        with self.assertRaisesRegex(ValueError, 'delta queue_person_s'):
            verify_scenarios(self.directory)

    def test_door_equality_is_late(self):
        self.change('door_scope', lambda r: r['clearance_s'] == '180', deadline_verdict='under_180')
        with self.assertRaisesRegex(ValueError, 'strict deadline'):
            verify_scenarios(self.directory)

    def test_missing_assistance_route(self):
        self.change('supplement_access_check', lambda r: r['door'] == 'F1', A_missing_route='0')
        with self.assertRaisesRegex(ValueError, 'access supplement'):
            verify_scenarios(self.directory)
