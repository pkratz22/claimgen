#!/usr/bin/env python3
"""Compare claimgen output with your own claims files. Prints aggregates only (no member rows).
python3 compare_real.py --gen out --pharmacy rx.csv [more.csv ...] --medical med.csv [--members m.csv] [--eligibility e.csv]
                        [--map cost="Paid Amount"] [--dedup] [--csv summary.csv]
Columns are found by common names (claimgen's own, and names such as "Member ID", "Date of Service", "Allowed Amount");
--map FIELD=COLUMN names any the search misses. Fields: see PHARMACY, MEDICAL, MEMBERS and ELIGIBILITY below.
Your files and claimgen's output go through the same loader, so both sides use the same definitions: reversals and voids net
out by summing amounts; a visit is a member, date and setting whose amounts sum above zero. Without --eligibility, per-member
rates count only members with at least one claim, over the span of claim dates, on both sides (so a multi-year file needs
--eligibility). Line-level files with one row per inpatient day count each day as a stay. Several files of one kind are
each profiled and shown as a range.
"""
import argparse
import csv
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

import compare_medical
from claimgen import BANDS, dx_group

# field -> (required, names it goes by). Matching ignores case and surrounding spaces; the first name found wins.
PHARMACY = {"member_id": (True, ["member_id", "Member ID", "MemberID", "patient_id", "Patient ID"]),
            "date": (True, ["fill_date", "service_date", "Fill Date", "Service Date", "Date of Service"]),
            "drug": (True, ["ndc", "NDC Code", "drug_name", "Drug Name"]),
            "drug_name": (False, ["drug_name", "Drug Name"]),
            "cost": (True, ["allowed", "Allowed Amount", "allowed_amount", "Gross Cost"]),
            "days_supply": (False, ["days_supply", "Days Supply"]),
            "age": (False, ["Age"]), "birth_date": (False, ["birth_date", "Birth Date", "DOB", "Date of Birth"]),
            "sex": (False, ["sex", "Gender"])}
MEDICAL = {"member_id": PHARMACY["member_id"],
           "date": (True, ["service_date", "Service Date", "Date of Service"]),
           "place_of_service": (True, ["place_of_service", "Place of Service", "POS"]),
           "cost": (True, ["allowed", "Allowed Amount", "allowed_amount"]),
           "dx": (False, ["dx", "Primary Dx", "Diagnosis Code"]),
           "age": PHARMACY["age"], "birth_date": PHARMACY["birth_date"], "sex": PHARMACY["sex"]}
MEMBERS = {"member_id": PHARMACY["member_id"], "age": PHARMACY["age"], "birth_date": PHARMACY["birth_date"], "sex": PHARMACY["sex"]}
ELIGIBILITY = {"member_id": PHARMACY["member_id"],
               "start": (True, ["coverage_start", "Start Date", "start_date"]),
               "end": (True, ["coverage_end", "End Date", "end_date"])}
DATE_FORMATS = ("%m/%d/%Y", "%Y%m%d", "%m/%d/%y")


def money(s):
    s = (s or "").replace("$", "").replace(",", "").strip()
    neg = s.startswith("(") or s.startswith("-")
    s = s.strip("()-")
    return -float(s) if neg and s else float(s) if s else 0.0


def parse_date(text):
    text = (text or "").strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        pass
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_sex(text):
    t = (text or "").strip().upper()
    return "F" if t in ("F", "FEMALE", "2") else "M" if t in ("M", "MALE", "1") else "U"


def find_columns(header, spec, overrides):
    """{field: column} for the fields of spec found in header. Overrides win; a missing required field stops with the columns seen."""
    seen = {h.strip().lower(): h for h in header}
    out = {}
    for field, (required, names) in spec.items():
        if field in overrides:
            if overrides[field] not in header:
                raise SystemExit(f"--map {field}: '{overrides[field]}' is not a column (seen: {', '.join(header)})")
            out[field] = overrides[field]
            continue
        hit = next((seen[n.lower()] for n in names if n.lower() in seen), None)
        if hit is not None:
            out[field] = hit
        elif required:
            raise SystemExit(f"no column for {field}; name it with --map {field}=COLUMN (seen: {', '.join(header)})")
    return out


def read(path, spec, overrides):
    """(columns, rows) of a CSV file; columns maps fields to the file's own names."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        cols = find_columns(rd.fieldnames or [], spec, overrides)
        return cols, list(rd)


def age_on(birth, when):
    return when.year - birth.year - ((when.month, when.day) < (birth.month, birth.day))


class Claims:
    """Claims from one source, in one shape: pharmacy and medical rows, plus age, sex and years of exposure per member."""
    def __init__(self):
        self.rx, self.med, self.skipped = [], [], {}
        self.age, self.sex, self.birth, self.cover = {}, {}, {}, defaultdict(list)
        self.basis = "members with at least one claim, over the span of claim dates"

    @classmethod
    def load(cls, pharmacy=(), medical=(), members=None, eligibility=None, overrides=None):
        c, o = cls(), overrides or {}
        if members:
            c.add_members(members, o)
        for p in pharmacy:
            c.add_claims(p, PHARMACY, o, "pharmacy", c.rx)
        for p in medical:
            c.add_claims(p, MEDICAL, o, "medical", c.med)
        if eligibility:
            c.add_eligibility(eligibility, o)
        return c

    @classmethod
    def from_claimgen(cls, folder, use_eligibility=True):
        folder = Path(folder)
        elig = folder / "eligibility.csv" if use_eligibility and (folder / "eligibility.csv").exists() else None
        rx, med = folder / "pharmacy_claims.csv", folder / "medical_claims.csv"
        return cls.load([rx] if rx.exists() else [], [med] if med.exists() else [], folder / "members.csv", elig)

    def note_person(self, cols, r):
        m = r[cols["member_id"]].strip()
        if "sex" in cols and m not in self.sex:
            self.sex[m] = parse_sex(r[cols["sex"]])
        if "birth_date" in cols and m not in self.birth:
            self.birth[m] = parse_date(r[cols["birth_date"]])
        if "age" in cols and m not in self.age and r[cols["age"]].strip():
            self.age[m] = int(float(r[cols["age"]]))
        return m

    def add_members(self, path, o):
        cols, rows = read(path, MEMBERS, o)
        for r in rows:
            self.note_person(cols, r)

    def add_claims(self, path, spec, o, kind, into):
        cols, rows = read(path, spec, o)
        bad = 0
        for r in rows:
            d = parse_date(r[cols["date"]])
            try:
                cost = money(r[cols["cost"]])
            except ValueError:
                d = None
            if d is None:
                bad += 1
                continue
            m = self.note_person(cols, r)
            into.append(dict(member=m, date=d, cost=cost, **{f: r[c].strip() for f, c in cols.items() if f not in ("member_id", "date", "cost")}))
        if bad:
            self.skipped[kind] = self.skipped.get(kind, 0) + bad

    def age_at(self, m, when):
        """Age on a date from the birth date when known, else the file's age column, else None."""
        return age_on(self.birth[m], when) if self.birth.get(m) else self.age.get(m)

    @staticmethod
    def window(rows):
        """First and last claim date of one kind of claims (pharmacy dates never stretch the medical window)."""
        dates = [x["date"] for x in rows]
        return min(dates), max(dates)

    def add_eligibility(self, path, o):
        cols, rows = read(path, ELIGIBILITY, o)
        for r in rows:
            s, e = parse_date(r[cols["start"]]), parse_date(r[cols["end"]])
            if s and e:
                self.cover[r[cols["member_id"]].strip()].append((s, e))
        self.basis = "members covered at least half a year, per year of coverage inside the span of claim dates"

    def exposure(self, rows):
        """{member: years}: coverage inside the claim window when eligibility was given, else the window for members with claims."""
        w0, w1 = self.window(rows)
        span = ((w1 - w0).days + 1) / 365.25
        if not self.cover:
            return {x["member"]: span for x in rows}
        yrs = {m: sum(max((min(e, w1) - max(s, w0)).days + 1, 0) for s, e in spans) / 365.25 for m, spans in self.cover.items()}
        return {m: y for m, y in yrs.items() if y >= .5}

    def rows(self, dedup=False):
        """Pharmacy rows in the tuple shape profile() reads: (member, age, sex, date, cost, drug, days supply)."""
        seen, out = set(), []
        start = self.window(self.rx)[0] if self.rx else None
        for x in sorted(self.rx, key=lambda x: x["date"]) if dedup else self.rx:
            drug = x.get("drug") or x.get("drug_name", "")
            if dedup and (x["member"], drug) in seen:
                continue
            seen.add((x["member"], drug))
            out.append((x["member"], self.age_at(x["member"], start) or 0, self.sex.get(x["member"], "U"), x["date"], x["cost"], drug,
                        money(x.get("days_supply")) or None))
        return out


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(int(p * len(xs)), len(xs) - 1)]


def band(age):
    return next(b for lim, b in BANDS if age < lim)


def by_member(rows):
    mem = defaultdict(lambda: dict(n=0, cost=0.0, drugs=set(), age=0, sex="U"))
    for m, age, sx, _, c, drug, _ds in rows:
        x = mem[m]
        x["n"] += 1; x["cost"] += c; x["drugs"].add(drug); x["age"] = age; x["sex"] = sx
    return mem


def age_band_stats(mem, yrs):
    bm = defaultdict(list)
    for x in mem.values():
        bm[band(x["age"])].append(x["n"] / yrs)
    out = {}
    for _, b in BANDS:
        out[f"fills_yr_age_{b}"] = round(statistics.fmean(bm[b]), 2) if bm[b] else None
        out[f"share_age_{b}"] = round(len(bm[b]) / len(mem), 3)
    return out


def profile(rows):
    """Pharmacy metrics from (member, age, sex, date, cost, drug, days supply) rows."""
    if not rows:
        return {"claims": 0}
    days = (max(r[3] for r in rows) - min(r[3] for r in rows)).days + 1
    yrs = max(days / 365.25, 1e-9)
    mem = by_member(rows)
    costs = [r[4] for r in rows]
    per = sorted(x["cost"] / yrs for x in mem.values())
    known = [x for x in mem.values() if x["sex"] in "FM"]
    ds = [r[6] for r in rows if r[6]]
    return {
        "members": len(mem), "claims": len(rows), "span_yrs": round(yrs, 2),
        "mean_age": round(statistics.fmean(x["age"] for x in mem.values()), 1),
        "pct_female_of_known": round(sum(x["sex"] == "F" for x in known) / len(known), 3) if known else None,
        "fills_per_member_yr": round(len(rows) / len(mem) / yrs, 2),
        "uniq_drugs_per_member": round(statistics.fmean(len(x["drugs"]) for x in mem.values()), 2),
        "claim_cost_mean": round(statistics.fmean(costs), 2), "claim_cost_p50": round(pct(costs, .5), 2),
        "claim_cost_p90": round(pct(costs, .9), 2),
        "member_yr_cost_p50": round(pct(per, .5)), "member_yr_cost_p90": round(pct(per, .9)),
        "member_yr_cost_p99": round(pct(per, .99)),
        "top10pct_spend_share": round(sum(per[-max(len(per) // 10, 1):]) / max(sum(per), 1e-9), 3),
        "mean_days_supply": round(statistics.fmean(ds), 1) if ds else None,
        **age_band_stats(mem, yrs),
    }


def pharmacy_profile(c, dedup=False):
    return profile(c.rows(dedup))


def medical_profile(c):
    """Visit rates, member spend percentiles, cost per visit and dx shares (compare_medical.summarize), plus the claim span."""
    live = defaultdict(float)
    paid_cls, dx_paid, spend = defaultdict(float), defaultdict(float), defaultdict(float)
    for x in c.med:
        k = compare_medical.cls(x["place_of_service"])
        live[(x["member"], str(x["date"]), k)] += x["cost"]
        paid_cls[k] += x["cost"]
        dx_paid[dx_group(x.get("dx", ""))] += x["cost"]
        spend[x["member"]] += x["cost"]
    expo = c.exposure(c.med)
    w0, w1 = c.window(c.med)
    ages = {m: c.age_at(m, w0) for m in expo}
    bands = {m: "unknown" if a is None else band(a) for m, a in ages.items()}
    visits = {k for k, v in live.items() if v > 0 and k[0] in expo}
    out = compare_medical.summarize(visits, {m: spend[m] / expo[m] for m in expo}, bands, expo, paid_cls, dx_paid)
    return {**out, "span_yrs": round(((w1 - w0).days + 1) / 365.25, 2), "members": len(expo)}


def flat(p):
    """Medical profile keys as plain names (band "all" only), so pharmacy and medical print the same way."""
    return {k if isinstance(k, str) else k[0]: v for k, v in p.items() if isinstance(k, str) or k[1] == "all"}


def fmt(v):
    return "-" if v is None else f"{v:,.2f}" if isinstance(v, float) else str(v)


def print_table(kind, mine, theirs, names):
    """One real source: claimgen, real and the difference. Several: claimgen and the real min, median and max."""
    keys = [k for k in mine if any(t.get(k) is not None for t in theirs)]
    if len(theirs) == 1:
        print(f"{kind:30}{'claimgen':>14}{'real':>14}{'diff':>9}")
        for k in keys:
            a, b = mine[k], theirs[0].get(k)
            d = f"{(a / b - 1) * 100:+.0f}%" if isinstance(a, (int, float)) and isinstance(b, (int, float)) and b else ""
            print(f"{k:30}{fmt(a):>14}{fmt(b):>14}{d:>9}")
        return
    print(f"{kind:30}{'claimgen':>14}{'real_min':>14}{'real_med':>14}{'real_max':>14}")
    for k in keys:
        v = [t[k] for t in theirs if t.get(k) is not None]
        print(f"{k:30}{fmt(mine[k]):>14}{fmt(min(v)):>14}{fmt(statistics.median(v)):>14}{fmt(max(v)):>14}")


def write_table(path, sections):
    """sections: [(kind, {source: profile})]. One row per kind and source."""
    keys = sorted({k for _, profiles in sections for p in profiles.values() for k in p})
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["kind", "source"] + keys)
        for kind, profiles in sections:
            for source, p in profiles.items():
                w.writerow([kind, source] + [p.get(k) for k in keys])
    print(f"\nsummary table: {path}", file=sys.stderr)


def parse_map(pairs):
    out = {}
    for pair in pairs:
        field, sep, column = pair.partition("=")
        if not sep or not field.strip():
            raise SystemExit(f"--map takes FIELD=COLUMN (got {pair!r})")
        out[field.strip()] = column
    return out


def sections_for(a, overrides):
    mine = Claims.from_claimgen(a.gen, use_eligibility=bool(a.eligibility))
    out = []
    if a.pharmacy:
        real = {Path(p).name: pharmacy_profile(Claims.load(pharmacy=[p], members=a.members, overrides=overrides), a.dedup) for p in a.pharmacy}
        out.append(("pharmacy", {"claimgen": pharmacy_profile(mine, a.dedup), **real}, ""))
    if a.medical:
        loaded = {Path(p).name: Claims.load(medical=[p], members=a.members, eligibility=a.eligibility, overrides=overrides) for p in a.medical}
        real = {n: flat(medical_profile(c)) for n, c in loaded.items()}
        for n, p in real.items():
            if p["span_yrs"] > 2 and not a.eligibility:
                print(f"warning: {n} spans {p['span_yrs']:.1f} years. Members who were not covered the whole time make per-member "
                      "rates look low; give --eligibility, or cut the file to the years you want.", file=sys.stderr)
        out.append(("medical", {"claimgen": flat(medical_profile(mine)), **real}, next(iter(loaded.values())).basis))
    return out


def main():
    ap = argparse.ArgumentParser(description="Compare claimgen output with your own claims files.")
    ap.add_argument("--gen", required=True, help="claimgen output folder")
    ap.add_argument("--pharmacy", nargs="*", default=[], help="your pharmacy claims file(s)")
    ap.add_argument("--medical", nargs="*", default=[], help="your medical claims file(s)")
    ap.add_argument("--members", help="optional file with member_id and age or birth date and sex, when the claims files lack them")
    ap.add_argument("--eligibility", help="optional coverage file (member_id, start, end): rates per member-year of coverage on both sides")
    ap.add_argument("--map", action="append", default=[], metavar="FIELD=COLUMN", help="name a column the search misses; repeatable")
    ap.add_argument("--dedup", action="store_true", help="keep one pharmacy row per member and drug on both sides (for deduplicated files)")
    ap.add_argument("--csv", help="also write every metric for every source to this CSV")
    a = ap.parse_args()
    if not a.pharmacy and not a.medical:
        raise SystemExit("give your claims with --pharmacy and/or --medical")
    sections = sections_for(a, parse_map(a.map))
    for kind, profiles, basis in sections:
        print_table(kind, profiles["claimgen"], [p for n, p in profiles.items() if n != "claimgen"], list(profiles))
        if basis:
            print(f"basis: {basis}")
        print()
    if a.csv:
        write_table(a.csv, [(k, p) for k, p, _ in sections])


if __name__ == "__main__":
    main()
