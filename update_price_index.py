#!/usr/bin/env python3
"""Refresh price_index.csv: yearly averages of the US CPI for medical care (BLS series CUUR0000SAM, 1982-84 = 100).
python3 update_price_index.py [--out price_index.csv] [--first-year 2015] [--last-year THIS_YEAR]
A year is written once it is over, as the mean of its monthly values (at least 10; BLS skipped October 2025, for example).
claimgen projects later years from the recent growth rate.
Uses the keyless BLS public API (v1), which returns at most 10 years per request.
"""
import argparse
import csv
import datetime
import json
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

SERIES = "CUUR0000SAM"
URL = "https://api.bls.gov/publicAPI/v1/timeseries/data/"


def post_json(body):
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as f:
            return json.load(f)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        raise SystemExit(f"BLS request failed: {e}")


def monthly_values(post, first, last):
    """{year: [monthly index values]} for first..last, ten years per request. M13 (BLS's own annual average) is skipped."""
    by = defaultdict(list)
    for start in range(first, last + 1, 10):
        reply = post({"seriesid": [SERIES], "startyear": str(start), "endyear": str(min(start + 9, last))})
        if reply.get("status") != "REQUEST_SUCCEEDED":
            raise SystemExit(f"BLS request failed: {reply.get('message')}")
        for x in reply["Results"]["series"][0]["data"]:
            if x["period"] != "M13" and x["value"].replace(".", "", 1).isdigit():  # BLS writes "-" for a month never collected
                by[int(x["year"])].append(float(x["value"]))
    return by


def finished_years(by):
    """Years that are over (a later year has data) with at least 10 monthly values, averaged over the months present."""
    last = max(by, default=0)
    return [dict(year=y, index=round(sum(v) / len(v), 3), months=len(v)) for y, v in sorted(by.items()) if y < last and len(v) >= 10]


def main(argv=None, post=post_json):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).with_name("price_index.csv")))
    ap.add_argument("--first-year", type=int, default=2015)
    ap.add_argument("--last-year", type=int, default=datetime.date.today().year)
    a = ap.parse_args(argv)
    by = monthly_values(post, a.first_year, a.last_year)
    rows = finished_years(by)
    with open(a.out, "w", newline="") as f:
        w = csv.DictWriter(f, ["year", "index", "months"])
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} complete years ({rows[0]['year']}-{rows[-1]['year']}) -> {a.out}" if rows else f"no complete years -> {a.out}")


if __name__ == "__main__":
    main()
