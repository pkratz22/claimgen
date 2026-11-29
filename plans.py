"""Plan design: who pays what on each claim, from a deductible, coinsurance, copay and out-of-pocket maximum per plan.
Plan parameters follow Synthea's insurance_plans.csv (Deductible, Default Coinsurance, Default Copay, Max Out of Pocket).
"""
import csv
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import post

VISIT_POS = {"11", "22", "23"}  # office, outpatient and ER visits: the copay applies here when a plan has one
PREVENTIVE_CPT = {"99391", "99392", "99393", "99394", "99395", "99396", "99397"}
COLUMNS = ["slug", "name", "deductible", "share", "copay", "max_oop"]
FAMILY_COLUMNS = ["family_deductible", "family_max_oop"]


@dataclass(frozen=True)
class Plan:
    slug: str
    name: str
    deductible: float  # patient pays the first dollars of non-copay claims up to this each year
    share: float       # plan's share of the allowed amount after the deductible (Synthea: Default Coinsurance)
    copay: float       # flat patient amount per visit claim; 0 means visits follow the deductible and coinsurance
    max_oop: float     # most the patient pays in a year, copays included
    family_deductible: float = None  # household total that satisfies everyone's deductible; blank means twice the individual one
    family_max_oop: float = None     # household total out-of-pocket cap; blank means twice the individual one

    def __post_init__(self):
        if self.family_deductible is None:
            object.__setattr__(self, "family_deductible", 2 * self.deductible)
        if self.family_max_oop is None:
            object.__setattr__(self, "family_max_oop", 2 * self.max_oop)


class Ledger:
    """What has been paid toward the deductible and the out-of-pocket maximum so far in a plan year."""
    def __init__(self):
        self.deductible, self.oop = 0.0, 0.0


class YearAccumulator:
    """One member's cost sharing within one plan year. Members of a household share one family Ledger."""
    def __init__(self, plan, family=None):
        self.plan, self.member, self.family = plan, Ledger(), family or Ledger()

    def owe(self, allowed, visit, preventive=False):
        """What the patient owes on a claim of this allowed amount. visit is True for office, outpatient and ER visits."""
        p, m, f = self.plan, self.member, self.family
        if preventive:
            return 0.0
        if visit and p.copay:
            owe = min(p.copay, allowed)  # copay services skip the deductible
        else:
            d = min(allowed, max(min(p.deductible - m.deductible, p.family_deductible - f.deductible), 0.0))
            m.deductible, f.deductible = m.deductible + d, f.deductible + d
            owe = d + (allowed - d) * (1 - p.share)
        owe = min(owe, max(min(p.max_oop - m.oop, p.family_max_oop - f.oop), 0.0))
        m.oop, f.oop = m.oop + owe, f.oop + owe
        return owe


def parse_plan(path, r):
    """One plans.csv row as a Plan, or a SystemExit naming what is wrong with it."""
    try:
        family = [float(r[c]) if (r.get(c) or "").strip() else None for c in FAMILY_COLUMNS]
        plan = Plan(r["slug"].strip(), r["name"].strip(), *(float(r[c]) for c in COLUMNS[2:]), *family)
    except (KeyError, ValueError) as e:
        raise SystemExit(f"--plans: {path} needs numeric columns {COLUMNS[2:]} on every row (problem: {e})")
    if not 0 <= plan.share <= 1 or min(plan.deductible, plan.copay, plan.max_oop, plan.family_deductible, plan.family_max_oop) < 0:
        raise SystemExit(f"--plans: plan {plan.slug} has an invalid deductible, share, copay or max_oop")
    return plan


def load_plans(path):
    """Plans from a CSV with slug, name, deductible, share, copay, max_oop and optionally family_deductible, family_max_oop
    (blank means twice the individual limit). Other columns, such as source, are ignored."""
    try:
        rows = list(csv.DictReader(open(path, newline="")))  # pragma: no mutate (newline="" only matters for quoted line breaks)
    except OSError as e:
        raise SystemExit(f"--plans: cannot read {path} ({e.strerror})")
    out = [parse_plan(path, r) for r in rows]
    slugs = [p.slug for p in out]
    if not out:
        raise SystemExit(f"--plans: no plans in {path}")
    if len(set(slugs)) != len(slugs):
        raise SystemExit(f"--plans: duplicate plan slug in {path}")
    return out


def plan_weights(loaded, text):
    """Weight per plan, in file order, from "gold=3,silver=1". Unlisted plans get 0; no text means equal weights."""
    if not text:
        return [1.0] * len(loaded)
    named = {}
    for part in text.split(","):
        slug, _, w = part.partition("=")
        try:
            named[slug.strip()] = float(w)
        except ValueError:
            raise SystemExit(f'--plan-mix: "{part}" must look like gold=.5')
    unknown = set(named) - {p.slug for p in loaded}
    if unknown or sum(named.values()) <= 0 or min(named.values()) < 0:
        raise SystemExit(f"--plan-mix: {sorted(unknown) or 'weights'} not usable; plans are {[p.slug for p in loaded]}")
    return [named.get(p.slug, 0.0) for p in loaded]


def next_plan(loaded, weights, current, switch_rate, r):
    """The plan for the next year: a different one with probability switch_rate (when another has weight), else the same."""
    others = [(p, w) for p, w in zip(loaded, weights) if p is not current and w > 0]
    if others and post.chance(r, switch_rate):
        return r.choices([p for p, _ in others], [w for _, w in others])[0]
    return current


def assign_plans(loaded, weights, members, years, switch_rate, r):
    """Give every household one plan per year (set as m["plans"] = {year: Plan}, shared by its members). Households may switch at renewal."""
    schedules = {}
    for m in members:
        if m["household_id"] not in schedules:
            plan = r.choices(loaded, weights)[0]
            sched = {}
            for y in years:
                plan = next_plan(loaded, weights, plan, switch_rate if sched else 0.0, r)
                sched[y] = plan
            schedules[m["household_id"]] = sched
        m["plans"] = schedules[m["household_id"]]


def is_preventive(x):
    return x["dx"].startswith("Z00") or x.get("procedure_code") in PREVENTIVE_CPT


def apply_plans(members, med, rx):
    """Set paid on every claim: allowed minus what the member's plan makes them owe. Claims are taken in date order within each
    household and plan year, so family deductibles and out-of-pocket caps fill in the order care happened."""
    by = {m["id"]: m for m in members}
    claims = defaultdict(list)
    for x in med:
        d = x["service_date"]
        claims[(by[x["member_id"]]["household_id"], d.year)].append((d, x["claim_id"], x, x["place_of_service"] in VISIT_POS, is_preventive(x)))
    for x in rx:
        d = x["fill_date"]
        claims[(by[x["member_id"]]["household_id"], d.year)].append((d, x["claim_id"], x, False, False))
    for (_, year), rows in claims.items():
        family, accs = Ledger(), {}
        for d, _, x, visit, prev in sorted(rows):  # claim ids are unique, so the dicts are never compared
            acc = accs.setdefault(x["member_id"], YearAccumulator(by[x["member_id"]]["plans"][year], family))
            x["paid"] = round(x["allowed"] - acc.owe(x["allowed"], visit, prev), 2)
