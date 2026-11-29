#!/usr/bin/env python3
"""Build national-average tables from AHRQ MEPS public-use files (downloaded and cached on first run).
To update your own tables, use update_tables.py --apply, which runs this and checks the result before using it.
python3 build_national_tables.py --year 2024 --out new/drug_table.csv --out-dir new
Writes every national table and tables.json. Downloads are reused; delete ~/.cache/claimgen-meps to fetch revised files.
Needs pandas (build-time only; claimgen itself uses the standard library): pip install -r requirements.txt
Sources: MEPS public-use files, listed by year in meps_files.json. https://meps.ahrq.gov
Output is aggregate only. Classes need >= 30 sampled persons, drugs >= 15.
"""
import argparse
import datetime
import json
import math
import os
import shutil
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from claimgen import BANDS

CACHE = Path.home() / ".cache" / "claimgen-meps"
URL = "https://meps.ahrq.gov/mepsweb/data_files/pufs/{n}/{n}dta.zip"


def fetch(name):
    """Path of the unzipped Stata file for a MEPS file id, downloading and unzipping on first use."""
    CACHE.mkdir(parents=True, exist_ok=True)
    if (CACHE / f"{name}.dta").exists():
        return CACHE / f"{name}.dta"
    z = CACHE / f"{name}.zip"
    if not z.exists():
        part = z.with_suffix(".part")  # renamed only when complete, so an interrupted download is never reused
        urllib.request.urlretrieve(URL.format(n=name), part)
        os.replace(part, z)
    with zipfile.ZipFile(z) as f:
        member = f.namelist()[0]  # the link file h248i unzips to h248if1.dta
        if not (CACHE / member).exists():
            part = CACHE / (Path(member).name + ".part")
            with f.open(member) as src, open(part, "wb") as dest:
                shutil.copyfileobj(src, dest)
            os.replace(part, CACHE / member)
    return CACHE / member
def wmedian(x, w):
    o = np.argsort(x)
    x, w = np.asarray(x)[o], np.asarray(w)[o]
    return x[np.searchsorted(np.cumsum(w), w.sum() / 2)]


def wsd(x, w):
    m = np.average(x, weights=w)
    return math.sqrt(np.average((x - m) ** 2, weights=w))


def wquant(x, w, q):
    o = np.argsort(x)
    x, w = np.asarray(x)[o], np.asarray(w)[o]
    return float(x[min(np.searchsorted(np.cumsum(w), q * w.sum()), len(x) - 1)])


BAD_CLASS = ("INAPPLICABLE", "DON'T KNOW", "REFUSED", "CANNOT BE COMPUTED", "NOT ASCERTAINED")
LINK_EVENTS = {1: "office", 2: "outpatient", 3: "er", 4: "inpatient"}  # EVENTYPE codes in the condition-event link file
EVENT_DX_FLAGS = [("office", "OBCOND"), ("outpatient", "OPCOND"), ("er", "ERCOND"), ("inpatient", "IPCOND"), ("other", "OBCOND")]


def read(file_id, **kw):
    return pd.read_stata(fetch(file_id), convert_categoricals=False, **kw)


def people(fy, yy):
    """Full-year weighted persons with their age band. Returns (persons, weight column, weight per band, weight per sex)."""
    wt = f"PERWT{yy}F"
    fy = fy[fy[wt] > 0].copy()
    fy["band"] = np.digitize(fy["AGELAST"], [b[0] for b in BANDS[:-1]])
    return fy, wt, fy.groupby("band")[wt].sum(), fy.groupby("SEX")[wt].sum()


def age_mix(fy, wt, bw, yy):
    """National age mix: everyone, and persons with any private insurance (closest to an employer population)."""
    pw = fy[fy[f"INSCOV{yy}"] == 1].groupby("band")[wt].sum()
    rows = [("us", i, bw[i] / bw.sum()) for i in range(len(BANDS))] + [("private", i, pw[i] / pw.sum()) for i in range(len(BANDS))]
    return pd.DataFrame([(p, BANDS[i][1], round(s, 5)) for p, i, s in rows], columns=["population", "band", "share"])


def region_shares(fy, wt, yy):
    rg = fy[fy[f"REGION{yy}"] > 0].groupby(f"REGION{yy}")[wt].sum()
    return pd.DataFrame({"region": ["Northeast", "Midwest", "South", "West"], "share": (rg / rg.sum()).round(5).values})


def clean_rx(rx, fy, wt, yy):
    """Purchases of known drugs by weighted persons, with class, group and drug names in plain text."""
    rx = rx[(rx["RXFLG"] == 1) & (rx["DUPERSID"].isin(fy["DUPERSID"]))]
    rx = rx.drop(columns=[wt]).merge(fy[["DUPERSID", wt, "band", "SEX"]], on="DUPERSID")
    rx = rx.rename(columns={wt: "w", f"RXXP{yy}X": "xp", f"RXSF{yy}X": "sf"})
    name = lambda col: rx[col].astype(str).str.replace(r"^\s*-?\d+\s+", "", regex=True).str.strip()
    rx["cls"], rx["grp"] = name("TC1S1"), name("TC1")
    rx["drug"] = rx["RXDRGNAM"].astype(str).str.strip().str.lower()
    return rx[~rx["cls"].str.upper().str.startswith(BAD_CLASS) & ~rx["drug"].str.match(r"^-?\d+$") & (rx["drug"] != "nan")]


def net_split(xp, sf, w):
    """Weighted share of purchases the patient paid in full (net 0), share paid in full by the plan, and the mean ratio between."""
    ratio = np.clip((xp - sf) / xp.where(xp > 0), 0, 1).dropna()
    w = w.loc[ratio.index]
    mid = ratio[(ratio > .001) & (ratio < .999)]
    return (float(w[ratio <= .001].sum() / w.sum()), float(w[ratio >= .999].sum() / w.sum()),
            float(np.average(mid, weights=w[mid.index])) if len(mid) else .5)


def female_ratio(users, sexw):
    fsh = users.loc[users.SEX == 2, "w"].sum() / sexw[2]
    msh = users.loc[users.SEX == 1, "w"].sum() / sexw[1]
    return float(min(max(fsh / msh, .1), 10)) if min((users.SEX == 2).sum(), (users.SEX == 1).sum()) >= 10 else 1.0


def ndc_shares(d):
    """Top five NDC9 packages of a drug as "ndc:share;..." (empty when none has a valid code)."""
    nd = d[d.RXNDC.astype(str).str.match(r"^\d{9,11}$")].assign(n9=lambda x: x.RXNDC.astype(str).str.zfill(11).str[:9])
    nd = nd.groupby("n9")["w"].sum().sort_values(ascending=False).head(5)
    return ";".join(f"{k}:{v / nd.sum():.3f}" for k, v in nd.items())


def product_shares(d):
    """Top five products of a drug as "strength~unit~form~ndc9=share;..." with each product's most common NDC9 package."""
    d = d[d.RXNDC.astype(str).str.match(r"^\d{9,11}$")].assign(n9=lambda x: x.RXNDC.astype(str).str.zfill(11).str[:9])
    clean = lambda col: d[col].astype(str).str.strip().str.replace("~", "-", regex=False).where(lambda s: ~s.str.match(r"^-\d+$"), "")
    d = d.assign(st=clean("RXSTRENG"), un=clean("RXSTRUNT"), fo=clean("RXFORM"))
    p = d.groupby(["st", "un", "fo"])["w"].sum().sort_values(ascending=False).head(5)
    top_ndc = lambda st, un, fo: d[(d.st == st) & (d.un == un) & (d.fo == fo)].groupby("n9")["w"].sum().idxmax()
    return ";".join(f"{st}~{un}~{fo}~{top_ndc(st, un, fo)}={v / p.sum():.3f}" for (st, un, fo), v in p.items())


def drug_stats(drug, d):
    """(drug, maintenance flag, weighted users, price per day, its log-sd, days-supply mix, ndc mix), or None if too small to publish."""
    du = d.drop_duplicates("DUPERSID")
    dd = d[(d.RXDAYSUP > 0) & (d.RXDAYSUP <= 365) & (d.xp > 0)]
    if len(du) < 15 or len(dd) < 10:
        return None
    gpd = np.log(dd.xp / dd.RXDAYSUP)
    days = dd.groupby("RXDAYSUP")["w"].sum().sort_values(ascending=False).head(6)
    f = d.groupby("DUPERSID").agg(n=("xp", "size"), w=("w", "first"))
    maint = float(np.average(f.n, weights=f.w) >= 2.5)  # refilled drug (maintenance) vs one-off course
    ndc = ndc_shares(d)
    if not ndc:
        return None  # a category label such as "narcotic analgesics", not a product
    return (drug, maint, du.w.sum(), float(np.exp(wmedian(gpd, dd.w))), wsd(gpd, dd.w),
            ";".join(f"{int(k)}:{v / days.sum():.3f}" for k, v in days.items()), ndc, product_shares(d))


def class_rows(cls, g, bw, sexw):
    """One row per publishable drug of a class; empty when the class has under 30 sampled persons or no publishable drug."""
    users = g.drop_duplicates("DUPERSID")
    if len(users) < 30:
        return []
    drugs = [x for x in (drug_stats(drug, d) for drug, d in g.groupby("drug")) if x]
    tot = sum(x[2] for x in drugs)
    prev = [users.loc[users.band == i, "w"].sum() / bw[i] for i in range(len(BANDS))]
    pr = g[g.xp >= 0]
    p0, p1, mid = net_split(pr.xp, pr.sf, pr.w)
    return [dict(group=g["grp"].iloc[0], class_=cls, maint=maint, f_ratio=round(female_ratio(users, sexw), 3),
                 **{f"prev_{BANDS[i][1]}": round(prev[i], 5) for i in range(len(BANDS))},
                 net_p0=round(p0, 3), net_p1=round(p1, 3), net_mid=round(mid, 3), drug=drug,
                 drug_share=round(w / tot, 4), gross_per_day=round(gpd, 4), gpd_logsd=round(sd, 3), days=days, ndc=ndc,
                 products=products)
            for drug, maint, w, gpd, sd, days, ndc, products in drugs]


def event_spec(a):
    """event -> (file, per-person count column, expenditure column, self-pay columns)."""
    yy, (ip, er, op, ob) = a.yy, a.events.split(",")
    return {"inpatient": (ip, f"IPDIS{yy}", f"IPXP{yy}X", [f"IPFSF{yy}X", f"IPDSF{yy}X"]),
            "er": (er, f"ERTOT{yy}", f"ERXP{yy}X", [f"ERFSF{yy}X", f"ERDSF{yy}X"]),
            "outpatient": (op, f"OPTOTV{yy}", f"OPXP{yy}X", [f"OPFSF{yy}X", f"OPDSF{yy}X"]),
            "office": (ob, f"OBTOTV{yy}", f"OBXP{yy}X", [f"OBSF{yy}X"]),
            "other": (a.other, "OMN", f"OMXP{yy}X", [f"OMSF{yy}X"])}


def count_moments(c, w):
    """Weighted mean count and the gamma shape of the person-level multiplier (negative-binomial moments)."""
    mean = np.average(c, weights=w)
    var = np.average((c - mean) ** 2, weights=w)
    return mean, min(mean ** 2 / (var - mean) if var > mean else 100.0, 100)


def event_row(ev, i, p, wt, cnt, b):
    """One medical_table row: event rate, spread, cost and net/gross for age band i. b are that band's events (or all events if few)."""
    mean, shape = count_moments(p[cnt].clip(lower=0), p[wt])
    ratio = np.clip(1 - b["self"] / b.xp, 0, 1)
    mid = ratio[(ratio > .001) & (ratio < .999)]
    nights = ""
    if ev == "inpatient":
        n = b.groupby(b["NUMNIGHX"].clip(lower=1, upper=30))["w"].sum()
        nights = ";".join(f"{int(k)}:{v / n.sum():.3f}" for k, v in n.items())
    return dict(event=ev, band=BANDS[i][1], rate=round(mean, 5), shape=round(shape, 3),
                cost_median=round(wquant(b.xp, b.w, .5), 2), cost_logsd=round(wsd(np.log(b.xp), b.w), 3),
                net_p0=round(b.w[ratio <= .001].sum() / b.w.sum(), 3), net_p1=round(b.w[ratio >= .999].sum() / b.w.sum(), 3),
                net_mid=round(float(np.average(mid, weights=b.w[mid.index])) if len(mid) else .5, 3), nights=nights)


def medical_table(a, fy, wt):
    """Event rates and costs by age band. fy needs the OMN column (count of other-medical events)."""
    rows = []
    for ev, (fid, cnt, xp, sf) in event_spec(a).items():
        e = read(fid).drop(columns=[wt]).merge(fy[["DUPERSID", wt, "band"]], on="DUPERSID").rename(columns={wt: "w"})
        e["xp"], e["self"] = e[xp], e[sf].clip(lower=0).sum(axis=1)
        e = e[e.xp > 0]
        for i in range(len(BANDS)):
            b = e[e.band == i]
            rows.append(event_row(ev, i, fy[fy.band == i], wt, cnt, b if len(b) >= 40 else e))
    return pd.DataFrame(rows)


def dx_table(a, fy, wt):
    """Top 40 three-character ICD-10 codes per event type and age band, from the conditions file."""
    cd = read(a.cond).drop(columns=[wt]).merge(fy[["DUPERSID", wt, "band"]], on="DUPERSID").rename(columns={wt: "w"})
    cd["icd"] = cd["ICD10CDX"].astype(str).str.strip()
    cd = cd[cd.icd.str.match(r"^[A-Z]\d\d")]
    dx = []
    for ev, flag in EVENT_DX_FLAGS:
        for i in range(len(BANDS)):
            t = cd[(cd[flag] == 1) & (cd.band == i)].groupby("icd").agg(w=("w", "sum"), n=("w", "size"))
            t = t[t.n >= 5].sort_values("w", ascending=False).head(40)
            dx += [dict(event=ev, band=BANDS[i][1], icd=k, share=round(v / t.w.sum(), 5)) for k, v in t.w.items()]
    return pd.DataFrame(dx)


def dx_count_table(a, fy, wt):
    """Share of events (by type and age band) that list 1, 2, ... 6+ conditions, from the condition-event link file."""
    n = read(a.links)
    n = n[n.EVENTYPE.isin(LINK_EVENTS)].groupby(["EVENTYPE", "EVNTIDX", "DUPERSID"]).size().rename("n").reset_index()
    n = n.merge(fy[["DUPERSID", wt, "band"]], on="DUPERSID")
    rows = []
    for code, ev in LINK_EVENTS.items():
        e = n[n.EVENTYPE == code]
        for i in range(len(BANDS)):
            b = e[e.band == i]
            b = b if len(b) >= 40 else e
            d = b.groupby(b.n.clip(upper=6))[wt].sum()
            rows += [dict(event=ev, band=BANDS[i][1], n=int(k), share=round(v / d.sum(), 5)) for k, v in d.items()]
    return pd.DataFrame(rows)


def family_type(ages):
    """(adults, dependents) of a family: people 26+ are adults (at most 2 counted), people under 26 are dependents (at most 5)
    when someone 26+ is in the family; a family with nobody 26+ counts as adults only."""
    old = sum(a >= 26 for a in ages)
    return (min(old, 2), min(len(ages) - old, 5)) if old else (min(len(ages), 2), 0)


def household_table(fy, yy):
    """Make-up of families with at least one privately insured member, weighted by the MEPS family weight."""
    fw, rows = f"FAMWT{yy}F", []
    for _, d in fy.groupby(["DUID", "FAMIDYR"]):
        if (d[f"INSCOV{yy}"] == 1).any() and d[fw].iloc[0] > 0:
            rows.append((*family_type(d["AGELAST"]), d[fw].iloc[0]))
    t = pd.DataFrame(rows, columns=["adults", "dependents", "w"]).groupby(["adults", "dependents"])["w"].sum()
    return (t / t.sum()).round(5).rename("share").reset_index()


def band_benchmarks(sub, wt, yy):
    """Visit rates and member-spend percentiles for one age band, weighted."""
    w, out = sub[wt], {}
    clip = lambda col: sub[col].clip(lower=0)
    out["op_visits_per_member_yr"] = np.average(clip(f"OBTOTV{yy}") + clip(f"OPTOTV{yy}"), weights=w)
    out["ed_visits_per_member_yr"] = np.average(clip(f"ERTOT{yy}"), weights=w)
    out["ip_stays_per_member_yr"] = np.average(clip(f"IPDIS{yy}"), weights=w)
    out["other_events_per_member_yr"] = np.average(sub["OMN"], weights=w)
    out["other_dollars_per_member_yr"] = np.average(clip(f"OTHEXP{yy}"), weights=w)
    out["medical_mean"] = np.average(sub.med, weights=w)
    for q in (.5, .75, .9, .99):
        out[f"medical_p{int(q * 100)}"] = wquant(sub.med, w, q)
    o = np.argsort(sub.med.values)
    cs, cw = np.cumsum((sub.med.values * w.values)[o]), np.cumsum(w.values[o])
    out["medical_top10pct_share"] = 1 - np.interp(.9 * cw[-1], cw, cs) / cs[-1]
    return out


def benchmarks(fy, wt, yy):
    f = fy.copy()
    # the five modelled event types only (excludes dental, home health and Rx)
    f["med"] = sum(f[f"{p}{yy}"].clip(lower=0) for p in ("OBVEXP", "OPTEXP", "ERTEXP", "IPTEXP", "OTHEXP"))
    bench = []
    for label, sub in [("all", f)] + [(BANDS[i][1], f[f.band == i]) for i in range(len(BANDS))]:
        bench += [dict(metric=m, band=label, value=round(float(v), 4)) for m, v in band_benchmarks(sub, wt, yy).items()]
    return pd.DataFrame(bench)


MANIFEST = Path(__file__).with_name("meps_files.json")
FILE_FLAGS = ["fy", "rx", "events", "cond", "other", "links"]
TABLE_FILES = {"medical_table.csv", "dx_table.csv", "dx_count_table.csv", "household_table.csv", "national_benchmarks.csv",
               "national_age_bands.csv", "national_region.csv"}


def parse_args(argv=None):
    """MEPS file ids come from meps_files.json for --year (default: the newest year listed); any file flag overrides its entry."""
    manifest = json.loads(MANIFEST.read_text())
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=max(map(int, manifest)), help="MEPS data year; its file ids come from meps_files.json")
    ap.add_argument("--rx", help="MEPS prescribed-medicines file id")
    ap.add_argument("--fy", help="MEPS full-year consolidated file id")
    ap.add_argument("--out", default="drug_table.csv", help="drug table path; the other tables go in --out-dir")
    ap.add_argument("--out-dir", default=".", help="folder for medical_table, dx_table, national_* files")
    ap.add_argument("--events", help="inpatient, ER, outpatient, office event file ids")
    ap.add_argument("--cond", help="medical conditions file id")
    ap.add_argument("--other", help="other medical expenses file id")
    ap.add_argument("--links", help="condition-event link file id (appendix to the event files)")
    a = ap.parse_args(argv)
    files = manifest.get(str(a.year), {})
    if not all(getattr(a, k) or files.get(k) for k in FILE_FLAGS):
        raise SystemExit(f"--year {a.year} is not in {MANIFEST.name} (known: {', '.join(sorted(manifest))}). Give every file flag, or add its MEPS file ids "
                         "from https://meps.ahrq.gov/data_stats/download_data_files.jsp")
    for k in FILE_FLAGS:
        setattr(a, k, getattr(a, k) or files[k])
    a.yy = str(a.year)[2:]
    return a


def main(argv=None):
    a = parse_args(argv)
    out = Path(a.out_dir)
    fy, wt, bw, sexw = people(read(a.fy), a.yy)
    age_mix(fy, wt, bw, a.yy).to_csv(out / "national_age_bands.csv", index=False)
    region_shares(fy, wt, a.yy).to_csv(out / "national_region.csv", index=False)
    rx = read(a.rx)
    lab = pd.read_stata(fetch(a.rx), convert_categoricals=True, columns=["TC1", "TC1S1"]).astype(str)  # numeric codes -> names
    rx["TC1"], rx["TC1S1"] = lab["TC1"], lab["TC1S1"]
    rx = clean_rx(rx, fy, wt, a.yy)
    rows = [row for cls, g in rx.groupby("cls") for row in class_rows(cls, g, bw, sexw)]
    pd.DataFrame(rows).to_csv(a.out, index=False)
    # other medical expenses (DME, ambulance, glasses and similar) have no per-person count column; count them from the event file
    om = read(a.other).groupby("DUPERSID").size().rename("OMN").reset_index()
    fy = fy.merge(om, on="DUPERSID", how="left").fillna({"OMN": 0})
    medical_table(a, fy, wt).to_csv(out / "medical_table.csv", index=False)
    dx_table(a, fy, wt).to_csv(out / "dx_table.csv", index=False)
    dx_count_table(a, fy, wt).to_csv(out / "dx_count_table.csv", index=False)
    household_table(fy, a.yy).to_csv(out / "household_table.csv", index=False)
    benchmarks(fy, wt, a.yy).to_csv(out / "national_benchmarks.csv", index=False)
    meta = dict(data_year=a.year, source_files={k: getattr(a, k) for k in FILE_FLAGS}, built=datetime.date.today().isoformat(),
                builder="build_national_tables.py", rxnorm_version="", files=sorted(TABLE_FILES | {Path(a.out).name}))
    (out / "tables.json").write_text(json.dumps(meta, indent=1) + "\n")
    print("medical_table.csv, dx_table.csv, national_benchmarks.csv, tables.json written")
    wmean = np.average(rx.groupby("DUPERSID")["drug"].nunique().reindex(fy["DUPERSID"]).fillna(0), weights=fy[wt])
    print(f"{a.out}: {len({r['class_'] for r in rows})} classes, {len(rows)} drugs. "
          f"National mean unique drugs per person (all ages): {wmean:.2f}")


if __name__ == "__main__":
    main()
