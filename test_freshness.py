"""Keeping national data current: table metadata, inflation to the claim year, stale-table warnings, and the price index."""
import csv
import datetime
import json

import pytest

import claimgen
import update_price_index as upi

INDEX = {2020: 100.0, 2021: 104.0, 2022: 106.0, 2023: 110.0, 2024: 115.0}


def test_price_factor_uses_actual_index_years():
    f = claimgen.PriceIndex(INDEX).factor
    assert (f(2023, 2023), f(2023, 2024), f(2024, 2023)) == (1.0, 115 / 110, 110 / 115)


def test_price_factor_projects_past_the_last_year_with_the_recent_growth_rate():
    pi = claimgen.PriceIndex(INDEX)
    growth = (115 / 100) ** (1 / 4)  # mean yearly growth over the last four steps
    assert pi.index(2026) == pytest.approx(115 * growth ** 2)
    assert pi.factor(2023, 2026) == pytest.approx(115 * growth ** 2 / 110)
    assert pi.index(2019) == 100.0  # before the first year: held at the first value


def test_shipped_price_index_has_complete_years_and_rises():
    rows = list(csv.DictReader(open("price_index.csv")))
    years = [int(r["year"]) for r in rows]
    assert years == list(range(years[0], years[-1] + 1)) and years[0] <= 2015 and years[-1] >= 2025
    assert all(int(r["months"]) >= 10 for r in rows) and float(rows[-1]["index"]) > float(rows[0]["index"])


def run(*args):
    return claimgen.build(claimgen.parse(["--members", "300", "--seed", "4", "--drug-table", "drug_table.csv",
                                          "--medical-table", "medical_table.csv", *args]))


def test_claims_are_inflated_from_the_table_year_to_the_claim_year():
    year = claimgen.table_year("medical_table.csv")
    _, med, rx, _, _ = run("--start-year", str(year + 2))
    _, med0, rx0, _, _ = run("--start-year", str(year + 2), "--no-inflation")
    want = claimgen.PriceIndex.load().factor(year, year + 2)
    ratios = [a["allowed"] / b["allowed"] for a, b in zip(med + rx, med0 + rx0) if b["allowed"] > 5]
    assert len(med) == len(med0) and len(rx) == len(rx0) and want > 1.03
    assert min(ratios) == pytest.approx(want, rel=2e-3) and max(ratios) == pytest.approx(want, rel=2e-3)


def test_claims_in_the_table_year_are_not_changed():
    year = str(claimgen.table_year("medical_table.csv"))
    _, med, rx, _, _ = run("--start-year", year)
    _, med0, rx0, _, _ = run("--start-year", year, "--no-inflation")
    assert [x["allowed"] for x in med + rx] == [x["allowed"] for x in med0 + rx0]


def test_tables_without_metadata_are_not_inflated():
    args = ["--members", "200", "--seed", "1", "--drug-table", "drug_table_custom.csv", "--start-year", "2030"]
    _, _, rx, _, _ = claimgen.build(claimgen.parse(args))
    _, _, rx0, _, _ = claimgen.build(claimgen.parse([*args, "--no-inflation"]))
    assert claimgen.table_year("drug_table_custom.csv") is None and [x["allowed"] for x in rx] == [x["allowed"] for x in rx0]


def test_default_start_year_is_the_current_year():
    assert claimgen.parse([]).start_year == datetime.date.today().year


def test_old_tables_produce_a_warning_and_the_summary_names_the_data_year(tmp_path, capsys):
    year = claimgen.table_year("medical_table.csv")
    base = ["--members", "30", "--seed", "1", "--medical-table", "medical_table.csv", "--out", str(tmp_path)]
    claimgen.main([*base, "--start-year", str(year + claimgen.STALE_YEARS + 1)])
    out = capsys.readouterr()
    assert f"tables are {year} data" in out.err and f"table_data_year: {year}" in out.out
    claimgen.main([*base, "--start-year", str(year + 1)])
    assert "tables are" not in capsys.readouterr().err


def test_shipped_tables_say_where_they_came_from():
    meta = json.load(open("tables.json"))
    manifest = json.load(open("meps_files.json"))
    assert meta["data_year"] == claimgen.table_year("drug_table.csv")
    assert meta["source_files"] == manifest[str(meta["data_year"])] and meta["rxnorm_version"] and meta["built"]


def fake_bls(payloads):
    calls = []

    def post(body):
        calls.append(body)
        return payloads[body["startyear"]]
    return post, calls


def month(year, m, v):
    return {"year": str(year), "period": f"M{m:02d}", "value": str(v)}


def test_update_price_index_keeps_complete_years_and_averages_months(tmp_path):
    first = {"status": "REQUEST_SUCCEEDED", "Results": {"series": [{"data": [month(2016, m, 100 + m) for m in range(1, 13)]
                                                                     + [{"year": "2016", "period": "M13", "value": "999"}]
                                                                     + [month(2017, m, 110) for m in range(1, 10)] + [month(2017, 10, "-")]
                                                                     + [month(2018, m, 120 if m != 10 else "-") for m in range(1, 13)]}]}}
    second = {"status": "REQUEST_SUCCEEDED", "Results": {"series": [{"data": [month(2026, m, 200) for m in range(1, 11)]}]}}
    post, calls = fake_bls({"2016": first, "2026": second})
    out = tmp_path / "p.csv"
    upi.main(["--out", str(out), "--first-year", "2016", "--last-year", "2026"], post=post)
    rows = list(csv.DictReader(open(out)))
    assert rows == [{"year": "2016", "index": "106.5", "months": "12"}, {"year": "2018", "index": "120.0", "months": "11"}]
    # M13 ignored; 2017 has 9 real months; 2018 skips a "-" month; 2026 is not over yet
    assert [(c["startyear"], c["endyear"]) for c in calls] == [("2016", "2025"), ("2026", "2026")]


def test_update_price_index_stops_on_a_failed_request(tmp_path):
    post, _ = fake_bls({"2020": {"status": "REQUEST_NOT_PROCESSED", "message": ["daily limit"]}})
    with pytest.raises(SystemExit, match="daily limit"):
        upi.main(["--out", str(tmp_path / "p.csv"), "--first-year", "2020", "--last-year", "2021"], post=post)




def test_table_year_of_no_table_is_none():
    assert claimgen.table_year(None) is None and claimgen.table_year("") is None
