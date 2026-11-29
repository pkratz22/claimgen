#!/usr/bin/env python3
"""Check for newer national data, or update your tables with it.
python3 update_tables.py --check   look for newer or revised data; changes nothing (standard library only)
python3 update_tables.py --apply   build a new set of tables in local_tables/ and switch to it
                                   (new or revised MEPS data needs: pip install -r requirements.txt)
Checks MEPS (new years and revised files), RxNorm (drug codes) and BLS (medical prices). --apply switches only after the
whole set is built and passes its checks, so a failed update leaves your tables as they were. claimgen uses the newer of
the local and bundled sets; pick one yourself with claimgen.py --tables.
Exit codes: 0 up to date (or updated), 1 updates available (--check), 2 something could not be checked and no update
was found (--check), or the update could not be made (--apply).
"""
import argparse
import csv
import datetime
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.request
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from pathlib import Path

import add_rxnorm
import claimgen
import table_sets
import update_price_index

LISTING = ("https://meps.ahrq.gov/mepsweb/data_stats/download_data_files_results.jsp"
           "?cboDataYear={year}&buttonYearandDataType=Search&cboPufNumber=All")
DATA_FILE = "https://meps.ahrq.gov/mepsweb/data_files/pufs/{n}/{n}dta.zip"
TITLES = {"fy": "{year} Full Year Consolidated Data File", "rx": "{year} Prescribed Medicines File",
          "inpatient": "{year} Hospital Inpatient Stays File", "er": "{year} Emergency Room Visits File",
          "outpatient": "{year} Outpatient Visits File", "office": "{year} Office-Based Medical Provider Visits File",
          "cond": "{year} Medical Conditions File", "other": "{year} Other Medical Expenses File",
          "links": "Appendix to MEPS {year} Event Files"}
EVENTS = ("inpatient", "er", "outpatient", "office")  # the order build_national_tables.py --events takes
MAX_CHANGE = 1.3      # a national benchmark that moves by more than this factor stops the update
MIN_DRUG_SHARE = .7   # so does losing more than 30 percent of the drugs
MIN_RXNORM = .8       # or finding RxNorm codes for under 80 percent of them
# What a failed request or an unexpected reply can raise. The shared helpers stop with SystemExit.
SOURCE_ERRORS = (OSError, SystemExit, ValueError, KeyError, IndexError, TypeError, AttributeError)


class UpdateError(Exception):
    """The update cannot go ahead. The message says why."""


def get_text(url):
    with urllib.request.urlopen(url, timeout=60) as f:
        return f.read().decode("utf-8", "replace")


def last_modified(file_id):
    """When MEPS last changed a data file, as UTC text."""
    request = urllib.request.Request(DATA_FILE.format(n=file_id), method="HEAD")
    with urllib.request.urlopen(request, timeout=60) as f:
        stamp = f.headers.get("Last-Modified")
    if not stamp:
        raise ValueError(f"MEPS gave no date for {file_id}")
    return parsedate_to_datetime(stamp).astimezone(datetime.timezone.utc).isoformat()


def parse_listing(html):
    """{title: file id} from a MEPS search page. A page that does not look like search results is an error, not "no files"."""
    count = re.search(r"Results:(?:\s|&nbsp;|<[^>]*>)*(\d+)", html)
    found = re.findall(r'cboPufNumber=(HC-\w+)">.*?class="contentStyle">(.*?)</', html, re.S)
    if not count or bool(int(count.group(1))) != bool(found):
        raise ValueError("the MEPS file list was not in the expected format")
    return {" ".join(re.sub(r"<[^>]+>", " ", title).split()): i.replace("HC-", "h").lower() for i, title in found}  # HC-254A -> h254a


def year_files(year):
    """(file ids as in meps_files.json, titles not published yet) for a data year."""
    listing = parse_listing(get_text(LISTING.format(year=year)))
    titles = {k: t.format(year=year) for k, t in TITLES.items()}
    missing = [t for t in titles.values() if t not in listing]
    if missing:
        return None, missing
    ids = {k: listing[t] for k, t in titles.items()}
    return {"fy": ids["fy"], "rx": ids["rx"], "events": ",".join(ids[e] for e in EVENTS),
            "cond": ids["cond"], "other": ids["other"], "links": ids["links"]}, []


def file_ids(files):
    return [i for v in files.values() for i in v.split(",")]


@dataclass
class Report:
    year: int = 0
    files: dict = field(default_factory=dict)
    modified: dict = field(default_factory=dict)
    meps: list = field(default_factory=list)      # reasons to rebuild from MEPS
    rxnorm: str = ""                              # a newer RxNorm release
    prices: list = field(default_factory=list)    # price years not in the index yet
    notes: list = field(default_factory=list)
    failed: list = field(default_factory=list)

    def updates(self):
        return (self.meps + ([f"RxNorm release {self.rxnorm}"] if self.rxnorm else [])
                + ([f"medical prices for {', '.join(map(str, self.prices))}"] if self.prices else []))


def check_meps(report, meta, today):
    have = meta["data_year"]
    files, missing = year_files(have)
    if missing:  # this year was complete when the tables were built, so the titles or the page must have changed
        raise ValueError(f"MEPS no longer lists {missing[0]!r} for {have}")
    year = have
    for y in range(have + 1, today.year + 1):
        newer, missing = year_files(y)
        if newer:
            year, files = y, newer
        elif len(missing) < len(TITLES):
            report.notes.append(f"MEPS {y} is only partly published; still missing: {', '.join(missing)}")
    modified = {i: last_modified(i) for i in file_ids(files)}
    if year > have:
        report.meps.append(f"MEPS {year} data (you have {have})")
    else:
        if files != meta.get("source_files"):
            report.meps.append(f"MEPS replaced some of its {year} files")
        before, built = meta.get("source_modified", {}), meta.get("built", "")
        changed = [i for i, t in modified.items() if (t != before[i] if i in before else t[:10] >= built)]
        if changed:
            report.meps.append(f"revised MEPS {year} files: {', '.join(changed)}")
    report.year, report.files, report.modified = year, files, modified


def check_rxnorm(report, meta, today):
    version = add_rxnorm.fetch_json("version.json")["version"]
    if not version:
        raise ValueError("RxNav gave no release")
    if version != meta.get("rxnorm_version"):
        report.rxnorm = version


def price_years(path):
    with open(path, newline="", encoding="utf-8") as f:
        return [int(r["year"]) for r in csv.DictReader(f)]


def check_prices(report, meta, today, folder):
    last = max(price_years(table_sets.prices(folder)))
    by = update_price_index.monthly_values(update_price_index.post_json, last, today.year)
    if last not in by:
        raise ValueError(f"BLS returned no prices for {last}")
    report.prices = [r["year"] for r in update_price_index.finished_years(by) if r["year"] > last]


def check(folder, today=None):
    """Compare a set of tables with what each source offers now. A source that cannot be read goes in report.failed."""
    today, meta, report = today or datetime.date.today(), table_sets.info(folder), Report()
    for name, look in (("MEPS", check_meps), ("RxNorm", check_rxnorm),
                       ("BLS prices", lambda *args: check_prices(*args, folder))):
        try:
            look(report, meta, today)
        except SOURCE_ERRORS as e:
            report.failed.append(f"{name}: {e}")
    return report


def show(report, folder):
    meta = table_sets.info(folder)
    kind = "bundled" if folder == table_sets.HERE else "local"
    print(f"Tables in use: {kind}, MEPS {meta.get('data_year')}, RxNorm {meta.get('rxnorm_version') or 'none'}, "
          f"prices through {max(price_years(table_sets.prices(folder)))}")
    if kind == "bundled" and table_sets.local():
        print("Your local tables are older than the bundled ones, so they are not used.")
    for x in report.updates():
        print(f"  update available: {x}")
    for x in report.notes:
        print(f"  note: {x}")
    for x in report.failed:
        print(f"  could not check {x}")
    if not report.updates() and not report.failed:
        print("Everything is up to date.")
    elif not report.updates():
        print("No updates found, but not every source could be checked.")


def copy_set(old, new):
    for name in (*table_sets.NATIONAL, "tables.json"):
        shutil.copyfile(old / name, new / name)


def build_meps(report, new):
    """Build every national table from fresh downloads, so a revised file is never read from an old copy."""
    try:
        import build_national_tables as builder
    except ImportError as e:
        raise UpdateError(f"building tables from MEPS needs more packages ({e.name} is missing). "
                          f"Run: {sys.executable} -m pip install -r requirements.txt")
    flags = [x for k, v in report.files.items() for x in (f"--{k}", v)]
    shared = builder.CACHE
    with tempfile.TemporaryDirectory() as downloads:
        builder.CACHE = Path(downloads)
        try:
            builder.main(["--year", str(report.year), *flags, "--out", str(new / "drug_table.csv"), "--out-dir", str(new)])
        finally:
            builder.CACHE = shared


def rows_of(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def check_totals(new):
    """Every group of shares must add up to 1."""
    for name, keys in (("national_age_bands.csv", ["population"]), ("national_region.csv", []), ("household_table.csv", []),
                       ("dx_table.csv", ["event", "band"]), ("dx_count_table.csv", ["event", "band"])):
        totals = {}
        for r in rows_of(new / name):
            k = tuple(r[x] for x in keys)
            totals[k] = totals.get(k, 0) + float(r["share"])
        if not totals or any(abs(t - 1) > .01 for t in totals.values()):
            raise UpdateError(f"the shares in the new {name} do not add up to 1")


def large_changes(new, old):
    bench = [{r["metric"]: float(r["value"]) for r in rows_of(d / "national_benchmarks.csv") if r["band"] == "all"} for d in (new, old)]
    out = [f"{k} went from {v:g} to {bench[0].get(k, 0):g}" for k, v in bench[1].items()
           if v > 0 and not 1 / MAX_CHANGE <= bench[0].get(k, 0) / v <= MAX_CHANGE]
    drugs = [len(rows_of(d / "drug_table.csv")) for d in (new, old)]
    if drugs[0] < MIN_DRUG_SHARE * drugs[1]:
        out.append(f"the drug table went from {drugs[1]} to {drugs[0]} drugs")
    return out


def validate(new, old, allow_large_changes=False):
    """Stop with UpdateError unless the new set is complete, consistent, close to the old one and works in claimgen."""
    if not table_sets.complete(new) or not (new / table_sets.PRICES).is_file():
        raise UpdateError("the new set of tables is incomplete")
    check_totals(new)
    drugs = rows_of(new / "drug_table.csv")
    if sum(bool(r.get("rxcui")) for r in drugs) < MIN_RXNORM * len(drugs):
        raise UpdateError("too few drugs in the new table have RxNorm codes")
    years, before = price_years(new / table_sets.PRICES), price_years(table_sets.prices(old))
    if not years or years != list(range(years[0], years[-1] + 1)) or years[0] > before[0] or years[-1] < before[-1]:
        raise UpdateError("the new price index is missing years")
    changes = large_changes(new, old)
    if changes and not allow_large_changes:
        raise UpdateError("unusually large changes, which more often come from a changed file than from real change: "
                          f"{'; '.join(changes)}. If they are right, run again with --allow-large-changes")
    _, med, rx, _, _ = claimgen.build(claimgen.parse([
        "--members", "200", "--seed", "1", "--age-dist", "private", "--tables", str(new),
        "--drug-table", str(new / "drug_table.csv"), "--medical-table", str(new / "medical_table.csv")]))
    if not med or not rx:
        raise UpdateError("claimgen made no claims from the new tables")


def switch_to(new):
    """Make a finished set the one in use. Replacing one small file is all-or-nothing on Windows, macOS and Linux."""
    part = table_sets.LOCAL / (table_sets.POINTER + ".part")
    part.write_text(json.dumps({"set": new.name}) + "\n", encoding="utf-8")
    os.replace(part, table_sets.LOCAL / table_sets.POINTER)


def apply(report, old, allow_large_changes=False):
    """Build, check and switch to a new local set. On any failure the new folder is removed and nothing else changes."""
    table_sets.LOCAL.mkdir(exist_ok=True)
    new = Path(tempfile.mkdtemp(prefix=f"{report.year}-", dir=table_sets.LOCAL))
    try:
        if report.meps:
            build_meps(report, new)
        else:
            copy_set(old, new)
        if report.meps or report.rxnorm:
            print("Looking up RxNorm codes (about 10 minutes for a new release)...", flush=True)
            add_rxnorm.main(["--table", str(new / "drug_table.csv")])
        if report.prices:
            update_price_index.main(["--out", str(new / table_sets.PRICES)])
        else:
            shutil.copyfile(table_sets.prices(old), new / table_sets.PRICES)
        now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        meta = {**table_sets.info(new), "source_modified": report.modified,
                "updated": max(now, table_sets.age_key(old)[1])}  # never older than the set it replaces, even if this clock is slow
        (new / "tables.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
        validate(new, old, allow_large_changes)
        switch_to(new)
    except BaseException:  # including Ctrl+C: never leave a half-built set behind
        shutil.rmtree(new, ignore_errors=True)
        raise
    return new


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check for newer national data, or update your tables with it.")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="look for newer or revised data; changes nothing")
    mode.add_argument("--apply", action="store_true", help="build new tables in local_tables/ and switch to them")
    ap.add_argument("--allow-large-changes", action="store_true", help="with --apply: accept unusually large changes in the data")
    a = ap.parse_args(argv)
    old = table_sets.newest()
    report = check(old)
    show(report, old)
    if a.check:
        if report.updates():
            print("To update: run update_tables.py --apply. If you use git, try `git pull` first: it may already have them.")
        return 1 if report.updates() else 2 if report.failed else 0
    if report.failed:
        print("Nothing was changed. Try again when every source can be checked.", file=sys.stderr)
        return 2
    if not report.updates():
        return 0
    try:
        new = apply(report, old, a.allow_large_changes)
    except (UpdateError, *SOURCE_ERRORS) as e:
        print(f"Update failed, and your tables were not changed: {e}", file=sys.stderr)
        return 2
    print(f"Updated. claimgen now uses {new}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
