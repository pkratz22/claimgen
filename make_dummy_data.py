#!/usr/bin/env python3
"""Write made-up example inputs, so every tool can be tried without any claims data of your own.
python3 make_dummy_data.py cohort DIR          # members, eligibility and medical claims for --cohort (compare_medical.py, calibrate_medical.py)
python3 make_dummy_data.py custom-table [OUT]  # drug_table_custom.csv: the national drug table with jittered numbers, in build_drug_table.py's layout
Everything is random: derived from public data (MEPS) or invented.
"""
import csv
import random
import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).parent
NUMERIC = ["f_ratio", "prev_0-19", "prev_20-29", "prev_30-39", "prev_40-49", "prev_50-59", "prev_60-69", "prev_70+", "gross_per_day"]


def make_cohort(folder, n=240, first=2020, years=5):
    """A cohort in claimgen's output layout. The visit rates (10 office, 0.5 ER and 0.1 inpatient a year) and costs are invented."""
    r, folder = random.Random(5), Path(folder)
    ids = [f"D{i:06d}" for i in range(n)]

    def save(name, fields, rows):
        with open(folder / name, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(fields)
            w.writerows(rows)

    save("members.csv", ["member_id", "sex", "birth_date"], [(m, r.choice("FM"), f"{r.randrange(1950, 2015)}-06-01") for m in ids])
    save("eligibility.csv", ["member_id", "coverage_start", "coverage_end"], [(m, f"{first}-01-01", "9999-12-31") for m in ids])
    days = (date(first + years, 1, 1) - date(first, 1, 1)).days
    claims = []
    for m in ids:
        for pos, per_year, log_cost in (("11", 10, 5), ("23", .5, 7), ("21", .1, 9)):
            for _ in range(int(r.expovariate(1 / (per_year * years)) + r.random())):  # the random part makes rounding average out
                claims.append((f"C{len(claims) + 1:07d}", m, date(first, 1, 1) + timedelta(days=r.randrange(days)), pos,
                               r.choice(["I10", "E11", "M54", "Z00", "C50", "R10"]), round(r.lognormvariate(log_cost, 1), 2)))
    save("medical_claims.csv", ["claim_id", "member_id", "service_date", "place_of_service", "dx", "paid"], claims)


def make_custom_table(src=HERE / "drug_table.csv", out=HERE / "drug_table_custom.csv", seed=7):
    """Columns up to `days` of the national table (no NDC, product or RxNorm columns, as build_drug_table.py writes), numbers jittered 0.7-1.3x."""
    r = random.Random(seed)
    with open(src, newline="") as f:
        rd = csv.DictReader(f)
        cols = rd.fieldnames[: rd.fieldnames.index("days") + 1]
        rows = list(rd)
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, cols)
        w.writeheader()
        for row in rows:
            row = {k: row[k] for k in cols}
            for k in NUMERIC:
                row[k] = round(float(row[k]) * r.uniform(.7, 1.3), 5)
            row["drug"] = row["drug"].upper()
            w.writerow(row)


if __name__ == "__main__":
    what, *rest = sys.argv[1:] or ["?"]
    if what == "cohort" and rest:
        Path(rest[0]).mkdir(parents=True, exist_ok=True)
        make_cohort(rest[0])
    elif what == "custom-table":
        make_custom_table(out=rest[0] if rest else HERE / "drug_table_custom.csv")
    else:
        sys.exit(__doc__)
