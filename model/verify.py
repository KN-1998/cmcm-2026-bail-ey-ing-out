"""Rebuild both generations in a temporary directory and audit published ledgers."""
from pathlib import Path
import tempfile
import unittest

from audit_tables import verify_ledgers
from audit_scenarios import verify_scenarios
from verify_supplement import verify_supplement
from paired_results import TABLES as PAIRED_TABLES, write_results as write_paired
from reference import write_results as write_legacy

ROOT = Path(__file__).resolve().parents[1]
LEGACY_TABLES = ('synthetic_pairs.csv', 'synthetic_q3_factorial.csv')
TABLES = (*LEGACY_TABLES, *PAIRED_TABLES)


def verify_tables(reference, *, tables=TABLES):
    with tempfile.TemporaryDirectory(prefix='bailey-rebuild-') as tmp:
        rebuilt = Path(tmp)
        if set(LEGACY_TABLES).intersection(tables):
            write_legacy(rebuilt)
        if set(PAIRED_TABLES).intersection(tables):
            write_paired(rebuilt)
        return [name for name in tables
                if not (reference / name).is_file()
                or (rebuilt / name).read_bytes() != (reference / name).read_bytes()]


def main():
    suite = unittest.defaultTestLoader.discover(str(ROOT / 'model'))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        return 1
    published = ROOT / 'results'
    try:
        ledger = verify_ledgers(published)
        scenarios = verify_scenarios(published)
    except (KeyError, OSError, ValueError) as err:
        print(f'Independent ledger audit FAILED: {err}')
        return 1
    print(f'Independent ledger audit: {ledger}', flush=True)
    print(f'Scenario summary audit: {scenarios}', flush=True)
    diffs = verify_tables(published)
    for name in diffs:
        print(f'Frozen table mismatch: {name}')
    if not diffs:
        print(f'{len(TABLES)} frozen tables reproduced byte for byte.', flush=True)
        verify_supplement()
    return bool(diffs)


if __name__ == '__main__':
    raise SystemExit(main())
