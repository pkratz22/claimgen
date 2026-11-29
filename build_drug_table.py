#!/usr/bin/env python3
"""Build drug_table.csv (aggregate drug-class statistics) from your own pharmacy claims files.
python3 build_drug_table.py --real DIR [--out my_drug_table.csv] [--min-members 30] [--map paid="Plan Paid"]
Reads every CSV file in DIR that has the columns in FIELDS below. Columns are found by common names, as in compare_real.py;
--map FIELD=COLUMN names any others. The output has no member rows or file names. Classes and drugs with fewer than --min-members distinct members
(pooled across all files) are dropped. Prevalence is P(member has >=1 fill in class | member has >=1 fill at all),
because claims files only contain members with a claim.
"""
import argparse
import csv
import math
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from compare_real import BANDS, PHARMACY, find_columns, money, parse_map

# field -> (required, names it goes by), as in compare_real.py
FIELDS = {"member_id": PHARMACY["member_id"], "age": (True, PHARMACY["age"][1]), "sex": PHARMACY["sex"],
          "drug_name": (True, PHARMACY["drug_name"][1]), "drug_group": (True, ["drug_group", "Drug Group"]),
          "drug_class": (True, ["drug_class", "Drug Class"]), "maintenance": (True, ["maintenance", "Maintenance"]),
          "days_supply": (True, PHARMACY["days_supply"][1]), "allowed": PHARMACY["cost"], "paid": (True, ["paid", "Paid Amount"])}


def drug_word(label):
    m = re.match(r"[A-Z][A-Z\-]{2,}", (label or "").upper().strip())
    return m.group(0) if m else None


class Tally:
    """Counts pooled across every file."""
    def __init__(self):
        nb = len(BANDS)
        self.denom, self.denom_sex = [0] * nb, {"F": 0, "M": 0}
        self.cls_users = defaultdict(lambda: [set() for _ in range(nb)])  # class -> band -> {(file, member)}
        self.cls_sex = defaultdict(lambda: {"F": set(), "M": set()})
        self.cls_meta, self.cls_maint = {}, defaultdict(Counter)
        self.cls_net = defaultdict(list)  # net/gross per claim
        self.drug_users, self.drug_days, self.drug_gpd = defaultdict(set), defaultdict(Counter), defaultdict(list)
    def add_member(self, b, sx):
        self.denom[b] += 1
        if sx in self.denom_sex:
            self.denom_sex[sx] += 1
    def add_claim(self, mid, b, sx, cls, w, r, gross, net, days):
        self.cls_meta[cls] = r["drug_group"].strip()
        self.cls_users[cls][b].add(mid)
        if sx in self.denom_sex:
            self.cls_sex[cls][sx].add(mid)
        self.cls_maint[cls][r["maintenance"].strip().upper() in ("Y", "YES", "TRUE", "1")] += 1
        if gross > 0:
            self.cls_net[cls].append(min(max(net / gross, 0), 1))
        k = (cls, w)
        self.drug_users[k].add(mid)
        if days > 0:
            self.drug_days[k][days] += 1
            if gross > 0:
                self.drug_gpd[k].append(math.log(gross / days))
def ingest_row(t, name, r, seen):
    try:
        age = int(float(r["age"]))
        gross, net, days = money(r["allowed"]), money(r["paid"]), int(money(r["days_supply"]))
    except (KeyError, ValueError):
        return
    mid, b, sx = (name, r["member_id"]), BANDS.index(next(x for x in BANDS if age < x[0])), r.get("sex", "")[:1].upper()
    if mid not in seen:
        seen.add(mid)
        t.add_member(b, sx)
    cls, w = r["drug_class"].strip(), drug_word(r["drug_name"])
    if cls and w:
        t.add_claim(mid, b, sx, cls, w, r, gross, net, days)
def ingest_file(t, f, overrides=None):
    """Add one file to the tally. False when it lacks a required column."""
    with open(f, newline="", encoding="utf-8-sig") as fh:
        rd = csv.DictReader(fh)
        try:
            cols = find_columns(rd.fieldnames or [], FIELDS, overrides or {})
        except SystemExit:
            return False
        seen = set()
        for r in rd:
            ingest_row(t, f.name, {k: r[c] for k, c in cols.items()}, seen)
    return True
def net_stats(ratios):
    """Share of claims with net 0, share with net equal to gross, and the mean ratio in between."""
    mids = [x for x in ratios if 0 < x < .995]
    return (sum(x == 0 for x in ratios) / len(ratios), sum(x >= .995 for x in ratios) / len(ratios),
            statistics.fmean(mids) if mids else .5)
def female_ratio(t, cls):
    f, m = t.cls_sex[cls]["F"], t.cls_sex[cls]["M"]
    if min(len(f), len(m)) < 10:
        return 1.0
    return min(max((len(f) / max(t.denom_sex["F"], 1)) / (len(m) / max(t.denom_sex["M"], 1)), .1), 10)
def class_rows(t, cls, min_members):
    """One row per drug in the class, or nothing when the class or its drugs are too small to publish."""
    byband = t.cls_users[cls]
    if len(set().union(*byband)) < min_members:
        return []
    drugs = [(k, len(u)) for k, u in t.drug_users.items() if k[0] == cls and len(u) >= min_members and len(t.drug_gpd[k]) >= 10]
    tot = sum(n for _, n in drugs)
    prev = [len(byband[i]) / t.denom[i] if t.denom[i] else 0 for i in range(len(BANDS))]
    p0, p1, mid = net_stats(t.cls_net[cls])
    maint = t.cls_maint[cls][True] / sum(t.cls_maint[cls].values())
    return [dict(group=t.cls_meta[cls], class_=cls, maint=round(maint, 3), f_ratio=round(female_ratio(t, cls), 3),
                 **{f"prev_{BANDS[i][1]}": round(prev[i], 5) for i in range(len(BANDS))},
                 net_p0=round(p0, 3), net_p1=round(p1, 3), net_mid=round(mid, 3), drug=k[1], drug_share=round(n / tot, 4),
                 gross_per_day=round(math.exp(statistics.median(t.drug_gpd[k])), 4),
                 gpd_logsd=round(statistics.pstdev(t.drug_gpd[k]), 3),
                 days=";".join(f"{d}:{c / sum(t.drug_days[k].values()):.3f}" for d, c in t.drug_days[k].most_common(6)))
            for k, n in drugs]
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", required=True, help="folder of your pharmacy claims CSV files")
    ap.add_argument("--out", default="drug_table.csv")
    ap.add_argument("--min-members", type=int, default=30)
    ap.add_argument("--map", action="append", default=[], metavar="FIELD=COLUMN", help="name a column the search misses; repeatable")
    a = ap.parse_args()
    t = Tally()
    overrides = parse_map(a.map)
    files = sum(ingest_file(t, f, overrides) for f in sorted(Path(a.real).glob("*.csv")))
    rows = [row for cls in t.cls_users for row in class_rows(t, cls, a.min_members)]
    if not rows:
        raise SystemExit(f"no usable files (columns needed: {', '.join(k for k, (need, _) in FIELDS.items() if need)}; name yours with --map)")
    with open(a.out, "w", newline="") as fh:
        w = csv.DictWriter(fh, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"{files} files, {len({r['class_'] for r in rows})} classes, {len(rows)} drugs -> {a.out}")
if __name__ == "__main__":
    main()
