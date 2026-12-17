"""Verify the R2 diagnostic supplement without editing published outputs.

Run from the repo with python -B model/verify_supplement.py.
Use --tables-only to validate the published files and numerical anchors only.
"""
import argparse
import csv
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = "model/diagnostics_r2_supplement.py"
PREFIX = "results/r2_supplement_"
COUNTS = dict(access_check=76, allocator=160, manager_input=3, preferences=32,
              response_scan=202, same_count=63, saturation=16, tie_order=36)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def verify_files(root):
    manifest = read(root / (PREFIX + "manifest.csv"))
    labels = {PREFIX + k + ".csv": k for k in COUNTS}
    wanted = set(labels) | {SCRIPT}
    require(len(manifest) == len(wanted) and {r["file"] for r in manifest} == wanted,
            "manifest has missing, duplicate or unexpected paths")
    tables = {}
    for r in manifest:
        name = r["file"]
        path = root / name
        data = path.read_bytes()
        if name == SCRIPT:
            data = data.replace(b"\r\n", b"\n")
        require(hashlib.sha256(data).hexdigest() == r["sha256"], "SHA-256 differs: " + name)
        if name in labels:
            key = labels[name]
            tables[key] = read(path)
            require(len(tables[key]) == COUNTS[key] == int(r["rows_excluding_header"]),
                    "row count differs: " + name)
    return tables


def verify_anchors(tables):
    def one(name, **keys):
        hits = [r for r in tables[name] if all(r[k] == str(v) for k, v in keys.items())]
        require(len(hits) == 1, f"ambiguous/missing {name} {keys}")
        return hits[0]

    def residual(r):
        return tuple(int(r[k]) for k in ("left_strict", "left_180", "left_horizon"))

    row = one("tie_order", closed="P0", policy="prompt", tie="hash")
    require(float(row["T_s"]) == 182 and residual(row) == (4, 2, 0), "P0 timing")
    for door, policy, exp in (("F0", "staff", (178, 180)), ("F0", "prompt", (162, 164)),
                              ("P0", "staff", (175, 175)), ("P0", "prompt", (177, 184))):
        pair = tuple(float(one("preferences", closed=door, policy=policy,
                               keep_available_choice=k)["T_s"]) for k in (0, 1))
        require(pair == exp, f"preference {door} {policy}: {pair}")
    slow = one("response_scan", profile="side_slow", response_pct=100)
    require(not slow["T_s"] and slow["status"] == "right_censored"
            and residual(slow) == (664, 661, 300)
            and (int(slow["required_P"]), int(slow["prompted"])) == (1010, 627),
            "100 percent: check exposure and horizon")
    for profile, pct, extra, total, last in (("center", 58, 479, 683, 181),
                                             ("side_slow", 13, 105, 309, 180)):
        r = one("response_scan", profile=profile, response_pct=pct)
        require((int(r["prompted"]), int(r["required_P"]), float(r["T_s"])) ==
                (extra, total, last) and total - extra == 204, "response scan: " + profile)
    for profile, door, pct, extra, total, lo, hi, passed in (
            ("center", "open", 58, 479, 683, 175, 184, 10),
            ("side_slow", "open", 13, 105, 309, 169, 184, 15),
            ("center", "P0", 50, 411, 615, 176, 192, 4)):
        group = [one("same_count", profile=profile, closed=door, response_pct=pct,
                     cue_seed=i) for i in range(21)]
        require(all((int(r["prompted"]), int(r["required_P"])) == (extra, total)
                    for r in group), f"cohort {profile}/{door}")
        times = [float(r["T_s"]) for r in group]
        require((min(times), max(times), sum(t < 180 for t in times)) == (lo, hi, passed),
                f"composition {profile}/{door}")
        print(f"{profile}/{door}/{pct}%: prompted {extra}, total P {total}, "
              f"T={lo}..{hi}s, {passed}/21 under 180s (design counts only)")


def verify_rebuild(root, out):
    expected = {name + ".csv" for name in COUNTS}
    require({f.name for f in out.iterdir()} == expected, "unexpected or missing rebuild outputs")
    for file in sorted(expected):
        require((out / file).read_bytes() == (root / (PREFIX + file)).read_bytes(),
                "rebuild mismatch: " + file)


def verify_supplement(*, tables_only=False):
    tables = verify_files(ROOT)
    verify_anchors(tables)
    print("Supplement manifest OK: script (LF), 8 tables (raw), 588 data rows.", flush=True)
    if not tables_only:
        with tempfile.TemporaryDirectory(prefix="r2-diag-") as tmp:
            subprocess.run([sys.executable, "-B", str(ROOT / SCRIPT), str(ROOT), tmp],
                           cwd=ROOT, check=True)
            verify_rebuild(ROOT, Path(tmp))
        print("8 supplemental tables reproduced byte for byte.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tables-only", action="store_true")
    args = parser.parse_args()
    verify_supplement(tables_only=args.tables_only)


if __name__ == "__main__":
    main()
