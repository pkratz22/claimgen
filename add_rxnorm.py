#!/usr/bin/env python3
"""Add RxNorm ingredient codes and ATC classes to drug_table.csv, using the NLM RxNav web services (the idea behind MDT).
python3 add_rxnorm.py [--table drug_table.csv] [--cache ~/.cache/claimgen-rxnorm.json] [--pause 0.2]
Each drug name is matched to an RxNorm concept, then to its ingredient(s) and the ATC classes RxClass lists for them.
Needs network access; answers are cached by drug name for the current RxNorm release (RxNav version.json), so reruns in the
same release make no lookups and a new monthly release redoes them. The release is written into tables.json. Run it after
build_national_tables.py, which writes the table without these columns.
"""
import argparse
import csv
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://rxnav.nlm.nih.gov/REST/"
NEW = ["rxcui", "ingredient", "atc_classes"]
BLANK = dict.fromkeys(NEW, "")


def fetch_json(path):
    try:
        with urllib.request.urlopen(BASE + path, timeout=30) as f:
            return json.load(f)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        raise SystemExit(f"RxNav request failed for {path}: {e}")


def find_concept(get, name):
    """RxCUI of the concept a drug name matches (normalised search, then approximate match), or "" if none."""
    q = urllib.parse.quote(name)
    ids = get(f"rxcui.json?name={q}&search=2").get("idGroup", {}).get("rxnormId", [])
    if ids:
        return ids[0]
    cand = get(f"approximateTerm.json?term={q}&maxEntries=1").get("approximateGroup", {}).get("candidate", [])
    return cand[0]["rxcui"] if cand else ""


def ingredients(get, rxcui):
    groups = get(f"rxcui/{rxcui}/related.json?tty=IN").get("relatedGroup", {}).get("conceptGroup", [])
    return [(c["rxcui"], c["name"]) for g in groups for c in g.get("conceptProperties", [])]


def atc_codes(get, rxcui):
    """Every 4th-level ATC class RxClass lists for the ingredient. These are all the classes it appears in, not its indication."""
    items = get(f"rxclass/class/byRxcui.json?rxcui={rxcui}&relaSource=ATC").get("rxclassDrugInfoList", {}).get("rxclassDrugInfo", [])
    return {i["rxclassMinConceptItem"]["classId"] for i in items}


def lookup(get, name):
    """{rxcui, ingredient, atc_classes} for a drug name. Combinations join ingredients with "+" (codes) and " / " (names)."""
    rxcui = find_concept(get, name)
    if not rxcui:
        return dict(BLANK)
    found = ingredients(get, rxcui)
    ids = [c for c, _ in found] or [rxcui]
    codes = set().union(*(atc_codes(get, c) for c in ids))
    return dict(rxcui="+".join(ids), ingredient=" / ".join(n for _, n in found), atc_classes=";".join(sorted(codes)))


# MEPS RXFORM codes -> the RxNorm dose forms they can be. A clinical drug name must end with one of these exactly.
FORMS = {"TABS": ("Oral Tablet",), "TAB": ("Oral Tablet",), "CAPS": ("Oral Capsule",), "CAP": ("Oral Capsule",),
         "TB24": ("Extended Release Oral Tablet",), "TB12": ("Extended Release Oral Tablet",), "TBCR": ("Extended Release Oral Tablet",),
         "TBEC": ("Delayed Release Oral Tablet",), "TBDP": ("Disintegrating Oral Tablet",), "CHEW": ("Chewable Tablet",),
         "CP24": ("Extended Release Oral Capsule",), "CP12": ("Extended Release Oral Capsule",), "CPEP": ("Extended Release Oral Capsule",),
         "CPDR": ("Delayed Release Oral Capsule",), "SOLN": ("Oral Solution", "Injectable Solution", "Ophthalmic Solution", "Topical Solution"),
         "SUSR": ("Oral Suspension",), "SUSP": ("Oral Suspension", "Ophthalmic Suspension", "Injectable Suspension"),
         "SOPN": ("Pen Injector", "Auto-Injector"), "SOSY": ("Prefilled Syringe",), "CREA": ("Topical Cream",),
         "OINT": ("Topical Ointment", "Ophthalmic Ointment"), "GEL": ("Topical Gel",), "LOTN": ("Topical Lotion",),
         "PTCH": ("Transdermal System",), "SUPP": ("Rectal Suppository",)}
UNITS = {"MCG/ACT": "MCG/ACTUAT", "UNIT/ML": "UNT/ML", "U/ML": "UNT/ML", "UNIT": "UNT"}


def rxnorm_strength(strength, unit):
    """MEPS strength and unit spelled as RxNorm writes them: "400/5 MG/ML" -> "80 MG/ML", "100 UNIT/ML" -> "100 UNT/ML"."""
    unit = UNITS.get(unit.upper(), unit.upper())
    if "/" in strength and unit.endswith("/ML"):
        num, den = strength.split("/", 1)
        try:
            strength = f"{float(num) / float(den):g}"
        except ValueError:
            return ""
    return f"{strength} {unit}"


def clinical_drugs(get, name):
    """[(rxcui, name)] of the RxNorm clinical drugs (SCD) for a drug name, e.g. "sertraline 50 MG Oral Tablet"."""
    groups = get(f"drugs.json?name={urllib.parse.quote(name)}").get("drugGroup", {}).get("conceptGroup", [])
    return [(c["rxcui"], c["name"]) for g in groups if g.get("tty") == "SCD" for c in g.get("conceptProperties", [])]


def dose_form_after(name, token):
    """The words after the strength in a clinical drug name ("sertraline 50 MG Oral Tablet" -> "Oral Tablet"), "" if absent."""
    i = f" {name} ".find(f" {token} ")
    return name[i + len(token) + 1:].strip() if i >= 0 else ""


def match_product(scds, strength, unit, form):
    """RxCUI of the single-ingredient clinical drug with this strength and dose form, or "" when none fits.
    Names may start with a package quantity ("3 ML ..."); when several quantities fit, the smallest RxCUI is used."""
    token, forms = rxnorm_strength(strength, unit), FORMS.get(form.upper())
    if not strength or not forms or not token:
        return ""
    hits = [c for c, n in scds if " / " not in n and dose_form_after(n, token) in forms]
    return min(hits, key=int) if hits else ""


def strip_codes(products):
    """The products string without any fifth (RxCUI) field, so a rerun on an already coded table sees the same input."""
    return ";".join("~".join(e.split("=")[0].split("~")[:4]) + "=" + e.split("=")[1] for e in products.split(";") if e)


def with_product_codes(get, name, products):
    """The products string with each entry's clinical-drug RxCUI added as a fifth field (blank when unmatched)."""
    if not products:
        return ""
    scds, out = clinical_drugs(get, name), []
    for entry in products.split(";"):
        key, share = entry.split("=")
        strength, unit, form, ndc = key.split("~")[:4]
        out.append(f"{strength}~{unit}~{form}~{ndc}~{match_product(scds, strength, unit, form)}={share}")
    return ";".join(out)


def load_cache(path, version):
    """The lookup cache for this RxNorm release. A cache from another release, or in the old one-level layout, starts empty."""
    old = json.loads(path.read_text()) if path.exists() else {}
    return old if old.get("rxnorm_version") == version and "drugs" in old else {"rxnorm_version": version, "drugs": {}}


def refresh(get, entry, name, raw, pause):
    """A cache entry with the ingredient lookup and the product codes for this products string, fetching only what is missing."""
    entry = dict(entry)
    if "rxcui" not in entry:
        entry.update(lookup(get, name))
        time.sleep(pause)
    if entry.get("products_key") != raw:
        entry.update(products=with_product_codes(get, name, raw), products_key=raw)
        time.sleep(pause)
    return entry


def record_version(meta_path, version):
    """Write the RxNorm release into tables.json when the table has one."""
    if meta_path.exists():
        meta = json.loads(meta_path.read_text())
        meta_path.write_text(json.dumps({**meta, "rxnorm_version": version}, indent=1) + "\n")


def main(argv=None, get=fetch_json):
    ap = argparse.ArgumentParser()
    ap.add_argument("--table", default="drug_table.csv")
    ap.add_argument("--cache", default=str(Path.home() / ".cache" / "claimgen-rxnorm.json"))
    ap.add_argument("--pause", type=float, default=0.2, help="seconds between drugs, to stay under RxNav's 20 requests a second")
    a = ap.parse_args(argv)
    rows = list(csv.DictReader(open(a.table, newline="")))
    version = get("version.json").get("version", "")
    cache_path = Path(a.cache)
    cache = load_cache(cache_path, version)
    try:
        for name, products in sorted({(r["drug"], r.get("products", "")) for r in rows}):
            cache["drugs"][name] = refresh(get, cache["drugs"].get(name, {}), name, strip_codes(products), a.pause)
    finally:  # keep what was fetched even if a request fails part-way
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, indent=1, sort_keys=True))
    record_version(Path(a.table).with_name("tables.json"), version)
    cache = cache["drugs"]
    fields = [f for f in rows[0] if f not in NEW] + NEW
    with open(a.table, "w", newline="") as f:
        w = csv.DictWriter(f, fields)
        w.writeheader()
        w.writerows({**{k: v for k, v in r.items() if k not in NEW}, **{k: cache[r["drug"]][k] for k in NEW},
                     **({"products": cache[r["drug"]]["products"]} if "products" in r else {})} for r in rows)
    print(f"{sum(bool(cache[r['drug']]['rxcui']) for r in rows)} of {len(rows)} drugs matched -> {a.table}")


if __name__ == "__main__":
    main()
