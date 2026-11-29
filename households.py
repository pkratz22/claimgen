"""Households: who is the subscriber, who is the spouse, who are the dependents.
Family make-up (adults, dependents) comes from household_table.csv, built from the MEPS full-year file for families with a
privately insured member. Members already have ages, so households are assembled around them: subscribers pick a family
type, then a spouse close in age and dependents at least 16 years younger.
"""
import csv
import math
from bisect import bisect_left, bisect_right
from pathlib import Path
import post

SPOUSE_GAP = 12     # most years apart for a spouse pair. Assumption.
PARENT_GAP = 16     # a dependent is at least this many years younger than the subscriber. Assumption.
FIT_SLACK = 0.02  # --mean-family-size may sit this far outside the probed range (the probes themselves are noisy)
ADULT_AGE = 26      # from this age a member can be a subscriber; younger members are dependents unless nobody can take them
DEFAULT_TABLE = Path(__file__).with_name("household_table.csv")


def load_family_types(path=DEFAULT_TABLE):
    """([(adults, dependents), ...], [share, ...]) from household_table.csv."""
    rows = list(csv.DictReader(open(path, newline="")))  # pragma: no mutate (newline="" is a no-op on POSIX for this file)
    return [(int(r["adults"]), int(r["dependents"])) for r in rows], [float(r["share"]) for r in rows]


def tilt_to_mean_size(types, shares, target):
    """Reweight family types by exp(theta * size) so the mean household size is target (bisection on theta)."""
    sizes = [a + d for a, d in types]
    if not min(sizes) <= target <= max(sizes):
        raise SystemExit(f"--mean-family-size must be between {min(sizes)} and {max(sizes)}")

    def weights(theta):
        w = [s * math.exp(theta * z) for s, z in zip(shares, sizes)]
        return [x / sum(w) for x in w]
    lo, hi = -5.0, 5.0  # pragma: no mutate (any bracket around the root converges to it)
    for _ in range(60):  # pragma: no mutate (more steps only shrink the bracket below float precision)
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if post.below(sum(w * z for w, z in zip(weights(mid), sizes)), target) else (lo, mid)
    return weights((lo + hi) / 2)


class Pool:
    """Members sorted by age, so "someone about this old" and "someone at most this old" are bisections."""
    def __init__(self, members):
        self.items = sorted(members, key=lambda m: m["age"])
        self.ages = [m["age"] for m in self.items]

    def __len__(self):
        return len(self.items)

    def take(self, i):
        self.ages.pop(i)
        return self.items.pop(i)

    def window(self, lo, hi):
        """Index range of members aged from lo to hi inclusive."""
        return bisect_left(self.ages, lo), bisect_right(self.ages, hi)
    def upto(self, hi):
        """How many members are aged hi or younger (they sit at the front of the pool)."""
        return bisect_right(self.ages, hi)


def take_random(pool, a, b, r, k=1):
    """Up to k random members from index range [a, b) of the pool."""
    picks = sorted(r.sample(range(a, b), min(k, b - a)), reverse=True)
    return [pool.take(i) for i in picks]


def join(household_id, head, member, relation):
    member.update(household_id=household_id, relation=relation, subscriber_id=head["id"])


def attach_orphans(pool, households, r):
    """Dependents nobody took: children go to a random household (an age-compatible one if found in 10 tries), young adults stand alone."""
    for child in pool.items:
        grown = child["age"] >= 19  # pragma: no mutate (ages are continuous, so an age of exactly 19 never occurs)
        if grown or not households:
            hid = f"H{len(households) + 1:07d}"
            households[hid] = child
            join(hid, child, child, "Subscriber" if grown else "Dependent")
            continue
        picks = [r.choice(list(households)) for _ in range(10)]
        gap_ok = lambda h: households[h]["age"] - child["age"] >= PARENT_GAP  # pragma: no mutate (continuous ages: never exactly 16 apart)
        hid = next((h for h in picks if gap_ok(h)), picks[0])  # pragma: no mutate (every pick is a random household, so any index is the same draw)
        join(hid, households[hid], child, "Dependent")


def form_households(members, types, shares, r):
    """Set household_id, relation and subscriber_id on every member. Returns {household_id: subscriber}."""
    grown = {m["id"]: m["age"] >= ADULT_AGE for m in members}  # one decision for both pools
    adults, young = Pool([m for m in members if grown[m["id"]]]), Pool([m for m in members if not grown[m["id"]]])
    households = {}
    while len(adults):
        head = adults.take(r.randrange(len(adults)))
        n_adults, n_dep = r.choices(types, shares)[0]
        hid = f"H{len(households) + 1:07d}"
        households[hid] = head
        join(hid, head, head, "Subscriber")
        a, b = adults.window(head["age"] - SPOUSE_GAP, head["age"] + SPOUSE_GAP)
        if n_adults == 2 and b > a:
            join(hid, head, take_random(adults, a, b, r)[0], "Spouse")
        for kid in take_random(young, 0, young.upto(head["age"] - PARENT_GAP), r, n_dep):
            join(hid, head, kid, "Dependent")
    attach_orphans(young, households, r)
    return households


def mean_size(members, heads):
    return len(members) / len(heads)


def assemble(members, types, shares, target, make_rng):
    """Form households; with a target mean size, first search for the family-type tilt that makes the formed households hit it.
    Children must live somewhere, so the age mix bounds what is reachable: outside that range this stops with the range.
    make_rng() returns a fresh seeded generator, so every trial is repeatable. Returns {household_id: subscriber}."""
    if target is None:
        return form_households(members, types, shares, make_rng())
    sizes = [a + d for a, d in types]
    lo_t, hi_t = float(min(sizes)), float(max(sizes))
    probe = lambda t: mean_size(members, form_households(members, types, tilt_to_mean_size(types, shares, t), make_rng()))
    lo, hi = probe(lo_t), probe(hi_t)
    if post.below(target, lo - FIT_SLACK) or post.below(hi + FIT_SLACK, target):
        raise SystemExit(f"--mean-family-size {target} is outside what this age mix allows ({lo:.2f} to {hi:.2f})")
    a, b = lo_t, hi_t
    for _ in range(14):  # pragma: no mutate (more steps only refine the tilt below what household sizes can show)
        mid = (a + b) / 2
        a, b = (mid, b) if post.below(probe(mid), target) else (a, mid)
    return form_households(members, types, tilt_to_mean_size(types, shares, (a + b) / 2), make_rng())
