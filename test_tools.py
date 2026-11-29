"""Behavior tests for the comparison and calibration scripts, built on tiny hand-made inputs and claimgen's own output."""
import csv
import json
from datetime import date

import pytest

import claimgen
import compare_real as cr

ROWS = [("A", 30, "F", date(2023, 1, 1), 10.0, "x", 30), ("A", 30, "F", date(2023, 12, 31), 20.0, "y", 90),
        ("B", 65, "M", date(2023, 6, 1), 100.0, "x", None)]


@pytest.mark.parametrize("text,value", [("$1,234.50 ", 1234.5), ("", 0.0), ("(5.00)", -5.0), ("-2", -2.0), (None, 0.0)])
def test_money(text, value):
    assert cr.money(text) == value


def test_profile_of_three_fills():
    p = cr.profile(ROWS)
    assert (p["members"], p["claims"], p["mean_age"], p["pct_female_of_known"]) == (2, 3, 47.5, 0.5)
    assert (p["fills_per_member_yr"], p["uniq_drugs_per_member"], p["mean_days_supply"]) == (1.5, 1.5, 60.0)
    assert (p["claim_cost_mean"], p["claim_cost_p50"], p["claim_cost_p90"]) == (43.33, 20.0, 100.0)
    assert (p["member_yr_cost_p50"], p["member_yr_cost_p99"], p["top10pct_spend_share"]) == (100, 100, 0.769)
    assert (p["fills_yr_age_30-39"], p["fills_yr_age_60-69"], p["fills_yr_age_0-19"]) == (2.0, 1.0, None)
    assert (p["share_age_30-39"], p["share_age_60-69"], p["share_age_70+"]) == (0.5, 0.5, 0.0)


def test_profile_of_nothing():
    assert cr.profile([]) == {"claims": 0}


def write_real(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Fill Date", "member_id", "NDC", "Age", "Gender", "Allowed Amount", "Days Supply"])
        w.writerows(rows)


import compare_medical as cm


def test_cls_by_place_of_service():
    assert [cm.cls(p) for p in ("21", "23", "99", "11", "22")] == ["ip", "ed", "other", "op", "op"]


def test_summarize_hand_example():
    visits = {("A", "d1", "op"), ("A", "d2", "op"), ("A", "d3", "ed"), ("B", "d1", "ip")}
    out = cm.summarize(visits, {"A": 1000.0, "B": 3000.0}, {"A": "30-39", "B": "60-69"}, {"A": 1.0, "B": 0.5},
                       {"op": 200.0, "ed": 500.0, "ip": 3000.0, "other": 50.0}, {"I": 3000.0, "E": 1000.0})
    got = lambda k, b="all": round(out[(k, b)], 4)
    assert (got("op_visits_per_member_yr"), got("ed_visits_per_member_yr"), got("ip_stays_per_member_yr")) == (1.3333, 0.6667, 0.6667)
    assert (got("medical_mean"), got("medical_p50"), got("medical_p99"), got("medical_top10pct_share")) == (2000, 3000, 3000, 0.75)
    assert (got("op_visits_per_member_yr", "30-39"), got("ip_stays_per_member_yr", "30-39"), got("medical_mean", "60-69")) == (2.0, 0.0, 3000)
    assert ("medical_mean", "0-19") not in out
    assert (got("cost_per_op_visit"), got("cost_per_ed_visit"), got("cost_per_ip_visit")) == (100, 500, 3000)
    assert got("other_dollars_per_member_yr") == 33.3333 and ("other_events_per_member_yr", "all") not in out
    assert (got("dx_share_I"), got("dx_share_E")) == (0.75, 0.25)


def test_from_gen_reads_claimgen_output_with_coverage(tmp_path):
    claimgen.main(["--members", "300", "--seed", "1", "--age-dist", "us", "--medical-table", "medical_table.csv",
                   "--turnover", "0.4", "--out", str(tmp_path)])
    allowed, paid = cm.from_gen(tmp_path, "allowed"), cm.from_gen(tmp_path, "paid")
    assert 0 < paid[("medical_mean", "all")] <= allowed[("medical_mean", "all")]
    assert allowed[("op_visits_per_member_yr", "all")] > 1
    assert allowed[("other_events_per_member_yr", "all")] > 0


def test_main_prints_columns(tmp_path, monkeypatch, capsys):
    claimgen.main(["--members", "150", "--seed", "2", "--medical-table", "medical_table.csv", "--out", str(tmp_path)])
    capsys.readouterr()
    monkeypatch.setattr("sys.argv", ["compare_medical", "--gen", str(tmp_path)])
    cm.main()
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split() == ["metric", "band", "claimgen_allowed", "national", "claimgen_paid"]
    assert any(l.startswith("medical_top10pct_share") for l in lines)
    assert not any(l.startswith("medical_mean") and " 0-19 " in l for l in lines)


def test_from_cohort_on_a_tiny_cohort(tmp_path):
    (tmp_path / "members.csv").write_text("member_id,sex,birth_date\nA,F,1990-01-01\nB,M,1960-01-01\n")
    (tmp_path / "medical_claims.csv").write_text("claim_id,member_id,service_date,place_of_service,dx,paid\n"
                                                 "1,A,2023-02-01,11,I10,100\n2,A,2023-03-01,23,E11,300\n3,B,2023-04-01,11,I10,200\n")
    out, meta = cm.from_cohort(tmp_path)
    assert meta["pct_female"] == 0.5 and (meta["band_share"]["30-39"], meta["band_share"]["60-69"]) == (0.5, 0.5)
    assert (out[("op_visits_per_member_yr", "all")], out[("ed_visits_per_member_yr", "all")]) == (1.0, 0.5)
    assert (out[("medical_mean", "all")], out[("dx_share_I", "all")]) == (300.0, 0.5)


import calibrate


def test_targets_from_hand_rows():
    rows = [("A", 25, "F", date(2023, 1, 1), 1.0, "x", 30), ("A", 25, "F", date(2023, 2, 1), 1.0, "y", 30),
            ("B", 72, "M", date(2023, 1, 1), 1.0, "x", 30), ("C", 5, "U", date(2023, 1, 1), 1.0, "x", 30)]
    share, fem, drugs = calibrate.targets(rows)
    assert [round(s, 3) for s in share] == [0.333, 0.333, 0, 0, 0, 0, 0.333]
    assert fem == 0.5 and round(drugs, 3) == 1.333


def test_calibrate_finds_a_scale_that_hits_the_drug_count(tmp_path, monkeypatch, capsys):
    rows = [["2023-03-01", str(m), str(100 + d), str(20 + m % 50), "F" if m % 2 else "M", "$10.00", "30"]
            for m in range(1, 301) for d in range(3)]
    write_real(tmp_path / "Z_pharmacy_claims_1.csv", rows)
    monkeypatch.setattr("sys.argv", ["calibrate", str(tmp_path / "Z_pharmacy_claims_1.csv"), "--members", "300"])
    calibrate.main()
    out = capsys.readouterr().out
    assert out.startswith("python3 claimgen.py") and "--rx-scale" in out and "--age-dist bands" in out
    row = next(l for l in out.splitlines() if l.startswith("uniq_drugs_per_member")).split()
    assert abs(float(row[1]) - 3.0) < 0.4 and float(row[2]) == 3.0


def test_calibrate_rejects_an_empty_file(tmp_path, monkeypatch):
    write_real(tmp_path / "E_pharmacy_claims_1.csv", [])
    monkeypatch.setattr("sys.argv", ["calibrate", str(tmp_path / "E_pharmacy_claims_1.csv")])
    with pytest.raises(SystemExit, match="no parseable rows"):
        calibrate.main()


import calibrate_medical as calmed
import make_dummy_data as mdd


def test_calibrate_medical_moves_the_rates_toward_the_cohort(tmp_path, monkeypatch, capsys):
    mdd.make_cohort(tmp_path)
    monkeypatch.setattr("sys.argv", ["calibrate_medical", "--cohort", str(tmp_path), "--members", "250"])
    calmed.main()
    out = capsys.readouterr().out
    assert out.startswith("python3 claimgen.py") and "--event-scale" in out and "--dx-mix" in out
    row = next(l for l in out.splitlines() if l.startswith("op_visits_per_member_yr")).split()
    before, after, real = map(float, row[1:])
    assert abs(after - real) < abs(before - real) and abs(after - real) / real < .25
    assert "dx group share of paid" in out


import build_drug_table as bdt

COLUMNS = ["fill_date", "member_id", "ndc", "age", "sex", "drug_name", "drug_group", "drug_class", "maintenance", "Plan Cost", "allowed", "days_supply"]


def write_pharmacy(path, n=80):
    """n members on sertraline (30 days, $60 gross, net 0 for odd ids and $30 for even), a third also on one amoxicillin course (13 women, 14 men)."""
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for m in range(n):
            sex, age = ("F", 30) if m % 2 else ("M", 65)
            w.writerow(["2023-02-01", m, "111", age, sex, "SERTRALINE HCL", "ANTIDEPRESSANTS", "SSRIS", "Y", "$0.00" if m % 2 else "$30.00", "$60.00", 30])
            if m % 3 == 0:
                w.writerow(["2023-03-01", m, "222", age, sex, "AMOXICILLIN CAP", "PENICILLINS", "PENICILLINS", "N", "$5.00", "$10.00", 10])


def test_drug_word_takes_the_leading_name():
    assert [bdt.drug_word(x) for x in ("ZEPBOUND (4) PEN 7.5/0.5", "sertraline hcl", "A1", None, "")] == ["ZEPBOUND", "SERTRALINE", None, None, None]


def test_drug_table_from_a_tiny_pharmacy_file(tmp_path, monkeypatch):
    write_pharmacy(tmp_path / "claims.csv")
    out = tmp_path / "t.csv"
    monkeypatch.setattr("sys.argv", ["build", "--real", str(tmp_path), "--out", str(out), "--min-members", "10", "--map", "paid=Plan Cost"])
    bdt.main()
    rows = {r["drug"]: r for r in csv.DictReader(open(out))}
    assert set(rows) == {"SERTRALINE", "AMOXICILLIN"}
    s, a = rows["SERTRALINE"], rows["AMOXICILLIN"]
    assert (s["group"], s["class_"], s["maint"], s["drug_share"]) == ("ANTIDEPRESSANTS", "SSRIS", "1.0", "1.0")
    assert (float(s["gross_per_day"]), s["days"], float(s["net_p0"]), float(s["net_p1"]), float(s["net_mid"])) == (2.0, "30:1.000", 0.5, 0.0, 0.5)
    assert (a["maint"], float(a["gross_per_day"])) == ("0.0", 1.0)
    assert float(s["prev_30-39"]) == 1.0 and float(s["prev_60-69"]) == 1.0 and float(s["prev_0-19"]) == 0.0
    assert float(a["prev_30-39"]) == 0.325
    assert (float(s["f_ratio"]), float(a["f_ratio"])) == (1.0, 0.929)


def test_drug_table_refuses_files_without_the_needed_columns(tmp_path, monkeypatch):
    write_real(tmp_path / "N_pharmacy_claims_1.csv", [["2023-03-01", "1", "123", "40", "F", "$1.00", "30"]])
    monkeypatch.setattr("sys.argv", ["build", "--real", str(tmp_path), "--out", str(tmp_path / "t.csv")])
    with pytest.raises(SystemExit, match="no usable files"):
        bdt.main()


def test_drug_table_can_be_built_from_the_pipeline_export(tmp_path, monkeypatch):
    claimgen.main(["--members", "400", "--seed", "3", "--drug-table", "drug_table.csv", "--export-pipeline", "T", "--out", str(tmp_path)])
    out = tmp_path / "t.csv"
    monkeypatch.setattr("sys.argv", ["build", "--real", str(tmp_path / "pipeline"), "--out", str(out), "--min-members", "10"])
    bdt.main()
    assert claimgen.load_table(str(out))  # claimgen can read the table it built


def test_coverage_adds_up_every_row_of_a_member(tmp_path):
    (tmp_path / "e.csv").write_text("member_id,coverage_start,coverage_end\nA,2023-01-01,2023-12-31\nA,2024-01-01,9999-12-31\nB,2024-10-01,9999-12-31\n")
    got = cm.coverage_years(tmp_path / "e.csv", {"A": 2.0, "B": 2.0, "C": 2.0}, 2023, 2)
    assert {m: round(v, 2) for m, v in got.items()} == {"A": 2.0, "C": 2.0}  # B has a quarter of a year; C has no row


pytest.importorskip("pandas")
import build_national_tables as bnt


def links(ids):
    """Condition-event links: office events carry 1 condition for persons 1-400 and 2 for the rest; outpatient 3, ER 1, inpatient 2."""
    rows = []
    for i in ids:
        for etype, k in ((1, 1 if i <= 400 else 2), (2, 3), (3, 1), (4, 2)):
            rows += [dict(DUPERSID=i, CONDIDX=i * 100 + c, EVNTIDX=i * 10 + etype, CLNKIDX=f"{i}-{etype}-{c}", EVENTYPE=etype, PANEL=27) for c in range(k)]
    import pandas as pd
    return pd.DataFrame(rows)


def make_meps(cache):
    """A MEPS-shaped world of 800 persons (10 of each age 0-79, weight 1000). Everyone aged 40-49 takes sertraline, 3 fills of
    30 days at $30 total with $10 paid by the patient. Everyone has 2 office visits ($100, $20 self-pay), 1 outpatient visit, etc."""
    pd = pytest.importorskip("pandas")
    n = 800
    ids = list(range(1, n + 1))
    age = [(i - 1) % 80 for i in ids]
    fy = pd.DataFrame({"DUPERSID": ids, "DUID": [(i + 1) // 2 for i in ids], "FAMIDYR": "A", "FAMWT23F": 1000.0, "PERWT23F": 1000.0, "AGELAST": age, "SEX": [1 + i % 2 for i in ids], "INSCOV23": [1 if i % 5 else 2 for i in ids],
                       "REGION23": [1 + i % 4 for i in ids], "OBTOTV23": 2, "OPTOTV23": 1, "ERTOT23": 0, "IPDIS23": 0,
                       "OBVEXP23": 200.0, "OPTEXP23": 150.0, "ERTEXP23": 0.0, "IPTEXP23": 0.0, "OTHEXP23": 50.0})
    users = [i for i in ids if 40 <= age[i - 1] < 50]
    rx = pd.DataFrame([dict(DUPERSID=i, PERWT23F=1000.0, RXFLG=1, RXXP23X=30.0, RXSF23X=10.0, RXDRGNAM="SERTRALINE", RXDAYSUP=30,
                            RXNDC="00093713301" if i % 4 else "16729000101", RXSTRENG="50" if i % 4 else "100", RXSTRUNT="MG", RXFORM="TABS",
                            TC1="PSYCHOTHERAPEUTIC AGENTS", TC1S1="ANTIDEPRESSANTS") for i in users for _ in range(3)])
    for col in ("TC1", "TC1S1"):
        rx[col] = rx[col].astype("category")

    def events(prefix, count, xp, sf, sf_cols, **extra):
        rows = [dict(DUPERSID=i, PERWT23F=1000.0, **{f"{prefix}XP23X": xp}, **{k: sf for k in sf_cols}, **extra) for i in ids for _ in range(count)]
        return pd.DataFrame(rows)

    files = {"h251": fy, "h248a": rx,
             "h248g": events("OB", 2, 100.0, 20.0, sf_cols=["OBSF23X"]),
             "h248f": events("OP", 1, 200.0, 20.0, sf_cols=["OPFSF23X", "OPDSF23X"]),
             "h248e": events("ER", 1, 500.0, 0.0, sf_cols=["ERFSF23X", "ERDSF23X"]),
             "h248d": events("IP", 1, 9000.0, 0.0, sf_cols=["IPFSF23X", "IPDSF23X"], NUMNIGHX=2),
             "h248c": events("OM", 1, 80.0, 0.0, sf_cols=["OMSF23X"]),
             "h248i": links(ids),
             "h249": pd.DataFrame({"DUPERSID": ids, "PERWT23F": 1000.0, "ICD10CDX": "I10", "OBCOND": 1, "OPCOND": 0, "ERCOND": 0, "IPCOND": 0})}
    for name, df in files.items():
        df.to_stata(cache / f"{name}.dta", write_index=False, version=118)


@pytest.fixture
def meps_tables(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    make_meps(cache)
    monkeypatch.setattr(bnt, "CACHE", cache)
    bnt.main(["--year", "2023", "--out", str(tmp_path / "drug_table.csv"), "--out-dir", str(tmp_path)])
    return {**{p.stem: list(csv.DictReader(open(p))) for p in tmp_path.glob("*.csv")}, "tables.json": json.load(open(tmp_path / "tables.json"))}


def test_national_drug_table_from_a_tiny_meps(meps_tables):
    (row,) = meps_tables["drug_table"]
    assert (row["group"], row["class_"], row["drug"], row["maint"], row["drug_share"]) == ("PSYCHOTHERAPEUTIC AGENTS", "ANTIDEPRESSANTS", "sertraline", "1.0", "1.0")
    assert (row["gross_per_day"], row["days"], row["ndc"]) == ("1.0", "30:1.000", "000937133:0.800;167290001:0.200")
    assert row["products"] == "50~MG~TABS~000937133=0.800;100~MG~TABS~167290001=0.200"
    assert (row["prev_40-49"], row["prev_30-39"], row["prev_0-19"]) == ("1.0", "0.0", "0.0")
    assert (row["net_p0"], row["net_p1"], row["net_mid"]) == ("0.0", "0.0", "0.667")


def test_national_medical_table_from_a_tiny_meps(meps_tables):
    by = {(r["event"], r["band"]): r for r in meps_tables["medical_table"]}
    office = by[("office", "30-39")]
    assert (office["rate"], office["shape"], office["cost_median"], office["cost_logsd"], office["net_mid"]) == ("2.0", "100.0", "100.0", "0.0", "0.8")
    assert by[("inpatient", "0-19")]["nights"] == "2:1.000" and by[("er", "70+")]["net_p1"] == "1.0"
    assert len(meps_tables["medical_table"]) == 5 * 7
    assert {r["icd"] for r in meps_tables["dx_table"]} == {"I10"} and {r["event"] for r in meps_tables["dx_table"]} >= {"office", "other"}


def test_national_benchmarks_mix_and_region(meps_tables):
    bench = {(r["metric"], r["band"]): float(r["value"]) for r in meps_tables["national_benchmarks"]}
    assert (bench[("op_visits_per_member_yr", "all")], bench[("medical_mean", "all")], bench[("medical_top10pct_share", "all")] < .2) == (3.0, 400.0, True)
    mix = {(r["population"], r["band"]): float(r["share"]) for r in meps_tables["national_age_bands"]}
    assert (mix[("us", "0-19")], mix[("us", "70+")]) == (0.25, 0.125)
    assert round(sum(v for (p, _), v in mix.items() if p == "private"), 3) == 1.0
    assert [r["region"] for r in meps_tables["national_region"]] == ["Northeast", "Midwest", "South", "West"]
    assert [float(r["share"]) for r in meps_tables["national_region"]] == [.25] * 4


def test_weighted_statistics():
    x, w = [1.0, 2.0, 3.0, 10.0], [1, 1, 1, 1]
    assert (bnt.wmedian(x, w), bnt.wquant(x, w, .75), bnt.wquant(x, w, .99)) == (2.0, 3.0, 10.0)  # the median is the lower middle value
    assert round(bnt.wsd([1.0, 3.0], [1, 1]), 6) == 1.0
    assert bnt.count_moments(pd_series([0, 4]), pd_series([1, 1])) == (2.0, 2.0)  # variance 4 over mean 2 gives shape 2
    assert bnt.count_moments(pd_series([3, 3]), pd_series([1, 1])) == (3.0, 100)  # no spread beyond Poisson: capped at 100
    mean, shape = bnt.count_moments(pd_series([0, 0, 0, 6]), pd_series([1, 1, 1, 1]))
    assert (mean, round(shape, 4)) == (1.5, 0.4286)


def pd_series(v):
    import pandas as pd
    return pd.Series(v, dtype=float)


def test_flag_docs_rewrites_only_the_marked_section(tmp_path):
    import flag_docs
    readme = tmp_path / "README.md"
    readme.write_text(f"before\n{flag_docs.START}\nstale\n{flag_docs.END}\nafter\n")
    flag_docs.write(readme)
    text = readme.read_text()
    assert text.startswith(f"before\n{flag_docs.START}\n### population and output") and text.endswith(f"{flag_docs.END}\nafter\n")
    assert "stale" not in text and "`--turnover TURNOVER`" in text


def test_fetch_downloads_once_and_unzips(tmp_path, monkeypatch):
    import zipfile
    calls = []

    def fake_download(url, dest):
        calls.append(url)
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr("h999.dta", "data")
    monkeypatch.setattr(bnt, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(bnt.urllib.request, "urlretrieve", fake_download)
    first = bnt.fetch("h999")
    assert first.read_text() == "data" and calls == [bnt.URL.format(n="h999")]
    assert bnt.fetch("h999") == first and len(calls) == 1


def test_voided_claims_do_not_count_as_visits(tmp_path):
    claimgen.main(["--members", "300", "--seed", "2", "--medical-table", "medical_table.csv", "--adjustment-rate", "1", "--void-share", "1",
                   "--out", str(tmp_path)])
    out = cm.from_gen(tmp_path, "allowed")
    assert out[("op_visits_per_member_yr", "all")] == 0 and abs(out[("medical_mean", "all")]) < 0.01


def test_national_household_table_from_a_tiny_meps(meps_tables):
    rows = meps_tables["household_table"]
    assert round(sum(float(r["share"]) for r in rows), 4) == 1.0 and all(int(r["adults"]) + int(r["dependents"]) == 2 for r in rows)


def test_national_dx_counts_per_claim_from_the_link_file(meps_tables):
    counts = {}
    for r in meps_tables["dx_count_table"]:
        counts.setdefault((r["event"], r["band"]), {})[int(r["n"])] = float(r["share"])
    assert counts[("office", "30-39")] == {1: 0.5, 2: 0.5} and counts[("outpatient", "0-19")] == {3: 1.0}
    assert counts[("er", "70+")] == {1: 1.0} and counts[("inpatient", "50-59")] == {2: 1.0}
    assert len(counts) == 4 * 7


def test_household_table_counts_adults_and_dependents_in_privately_insured_families():
    pd = pytest.importorskip("pandas")
    rows = [(1, 1, 40, 1), (1, 1, 38, 1), (1, 1, 10, 1), (1, 1, 7, 2),    # two adults, two dependents (one uninsured child)
            (2, 1, 70, 1),                                                # one adult alone
            (3, 1, 30, 2), (3, 1, 3, 2),                                  # no private insurance: left out
            (4, 1, 24, 1), (4, 1, 22, 1),                                 # all under 26: two adults, no dependents
            (5, 1, 50, 1), (5, 1, 48, 1), (5, 1, 47, 1), (5, 1, 20, 1)]  # three adults and a dependent: adults capped at 2
    fy = pd.DataFrame(rows, columns=["DUID", "FAMIDYR", "AGELAST", "INSCOV23"])
    fy["FAMWT23F"] = 100.0
    t = bnt.household_table(fy, "23")
    got = {(int(r.adults), int(r.dependents)): r.share for r in t.itertuples()}
    assert got == {(2, 2): 0.25, (1, 0): 0.25, (2, 0): 0.25, (2, 1): 0.25}


def test_build_records_the_year_and_files_it_used(meps_tables):
    meta = meps_tables["tables.json"]
    assert meta["data_year"] == 2023 and meta["source_files"] == json.load(open("meps_files.json"))["2023"]
    assert meta["builder"] == "build_national_tables.py" and meta["built"][:4].isdigit()
    assert {"drug_table.csv", "medical_table.csv", "household_table.csv"} <= set(meta["files"]) and "drug_table_custom.csv" not in meta["files"]


def test_build_takes_the_file_ids_for_the_year_from_the_manifest():
    a = bnt.parse_args(["--year", "2024"])
    assert (a.yy, a.fy, a.rx, a.events, a.links) == ("24", "h256", "h254a", "h254d,h254e,h254f,h254g", "h254i")
    assert bnt.parse_args(["--year", "2024", "--fy", "h999"]).fy == "h999"  # an explicit flag wins
    assert bnt.parse_args([]).year == max(map(int, json.load(open("meps_files.json"))))


def test_build_rejects_a_year_missing_from_the_manifest():
    with pytest.raises(SystemExit, match="2031.*meps_files.json"):
        bnt.parse_args(["--year", "2031"])
