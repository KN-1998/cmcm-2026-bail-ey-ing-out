from pathlib import Path
import tempfile
import unittest
from reference import write_results

ROOT = Path(__file__).resolve().parents[1]
TABLES = ('synthetic_pairs.csv', 'synthetic_q3_factorial.csv')


def verify_tables(reference):
    with tempfile.TemporaryDirectory() as tmp:
        rebuilt = Path(tmp)
        write_results(rebuilt)
        return [name for name in TABLES
                if not (reference / name).is_file()
                or (rebuilt / name).read_bytes() != (reference / name).read_bytes()]


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.discover(str(ROOT / 'model'))
    passed = unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
    diffs = verify_tables(ROOT / 'results')
    for name in diffs:
        print(f'Frozen table mismatch: {name}')
    if passed and not diffs:
        print(f'{len(TABLES)} frozen tables reproduced byte for byte.')
    raise SystemExit(not passed or bool(diffs))
