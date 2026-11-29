#!/usr/bin/env python3
"""Calibrate claimgen flags to your own pharmacy claims file; print the command and a before/after check.
python3 calibrate.py YOUR_FILE.csv [--drug-table drug_table.csv] [--members 3000]
Moment matching, no ML: age-band shares and female share are read straight from the file; --rx-scale is found by
bisection so the generated unique drugs per member (among members with a fill) equals your file's.
Cost is not tuned: it comes from the drug table. Prints aggregates only.
"""
import argparse
import contextlib
import io
import statistics
import tempfile
from collections import defaultdict

import claimgen
from compare_real import Claims, profile

EDGES = [(0, 19), (20, 29), (30, 39), (40, 49), (50, 59), (60, 69), (70, 99)]  # BANDS as inclusive year ranges


def targets(rows):
    age, sex, drugs = {}, {}, defaultdict(set)
    for m, a, sx, _, _, drug, _ in rows:
        age[m], sex[m] = a, sx
        drugs[m].add(drug)
    share = [sum(lim_lo <= a <= lim_hi for a in age.values()) / len(age) for lim_lo, lim_hi in EDGES]
    known = [s for s in sex.values() if s in "FM"]
    fem = sum(s == "F" for s in known) / len(known) if known else 0.5
    return share, fem, statistics.fmean(len(d) for d in drugs.values())


def generate(argv):
    with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
        claimgen.main([*argv, "--out", d])
        return Claims.from_claimgen(d).rows(dedup=True)  # the same one row per member and drug as your file


def fit_rx_scale(base, want):
    """Bisect --rx-scale (geometric, 12 steps) so generated unique drugs per member equal want."""
    drugs_at = lambda k: profile(generate([*base, "--rx-scale", f"{k:.4f}"]))["uniq_drugs_per_member"]
    lo, hi = 0.05, 8.0
    if not drugs_at(lo) < want < drugs_at(hi):
        raise SystemExit(f"target {want:.2f} drugs/member is outside what --rx-scale 0.05..8 can reach")
    for _ in range(12):
        mid = (lo * hi) ** .5
        lo, hi = (mid, hi) if drugs_at(mid) < want else (lo, mid)
    return (lo * hi) ** .5
def report(base, k, got, ref):
    print("python3 claimgen.py " + " ".join(f'"{x}"' if " " in x or "," in x else x for x in [*base, "--rx-scale", f"{k:.3f}"]))
    print(f"\n{'metric':26}{'claimgen':>12}{'yours':>12}")
    for key in ref:
        if got.get(key) is not None and not key.startswith(("fills_yr", "span")):
            print(f"{key:26}{str(got[key]):>12}{str(ref[key]):>12}")
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("real")
    ap.add_argument("--drug-table", default="drug_table.csv")
    ap.add_argument("--members", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    real = Claims.load(pharmacy=[a.real]).rows(dedup=True)
    if not real:
        raise SystemExit("no parseable rows in " + a.real)
    share, fem, want = targets(real)
    bands = ",".join(f"{lo}-{hi}:{s:.4f}" for (lo, hi), s in zip(EDGES, share))
    base = ["--members", str(a.members), "--seed", str(a.seed), "--no-inflation",  # compare in the tables' own dollars
             "--age-dist", "bands", "--age-bands", bands,
            "--pct-female", f"{fem:.3f}", "--drug-table", a.drug_table, "--dedup"]
    k = fit_rx_scale(base, want)
    report(base, k, profile(generate([*base, "--rx-scale", f"{k:.4f}"])), profile(real))
if __name__ == "__main__":
    main()
