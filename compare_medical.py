#!/usr/bin/env python3
"""Compare claimgen medical claims with national MEPS benchmarks and, optionally, your own cohort.
python3 compare_medical.py --gen out [--cohort DIR]
Needs national_benchmarks.csv (build_national_tables.py). The national column is in data-year dollars, so generate with
--no-inflation (or --start-year set to the data year in tables.json) before comparing costs. Prints aggregates only.
A cohort is a folder with members.csv (member_id, sex, birth_date), medical_claims.csv (claim_id, member_id, service_date,
place_of_service, dx, paid) and, optionally, eligibility.csv (member_id, coverage_start, coverage_end), with claims for whole
calendar years. Column names and codes are claimgen's own, so its output folder is an example. Dates are YYYY-MM-DD; sex is F or M.
Columns: claimgen(allowed) and national are all-payer amounts. claimgen(paid) and cohort are plan-paid, so compare those two.
Definitions: visit = unique member+date+class, class IP = POS 21/51/61, ED = POS 23/41/42, Other = POS 99/81/12/32/34/14 (labs, equipment,
ambulance and similar), OP = anything else. Per-member annual figures divide by years of coverage (eligibility.csv when present).
"""
import argparse
import csv
from collections import defaultdict
from datetime import date
from pathlib import Path

import table_sets
from claimgen import BANDS, dx_group

IP, ED, OTHER = {"21", "51", "61"}, {"23", "41", "42"}, {"99", "81", "12", "32", "34", "14"}
LABELS = ["all"] + [b for _, b in BANDS]


def band_name(age):
    return next(b for lim, b in BANDS if age < lim)


def cls(pos):
    return "ip" if pos in IP else "ed" if pos in ED else "other" if pos in OTHER else "op"


def pctl(xs, q):
    xs = sorted(xs)
    return xs[min(int(q * len(xs)), len(xs) - 1)]


def band_metrics(label, mem, exposure, visits, spend):
    """Visit rates and member-spend percentiles for one age band (or "all")."""
    out, yrs, ms = {}, sum(exposure[m] for m in mem), set(mem)
    n = defaultdict(int)
    for m, _, c in visits:
        if m in ms:
            n[c] += 1
    for c, name in [("op", "op_visits_per_member_yr"), ("ed", "ed_visits_per_member_yr"), ("ip", "ip_stays_per_member_yr")]:
        out[(name, label)] = n[c] / yrs
    s = sorted(spend.get(m, 0.0) for m in mem)
    out[("medical_mean", label)] = sum(s) / len(s)
    for q in (.5, .75, .9, .99):
        out[(f"medical_p{int(q * 100)}", label)] = pctl(s, q)
    out[("medical_top10pct_share", label)] = sum(s[-max(len(s) // 10, 1):]) / max(sum(s), 1e-9)
    return out
def class_metrics(visits, exposure, paid_cls):
    """Other-class dollars and events per member-year, and paid per visit by class."""
    tot_yrs = sum(exposure.values()) or 1.0
    out = {("other_dollars_per_member_yr", "all"): paid_cls.get("other", 0.0) / tot_yrs}
    nv = defaultdict(int)
    for _, _, c in visits:
        nv[c] += 1
    if nv["other"]:
        out[("other_events_per_member_yr", "all")] = nv["other"] / tot_yrs
    for c in ("op", "ed", "ip", "other"):
        if nv[c]:
            out[(f"cost_per_{c}_visit", "all")] = paid_cls.get(c, 0.0) / nv[c]
    return out
def summarize(visits, spend, bands, exposure, paid_cls, dx_paid):
    """visits {(member, day, cls)}; spend {member: annual $}; bands/exposure per member; paid_cls {cls: $}; dx_paid {group: $}."""
    out = {}
    for label in LABELS:
        mem = [m for m in exposure if label == "all" or bands[m] == label]
        if sum(exposure[m] for m in mem):
            out.update(band_metrics(label, mem, exposure, visits, spend))
    out.update(class_metrics(visits, exposure, paid_cls))
    tot = sum(dx_paid.values()) or 1.0
    out.update({(f"dx_share_{g}", "all"): v / tot for g, v in dx_paid.items()})
    return out
def read_claims(path, col):
    """Visit set, spend per member, years seen, and dollars by class and by dx group, from medical_claims.csv.
    Dollars sum every row, so reversals and voids net out; a visit counts only if its claim history is still live."""
    spend, years = defaultdict(float), set()
    paid_cls, dx_paid, last = defaultdict(float), defaultdict(float), {}
    for r in csv.DictReader(open(path)):
        years.add(int(r["service_date"][:4]))
        c = cls(r["place_of_service"])
        v = float(r[col])
        spend[r["member_id"]] += v
        paid_cls[c] += v
        dx_paid[dx_group(r["dx"])] += v
        last[r.get("original_claim_id") or r["claim_id"]] = (r, c)
    live = [(r, c) for r, c in last.values() if r.get("claim_status", "original") in ("original", "replacement")]
    return {(r["member_id"], r["service_date"], c) for r, c in live}, spend, years, paid_cls, dx_paid
def coverage_years(path, expo, y0, ny):
    """Years of coverage inside the claim window, from eligibility.csv, where a member can have several rows (one per plan
    period). Members without a row keep their value in expo. Members under half a year are left out."""
    w0, w1 = date(y0, 1, 1), date(y0 + ny - 1, 12, 31)
    covered = defaultdict(float)
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            s_, e_ = max(date.fromisoformat(r["coverage_start"]), w0), min(date.fromisoformat(r["coverage_end"]), w1)
            covered[r["member_id"]] += max((e_ - s_).days + 1, 0) / 365.25
    return {m: v for m, v in {**expo, **covered}.items() if v >= .5}
def read_folder(d, col):
    """(metrics, {member: age band}, {member: sex}) for a folder in claimgen's output layout."""
    d = Path(d)
    with open(d / "members.csv", newline="") as f:
        people = {r["member_id"]: r for r in csv.DictReader(f)}
    visits, spend, years, paid_cls, dx_paid = read_claims(d / "medical_claims.csv", col)
    ny, y0 = max(len(years), 1), min(years, default=2023)
    bands = {m: band_name(y0 - date.fromisoformat(r["birth_date"]).year) for m, r in people.items()}
    expo = {m: float(ny) for m in people}
    if (d / "eligibility.csv").exists():
        expo = coverage_years(d / "eligibility.csv", expo, y0, ny)
        bands = {m: bands[m] for m in expo}
    metrics = summarize(visits, {m: v / expo[m] for m, v in spend.items() if m in expo}, bands, expo, paid_cls, dx_paid)
    return metrics, bands, {m: people[m]["sex"] for m in bands}
def from_gen(d, col):
    return read_folder(d, col)[0]
def from_cohort(d):
    """Returns (metrics, meta). meta has the age-band shares (by member) and female share, for calibration."""
    metrics, bands, sex = read_folder(d, "paid")
    if not bands:
        raise SystemExit(f"no members with at least half a year of coverage in {d}")
    known = [s for s in sex.values() if s in ("F", "M")]
    return metrics, dict(band_share={b: sum(x == b for x in bands.values()) / len(bands) for _, b in BANDS},
                         pct_female=sum(s == "F" for s in known) / len(known) if known else .5)
def shown(m, b, share):
    """Medical totals and dx shares print once (band all); tiny dx groups are left out."""
    if m.startswith(("medical", "cost_per", "dx_share")) and b != "all":
        return False
    return not (m.startswith("dx_share") and share < .02)
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gen", required=True, help="claimgen output dir")
    ap.add_argument("--bench", default=str(table_sets.newest() / "national_benchmarks.csv"),
                    help="national_benchmarks.csv (default: from the newest tables; after claimgen.py --tables, give that set's file)")
    ap.add_argument("--cohort", help="folder with your cohort's files, described at the top of this script (optional)")
    a = ap.parse_args()
    g_all, g_paid = from_gen(a.gen, "allowed"), from_gen(a.gen, "paid")
    nat = {(r["metric"], r["band"]): float(r["value"]) for r in csv.DictReader(open(a.bench))}
    cohort = from_cohort(a.cohort)[0] if a.cohort else {}
    cols = ["claimgen_allowed", "national", "claimgen_paid"] + (["cohort_paid"] if cohort else [])
    print(f"{'metric':26}{'band':>7}" + "".join(f"{c:>17}" for c in cols))
    order = lambda k: (k[0].startswith(("medical", "cost_per", "dx_share")), k[0], LABELS.index(k[1]))
    for (m, b) in sorted(g_all, key=order):
        if shown(m, b, g_all[(m, b)]):
            row = [g_all[(m, b)], nat.get((m, b)), g_paid.get((m, b)), cohort.get((m, b))][: len(cols)]
            print(f"{m:26}{b:>7}" + "".join(f"{('-' if x is None else f'{x:,.2f}'):>17}" for x in row))
if __name__ == "__main__":
    main()
