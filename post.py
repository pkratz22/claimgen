"""Stages that run after claims are generated: coverage, regions, providers, run-out dates, adjustments, claim lines, export.
Everything here uses its own random stream, so turning a stage on never changes the claims themselves.
"""
import csv
import random
from datetime import date, timedelta
from pathlib import Path

OPEN_END = date(9999, 12, 31)
# Line items per claim type. Procedure codes are placeholders; the first line always carries the claim's own procedure code.
LINE_CODES = dict(
    office=["36415", "85025", "80053", "81002", "93000", "90471", "J3301", "99000"],
    outpatient=["36415", "80053", "71046", "J1100", "96372", "99070", "J2250", "76700"],
    er=["99284", "71046", "93005", "80053", "85025", "96374", "J1885", "70450"],
    inpatient=["99223", "99232", "36415", "80053", "71046", "J2250", "94640", "97110"],
    other=["A4253", "E0601", "99070"],
)
LINE_RANGE = dict(office=(1, 3), outpatient=(1, 5), er=(2, 6), inpatient=(3, 9), other=(1, 2))
POS_EVENT = {"11": "office", "22": "outpatient", "23": "er", "21": "inpatient", "99": "other"}


def chance(r, p):  # pragma: no mutate block (random() < p and <= p differ only on a measure-zero draw)
    return r.random() < p


def below(u, p):  # pragma: no mutate block (u < p and u <= p differ only when a continuous draw equals p)
    return u < p
def rng_for(a, salt):
    return random.Random(a.seed * 1_000_003 + salt)


def npi(r):
    """Ten-digit identifier with a valid NPI check digit (Luhn over the 80840 prefix). Synthetic: not a real provider."""
    base = "1" + "".join(str(r.randrange(10)) for _ in range(8))
    digits = [int(c) for c in "80840" + base][::-1]
    total = sum(sum(divmod(d * 2, 10)) if i % 2 == 0 else d for i, d in enumerate(digits))
    return base + str((10 - total % 10) % 10)


def window(a):
    return date(a.start_year, 1, 1), date(a.start_year + a.years - 1, 12, 31)


def build_coverage(a, members, r):
    """{member_id: (start, end)}. --turnover is the yearly chance a member leaves; the same share joins part-way through."""
    w0, w1 = window(a)
    span = (w1 - w0).days
    p = 1 - (1 - a.turnover) ** a.years
    cov = {}
    for m in members:
        s, e = w0, w1
        if chance(r, p):
            s = w0 + timedelta(days=r.randrange(1, span))
        if chance(r, p):
            e = w0 + timedelta(days=r.randrange(1, span))
            if e <= s:
                e = w1  # joined after the drawn leave date: keep them to the end instead of an empty span
        cov[m["id"]] = (s, e)
    return cov


def apply_coverage(cov, med, rx):
    return ([x for x in med if cov[x["member_id"]][0] <= x["service_date"] <= cov[x["member_id"]][1]],
            [x for x in rx if cov[x["member_id"]][0] <= x["fill_date"] <= cov[x["member_id"]][1]])


def plan_periods(m, start, end):
    """[(start, end, plan)] splitting a member's coverage at each January 1 where the household's plan changes."""
    if not m["plans"]:
        return [(start, end, None)]
    out = []
    for y, plan in sorted(m["plans"].items()):
        s, e = max(start, date(y, 1, 1)), min(end, date(y, 12, 31))
        if s > e:
            continue
        if out and out[-1][2] is plan and out[-1][1] + timedelta(days=1) == s:
            out[-1] = (out[-1][0], e, plan)
        else:
            out.append((s, e, plan))
    return out
def eligibility(a, members, cov):
    """One row per member and plan period. A coverage that runs to the end of the window is written with an open end."""
    w0, w1 = window(a)
    return [dict(member_id=m["id"], coverage_start=s, coverage_end=OPEN_END if e >= w1 and e == cov[m["id"]][1] else e,
                 relation=m["relation"], household_id=m["household_id"], subscriber_id=m["subscriber_id"], region=m["region"],
                 plan_id=p.slug if p else "", plan_name=p.name if p else "")
            for m in members for s, e, p in plan_periods(m, *cov[m["id"]])]
def assign_regions(members, r, folder):
    with open(Path(folder) / "national_region.csv", newline="") as f:  # pragma: no mutate (newline and name case are no-ops on macOS)
        rows = list(csv.DictReader(f))
    names, w = [x["region"] for x in rows], [float(x["share"]) for x in rows]
    for m in members:
        m["region"] = r.choices(names, w)[0]
    return names


def provider_pools(regions, members, r):
    """{(region, kind): (ids, weights)}: a few busy providers and many small ones (Zipf weights)."""
    per = max(5, members // 120)
    pools = {}
    for reg in regions:
        for kind, n in (("prov", per), ("fac", max(3, per // 6)), ("pharm", max(3, per // 3))):
            pools[(reg, kind)] = ([npi(r) for _ in range(n)], [(i + 1) ** -.8 for i in range(n)])
    return pools
def providers(members, med, rx, regions, r):
    """Give each member a PCP and each claim a rendering provider, facility (institutional) or pharmacy and prescriber."""
    pools = provider_pools(regions, len(members), r)
    pick = lambda reg, kind: r.choices(*pools[(reg, kind)])[0]
    by = {m["id"]: m for m in members}
    for m in members:
        m["pcp"] = pick(m["region"], "prov")
    for x in med:
        m = by[x["member_id"]]
        x["provider_id"] = m["pcp"] if x["claim_type"] == "professional" and chance(r, .75) else pick(m["region"], "prov")
        x["facility_id"] = pick(m["region"], "fac") if x["claim_type"] == "institutional" else ""
    for x in rx:
        m = by[x["member_id"]]
        x["prescriber_id"] = m["pcp"] if chance(r, .6) else pick(m["region"], "prov")
        x["pharmacy_id"] = pick(m["region"], "pharm")
def run_out(med, rx, r):
    """paid_date: when the claim was processed. Medical claims arrive about two to six weeks after service."""
    for x in med:
        x["paid_date"] = x["discharge_date"] + timedelta(days=14 + int(r.expovariate(1 / 20)))
    for x in rx:
        x["paid_date"] = x["fill_date"] + timedelta(days=r.randrange(1, 4))


CHAIN_P = .15  # chance that a replacement is itself reversed and replaced again. Assumption.
def history(a, x, r):
    """All rows for one claim: the original, then for each adjustment a reversal and a replacement, or a final void.
    A reversal or void carries the negated amounts of the row it cancels. A replacement carries a changed amount."""
    root = x["claim_id"]
    x.update(claim_status="original", original_claim_id="", replaces_claim_id="", claim_version=1)
    rows, cur, k, p = [x], x, 1, a.adjustment_rate
    while chance(r, p):
        p, k = CHAIN_P, k + 1
        paid_date = cur["paid_date"] + timedelta(days=r.randrange(20, 90))
        status = "void" if chance(r, a.void_share) else "reversal"
        rows.append(dict(cur, claim_id=f"{root}-{k}", claim_status=status, original_claim_id=root, replaces_claim_id=cur["claim_id"],
                         allowed=-cur["allowed"], paid=-cur["paid"], paid_date=paid_date))
        if status == "void":
            break
        k += 1
        f = r.lognormvariate(0, .15)
        cur = dict(cur, claim_id=f"{root}-{k}", claim_status="replacement", claim_version=cur["claim_version"] + 1,
                   original_claim_id=root, replaces_claim_id=cur["claim_id"], allowed=round(cur["allowed"] * f, 2),
                   paid=round(cur["paid"] * f, 2), paid_date=paid_date)
        rows.append(cur)
    return rows
def adjustments(a, med, r):
    return [row for x in med for row in history(a, x, r)]
def current_claims(med):
    """The live row of each claim history: its last original or replacement, unless the history ends in a void."""
    last = {}
    for x in med:
        last[x["original_claim_id"] or x["claim_id"]] = x
    return [x for x in last.values() if x["claim_status"] in ("original", "replacement")]
def claim_lines(med, r):
    """Split each claim into line items. Line amounts add up to the claim's allowed and paid exactly."""
    lines = []
    for x in med:
        ev = POS_EVENT.get(x["place_of_service"], "office")
        lo, hi = LINE_RANGE[ev]
        n = r.randint(lo, hi)
        codes = [x["procedure_code"]] + r.sample(LINE_CODES[ev], min(n - 1, len(LINE_CODES[ev])))
        n = len(codes)
        w = [r.gammavariate(1, 1) for _ in range(n)]  # pragma: no mutate (weights are normalised, so the scale is a no-op)
        w[0] += sum(w) * .5  # the primary service carries about half the money or more
        tot = sum(w)
        a_left, p_left = x["allowed"], x["paid"]  # already whole cents
        for i, c in enumerate(codes):
            last = i == n - 1
            al = a_left if last else round(x["allowed"] * w[i] / tot, 2)
            pa = p_left if last else round(x["paid"] * w[i] / tot, 2)
            a_left, p_left = round(a_left - al, 2), round(p_left - pa, 2)  # pragma: no mutate (cents minus cents: 2 or 3 digits round alike)
            lines.append(dict(claim_id=x["claim_id"], line_number=i + 1, procedure_code=c, units=1,
                              revenue_code="" if x["claim_type"] == "professional" else ("0450" if ev == "er" else "0110" if ev == "inpatient" else "0510"),
                              service_date=x["service_date"], allowed=al, paid=pa))
    return lines


def export_pipeline(a, name, members, med, rx, out):
    """Write compact pharmacy, medical and eligibility files for other tools into OUT/pipeline."""
    _, w1 = window(a)
    out = Path(out) / "pipeline"
    out.mkdir(exist_ok=True)  # main() has already made the --out folder
    age = lambda m: w1.year - m["dob"].year  # w1 is December 31, so every birthday that year has passed
    first = {}
    for x in sorted(rx, key=lambda x: x["fill_date"]):  # one row per member and NDC9: the earliest fill
        if x["ndc"]:
            first.setdefault((x["member_id"], x["ndc"]), x)
    fields = ["member_id", "fill_date", "ndc", "drug_name", "drug_group", "drug_class", "maintenance", "days_supply", "pharmacy_id",
              "birth_date", "age", "sex", "allowed", "paid"]
    people = {m["id"]: dict(birth_date=m["dob"], age=age(m), sex=m["sex"]) for m in members}
    with open(out / f"{name}_pharmacy_claims.csv", "w", newline="") as f:  # pragma: no mutate (newline="" only matters on Windows)
        w = csv.DictWriter(f, fields, extrasaction="ignore")
        w.writeheader()
        w.writerows({**x, **people[x["member_id"]], "maintenance": "Y" if x["maintenance"] else "N"} for x in first.values())
    with open(out / f"{name}_medical_claims.csv", "w", newline="") as f:  # pragma: no mutate (newline="" only matters on Windows)
        w = csv.writer(f)
        w.writerow(["member_id", "dx_codes"])
        w.writerows((x["member_id"], ";".join(filter(None, [x["dx"], x["dx_secondary"]]))) for x in current_claims(med))
    with open(out / f"{name}_eligibility.csv", "w", newline="") as f:  # pragma: no mutate (newline="" only matters on Windows)
        w = csv.writer(f)
        w.writerow(["member_id", "age"])
        w.writerows((m["id"], age(m)) for m in members)
    return out
