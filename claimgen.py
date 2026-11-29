#!/usr/bin/env python3
"""claimgen: synthetic medical + pharmacy claims with population-level targets.

Stdlib only. Every modelling choice is explained in SOURCES.md.
"""
import argparse
import csv
import functools
import json
import sys
import math
import random
import statistics
from collections import defaultdict
import datetime
from datetime import date, timedelta
from pathlib import Path

import households
import plans
import post
import table_sets

PAID_RATIO = 0.8  # plan pays 80% of allowed; assumption, see SOURCES.md

# Chronic conditions. Prevalence(age, sex) = pmax * logistic((age - a50) / s) * sex_mult.
# meds: (drug, median allowed cost per 30-day fill in USD, placeholder).
# visit: office-visit median allowed USD. admit/ed: annual probability given the condition.
COND = [
    dict(name="Essential hypertension", icd="I10", pmax=.65, a50=50, s=12, amin=18, sex=(1, 1),
         meds=[("lisinopril", 12), ("amlodipine", 12), ("hydrochlorothiazide", 10)], lab="80053", admit=.01, ed=.02),
    dict(name="Type 2 diabetes", icd="E11.9", pmax=.25, a50=55, s=12, amin=18, sex=(1, 1.1),
         meds=[("metformin", 10), ("glipizide", 12), ("insulin glargine", 320)], lab="83036", admit=.04, ed=.05),
    dict(name="Hyperlipidemia", icd="E78.5", pmax=.50, a50=50, s=12, amin=18, sex=(1, 1.1),
         meds=[("atorvastatin", 14), ("simvastatin", 10)], lab="80061", admit=0, ed=0),
    dict(name="Asthma", icd="J45.909", pmax=.09, a50=3, s=2, amin=2, sex=(.9, 1),
         meds=[("albuterol inhaler", 45), ("fluticasone inhaler", 280)], lab=None, admit=.01, ed=.06),
    dict(name="Depression", icd="F32.A", pmax=.14, a50=16, s=4, amin=12, sex=(1.5, .7),
         meds=[("sertraline", 12), ("escitalopram", 14), ("bupropion", 20)], lab=None, admit=.01, ed=.02),
    dict(name="Hypothyroidism", icd="E03.9", pmax=.12, a50=45, s=12, amin=18, sex=(2.5, .4),
         meds=[("levothyroxine", 15)], lab="84443", admit=0, ed=0),
    dict(name="COPD", icd="J44.9", pmax=.14, a50=62, s=8, amin=40, sex=(1, 1),
         meds=[("tiotropium inhaler", 450), ("albuterol inhaler", 45)], lab=None, admit=.12, ed=.12),
    dict(name="Heart failure", icd="I50.9", pmax=.09, a50=72, s=8, amin=40, sex=(.9, 1.1),
         meds=[("furosemide", 10), ("carvedilol", 14), ("sacubitril/valsartan", 520)], lab="80048", admit=.20, ed=.15),
    dict(name="GERD", icd="K21.9", pmax=.20, a50=45, s=15, amin=12, sex=(1, 1),
         meds=[("omeprazole", 12), ("pantoprazole", 14)], lab=None, admit=0, ed=.01),
    dict(name="Osteoarthritis", icd="M19.90", pmax=.35, a50=60, s=10, amin=30, sex=(1.2, .9),
         meds=[("meloxicam", 12), ("naproxen", 10)], lab=None, admit=0, ed=.01),
]
# Acute episodes: (icd, name, drug, drug median, female-only?)
ACUTE = [("J01.90", "acute sinusitis", "amoxicillin", 12, False),
         ("N39.0", "urinary tract infection", "nitrofurantoin", 25, True),
         ("J02.9", "acute pharyngitis", "azithromycin", 20, False),
         ("J06.9", "upper respiratory infection", None, 0, False)]
# Preventive visit CPT by age at service.
PREV = [(1, "99391"), (5, "99392"), (12, "99394"), (18, "99395"), (40, "99396"), (200, "99397")]
# Median allowed USD per medical service (placeholders, see SOURCES.md).
COST = {"99213": 110, "99214": 160, "preventive": 150, "lab": 25, "ed": 900, "inpatient": 14000, "acute": 110}


# Specialty drugs: (drug, median allowed per 30-day fill, icd). Placeholders.
SPECIALTY = [("adalimumab", 6500, "M06.9"), ("ustekinumab", 12000, "L40.0"), ("dupilumab", 3800, "L20.9"),
             ("tirzepatide", 1100, "E66.9"), ("oral oncolytic", 15000, "C80.1")]
SPECIALTY_W = [.25, .1, .2, .4, .05]
BANDS = [(20, "0-19"), (30, "20-29"), (40, "30-39"), (50, "40-49"), (60, "50-59"), (70, "60-69"), (999, "70+")]
# Drug classes that map onto a modelled condition (matched as substrings of "class group", upper case), so table-drawn
# drugs also drive medical claims. Covers the MEPS class names and other common ones.
CLASS_COND = [("ANTIDEPRESSANT", "F32.A"), ("ANTIHYPERLIPIDEMIC", "E78.5"), ("ANTIDIABETIC", "E11.9"),
              ("ANTIHYPERTENSIVE", "I10"), ("ANGIOTENSIN", "I10"), ("BETA", "I10"), ("CALCIUM CHANNEL", "I10"),
              ("DIURETIC", "I10"), ("THYROID", "E03.9"), ("BRONCHODILATOR", "J45.909"), ("PROTON PUMP", "K21.9"),
              ("H2 ANTAGONIST", "K21.9"), ("ULCER DRUGS", "K21.9")]
FILL_JITTER = .1  # fill-to-fill price noise for one member and drug; the rest of the spread is between members. Assumption.
FRAILTY_SHAPE = 1.5  # member-level multiplier on class probabilities (gamma, mean 1); makes drug counts over-dispersed. Assumption.
STALE_YEARS = 3  # warn when claims start more than this many years after the national tables' data year
class PriceIndex:
    """Yearly US CPI for medical care (price_index.csv). Years after the last one grow at the mean rate of the last four steps."""
    def __init__(self, by_year):
        self.by_year = dict(sorted(by_year.items()))
        ys = list(self.by_year)[-5:]
        self.growth = (self.by_year[ys[-1]] / self.by_year[ys[0]]) ** (1 / max(len(ys) - 1, 1))
    @classmethod
    def load(cls, path=None):
        with open(path or table_sets.prices(table_sets.newest()), newline="") as f:  # pragma: no mutate (newline="" is a no-op on POSIX for this file)
            return cls({int(r["year"]): float(r["index"]) for r in csv.DictReader(f)})
    def index(self, year):
        first, last = min(self.by_year), max(self.by_year)
        if year > last:  # pragma: no mutate (at year == last the growth factor is 1, same result)
            return self.by_year[last] * self.growth ** (year - last)
        return self.by_year[max(year, first)]
    def factor(self, from_year, to_year):
        return self.index(to_year) / self.index(from_year)
def lower_gamma_share(k, x):
    """Regularized lower incomplete gamma P(k, x): the share of a gamma(k, 1) distribution below x (series, in logs)."""
    if x <= 0:
        return 0.0
    term = total = 1.0 / k
    n = 1
    while term > total * 1e-14:  # pragma: no mutate (>= adds one more term of relative size 1e-14)
        term *= x / (k + n)
        total += term
        n += 1
    return min(math.exp(k * math.log(x) - x - math.lgamma(k)) * total, 1.0)
@functools.lru_cache(maxsize=None)
def gamma_median(k):
    """Median of a gamma(k, 1) distribution: the x where P(k, x) = 0.5, found by bisection (the median always lies below k + 1)."""
    lo, hi = 0.0, k + 1.0
    for _ in range(80):  # pragma: no mutate (more steps only shrink the bracket below float precision)
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if post.below(lower_gamma_share(k, mid), 0.5) else (lo, mid)
    return (lo + hi) / 2
def table_year(path):
    """Data year of a national table, from the tables.json written next to it by build_national_tables.py.
    None when there is no tables.json or it does not list this file (a custom table kept in the same folder, for example)."""
    if not path:
        return None
    meta = Path(path).with_name("tables.json")  # pragma: no mutate (name case is a no-op on macOS)
    info = json.loads(meta.read_text()) if meta.exists() else {}
    return info.get("data_year") if Path(path).name in info.get("files", []) else None
def inflate(rows, date_key, data_year, prices):
    """Move allowed amounts from the table's data year to each claim's own year."""
    for x in rows:
        x["allowed"] *= prices.factor(data_year, x[date_key].year)
def band_of(age):
    return next(i for i, (lim, _) in enumerate(BANDS) if age < lim)
def legacy(name, price, days=30, maint=True):
    return dict(name=name, ppd=price / days, sd=None, days=[(days, 1.0)], maint=maint, net=None, ndc=[], klass="", group="",
                rxcui="", ingredient="", atc_classes="", products=[])
NO_PRODUCT = dict(strength="", dose_form="", ndc="", product_rxcui="")
def parse_products(text):
    """[(product, share)] from "strength~unit~form~ndc9[~rxcui]=share;..."; product is a dict of the claim's product fields."""
    out = []
    for entry in filter(None, text.split(";")):
        key, share = entry.split("=")
        strength, unit, form, ndc, *code = key.split("~")
        out.append((dict(strength=f"{strength} {unit}".strip(), dose_form=form, ndc=ndc, product_rxcui=(code or [""])[0]), float(share)))
    return out
def load_table(path):
    cl = {}
    with open(path, newline="") as f:  # pragma: no mutate (newline="" is a no-op on POSIX for this file)
        for row in csv.DictReader(f):
            c = cl.setdefault(row["class_"], dict(name=f'{row["class_"]} {row["group"]}'.upper(), fr=float(row["f_ratio"]),
                                                  prev=[float(row["prev_" + b]) for _, b in BANDS],
                                                  net=(float(row["net_p0"]), float(row["net_p1"]), float(row["net_mid"])),
                                                  drugs=[], w=[]))
            days = [(int(d), float(p)) for d, p in (x.split(":") for x in row["days"].split(";"))]
            c["drugs"].append(dict(name=row["drug"].lower(), ppd=float(row["gross_per_day"]),
                                   sd=min(max(float(row["gpd_logsd"]), .2), 1.2), days=days, maint=float(row["maint"]) > .5, net=c["net"],
                                   ndc=[(k, float(v)) for k, v in (x.split(":") for x in row["ndc"].split(";"))] if row.get("ndc") else [],
                                   klass=row["class_"], group=row["group"], rxcui=row.get("rxcui", ""),
                                   ingredient=row.get("ingredient", ""), atc_classes=row.get("atc_classes", ""),
                                   products=parse_products(row.get("products", ""))))
            c["w"].append(float(row["drug_share"]))
    return list(cl.values())
EVENTS = ["office", "outpatient", "er", "inpatient", "other"]
# Extra utilisation per modelled chronic condition, by event type (relative to a member with none). Placeholder, see SOURCES.md.
COND_UTIL = dict(office=.25, outpatient=.25, er=.25, inpatient=.6, other=.25)
# Claim attributes per event type: (claim_type, place of service, procedure code)
EVENT_CLAIM = dict(office=("professional", "11", "99213"), outpatient=("institutional", "22", "G0463"),
                   er=("institutional", "23", "99284"), inpatient=("institutional", "21", "DRG"),
                   other=("professional", "99", "E0601"))
OTHER_CODES = ["E0601", "A4253", "L1832", "V2020", "A0427", "E1390"]  # DME, supplies, ambulance. Placeholder codes for MEPS "other medical".
# Representative codes for diagnosis groups the national dx table does not cover (it is built from self-reported conditions).
FALLBACK_DX = {"A": ["A09", "A49"], "B": ["B34", "B35"], "C": ["C50", "C61", "C34", "C18"], "D_neo": ["D22", "D12", "D25"],
               "D_other": ["D64", "D50"], "E": ["E11", "E78", "E66"], "F": ["F32", "F41"], "G": ["G43", "G47"], "H": ["H52", "H66"],
               "I": ["I10", "I25"], "J": ["J06", "J45"], "K": ["K21", "K59"], "L": ["L30", "L70"], "M": ["M54", "M25"],
               "N": ["N39", "N92"], "O": ["O80", "O26"], "P": ["P07"], "Q": ["Q21"], "R": ["R10", "R07", "R05"],
               "S": ["S93", "S61"], "T": ["T78"], "U": ["U07"], "Z": ["Z00", "Z23"]}
def dx_group(icd):
    """First letter of the dx, with D split into neoplasm (D00-D49) and other,."""
    c = (icd or "?").strip().upper()
    if c[:1] == "D":
        return "D_neo" if c[1:3].isdigit() and int(c[1:3]) <= 49 else "D_other"
    return c[:1] if c[:1].isalpha() else "other"
def parse_mix(text):
    """Parse "E=.03,I=.07" into {group: share}. Groups are dx letters plus D_neo and D_other."""
    out = {}
    for part in filter(None, (text or "").split(",")):
        k, v = part.split("=")
        if k.strip() not in FALLBACK_DX or float(v) < 0:
            raise ValueError(part)
        out[k.strip()] = float(v)
    if text and sum(out.values()) <= 0:
        raise ValueError(text)
    return out
def event_scales(text):
    """Parse "office=1.5,er=2" into a dict covering every event type (missing types are 1)."""
    out = dict.fromkeys(EVENTS, 1.0)
    for part in filter(None, (text or "").split(",")):
        k, v = part.split("=")
        if k.strip() not in out or float(v) <= 0:
            raise ValueError(part)
        out[k.strip()] = float(v)
    return out
def load_medical(path):
    """medical_table.csv plus the dx_table.csv next to it (both built by build_national_tables.py)."""
    mt = {e: [None] * len(BANDS) for e in EVENTS}
    with open(path, newline="") as f:  # pragma: no mutate (newline="" is a no-op on POSIX for this file)
        for row in csv.DictReader(f):
            nights = [(int(k), float(v)) for k, v in (x.split(":") for x in row["nights"].split(";"))] if row["nights"] else None
            mt[row["event"]][[b for _, b in BANDS].index(row["band"])] = dict(
                rate=float(row["rate"]), shape=float(row["shape"]), median=float(row["cost_median"]), sd=float(row["cost_logsd"]),
                net=(float(row["net_p0"]), float(row["net_p1"]), float(row["net_mid"])), nights=nights)
    dx = {}
    with open(Path(path).with_name("dx_table.csv"), newline="") as f:  # pragma: no mutate (newline and name case are no-ops on macOS)
        for row in csv.DictReader(f):
            k = (row["event"], [b for _, b in BANDS].index(row["band"]))
            dx.setdefault(k, ([], []))
            dx[k][0].append(row["icd"])
            dx[k][1].append(float(row["share"]))
    return mt, dx
def net_ratio(r, net):
    p0, p1, mid = net
    u = r.random()
    return 0.0 if post.below(u, p0) else 1.0 if post.below(u, p0 + p1) else r.betavariate(mid * 4, (1 - mid) * 4)
def national_bands(population, folder):
    """Age-band string for --age-dist us|private from national_age_bands.csv (built by build_national_tables.py from MEPS)."""
    with open(Path(folder) / "national_age_bands.csv", newline="") as f:  # pragma: no mutate (newline and name case are no-ops on macOS)
        shares = {r["band"]: r["share"] for r in csv.DictReader(f) if r["population"] == population}
    return ",".join(f"{b.replace('+', '-99')}:{s}" for b, s in shares.items())
def band_weights(xs, text):
    """Grid weights from "lo-hi:share,..." (inclusive year ranges, uniform inside each)."""
    w = [0.0] * len(xs)
    for part in text.split(","):
        rng, share = part.split(":")
        lo, hi = (int(v) for v in rng.split("-"))
        for i, x in enumerate(xs):
            if lo <= int(x) <= hi:
                w[i] += float(share) / ((hi + 1 - lo) * 2)
    return w
def split_weights(xs, c, scale, shape):
    """Two-piece generalised normal around centre c: exp(-0.5 * |z|^p), z = (x - c) / scale; p = 2 is a normal tail.
    scale and shape are (low, high) pairs."""
    side = [0 if x < c else 1 for x in xs]  # pragma: no mutate (at x == c both tails give exponent 0)
    e = [.5 * (abs(x - c) / scale[k]) ** shape[k] for x, k in zip(xs, side)]
    return [math.exp(min(e) - v) for v in e]  # shift by min exponent so far-away centres do not underflow
def grid_mean(xs, w):
    return sum(x * v for x, v in zip(xs, w)) / sum(w)
def solve_split(a, xs):
    """Bisect the centre so the truncated mean equals --mean-age."""
    scale, shape = (a.age_scale_low or a.age_sd, a.age_scale_high or a.age_sd), (a.age_shape_low, a.age_shape_high)
    mean = lambda c: grid_mean(xs, split_weights(xs, c, scale, shape))
    lo, hi = -150.0, 250.0  # pragma: no mutate (any bracket wide enough to hold the centre converges to it)
    if not mean(lo) < a.mean_age < mean(hi):
        raise SystemExit("--mean-age is unreachable with these --age-scale/--age-shape values")
    for _ in range(60):  # pragma: no mutate (more steps only shrink the bracket below float precision)
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if post.below(mean(mid), a.mean_age) else (lo, mid)
    return split_weights(xs, (lo + hi) / 2, scale, shape)
def age_grid(a):
    """Weights on a 0.5-year grid for --age-dist split|bands|us|private."""
    xs = [i * .5 + .25 for i in range(200)]
    if a.age_dist == "split":
        return xs, solve_split(a, xs)
    return xs, band_weights(xs, a.age_bands if a.age_dist == "bands" else national_bands(a.age_dist, a.table_dir))
def sample_ages(a, r):
    if a.age_dist == "beta":
        m = a.mean_age / 100
        k = m * (1 - m) / (a.age_sd / 100) ** 2 - 1
        if k <= 0:
            raise SystemExit("--age-sd is too large for --mean-age (Beta distribution is undefined)")
        return [r.betavariate(m * k, (1 - m) * k) * 100 for _ in range(a.members)]
    xs, w = age_grid(a)
    return [x + r.uniform(-.25, .25) for x in r.choices(xs, w, k=a.members)]
def logistic(x):
    return 1 / (1 + math.exp(-x))  # pragma: no mutate (prevalence is only used as relative weights, so any scale gives the same draws)


def prevalence(c, age, sex):
    if age < c["amin"]:
        return 0.0
    return c["pmax"] * logistic((age - c["a50"]) / c["s"]) * c["sex"][sex == "M"]  # below 1 for every built-in condition


def poisson(r, lam):
    L, k, p = math.exp(-lam), 0, 1.0  # shortcut: Knuth, fine for lam < ~30
    while True:
        p *= r.random()
        if p <= L:  # pragma: no mutate (p is a continuous product of draws, so p == L never happens)
            return k
        k += 1


def table_draw(a, r, T, age, sex):
    """Draw drug classes from the drug table. Classes tied to a modelled condition also create that condition."""
    by_icd = {c["icd"]: c for c in COND}
    conds, bg, f = {}, [], r.gammavariate(FRAILTY_SHAPE, 1 / FRAILTY_SHAPE)
    b = band_of(age)
    for cl in T:
        p = cl["prev"][b] / (.5 * cl["fr"] + .5) * (cl["fr"] if sex == "F" else 1)
        if not post.chance(r, p * a.rx_scale * f):
            continue
        dg = r.choices(cl["drugs"], cl["w"])[0]
        c = by_icd.get(next((icd for k, icd in CLASS_COND if k in cl["name"]), None))
        if c and age >= c["amin"]:
            conds.setdefault(c["icd"], (c, []))[1].append(dg)
        else:
            bg.append(dg)
    return list(conds.values()), bg
def legacy_conditions(r, n, age, sex):
    """Built-in condition model: draw conditions by age/sex prevalence until n chronic drugs are assigned."""
    pool, conds, got = list(COND), [], 0
    while got < n:
        w = [prevalence(c, age, sex) for c in pool]
        if sum(w) <= 0:
            break  # nothing eligible left: member ends up below target
        c = r.choices(pool, w)[0]
        pool.remove(c)
        take = min(n - got, 1 + post.chance(r, .3), len(c["meds"]))
        conds.append((c, [legacy(*d) for d in r.sample(c["meds"], take)]))
        got += take
    return conds
def maybe_specialty(a, r, age):
    if not post.chance(r, a.specialty_rate * (1 if age >= 18 else .3)):
        return None
    drug, price, icd = r.choices(SPECIALTY, SPECIALTY_W)[0]
    return legacy(drug, price), icd
def make_members(a, r, T=None):
    ages = sample_ages(a, r)
    burden = lambda x: 0.15 + (x / 70) ** 1.5  # relative chronic-med burden by age
    scale = a.avg_meds / statistics.fmean(burden(x) for x in ages)
    start = date(a.start_year, 1, 1)
    out = []
    for i, age in enumerate(ages):
        sex = "F" if post.chance(r, a.pct_female) else "M"
        mean = scale * burden(age)
        n = poisson(r, r.gammavariate(2, mean / 2)) if mean > 0 else 0  # negative binomial
        conds, bg = table_draw(a, r, T, age, sex) if T else (legacy_conditions(r, n, age, sex), [])
        out.append(dict(id=f"M{i + 1:07d}", sex=sex, age=age, dob=start - timedelta(days=int(age * 365.25)),
                        conds=conds, bg=bg, adherence=r.betavariate(6, 2),
                        specialty=None if T else maybe_specialty(a, r, age)))
    return out
def build_pool(DX):
    """{(event, band, dx group): (codes, weights)} from the national dx table."""
    pool = {}
    for (ev, b), (icds, w) in (DX or {}).items():
        for i, x in zip(icds, w):
            codes = pool.setdefault((ev, b, dx_group(i)), ([], []))
            codes[0].append(i)
            codes[1].append(x)
    return pool
def allowed(g, m, age):
    """Pregnancy codes only for women 15-49, perinatal codes only under 1."""
    return not ((g == "O" and not (m["sex"] == "F" and 15 <= age < 50)) or (g == "P" and age >= 1))
class DxMix:
    """--dx-mix: pick a diagnosis group from target shares, then a code inside it."""
    def __init__(self, mix, DX, members):
        self.mix, self.norm, self.pool = mix, sum(mix.values()), build_pool(DX)
        # share of members eligible for each restricted group, so its population share holds
        self.share = {g: max(sum(allowed(g, m, int(m["age"])) for m in members) / len(members), 1e-3) if members else 1.0
                      for g in mix}
    def weights(self, m, age):
        w = {g: v / self.norm for g, v in self.mix.items()}
        for g in ("O", "P"):  # zero where impossible, boosted where possible
            if g not in w:
                continue
            if not allowed(g, m, age):
                w[g] = 0.0
                continue
            p = min(w[g] / self.share[g], .95)
            rest = sum(v for k, v in w.items() if k != g) or 1.0  # pragma: no mutate (when the others sum to 0 they are all 0, so any divisor gives the same weights)
            w = {k: v * (1 - p) / rest if k != g else p for k, v in w.items()}
        return w
    def pick(self, r, m, ev, b, age):
        """A group, then one of the member's own conditions in it (70%) or a national code from it."""
        w = self.weights(m, age)
        g = r.choices(list(w), list(w.values()) if any(w.values()) else list(self.mix.values()))[0]
        own = [c["icd"] for c, _ in m["conds"] if dx_group(c["icd"]) == g]
        if own and post.chance(r, .7):
            return r.choice(own)
        codes = self.pool.get((ev, b, g))
        return r.choices(*codes)[0] if codes else r.choice(FALLBACK_DX[g])
MAX_DX = 12     # most diagnosis codes on one claim
OWN_DX_P = .7   # chance an extra code is one of the member's own conditions, when any are left. Assumption.
def load_dx_counts(path):
    """{(event, band): (counts, shares)} from dx_count_table.csv, or None when the file is missing (tables from before it existed)."""
    if not Path(path).exists():
        return None
    out = {}
    with open(path, newline="") as f:  # pragma: no mutate (newline="" is a no-op on POSIX for this file)
        for row in csv.DictReader(f):
            ns, ws = out.setdefault((row["event"], [b for _, b in BANDS].index(row["band"])), ([], []))
            ns.append(int(row["n"]))
            ws.append(float(row["share"]))
    return out
class SecondaryDx:
    """More diagnosis codes per claim. How many comes from the national table (MEPS conditions linked to each event) or from
    --dx-per-claim; the codes come from the member's own conditions first, then the national diagnosis mix."""
    def __init__(self, a, counts, DX):
        self.mean, self.counts, self.DX, self.start = a.dx_per_claim, counts, DX, a.start_year
    def count(self, r, ev, b):
        if self.mean is not None:
            return min(1 + poisson(r, self.mean - 1), MAX_DX)
        ns, ws = self.counts[(ev, b)]
        return r.choices(ns, ws)[0]
    def new_code(self, r, own, codes, ev, b):
        """One code not already on the claim: an own condition, else up to 6 draws from the national mix (None if all repeat)."""
        icds, w = self.DX[(ev, b)]
        if own and post.chance(r, OWN_DX_P):
            return own.pop()
        return next((c for c in (r.choices(icds, w)[0] for _ in range(6)) if c not in codes), None)
    def extra_codes(self, r, m, primary, ev, b, n):
        codes, own = [primary], [c["icd"] for c, _ in m["conds"] if c["icd"] != primary]
        r.shuffle(own)
        for _ in range(n - 1):
            code = self.new_code(r, own, codes, ev, b)
            if code and code not in codes:
                codes.append(code)
        return codes[1:]
    def apply(self, members, med, r):
        by = {m["id"]: m for m in members}
        for x in med:
            m, ev = by[x["member_id"]], post.POS_EVENT.get(x["place_of_service"], "office")
            b = band_of(m["age"] + x["service_date"].year - self.start)
            n = self.count(r, "office" if ev == "other" else ev, b)
            x["dx_secondary"] = ";".join(self.extra_codes(r, m, x["dx"], ev, b, n))
class Generator:
    """Draws every member-year of claims. One instance per run; all randomness comes from one seeded stream."""
    def __init__(self, a):
        self.a, self.r = a, random.Random(a.seed)
        self.T = load_table(a.drug_table) if a.drug_table else None
        self.members = make_members(a, self.r, self.T)
        self.med, self.rx, self.n = [], [], 0
        self.MT, self.DX = load_medical(a.medical_table) if a.medical_table else (None, None)
        self.ev_scale, self.cost_scale = event_scales(a.event_scale), event_scales(a.event_cost_scale)
        mix = parse_mix(a.dx_mix)
        self.dxmix = DxMix(mix, self.DX, self.members) if mix else None
        self.avg_w = self.band_weights() if self.MT else {}
        self.med_year, self.rx_year = table_year(a.medical_table), table_year(a.drug_table)
    def years(self):
        return range(self.a.start_year, self.a.start_year + self.a.years)
    def band_weights(self):
        """Mean of (1 + util * conditions) per year, event and age band, so national rates are preserved on average."""
        out = {}
        for y in self.years():
            for ev in EVENTS:
                tot, cnt = defaultdict(float), defaultdict(int)
                for m in self.members:
                    b = band_of(m["age"] + y - self.a.start_year)
                    tot[b] += 1 + COND_UTIL[ev] * len(m["conds"])
                    cnt[b] += 1
                for b in range(len(BANDS)):
                    out[(y, ev, b)] = tot[b] / cnt[b] if cnt[b] else 1.0
        return out
    def cost(self, median, s):
        """One cost draw. s is the spread in lognormal-sigma units; --cost-dist picks the family."""
        a, r = self.a, self.r
        if a.cost_dist == "gamma":  # shape 1/s^2 (coefficient of variation s), scaled so the median is exact
            k = 1 / s ** 2
            return r.gammavariate(k, median / gamma_median(k))
        if a.cost_dist == "pareto":  # alpha = tail_alpha / s; xm set so the median is exact
            al = a.tail_alpha / s
            return median / 2 ** (1 / al) * r.paretovariate(al)
        return r.lognormvariate(math.log(median), s)
    def day(self, y):
        return date(y, 1, 1) + timedelta(days=self.r.randrange(365))
    def medical(self, m, d, ctype, dx, proc, pos, median, end=None, s=None, ratio=None):
        self.n += 1
        end = end or d
        allowed = self.cost(median, self.a.cost_sigma if s is None else s)
        ratio = PAID_RATIO if ratio is None else ratio
        self.med.append(dict(claim_id=f"C{self.n:09d}", member_id=m["id"], claim_type=ctype, service_date=d, discharge_date=end,
                             dx=dx, procedure_code=proc, place_of_service=pos, allowed=allowed, ratio=ratio))
        return self.med[-1]
    def event_dx(self, m, ev, b, age):
        nc = len(m["conds"])
        if self.dxmix:
            return self.dxmix.pick(self.r, m, ev, b, age)
        icds, w = self.DX[(ev, b)]
        return self.r.choice([c["icd"] for c, _ in m["conds"]]) if nc and post.chance(self.r, min(.8, .25 * nc)) else self.r.choices(icds, w)[0]
    def event_claim(self, ev, row, dx, age, d):
        """(procedure code, discharge date, median cost) for one national event."""
        r = self.r
        proc = EVENT_CLAIM[ev][2]
        if ev == "other":
            proc = r.choice(OTHER_CODES)
        if ev == "office":
            proc = next(c for lim, c in PREV if age < lim) if dx.startswith("Z00") else r.choice(["99213", "99214"])
        median, end = row["median"] * self.cost_scale[ev], None
        if ev == "inpatient":
            ks, ps = zip(*row["nights"])
            los = r.choices(ks, ps)[0]
            end = d + timedelta(days=los)
            median *= (los / sum(k * p for k, p in row["nights"])) ** .7  # longer stays cost more; sub-linear
        return proc, end, median
    def event_count(self, m, y, b, ev):
        row, r = self.MT[ev][b], self.r
        k = row["shape"] * self.a.util_shape_scale
        mean = row["rate"] * self.ev_scale[ev] * (1 + COND_UTIL[ev] * len(m["conds"])) / self.avg_w[(y, ev, b)] * r.gammavariate(k, 1 / k)
        return poisson(r, min(mean, 150))
    def national_events(self, m, y, age, b):
        """Draw this member-year's events from the national rates; each event gets a dx and a net/gross outcome."""
        made = []  # this member-year's office visits, so each treated condition can be tied to at least one of them
        for ev in EVENTS:
            row = self.MT[ev][b]
            for _ in range(self.event_count(m, y, b, ev)):
                d = self.day(y)
                dx = self.event_dx(m, ev, b, age)
                proc, end, median = self.event_claim(ev, row, dx, age, d)
                ctype, pos, _ = EVENT_CLAIM[ev]
                x = self.medical(m, d, ctype, dx, proc, pos, median, end, row["sd"], net_ratio(self.r, row["net"]))
                if ev == "office":
                    made.append(x)
        self.link_conditions(m, y, b, made)
    def link_conditions(self, m, y, b, made):
        """A member on treatment for a condition has a visit coded to it (85%): relabel one office visit, or add one if there are none."""
        if self.dxmix:
            return  # --dx-mix owns the diagnosis shares
        r, row = self.r, self.MT["office"][b]
        have = {x["dx"][:3] for x in made}
        own = {k["icd"][:3] for k, _ in m["conds"]}
        for c, _ in m["conds"]:
            if c["icd"][:3] in have or not post.chance(r, .85):
                continue
            free = [x for x in made if x["dx"][:3] not in own]
            if free:
                r.choice(free)["dx"] = c["icd"]
            else:
                made.append(self.medical(m, self.day(y), "professional", c["icd"], r.choice(["99213", "99214"]), "11",
                                         row["median"] * self.cost_scale["office"], None, row["sd"], net_ratio(r, row["net"])))
            have.add(c["icd"][:3])
    def fill(self, m, d, dg, ds, dx, ratio, product, level):
        self.n += 1
        allowed = level * self.r.lognormvariate(0, FILL_JITTER)
        self.rx.append(dict(claim_id=f"C{self.n:09d}", member_id=m["id"], claim_type="pharmacy", fill_date=d, drug_name=dg["name"],
                            **product, rxcui=dg["rxcui"], ingredient=dg["ingredient"], atc_classes=dg["atc_classes"], drug_class=dg["klass"],
                            drug_group=dg["group"], maintenance=dg["maint"], days_supply=ds,
                            dx=dx, allowed=allowed, ratio=ratio))
    def pick_product(self, dg):
        """One product (strength, form and its package) per member-drug; tables without products give only an NDC."""
        if dg["products"]:
            return self.r.choices(*zip(*dg["products"]))[0]
        return dict(NO_PRODUCT, ndc=self.r.choices(*zip(*dg["ndc"]))[0] if dg["ndc"] else "")
    def schedule(self, m, y, dg, dx, d0=None):
        """One member's fills of one drug in year y: a single fill, or a refill every days-supply for maintenance drugs."""
        r = self.r
        ds = r.choices(*zip(*dg["days"]))[0] if len(dg["days"]) > 1 else dg["days"][0][0]
        ratio = net_ratio(r, dg["net"]) if dg["net"] else PAID_RATIO  # one benefit outcome per member-drug, not per fill
        product = self.pick_product(dg)
        s = self.a.cost_sigma / 2 if dg["sd"] is None else dg["sd"]
        level = self.cost(dg["ppd"] * ds, math.sqrt(max(s * s - FILL_JITTER ** 2, .05 ** 2)))  # price level of this member's fills
        if not dg["maint"]:
            return self.fill(m, d0 or self.day(y), dg, ds, dx, ratio, product, level)
        d = date(y, 1, 1) + timedelta(days=r.randrange(ds))
        while d.year == y:
            if post.chance(r, m["adherence"]):
                self.fill(m, d, dg, ds, dx, ratio, product, level)
            d += timedelta(days=ds)
    def condition_visits(self, m, y, c):
        """Built-in condition model: office visits and labs, then possible ED visit and admission."""
        r = self.r
        for _ in range(min(1 + poisson(r, 2), 6)):
            d = self.day(y)
            self.medical(m, d, "professional", c["icd"], r.choice(["99213", "99214"]), "11", COST["99213"])
            if c["lab"] and post.chance(r, .7):
                self.medical(m, d, "professional", c["icd"], c["lab"], "81", COST["lab"])
        if post.chance(r, c["ed"]):
            self.medical(m, self.day(y), "institutional", c["icd"], "99284", "23", COST["ed"])
        if post.chance(r, c["admit"]):
            d, los = self.day(y), 2 + poisson(r, 3)
            self.medical(m, d, "institutional", c["icd"], "DRG", "21", COST["inpatient"] * los / 5, d + timedelta(days=los))
    def condition_year(self, m, y, c, drugs):
        if not self.MT:
            self.condition_visits(m, y, c)
        for dg in drugs:
            self.schedule(m, y, dg, c["icd"])
    def acute_episodes(self, m, y, age):
        r = self.r
        for _ in range(0 if self.MT else poisson(r, 0.8 + (1.0 if age < 12 else 0))):
            icd, _name, drug, price, f_only = r.choice([x for x in ACUTE if not x[4] or m["sex"] == "F"])
            d = self.day(y)
            self.medical(m, d, "professional", icd, "99213", "11", COST["acute"])
            if drug and not self.T and post.chance(r, .6):
                self.schedule(m, y, legacy(drug, price, 10, False), icd, d)  # pragma: no mutate (y is unused when a fill date is given for a non-maintenance drug)
    def member_year(self, m, y):
        age = m["age"] + (y - self.a.start_year)
        if self.MT:
            self.national_events(m, y, age, band_of(age))
        else:
            prev = next(c for lim, c in PREV if age < lim) if age >= 1 else "99391"
            self.medical(m, self.day(y), "professional", "Z00.00" if age >= 18 else "Z00.129", prev, "11", COST["preventive"])
        for c, drugs in m["conds"]:
            self.condition_year(m, y, c, drugs)
        for dg in m["bg"]:
            self.schedule(m, y, dg, "")
        if m["specialty"]:
            self.schedule(m, y, *m["specialty"])
        self.acute_episodes(m, y, age)
    def inflate(self, rx):
        """Move national-table costs to each claim's year, unless --no-inflation."""
        if self.a.no_inflation:
            return
        prices = PriceIndex.load(table_sets.prices(self.a.table_dir))
        for part, key, year in ((self.med, "service_date", self.med_year), (rx, "fill_date", self.rx_year)):
            if year:
                inflate(part, key, year, prices)
    def finish(self):
        """Dedup, rescale to --mean-claim-cost, turn net/gross ratios into paid, round."""
        a, rx = self.a, self.rx
        if a.dedup:  # keep each member's earliest fill per drug
            first = {}
            for x in sorted(rx, key=lambda x: x["fill_date"]):
                first.setdefault((x["member_id"], x["drug_name"]), x)
            rx = list(first.values())
        self.inflate(rx)
        rows = self.med + rx
        if a.mean_claim_cost and rows:
            k = a.mean_claim_cost / statistics.fmean(x["allowed"] for x in rows)
            for x in rows:
                x["allowed"] *= k
        for x in rows:
            x["paid"] = round(x["allowed"] * x.pop("ratio"), 2)
            x["allowed"] = round(x["allowed"], 2)
        return self.members, self.med, rx
    def run(self):
        for m in self.members:
            for y in self.years():
                self.member_year(m, y)
        return self.finish()
def generate(a):
    return Generator(a).run()
def write(path, rows, fields):
    with open(path, "w", newline="") as f:  # pragma: no mutate (newline="" is a no-op on POSIX)
        w = csv.DictWriter(f, fields)
        w.writeheader()
        w.writerows(rows)


def summarize(a, members, med, rx):
    rows = med + rx
    per = {m["id"]: 0.0 for m in members}
    for x in rows:
        per[x["member_id"]] += x["allowed"]
    costs = sorted(per.values())
    q = lambda p: costs[int(p * len(costs))]
    top = sum(costs[-max(len(costs) // 10, 1):]) / max(sum(costs), 1e-9)
    return {
        "members": len(members),
        "mean_age": round(statistics.fmean(m["age"] for m in members), 1),
        "pct_female": round(sum(m["sex"] == "F" for m in members) / len(members), 3),
        "avg_chronic_meds": round(statistics.fmean(sum(len(d) for _, d in m["conds"]) for m in members), 2),
        "claims": len(rows),
        "mean_claim_cost": round(statistics.fmean(x["allowed"] for x in rows), 2) if rows else 0,
        "annual_cost_per_member_p50/p90/p99": [round(q(p) / a.years, 0) for p in (.5, .9, .99)],
        "top10pct_share_of_spend": round(top, 3),
    }


def build_parser():
    p = argparse.ArgumentParser(description="Generate synthetic members, medical claims and pharmacy claims with population-level targets.",
                                formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    g = p.add_argument_group("population and output")
    g.add_argument("--members", type=int, default=1000, help="number of members to generate")
    g.add_argument("--years", type=int, default=1, help="number of consecutive calendar years of claims; members age one year each year")
    g.add_argument("--start-year", type=int, default=datetime.date.today().year,
                   help="first calendar year of claims (default: this year). Pin it to get the same files next year")
    g.add_argument("--no-inflation", action="store_true",
                   help="keep costs in the national tables' data-year dollars instead of moving them to each claim's year "
                        "with the CPI for medical care (price_index.csv)")
    g.add_argument("--tables", default="auto", metavar="SET",
                   help="national tables to use. auto: the newer of the bundled tables and your local ones from update_tables.py. "
                        "bundled or local: that set. A data year such as 2023, or a folder: that set. Sets the age mix, regions, "
                        "households and prices, and the --drug-table and --medical-table files when given by name only. "
                        "Pin it, with --start-year, to get the same files after an update")
    g.add_argument("--pct-female", type=float, default=.51, help="share of members who are female (0 to 1)")
    g.add_argument("--seed", type=int, default=0, help="random seed; the same flags and seed always give the same files")
    g.add_argument("--out", default="out", help="output folder for members.csv, medical_claims.csv and pharmacy_claims.csv (created if missing)")
    g = p.add_argument_group("age mix")
    g.add_argument("--age-dist", choices=["beta", "split", "bands", "us", "private"], default="beta",
                   help="shape of the age distribution. beta: smooth, set by --mean-age and --age-sd. "
                        "split: --mean-age is hit exactly and each tail is set separately by --age-scale-* and --age-shape-*. "
                        "bands: explicit shares from --age-bands (--mean-age is ignored). "
                        "us: US civilian population age mix from MEPS. private: privately insured age mix from MEPS, "
                        "closest to an employer population (us and private ignore --mean-age and need national_age_bands.csv)")
    g.add_argument("--mean-age", type=float, default=42, help="target mean age in years. Used by beta and split; ignored by bands, us and private")
    g.add_argument("--age-sd", type=float, default=22,
                   help="beta: standard deviation of age in years. split: default for --age-scale-low and --age-scale-high")
    g.add_argument("--age-scale-low", type=float, help="split only: spread of ages below the centre, in years (default --age-sd)")
    g.add_argument("--age-scale-high", type=float, help="split only: spread of ages above the centre, in years (default --age-sd)")
    g.add_argument("--age-shape-low", type=float, default=2,
                   help="split only: lower-tail shape. 2 is a normal tail, below 2 is heavier (more very young members), above 2 is lighter and boxier")
    g.add_argument("--age-shape-high", type=float, default=2,
                   help="split only: upper-tail shape. 2 is a normal tail, below 2 is heavier (more very old members), above 2 is lighter")
    g.add_argument("--age-bands",
                   help='bands only: shares by age range, for example "0-19:.2,20-39:.35,40-59:.3,60-99:.15". Ranges are inclusive and '
                        "shares are normalised; ages are uniform within a range")
    g = p.add_argument_group("pharmacy claims")
    g.add_argument("--drug-table",
                   help="drug_table.csv (national, from build_national_tables.py; or custom, from build_drug_table.py). "
                        "Draws drug classes by age and sex, prices, days supply and net/gross like the table's source. "
                        "When set, --avg-meds, --specialty-rate and --cost-sigma no longer affect pharmacy claims. Prevalence is per person, "
                        "so some members have no drugs")
    g.add_argument("--rx-scale", type=float, default=1.0,
                   help="with --drug-table only: multiplier on every class probability, so 1.2 gives about 20 percent more drugs per member")
    g.add_argument("--avg-meds", type=float, default=2.0,
                   help="without --drug-table only: mean number of chronic (maintenance) drugs per member, spread by age through the 10 built-in conditions")
    g.add_argument("--specialty-rate", type=float, default=0.0,
                   help="without --drug-table only: share of adults on one specialty drug ($1k to $15k per fill). Raises the spend tail; children get 30 percent of this rate")
    g.add_argument("--dedup", action="store_true",
                   help="keep one pharmacy row per member and drug (the earliest fill)")
    g = p.add_argument_group("medical claims")
    g.add_argument("--medical-table",
                   help="medical_table.csv from build_national_tables.py (dx_table.csv must be in the same folder). Draws office, outpatient, "
                        "ER and inpatient events from national rates, costs, length of stay, diagnoses and net/gross by age. "
                        "Without it, medical claims come only from the built-in conditions, with placeholder costs")
    g.add_argument("--event-scale", default="",
                   help='with --medical-table only: multiply national event rates, for example "office=1.2,er=1.5,inpatient=0.8" '
                        "(types: office, outpatient, er, inpatient; omitted types stay at 1)")
    g.add_argument("--event-cost-scale", default="",
                   help="with --medical-table only: multiply national cost per event, same format as --event-scale")
    g.add_argument("--dx-per-claim", type=float, metavar="MEAN",
                   help="with --medical-table: mean number of diagnosis codes per claim, at least 1 (1 plus a Poisson draw, up to 12). "
                        "Default: the national distribution from MEPS (about 1.1 to 1.4, from dx_count_table.csv). Extra codes go in dx_secondary, "
                        "taken from the member's own conditions first, then the national diagnosis mix; the primary dx does not change")
    g.add_argument("--dx-mix", default="",
                   help='with --medical-table only: target share of events by diagnosis group, for example "E=.1,I=.2,M=.2,Z=.5". '
                        "Groups are the ICD-10 first letter, with D_neo (D00-D49) and D_other. Shares are normalised and unlisted groups get none. "
                        "Each event picks a group, then one of the member's own conditions in it (70 percent of the time) or a national code. "
                        "Without it, dx follow the national mix and the member's conditions")
    g.add_argument("--util-shape-scale", type=float, default=1.0,
                   help="with --medical-table only: multiplier on the gamma shape of the per-member utilisation draw. "
                        "Below 1 concentrates events and spend in fewer members; above 1 spreads them evenly")
    g = p.add_argument_group("coverage, structure and export")
    g.add_argument("--turnover", type=float, default=0.0,
                   help="yearly share of members who leave, and the same share who join part-way through (0 to 1). Claims exist only inside "
                        "a member's coverage dates; eligibility.csv lists them. 0 keeps everyone covered the whole period")
    g.add_argument("--adjustment-rate", type=float, default=0.0,
                   help="share of medical claims that are adjusted after payment (0 to 1). An adjustment adds a reversal row with negated "
                        "amounts and a replacement row with a changed amount, and 15 percent of replacements are adjusted again. "
                        "Every row carries claim_status, claim_version, original_claim_id (the first claim) and replaces_claim_id (the row it cancels or replaces)")
    g.add_argument("--void-share", type=float, default=0.3,
                   help="with --adjustment-rate: share of adjustments that are voids (a void row cancels the claim and nothing replaces it) "
                        "instead of reversal plus replacement")
    g.add_argument("--plans", metavar="CSV",
                   help="plan design file (plans.csv layout: slug, name, deductible, share, copay, max_oop). Each member gets a plan, and paid is the "
                        "allowed amount minus a deductible, coinsurance, copay and out-of-pocket maximum applied claim by claim within each calendar "
                        "year, medical and pharmacy together. Preventive visits are free. Replaces the empirical net/gross mix")
    g.add_argument("--plan-mix", metavar="MIX",
                   help='with --plans: plan shares by slug, for example "gold=.5,silver=.3,bronze=.2" (default: equal across the file)')
    g.add_argument("--plan-switch-rate", type=float, default=0.0,
                   help="with --plans: yearly chance that a household moves to a different plan at renewal (January 1). "
                        "Eligibility then has one row per plan period. Default 0: households keep their plan")
    g.add_argument("--mean-family-size", type=float, metavar="PERSONS",
                   help="target mean household size (persons per subscriber). Default: the MEPS family make-up for privately insured families "
                        "(about 2.3). Households are formed repeatedly until the target is met; how far it can move depends on the age mix (large families need many children, and children must live somewhere), and the error message gives the reachable range")
    g.add_argument("--claim-lines", action="store_true",
                   help="also write medical_claim_lines.csv: each medical claim split into line items whose amounts add up to the claim")
    g.add_argument("--export-pipeline", metavar="NAME",
                   help="also write three compact files for other tools into OUT/pipeline: NAME_pharmacy_claims.csv (one row per member and NDC, "
                        "with age and sex), NAME_medical_claims.csv (member and diagnosis codes) and NAME_eligibility.csv (member and age)")
    g = p.add_argument_group("cost shape")
    g.add_argument("--cost-dist", choices=["lognormal", "gamma", "pareto"], default="lognormal",
                   help="family of the per-claim cost spread around each service or drug median. pareto gives the heaviest tail. "
                        "Tables carry their own spread per service or drug; the family still applies")
    g.add_argument("--cost-sigma", type=float, default=1.0,
                   help="spread of per-claim cost in lognormal-sigma units (higher gives a heavier tail). Pharmacy uses half. "
                        "Ignored for services and drugs that come from a table")
    g.add_argument("--tail-alpha", type=float, default=2.0,
                   help="pareto only: shape at --cost-sigma 1 (alpha = tail-alpha / sigma). Lower is a heavier tail; must be above 1")
    g.add_argument("--mean-claim-cost", type=float,
                   help="rescale every allowed amount by one factor so the mean allowed amount per claim (medical and pharmacy together) equals this, in USD")
    return p


# flag -> (valid when, what it must be). Checked once, where the command line enters.
RULES = {"mean_age": (lambda v: 0 < v < 100, "must be between 0 and 100"), "age_sd": (lambda v: v > 0, "must be positive"),
         "pct_female": (lambda v: 0 <= v <= 1, "must be between 0 and 1"), "members": (lambda v: v >= 1, "must be at least 1"),
         "years": (lambda v: v >= 1, "must be at least 1"), "specialty_rate": (lambda v: 0 <= v <= 1, "must be between 0 and 1"),
         "cost_sigma": (lambda v: v > 0, "must be positive"), "tail_alpha": (lambda v: v > 1, "must be above 1"),
         "age_shape_low": (lambda v: v > 0, "must be positive"), "age_shape_high": (lambda v: v > 0, "must be positive"),
         "rx_scale": (lambda v: v >= 0, "must not be negative"), "turnover": (lambda v: 0 <= v <= 1, "must be between 0 and 1"),
         "adjustment_rate": (lambda v: 0 <= v <= 1, "must be between 0 and 1"),
         "void_share": (lambda v: 0 <= v <= 1, "must be between 0 and 1"),
         "util_shape_scale": (lambda v: v > 0, "must be positive"),
         "dx_per_claim": (lambda v: v is None or v >= 1, "must be at least 1"),
         "plan_switch_rate": (lambda v: 0 <= v <= 1, "must be between 0 and 1"),
         "mean_family_size": (lambda v: v is None or v >= 1, "must be at least 1")}
def check_scales(a):
    try:
        event_scales(a.event_scale), event_scales(a.event_cost_scale), parse_mix(a.dx_mix)
    except ValueError as e:
        return (f'--event-scale/--event-cost-scale must look like "office=1.5,er=2" with positive values (got {e}); '
                "--dx-mix takes ICD letters (plus D_neo, D_other) with non-negative shares")
def check_plans(a):
    if (a.plan_mix or a.plan_switch_rate) and not a.plans:
        return "--plan-mix and --plan-switch-rate need --plans"
def check_bands(a):
    if a.age_dist != "bands":
        return None
    if not a.age_bands:
        return "--age-dist bands needs --age-bands"
    try:
        sum(float(x.split(":")[1]) for x in a.age_bands.split(","))
        [int(v) for x in a.age_bands.split(",") for v in x.split(":")[0].split("-")]
    except (ValueError, IndexError):
        return '--age-bands must look like "0-19:.2,20-39:.35"'
def parse(argv=None):
    p = build_parser()
    a = p.parse_args(argv)
    try:
        a.table_dir = table_sets.find(a.tables)
    except ValueError as e:
        p.error(f"--tables: {e}")
    a.drug_table, a.medical_table, a.plans = (table_sets.resolve(x, a.table_dir) for x in (a.drug_table, a.medical_table, a.plans))
    for name, (ok, msg) in RULES.items():
        if not ok(getattr(a, name)):
            p.error(f"--{name.replace('_', '-')} {msg} (got {getattr(a, name)})")
    for problem in (check_scales(a), check_bands(a), check_plans(a)):
        if problem:
            p.error(problem)
    return a
def add_secondary_dx(a, g, members, med):
    """dx_secondary on every medical claim: blank, or extra codes when a national table (or --dx-per-claim) says how many."""
    for x in med:
        x["dx_secondary"] = ""
    name = "dx_count_table.csv"  # pragma: no mutate (name case is a no-op on macOS)
    counts = load_dx_counts(Path(a.medical_table).with_name(name)) if a.medical_table else None
    if g.MT and (counts or a.dx_per_claim is not None):
        SecondaryDx(a, counts, g.DX).apply(members, med, post.rng_for(a, 3))
def price_with_plans(a, g, members, med, rx):
    """Give households their plans by year and re-price paid under them; without --plans, members get no plans."""
    for m in members:
        m["plans"] = None
    if a.plans:
        loaded = plans.load_plans(a.plans)
        plans.assign_plans(loaded, plans.plan_weights(loaded, a.plan_mix), members, g.years(), a.plan_switch_rate, post.rng_for(a, 2))
        plans.apply_plans(members, med, rx)
def build(a):
    """generate() plus the post stages. Returns members, medical, pharmacy, eligibility rows and claim lines (or None)."""
    g = Generator(a)
    members, med, rx = g.run()
    r = post.rng_for(a, 1)
    regions = post.assign_regions(members, r, a.table_dir)
    cov = post.build_coverage(a, members, r)
    med, rx = post.apply_coverage(cov, med, rx)
    post.providers(members, med, rx, regions, r)
    add_secondary_dx(a, g, members, med)
    types, shares = households.load_family_types(a.table_dir / "household_table.csv")
    households.assemble(members, types, shares, a.mean_family_size, lambda: post.rng_for(a, 4))
    price_with_plans(a, g, members, med, rx)
    post.run_out(med, rx, r)
    med = post.adjustments(a, med, r)
    for x in med + rx:
        x["patient_pays"] = round(x["allowed"] - x["paid"], 2)  # pragma: no mutate (allowed and paid have 2 decimals, so 3 digits clean the float noise the same way)
    return members, med, rx, post.eligibility(a, members, cov), post.claim_lines(med, r) if a.claim_lines else None
def main(argv=None):
    a = parse(argv)
    members, med, rx, elig, lines = build(a)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    write(out / "members.csv", [dict(member_id=m["id"], sex=m["sex"], birth_date=m["dob"], region=m["region"], pcp_id=m["pcp"],
                                     conditions=";".join(c["icd"] for c, _ in m["conds"])) for m in members],
          ["member_id", "sex", "birth_date", "region", "pcp_id", "conditions"])
    write(out / "eligibility.csv", elig, ["member_id", "coverage_start", "coverage_end", "relation", "household_id", "subscriber_id", "region", "plan_id", "plan_name"])
    write(out / "medical_claims.csv", med, ["claim_id", "member_id", "claim_type", "service_date", "discharge_date", "paid_date",
                                            "claim_status", "claim_version", "original_claim_id", "replaces_claim_id", "dx", "dx_secondary", "procedure_code", "place_of_service",
                                            "provider_id", "facility_id", "allowed", "paid", "patient_pays"])
    write(out / "pharmacy_claims.csv", rx, ["claim_id", "member_id", "claim_type", "fill_date", "paid_date", "drug_name", "ndc", "strength", "dose_form", "product_rxcui", "rxcui", "ingredient", "atc_classes",
                                            "drug_class", "drug_group", "maintenance", "days_supply", "dx", "prescriber_id",
                                            "pharmacy_id", "allowed", "paid", "patient_pays"])
    if lines is not None:
        write(out / "medical_claim_lines.csv", lines, ["claim_id", "line_number", "procedure_code", "revenue_code", "units",
                                                       "service_date", "allowed", "paid"])
    if a.export_pipeline:
        post.export_pipeline(a, a.export_pipeline, members, med, rx, out)
    year, g_year = table_year(a.medical_table) or table_year(a.drug_table), table_sets.info(a.table_dir).get("data_year")
    if year and a.start_year - year > STALE_YEARS:
        print(f"warning: national tables are {year} data, {a.start_year - year} years before the claims start. Costs are inflated, "
              "but use, prices of new drugs and practice patterns are not. Look for newer data with: update_tables.py --check",
              file=sys.stderr)
    mixed = {y for y in (g_year, table_year(a.medical_table), table_year(a.drug_table)) if y}
    if year and len(mixed) > 1:
        print(f"warning: this run mixes tables from {' and '.join(map(str, sorted(mixed)))}. Use --tables to take them all from one year.",
              file=sys.stderr)
    print(f"table_data_year: {year or 'none'}")
    for k, v in summarize(a, members, med, rx).items():
        print(f"{k}: {v}")


if __name__ == "__main__":
    main()
