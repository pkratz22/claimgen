#!/usr/bin/env python3
"""Calibrate the medical flags to your own cohort (CSV files in claimgen's output layout) and print the command plus a before/after check.
python3 calibrate_medical.py --cohort DIR [--members 5000]
Moment matching, no ML, three passes of "scale = cohort / generated":
  --event-scale       op visits, ER visits and inpatient stays per member-year
  --event-cost-scale  plan-paid dollars per visit by class
  --util-shape-scale  bisection on the median member spend (fewer zero-spend members)
  --tail-alpha        with --cost-dist pareto, bisection on the top-10% share of member spend
  --dx-mix            set directly to the cohort's share of paid dollars by diagnosis group
Age mix and female share come from the cohort's members.csv. Prints aggregates only.
"""
import argparse
import contextlib
import io
import tempfile

import claimgen
from compare_medical import from_gen, from_cohort

KEYS = ["op_visits_per_member_yr", "ed_visits_per_member_yr", "ip_stays_per_member_yr", "cost_per_op_visit", "cost_per_ed_visit",
        "cost_per_ip_visit", "other_dollars_per_member_yr", "medical_mean", "medical_p50", "medical_p90", "medical_p99", "medical_top10pct_share"]
RATE = {"op": "op_visits_per_member_yr", "ed": "ed_visits_per_member_yr", "ip": "ip_stays_per_member_yr"}
CLASS_EVENTS = {"op": ["office", "outpatient"], "ed": ["er"], "ip": ["inpatient"]}


DAMP = .7


def clamp(x):
    return min(max(x, .2), 5.0)


def fmt(d):
    return ",".join(f"{k}={v:.3f}" for k, v in d.items())


def run(argv):
    """One quiet claimgen run, summarised on plan-paid dollars."""
    with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
        claimgen.main([*argv, "--out", d])
        return from_gen(d, "paid")
class Calibration:
    """The flags being fitted (event and cost scales, spread, tail, dx mix) and the cohort they are fitted to."""
    def __init__(self, real, base):
        self.real, self.base = real, base
        self.ev = dict.fromkeys(claimgen.EVENTS, 1.0)
        self.cost = dict.fromkeys(claimgen.EVENTS, 1.0)
        self.shape, self.alpha = 1.0, 2.0
        dxm = {k.split("dx_share_")[1]: v for (k, b), v in real.items() if k.startswith("dx_share_") and v >= .002}
        self.dxm = {k: v for k, v in dxm.items() if k in claimgen.FALLBACK_DX}
    def flags(self):
        return [*self.base, "--event-scale", fmt(self.ev), "--event-cost-scale", fmt(self.cost),
                "--util-shape-scale", f"{self.shape:.4f}", "--cost-dist", "pareto", "--tail-alpha", f"{self.alpha:.3f}",
                "--dx-mix", fmt(self.dxm)]
    def gen(self):
        return run(self.flags())
    def rescale(self):
        g, real = self.gen(), self.real
        step = lambda k: min(max((real[k] / g[k]) ** DAMP, .5), 2.0)  # damped: heavy-tailed means are noisy at this sample size
        self.cost["other"] = clamp(self.cost["other"] * step(("other_dollars_per_member_yr", "all")))
        for c, evs in CLASS_EVENTS.items():
            for e in evs:
                self.ev[e] = clamp(self.ev[e] * step((RATE[c], "all")))
                self.cost[e] = clamp(self.cost[e] * step((f"cost_per_{c}_visit", "all")))
    def bisect(self, name, lo, hi, target, grow_with_param):
        """Geometric bisection on one flag (shape or alpha) so that a generated metric meets the real target."""
        for _ in range(5):
            mid = (lo * hi) ** .5
            setattr(self, name, mid)
            lo, hi = (mid, hi) if (self.gen()[target] < self.real[target]) == grow_with_param else (lo, mid)
        setattr(self, name, (lo * hi) ** .5)
    def fit(self):
        self.rescale()
        self.rescale()
        self.bisect("shape", .03, 30, ("medical_p50", "all"), True)             # higher shape: fewer zero-spend members
        self.bisect("alpha", 1.05, 8, ("medical_top10pct_share", "all"), False)  # lower alpha: heavier tail, larger top share
        for _ in range(3):  # settle rates and costs with the spread fixed
            self.rescale()
        return self.gen()
def report(cal, before, after):
    real = cal.real
    print("python3 claimgen.py " + " ".join(f'"{x}"' if any(ch in x for ch in " ,=") else x for x in cal.flags()))
    print(f"\n{'metric':28}{'before':>12}{'after':>12}{'real':>12}")
    for k in KEYS:
        print(f"{k:28}{before[(k, 'all')]:>12,.2f}{after[(k, 'all')]:>12,.2f}{real[(k, 'all')]:>12,.2f}")
    print("\ndx group share of paid ($):  before / after / real")
    for k in sorted(real):
        if k[0].startswith("dx_share_") and real[k] >= .02:
            print(f"{k[0][9:]:10}{before.get(k, 0):>10.3f}{after.get(k, 0):>10.3f}{real[k]:>10.3f}")
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cohort", required=True, help="folder with your members.csv, medical_claims.csv and eligibility.csv")
    ap.add_argument("--members", type=int, default=5000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--drug-table", default="drug_table.csv", help="used only to give members realistic conditions")
    ap.add_argument("--medical-table", default="medical_table.csv")
    a = ap.parse_args()
    real, meta = from_cohort(a.cohort)
    bands = ",".join(f"{b.replace('+', '-99')}:{s:.4f}" for b, s in meta["band_share"].items())
    base = ["--members", str(a.members), "--seed", str(a.seed), "--no-inflation",  # compare in the tables' own dollars
             "--age-dist", "bands", "--age-bands", bands,
            "--pct-female", f"{meta['pct_female']:.3f}", "--drug-table", a.drug_table, "--medical-table", a.medical_table]
    cal = Calibration(real, base)
    before = run(base)  # table defaults, no calibration flags
    report(cal, before, cal.fit())
if __name__ == "__main__":
    main()
