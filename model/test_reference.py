import unittest
import tempfile
from pathlib import Path
from reference import rows, study, write_results
from verify import LEGACY_TABLES, verify_tables

class ReferenceChecks(unittest.TestCase):
    def test_paired_table(self):
        self.assertEqual(len(list(rows())),24)
    def test_synthetic_switches_sign(self):
        self.assertEqual(study('prompt',False,0,6)['clearance_s'],238)
        self.assertEqual(study('staff',False,0,6)['clearance_s'],232)
        self.assertEqual(study('prompt',False,0,9)['clearance_s'],170)
    def test_notice_not_anticipatory(self):
        self.assertEqual(study('prompt',True,0,9)['rerouted_from_B'],0)
        self.assertEqual(study('prompt',True,30,9)['rerouted_from_B'],442)
        self.assertEqual(study('prompt',True,90,9)['rerouted_from_B'],663)
    def test_unknown_not_unreachable(self):
        for label, expected in (('unknown','unknown_access'),('unreachable','unreachable')):
            r=study('staff',False,0,9,assisted=label)
            self.assertEqual((r['status'],r['clearance_s'],r['assisted_remaining']),(expected,None,3))
    def test_censored(self):
        r=study('staff',False,0,0)
        self.assertEqual((r['status'],r['remaining_at_horizon']),('right_censored',1329))
    def test_deadline(self):
        r=study('staff',False,0,9,step=5)
        self.assertEqual((r['status'],r['clearance_s'],r['remaining_at_180']),('not_under_180',180,0))
        self.assertIsNone(r['remaining_strictly_before_180'])
    def test_familiar_scenario_changes_a_mechanism(self):
        self.assertNotEqual(study('self',False,0,9)['clearance_s'],
                            study('self',False,0,9,familiar=True)['clearance_s'])

    def test_completion_at_horizon_is_observed(self):
        r = study('prompt', False, 0, 6, step=5, horizon=240)
        self.assertEqual((r['clearance_s'], r['remaining_at_horizon']), (240, 0))
        r = study('prompt', False, 0, 6, step=5, horizon=235)
        self.assertEqual((r['status'], r['clearance_s']), ('right_censored', None))

    def test_split_only_and_earlier_only(self):
        base = study('self', False, 0, 9)
        early = study('self', False, 0, 9, earlier_start=True)
        split = study('self', False, 0, 9, changed_split=True)
        self.assertEqual((base['clearance_s'], early['clearance_s'], split['clearance_s']), (191, 191, 166))
        self.assertGreater(early['peak_terminal_queue'], base['peak_terminal_queue'])
        self.assertEqual(early['initial_B'], base['initial_B'])

    def test_group_and_total_residual(self):
        for r in rows():
            for prefix in ('staff_', 'prompt_'):
                self.assertEqual(r[prefix+'remaining_at_180'], r[prefix+'assisted_remaining_at_180']
                                 + r[prefix+'general_remaining_at_180'])

    def test_edited_frozen_result_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            write_results(output)
            self.assertEqual(verify_tables(output, tables=LEGACY_TABLES), [])
            with (output / 'synthetic_pairs.csv').open('ab') as f:
                f.write(b'\n')
            self.assertEqual(verify_tables(output, tables=LEGACY_TABLES), ['synthetic_pairs.csv'])


if __name__=='__main__': unittest.main()
