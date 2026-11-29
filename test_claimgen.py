import math

import claimgen


def run(*args):
    a = claimgen.parse(["--start-year", "2023", "--members", "3000", "--seed", "1", *args])
    members, med, rx = claimgen.generate(a)
    return claimgen.summarize(a, members, med, rx), members, med, rx


def test_targets_hit():
    s, *_ = run("--mean-age", "55", "--pct-female", "0.6", "--avg-meds", "3", "--mean-claim-cost", "200")
    assert abs(s["mean_age"] - 55) < 1.5
    assert abs(s["pct_female"] - 0.6) < 0.03
    assert abs(s["mean_claim_cost"] - 200) < 1
    assert abs(s["avg_chronic_meds"] - 3) < 0.6  # shortfall possible when few conditions are eligible


def test_logic():
    _, members, med, rx = run()
    dob = {m["id"]: m for m in members}
    assert all(x["service_date"] >= dob[x["member_id"]]["dob"] for x in med)
    assert all(m["age"] >= 18 for m in members for c, _ in m["conds"] if c["icd"] in ("I10", "E11.9"))


def test_seed_repeatable():
    assert run()[0] == run()[0]
def test_specialty_and_dist():
    base = run()[3]
    spec = run("--specialty-rate", "0.05")[3]
    assert max(x["allowed"] for x in spec) > 2 * max(x["allowed"] for x in base)
    for d in ("gamma", "pareto"):
        _, _, _, rx = run("--cost-dist", d)
        assert rx and all(x["allowed"] > 0 for x in rx)
def ages(*args):
    return [m["age"] for m in run("--mean-age", "40", "--age-dist", "split", *args)[1]]
def test_split_age_hits_mean_and_tails():
    import statistics
    heavy = ages("--age-scale-high", "12", "--age-shape-high", "1")
    light = ages("--age-scale-high", "12", "--age-shape-high", "6")
    assert abs(statistics.fmean(heavy) - 40) < 1 and abs(statistics.fmean(light) - 40) < 1
    assert sum(x >= 75 for x in heavy) > sum(x >= 75 for x in light)  # heavier upper tail
def test_age_bands():
    _, members, *_ = run("--age-dist", "bands", "--age-bands", "0-9:1,60-69:1")
    assert all(m["age"] < 10 or 60 <= m["age"] < 70 for m in members)
def test_drug_table_and_dedup():
    _, _, _, rx = run("--drug-table", "drug_table.csv", "--dedup", "--mean-age", "45")
    assert len({(x["member_id"], x["drug_name"]) for x in rx}) == len(rx)
    assert len({x["days_supply"] for x in rx}) > 2
    assert any(x["paid"] == 0 for x in rx) and any(0 < x["paid"] < x["allowed"] for x in rx)
def test_every_flag_is_documented():
    import flag_docs
    parser = claimgen.build_parser()
    assert all(x.help for x in parser._actions), "every flag needs help text"
    readme = open("README.md", encoding="utf-8").read()
    assert flag_docs.render() in readme, "README flag table is stale: run python3 flag_docs.py --write"
def test_the_flag_reference_does_not_change_with_the_year(monkeypatch):
    import flag_docs
    now = flag_docs.render()
    monkeypatch.setattr(claimgen, "datetime", SimpleNamespace(date=SimpleNamespace(today=lambda: date(2041, 1, 1))))
    assert claimgen.parse([]).start_year == 2041 and flag_docs.render() == now
def test_medical_table_matches_national_mix():
    _, _, med, _ = run("--age-dist", "us", "--medical-table", "medical_table.csv")
    er = sum(x["place_of_service"] == "23" for x in med) / 3000
    assert 0.12 < er < 0.30  # national ER visits per person-year is about 0.20
    assert all(x["paid"] <= x["allowed"] for x in med)
def test_event_scale_and_dx_mix():
    def er(*args):
        return sum(x["place_of_service"] == "23" for x in run("--medical-table", "medical_table.csv", *args)[2])
    assert er("--event-scale", "er=2") > 1.5 * er()
    _, _, med, _ = run("--medical-table", "medical_table.csv", "--dx-mix", "I=1,Z=1", "--mean-age", "45")
    assert {claimgen.dx_group(x["dx"]) for x in med} <= {"I", "Z"}
def test_bad_scale_flags_rejected():
    import pytest
    for bad in (["--event-scale", "bogus=2"], ["--dx-mix", "Q=-1"], ["--util-shape-scale", "0"]):
        with pytest.raises(SystemExit):
            claimgen.parse(bad)
def cli_error(capsys, *argv):
    import pytest
    with pytest.raises(SystemExit):
        claimgen.parse(list(argv))
    return capsys.readouterr().err.strip().splitlines()[-1].split("error: ", 1)[1]
def test_scale_and_mix_errors_name_the_bad_part(capsys):
    assert "(got XYZ=.5)" in cli_error(capsys, "--dx-mix", "XYZ=.5")
    assert "(got E=0)" in cli_error(capsys, "--dx-mix", "E=0")
    assert "(got office=0)" in cli_error(capsys, "--event-scale", "office=0")
    assert "(got bogus=2)" in cli_error(capsys, "--event-cost-scale", "bogus=2")
    assert claimgen.parse(["--dx-mix", "E=0,I=1"]).dx_mix == "E=0,I=1"  # a zero share is fine while another is positive
def test_option_errors_say_what_is_wrong(capsys):
    assert cli_error(capsys, "--plan-mix", "gold=1") == "--plan-mix and --plan-switch-rate need --plans"
    assert cli_error(capsys, "--age-dist", "bands") == "--age-dist bands needs --age-bands"
    assert cli_error(capsys, "--age-dist", "bands", "--age-bands", "0-19:.2,ab-cd:.3") == '--age-bands must look like "0-19:.2,20-39:.35"'
def runb(*args):
    return claimgen.build(claimgen.parse(["--start-year", "2023", "--members", "800", "--seed", "3", "--years", "2", *args]))
def test_turnover_limits_claims_to_coverage():
    members, med, rx, elig, _ = runb("--turnover", "0.3", "--medical-table", "medical_table.csv")
    cov = {e["member_id"]: (e["coverage_start"], e["coverage_end"]) for e in elig}
    assert any(e["coverage_end"].year < 9999 for e in elig) and any(e["coverage_start"].year > 2023 or e["coverage_start"].month > 1 for e in elig)
    assert all(cov[x["member_id"]][0] <= x["service_date"] <= cov[x["member_id"]][1] for x in med)
    assert all(cov[x["member_id"]][0] <= x["fill_date"] <= cov[x["member_id"]][1] for x in rx)
def chains(med):
    out = {}
    for x in med:
        out.setdefault(x["original_claim_id"] or x["claim_id"], []).append(x)
    return out
def test_claim_histories_net_to_the_current_version():
    _, med, _, _, _ = runb("--adjustment-rate", "0.3", "--medical-table", "medical_table.csv")
    by = {x["claim_id"]: x for x in med}
    assert {"original", "reversal", "replacement", "void"} <= {x["claim_status"] for x in med}
    for root, rows in chains(med).items():
        assert rows[0]["claim_id"] == root and rows[0]["claim_status"] == "original" and rows[0]["claim_version"] == 1
        current = rows[-1]
        net = round(sum(x["allowed"] for x in rows), 2)
        assert net == (0 if current["claim_status"] == "void" else current["allowed"])
        assert [x["paid_date"] for x in rows] == sorted(x["paid_date"] for x in rows)
        for x in rows[1:]:
            target = by[x["replaces_claim_id"]]
            if x["claim_status"] in ("reversal", "void"):
                assert x["allowed"] == -target["allowed"] < 0 and x["claim_version"] == target["claim_version"]
            else:
                assert x["claim_status"] == "replacement" and x["claim_version"] == target["claim_version"] + 1
    assert len({x["claim_id"] for x in med}) == len(med)
def test_histories_can_chain_through_several_replacements():
    _, med, _, _, _ = runb("--adjustment-rate", "1", "--void-share", "0", "--medical-table", "medical_table.csv")
    assert max(x["claim_version"] for x in med) >= 3
    assert not any(x["claim_status"] == "void" for x in med)
def test_void_share_sets_the_split():
    _, med, _, _, _ = runb("--adjustment-rate", "1", "--void-share", "1", "--medical-table", "medical_table.csv")
    assert {x["claim_status"] for x in med} == {"original", "void"} and all(len(c) == 2 for c in chains(med).values())
def test_no_adjustments_by_default():
    _, med, _, _, _ = runb("--medical-table", "medical_table.csv")
    assert {x["claim_status"] for x in med} == {"original"} and all(x["replaces_claim_id"] == x["original_claim_id"] == "" for x in med)
def test_claim_lines_add_up():
    _, med, _, _, lines = runb("--claim-lines", "--adjustment-rate", "0.1", "--medical-table", "medical_table.csv")
    tot = {}
    for l in lines:
        t = tot.setdefault(l["claim_id"], [0, 0])
        t[0] += l["allowed"]; t[1] += l["paid"]
    assert all(abs(tot[x["claim_id"]][0] - x["allowed"]) < .011 and abs(tot[x["claim_id"]][1] - x["paid"]) < .011 for x in med)
def test_providers_and_npi():
    import post
    _, med, rx, _, _ = runb("--drug-table", "drug_table.csv", "--medical-table", "medical_table.csv")
    for npi in {x["provider_id"] for x in med[:300]}:
        digits = [int(c) for c in "80840" + npi[:9]][::-1]
        s = sum(d * 2 - 9 if i % 2 == 0 and d * 2 > 9 else d * 2 if i % 2 == 0 else d for i, d in enumerate(digits))
        assert (10 - s % 10) % 10 == int(npi[9])
    assert all(x["facility_id"] for x in med if x["claim_type"] == "institutional")
    assert all(x["ndc"] and len(x["ndc"]) == 9 for x in rx)
def test_pipeline_export(tmp_path):
    claimgen.main(["--members", "400", "--seed", "3", "--drug-table", "drug_table.csv", "--medical-table", "medical_table.csv",
                   "--export-pipeline", "T", "--out", str(tmp_path)])
    rxf = next((tmp_path / "pipeline").glob("T_pharmacy_claims.csv"))
    import csv
    rows = list(csv.DictReader(open(rxf)))
    assert len({(r["member_id"], r["ndc"]) for r in rows}) == len(rows)
    assert float(rows[0]["allowed"]) > 0 and rows[0]["maintenance"] in ("Y", "N") and rows[0]["sex"] in ("F", "M")
    assert open(next((tmp_path / "pipeline").glob("T_eligibility.csv"))).readline().strip() == "member_id,age"
    assert open(next((tmp_path / "pipeline").glob("T_medical_claims.csv"))).readline().strip() == "member_id,dx_codes"
def test_pregnancy_codes_only_where_possible():
    members, med, _, _, _ = runb("--medical-table", "medical_table.csv", "--dx-mix", "O=.2,Z=.8")
    sex = {m["id"]: m["sex"] for m in members}
    assert all(sex[x["member_id"]] == "F" for x in med if x["dx"].startswith("O"))
    assert sum(x["dx"].startswith("O") for x in med) / len(med) > .12
def test_treated_conditions_have_a_visit():
    members, med, _, _, _ = runb("--drug-table", "drug_table.csv", "--medical-table", "medical_table.csv")
    seen = {}
    for x in med:
        seen.setdefault(x["member_id"], set()).add(x["dx"][:3])
    treated = [(m["id"], c["icd"][:3]) for m in members for c, _ in m["conds"]]
    assert treated and sum(icd in seen.get(i, ()) for i, icd in treated) / len(treated) > .85
BAD = {"mean_age": "0", "age_sd": "0", "pct_female": "1.5", "members": "0", "years": "0", "specialty_rate": "2", "cost_sigma": "0",
       "tail_alpha": "1", "age_shape_low": "0", "age_shape_high": "-1", "rx_scale": "-1", "turnover": "1.2", "adjustment_rate": "-0.1", "void_share": "1.5", "dx_per_claim": "0.5", "plan_switch_rate": "1.5", "mean_family_size": "0.5",
       "util_shape_scale": "0"}
def test_each_bad_flag_is_named_in_the_error(capsys):
    import pytest
    assert set(BAD) == set(claimgen.RULES)
    for name, value in BAD.items():
        flag = "--" + name.replace("_", "-")
        with pytest.raises(SystemExit):
            claimgen.parse([flag, value])
        err = capsys.readouterr().err.strip().splitlines()[-1].split("error: ", 1)[1]  # the program name before it varies
        assert err.startswith(f"{flag} {claimgen.RULES[name][1]} (got "), err
def test_age_bands_errors(capsys):
    import pytest
    for argv in (["--age-dist", "bands"], ["--age-dist", "bands", "--age-bands", "oops"]):
        with pytest.raises(SystemExit):
            claimgen.parse(argv)
        assert "--age-bands" in capsys.readouterr().err
def test_dx_group_splits_neoplasms_from_other_blood_disorders():
    codes = ["I10", "e11.9", "D49", "D50", "D00.1", "", None, "9"]
    assert [claimgen.dx_group(x) for x in codes] == ["I", "E", "D_neo", "D_other", "D_neo", "other", "other", "other"]
def test_pipeline_export_keeps_only_live_claims(tmp_path):
    claimgen.main(["--members", "200", "--seed", "3", "--medical-table", "medical_table.csv", "--adjustment-rate", "1", "--void-share", "1",
                   "--export-pipeline", "V", "--out", str(tmp_path)])
    assert open(next((tmp_path / "pipeline").glob("V_medical_claims.csv"))).read().strip() == "member_id,dx_codes"
    claimgen.main(["--members", "200", "--seed", "3", "--medical-table", "medical_table.csv", "--adjustment-rate", "1", "--void-share", "0",
                   "--export-pipeline", "R", "--out", str(tmp_path / "r")])
    live = open(next((tmp_path / "r" / "pipeline").glob("R_medical_claims.csv"))).read().splitlines()[1:]
    import csv
    originals = sum(1 for x in csv.DictReader(open(tmp_path / "r" / "medical_claims.csv")) if x["claim_status"] == "original")
    assert len(live) == originals
def dx_counts(med):
    out = {}
    for x in med:
        out.setdefault(x["place_of_service"], []).append(1 + len([c for c in x["dx_secondary"].split(";") if c]))
    return {k: sum(v) / len(v) for k, v in out.items()}
def test_national_default_gives_claims_a_few_secondary_diagnoses():
    members, med, _, _, _ = claimgen.build(claimgen.parse(["--members", "1500", "--seed", "4", "--age-dist", "private", "--medical-table", "medical_table.csv"]))
    means = dx_counts(med)
    assert 1.2 < means["11"] < 1.5 and 1.05 < means["23"] < 1.35 and 1.1 < means["21"] < 1.5  # MEPS: office 1.3, ER 1.1-1.2, inpatient 1.2
    for x in med:
        codes = [x["dx"], *[c for c in x["dx_secondary"].split(";") if c]]
        assert len(set(codes)) == len(codes) and len(codes) <= 6
def test_dx_per_claim_sets_the_mean():
    _, med, _, _, _ = runb("--dx-per-claim", "3", "--medical-table", "medical_table.csv")
    all_counts = [1 + len([c for c in x["dx_secondary"].split(";") if c]) for x in med]
    assert 2.7 < sum(all_counts) / len(all_counts) < 3.3 and max(all_counts) <= 12
    _, med, _, _, _ = runb("--dx-per-claim", "1", "--medical-table", "medical_table.csv")
    assert {x["dx_secondary"] for x in med} == {""}
def test_primary_diagnoses_do_not_depend_on_the_secondary_setting():
    prim = lambda *a: [x["dx"] for x in runb("--medical-table", "medical_table.csv", *a)[1]]
    assert prim() == prim("--dx-per-claim", "1") == prim("--dx-per-claim", "4")
def test_extra_codes_prefer_the_members_own_conditions():
    members, med, _, _, _ = runb("--dx-per-claim", "3", "--drug-table", "drug_table.csv", "--medical-table", "medical_table.csv")
    own = {m["id"]: {c["icd"] for c, _ in m["conds"]} for m in members}
    extras = [(x["member_id"], c) for x in med if own[x["member_id"]] for c in x["dx_secondary"].split(";") if c]  # members with conditions
    assert len(extras) > 500 and sum(c in own[m] for m, c in extras) / len(extras) > .35  # most members have one or two conditions, so they run out
def test_without_a_medical_table_secondary_codes_are_blank():
    _, med, _, _, _ = claimgen.build(claimgen.parse(["--members", "100", "--seed", "1", "--dx-per-claim", "3"]))
    assert {x["dx_secondary"] for x in med} == {""}
def test_pipeline_export_lists_every_diagnosis(tmp_path):
    claimgen.main(["--members", "300", "--seed", "3", "--dx-per-claim", "4", "--medical-table", "medical_table.csv", "--export-pipeline", "D", "--out", str(tmp_path)])
    import csv
    rows = list(csv.DictReader(open(next((tmp_path / "pipeline").glob("D_medical_claims.csv")))))
    sizes = [len(r["dx_codes"].split(";")) for r in rows]
    assert min(sizes) >= 1 and max(sizes) >= 4 and 3 < sum(sizes) / len(sizes) < 5

def test_eligibility_has_households_and_roles_that_agree_with_ages():
    members, _, _, elig, _ = runb("--age-dist", "private")
    by = {e["member_id"]: e for e in elig}
    assert {e["relation"] for e in elig} == {"Subscriber", "Spouse", "Dependent"}
    assert all(by[m["id"]]["household_id"] == m["household_id"] and by[m["id"]]["subscriber_id"] == m["subscriber_id"] for m in members)
    subs = {e["member_id"] for e in elig if e["relation"] == "Subscriber"}
    assert all(e["subscriber_id"] in subs for e in elig) and all(m["age"] >= 19 for m in members if by[m["id"]]["relation"] != "Dependent")
def test_mean_family_size_flag_changes_household_sizes():
    sizes = lambda *a: [len(v) for v in chains_by(runb("--age-dist", "bands", "--age-bands", "0-17:.4,18-25:.05,26-64:.45,65-99:.1", *a)[3], "household_id").values()]
    small, large = sizes("--mean-family-size", "2"), sizes("--mean-family-size", "3.2")
    assert sum(large) / len(large) > sum(small) / len(small) + 0.8
def chains_by(rows, key):
    out = {}
    for x in rows:
        out.setdefault(x[key], []).append(x)
    return out
def test_help_prints(capsys):
    import pytest
    with pytest.raises(SystemExit) as e:
        claimgen.parse(["-h"])
    out = " ".join(capsys.readouterr().out.split())  # argparse wraps lines to the terminal width
    assert e.value.code == 0 and "--members" in out
    import re
    assert re.search(r"\] Generate synthetic members, medical claims and pharmacy claims with population-level targets\. (options|optional arguments):", out)
    assert "--dx-per-claim MEAN" in out and "--plans CSV" in out and "(default: 1000)" in out
    assert not [x.option_strings[0] for x in claimgen.build_parser()._actions if "%" in (x.help or "").replace("%(default)s", "")]
def test_bundled_table_names_work_from_any_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    a = claimgen.parse(["--drug-table", "drug_table.csv", "--medical-table", "medical_table.csv", "--plans", "plans.csv"])
    here = claimgen.Path(claimgen.__file__).parent
    assert (a.drug_table, a.medical_table, a.plans) == tuple(str(here / f) for f in ("drug_table.csv", "medical_table.csv", "plans.csv"))
    (tmp_path / "plans.csv").write_text("slug,name,deductible,share,copay,max_oop\nx,X,0,1,0,1\n")
    assert claimgen.parse(["--plans", "plans.csv"]).plans == "plans.csv"  # a file in the current folder wins
    assert claimgen.parse(["--plans", "nope.csv"]).plans == "nope.csv"    # unknown names are left for the loader to report
import csv
import random
from datetime import date, timedelta
from types import SimpleNamespace
import pytest
import post
class AlwaysDay100:
    """A random stream that always says yes and always draws day 100."""
    def random(self):
        return 0.0
    def randrange(self, lo, hi):
        return 100
def test_a_member_who_joins_and_leaves_the_same_day_stays_to_the_end():
    a = SimpleNamespace(start_year=2023, years=1, turnover=.5)
    w0, w1 = post.window(a)
    assert post.build_coverage(a, [{"id": "M1"}], AlwaysDay100()) == {"M1": (w0 + timedelta(days=100), w1)}
def test_provider_pools_grow_with_members_and_favour_a_few_busy_providers():
    sizes = lambda pools: {kind: len(ids) for (_, kind), (ids, _) in pools.items()}
    assert sizes(post.provider_pools(["X"], 100, random.Random(1))) == {"prov": 5, "fac": 3, "pharm": 3}
    big = post.provider_pools(["X"], 12000, random.Random(1))
    assert sizes(big) == {"prov": 100, "fac": 16, "pharm": 33}
    assert big[("X", "prov")][1][:2] == [1, pytest.approx(2 ** -.8)]
def test_claim_lines_treat_an_unmapped_place_of_service_as_an_office_visit():
    claims = [dict(claim_id=f"C{i}", place_of_service="81", procedure_code="80053", claim_type="professional",
                   service_date=date(2023, 1, 1), allowed=90.01, paid=70.0) for i in range(100)]
    lines = post.claim_lines(claims, random.Random(1))
    assert max(x["line_number"] for x in lines) == 3
    assert {x["procedure_code"] for x in lines} <= {"80053", *post.LINE_CODES["office"]}
def test_pipeline_files_for_one_member(tmp_path):
    a = SimpleNamespace(start_year=2023, years=2)
    m = dict(id="M0000012", dob=date(1980, 12, 31), sex="F")
    fill = dict(member_id=m["id"], fill_date=date(2024, 3, 1), ndc="123456789", drug_name="x", drug_group="g", drug_class="c",
                maintenance=True, pharmacy_id="P", paid=1.5, allowed=2.0, days_supply=30)
    out = post.export_pipeline(a, "E", [m], [], [], tmp_path)
    assert len(open(out / "E_pharmacy_claims.csv").read().splitlines()) == 1  # only the column names
    post.export_pipeline(a, "E", [m], [], [fill], tmp_path)  # a second export into the same folder
    rows = list(csv.DictReader(open(out / "E_pharmacy_claims.csv")))
    assert [(r["member_id"], r["age"], r["sex"], r["drug_name"], r["maintenance"], r["paid"]) for r in rows] == [("M0000012", "44", "F", "x", "Y", "1.5")]
    assert open(out / "E_eligibility.csv").read() == "member_id,age\nM0000012,44\n"
def test_price_index_growth_is_the_mean_rate_of_the_last_four_steps():
    steps = {2016: 100, 2017: 100, 2018: 100, 2019: 100, 2020: 100, 2021: 200}
    assert claimgen.PriceIndex(steps).growth == pytest.approx(2 ** (1 / 4))
    assert claimgen.PriceIndex({2020: 100, 2021: 110}).growth == pytest.approx(1.1)
def test_a_twentieth_birthday_moves_to_the_older_age_band():
    assert [claimgen.band_of(x) for x in (19.99, 20, 69.99, 70)] == [0, 1, 5, 6]
def test_a_built_in_drug_has_one_fill_size_and_no_product_data():
    assert claimgen.legacy("x", 30) == dict(name="x", ppd=1.0, sd=None, days=[(30, 1.0)], maint=True, net=None, ndc=[], klass="", group="",
                                            rxcui="", ingredient="", atc_classes="", products=[])
def test_a_product_without_an_rxcui_has_a_blank_one():
    assert claimgen.parse_products("5~MG~TABS~658620149=1;2~~CAPS~111~777=.5") == [
        (dict(strength="5 MG", dose_form="TABS", ndc="658620149", product_rxcui=""), 1.0),
        (dict(strength="2", dose_form="CAPS", ndc="111", product_rxcui="777"), .5)]
def drug_csv(tmp_path, extra_cols="", extra_vals=""):
    head = "group,class_,f_ratio,prev_0-19,prev_20-29,prev_30-39,prev_40-49,prev_50-59,prev_60-69,prev_70+,net_p0,net_p1,net_mid,drug,drug_share,gross_per_day,gpd_logsd,days,maint"
    row = "G,C,1,0,0,0,0,0,0,0,0,0,.5,{},.5,2,.5,30:1,{}"
    p = tmp_path / "t.csv"
    p.write_text(f"{head}{extra_cols}\n{row.format('A', '.5')}{extra_vals}\n{row.format('B', '.51')}{extra_vals}\n")
    return str(p)
def test_a_drug_table_without_product_columns_gives_blank_product_fields(tmp_path):
    a, b = claimgen.load_table(drug_csv(tmp_path))[0]["drugs"]
    assert (a["maint"], b["maint"]) == (False, True)  # more than half the fills are maintenance
    assert (a["ndc"], a["rxcui"], a["ingredient"], a["atc_classes"], a["products"]) == ([], "", "", "", [])
def test_a_drug_table_reads_ndc_and_ingredient_columns(tmp_path):
    a = claimgen.load_table(drug_csv(tmp_path, ",ndc,rxcui,ingredient,atc_classes", ",111:.4;222:.6,55,ing,N01"))[0]["drugs"][0]
    assert (a["ndc"], a["rxcui"], a["ingredient"], a["atc_classes"]) == ([("111", .4), ("222", .6)], "55", "ing", "N01")
def test_dx_group_survives_a_letter_after_the_d():
    assert [claimgen.dx_group(x) for x in ("DA5", "D12", "D50")] == ["D_other", "D_neo", "D_other"]
def test_band_weights_split_a_share_over_the_half_year_grid_and_add_overlaps():
    xs = [.25, .75, 1.25, 1.75, 2.25]
    assert claimgen.band_weights(xs, "0-1:.5") == [.125, .125, .125, .125, 0.0]
    assert claimgen.band_weights(xs, "0-1:.5,1-2:.3") == pytest.approx([.125, .125, .2, .2, .075])
def test_solve_split_rejects_a_mean_at_the_edge_of_the_grid():
    xs = [i * .5 + .25 for i in range(200)]
    for mean_age in (.25, 99.75):  # a narrow tail puts all weight on the end point, so that mean is the limit and not reachable
        a = SimpleNamespace(mean_age=mean_age, age_sd=1, age_scale_low=None, age_scale_high=None, age_shape_low=2, age_shape_high=2)
        with pytest.raises(SystemExit) as e:
            claimgen.solve_split(a, xs)
        assert e.value.code == "--mean-age is unreachable with these --age-scale/--age-shape values"
def test_a_condition_starts_at_its_minimum_age():
    c = claimgen.COND[0]
    assert (claimgen.prevalence(c, 17, "F"), claimgen.prevalence(c, 18, "F") > 0) == (0.0, True)
def test_a_table_drug_for_a_condition_makes_the_condition_from_its_minimum_age():
    T = [dict(name="ANTIHYPERTENSIVE X", fr=1, prev=[1] * 7, drugs=[claimgen.legacy("d", 10)], w=[1])]
    a = SimpleNamespace(rx_scale=1000)
    at = lambda age: claimgen.table_draw(a, random.Random(1), T, age, "M")
    assert ([c["icd"] for c, _ in at(18)[0]], len(at(18)[1])) == (["I10"], 0)
    assert (at(17)[0], len(at(17)[1])) == ([], 1)
class FixedDraw(random.Random):
    """random() always returns the same number."""
    def __init__(self, u):
        super().__init__(1)
        self.u = u
    def random(self):
        return self.u
def test_specialty_drugs_start_at_adulthood():
    a = SimpleNamespace(specialty_rate=.5)
    assert claimgen.maybe_specialty(a, FixedDraw(.2), 18) is not None  # .5 for adults, .15 for children
    assert claimgen.maybe_specialty(a, FixedDraw(.2), 17) is None
def test_pregnancy_codes_need_a_woman_of_15_to_49_and_perinatal_codes_need_a_baby():
    f, m = dict(sex="F"), dict(sex="M")
    assert [claimgen.allowed("P", f, x) for x in (0, 1, 2)] == [True, False, False]
    assert [claimgen.allowed("O", f, x) for x in (14, 15, 49, 50)] == [False, True, True, False]
    assert not claimgen.allowed("O", m, 30) and claimgen.allowed("E", m, 30)
def test_dx_mix_weights_boost_possible_groups_and_zero_impossible_ones():
    baby = dict(sex="M", age=0, conds=[])
    adults = [dict(sex="M", age=30, conds=[]) for _ in range(9)]
    mix = claimgen.DxMix({"O": 1, "P": 1, "E": 2}, None, [baby] + adults)
    assert mix.weights(baby, 0) == pytest.approx({"O": 0, "P": .95, "E": .05})  # P is 1 member in 10, so its weight is capped at .95
    assert claimgen.DxMix({"E": 3, "I": 1}, None, []).weights(baby, 0) == {"E": .75, "I": .25}
    assert claimgen.DxMix({"P": 1, "E": 0}, None, []).weights(baby, 0) == pytest.approx({"P": .95, "E": 0})
    assert claimgen.DxMix({"O": 1}, None, []).share == {"O": 1.0}
def test_dx_mix_falls_back_to_the_mix_when_no_group_is_possible():
    male = dict(sex="M", age=30, conds=[])
    assert claimgen.DxMix({"O": 1}, None, []).pick(random.Random(1), male, "office", 2, 30) in claimgen.FALLBACK_DX["O"]
def test_secondary_codes_treat_an_unmapped_place_of_service_as_an_office_visit():
    m = dict(id="M1", age=30.0, conds=[])
    med = [dict(member_id="M1", place_of_service="81", service_date=date(2023, 5, 1), dx="A")]
    sec = claimgen.SecondaryDx(SimpleNamespace(dx_per_claim=None, start_year=2023), {("office", 2): ([3], [1.0])}, {("office", 2): (list("ABCDEF"), [1] * 6)})
    sec.apply([m], med, random.Random(1))
    assert len(med[0]["dx_secondary"].split(";")) == 2 and "A" not in med[0]["dx_secondary"]
def tiny(*args):
    return claimgen.Generator(claimgen.parse(["--members", "1", "--start-year", "2023", "--seed", "2", *args]))
def test_a_band_without_members_keeps_the_national_rate():
    g = tiny("--medical-table", "medical_table.csv")
    own = claimgen.band_of(g.members[0]["age"])
    assert {v for (y, ev, b), v in g.avg_w.items() if b != own} == {1.0}
def test_gamma_cost_draws_have_the_requested_median_and_spread():
    import statistics
    g = SimpleNamespace(a=SimpleNamespace(cost_dist="gamma"), r=random.Random(1))
    for s in (.5, 1.0):
        xs = [claimgen.Generator.cost(g, 100, s) for _ in range(20000)]
        assert statistics.median(xs) == pytest.approx(100, rel=.04)
        assert statistics.pstdev(xs) / statistics.fmean(xs) == pytest.approx(s, rel=.05)  # shape 1/s^2 has coefficient of variation s
def test_a_preventive_visit_code_follows_the_age_on_the_day():
    g = SimpleNamespace(r=random.Random(1), cost_scale=dict(office=1.0))
    assert claimgen.Generator.event_claim(g, "office", dict(median=1), "Z00.00", 18, date(2023, 1, 1))[0] == "99396"
def test_preventive_visit_without_a_medical_table_follows_the_age():
    def visit(age):
        g = tiny("--avg-meds", "0")
        m = dict(g.members[0], age=age)
        g.member_year(m, 2023)
        return g.med[0]["dx"], g.med[0]["procedure_code"]
    assert [visit(x) for x in (1.0, 17.5, 18.0)] == [("Z00.129", "99392"), ("Z00.129", "99395"), ("Z00.00", "99396")]
    assert visit(0.5) == ("Z00.129", "99391")
def test_event_count_is_capped_at_150_before_the_poisson_draw():
    class Half(random.Random):
        def random(self):
            return .5
        def gammavariate(self, k, s):
            return 1.0
    g = SimpleNamespace(MT=dict(office=[dict(shape=1.0, rate=1e6)]), a=SimpleNamespace(util_shape_scale=1.0), ev_scale=dict(office=1.0),
                        avg_w={(2023, "office", 0): 1.0}, r=Half())
    assert claimgen.Generator.event_count(g, dict(conds=[]), 2023, 0, "office") == 216  # .5 ** 217 is the first below exp(-150)
def test_a_treated_condition_adds_one_visit_priced_at_the_office_median_and_each_diagnosis_group_once():
    g = tiny("--medical-table", "medical_table.csv", "--event-cost-scale", "office=2")
    g.r = FixedDraw(0.0)
    seen = []
    g.medical = lambda *args: seen.append(args) or dict(dx=args[3])
    m = dict(conds=[(dict(icd="E11.9"), []), (dict(icd="E11.0"), [])])
    g.link_conditions(m, 2023, 2, [])
    assert len(seen) == 1 and seen[0][6] == 2 * g.MT["office"][2]["median"]
def test_a_product_comes_from_the_drugs_ndc_list():
    pick = lambda dg: claimgen.Generator.pick_product(SimpleNamespace(r=random.Random(1)), dg)
    assert pick(dict(products=[], ndc=[("111", 1.0)])) == dict(claimgen.NO_PRODUCT, ndc="111")
    assert pick(dict(products=[], ndc=[])) == claimgen.NO_PRODUCT
def test_the_price_level_spread_has_a_floor():
    g = tiny("--cost-sigma", ".2")
    seen = []
    g.cost = lambda median, s: seen.append(s) or 1.0
    g.fill = lambda *args: None
    g.schedule(g.members[0], 2023, claimgen.legacy("x", 30, 30, False), "")
    assert seen == [pytest.approx(.05)]  # sqrt(.1 ** 2 - .1 ** 2) would be 0
def test_children_under_12_get_more_acute_episodes(monkeypatch):
    lams = []
    g = tiny()
    monkeypatch.setattr(claimgen, "poisson", lambda r, lam: lams.append(lam) or 0)
    for age in (11.9, 12):
        g.acute_episodes(g.members[0], 2023, age)
    assert lams == [1.8, .8]
def test_background_drugs_carry_no_diagnosis():
    g = tiny("--avg-meds", "0")
    g.member_year(dict(g.members[0], bg=[claimgen.legacy("x", 30, 30, False)]), 2023)
    assert g.rx[0]["dx"] == ""
def stats(n, scale=1.1111):
    members = [dict(id=f"M{i}", age=20 + i * 1.37, sex="F" if i % 3 == 0 else "M", conds=[(None, [1] * (i % 3))]) for i in range(1, n + 1)]
    med = [dict(member_id=m["id"], allowed=round(.6 * (i + 1) * scale, 2)) for i, m in enumerate(members)]
    rx = [dict(member_id=m["id"], allowed=round(.4 * (i + 1) * scale, 2)) for i, m in enumerate(members)]
    return members, med, rx
def test_summary_of_twenty_members():
    s = claimgen.summarize(SimpleNamespace(years=1), *stats(20))
    assert repr(s) == "{'members': 20, 'mean_age': 34.4, 'pct_female': 0.3, 'avg_chronic_meds': 1.05, 'claims': 40, 'mean_claim_cost': 5.83, 'annual_cost_per_member_p50/p90/p99': [12.0, 21.0, 22.0], 'top10pct_share_of_spend': 0.186}"
def test_summary_of_twelve_members_over_two_years():
    s = claimgen.summarize(SimpleNamespace(years=2), *stats(12))
    assert repr(s) == "{'members': 12, 'mean_age': 28.9, 'pct_female': 0.333, 'avg_chronic_meds': 1.0, 'claims': 24, 'mean_claim_cost': 3.61, 'annual_cost_per_member_p50/p90/p99': [4.0, 6.0, 7.0], 'top10pct_share_of_spend': 0.154}"
def test_summary_of_costs_below_one_dollar_and_of_no_claims():
    one = [dict(id="a", age=1, sex="F", conds=[])]
    assert claimgen.summarize(SimpleNamespace(years=1), one, [dict(member_id="a", allowed=.5)], [])["top10pct_share_of_spend"] == 1.0
    s = claimgen.summarize(SimpleNamespace(years=1), one, [], [])
    assert (repr(s["mean_claim_cost"]), repr(s["top10pct_share_of_spend"])) == ("0", "0.0")
def test_out_folder_is_created_with_its_parents(tmp_path):
    claimgen.main(["--members", "20", "--out", str(tmp_path / "a" / "b")])
    assert (tmp_path / "a" / "b" / "members.csv").exists()
def run_main(tmp_path, capsys, *args):
    claimgen.main(["--members", "20", "--out", str(tmp_path), *args])
    return capsys.readouterr()
YEAR = claimgen.table_year("drug_table.csv")
def test_main_reports_the_table_year_and_the_summary(tmp_path, capsys):
    out = run_main(tmp_path, capsys, "--drug-table", "drug_table.csv", "--start-year", str(YEAR)).out.splitlines()
    assert out[0] == f"table_data_year: {YEAR}"
    assert [l.split(":")[0] for l in out[1:]] == list(claimgen.summarize(SimpleNamespace(years=1), *stats(2)))
    assert out[1] == "members: 20"
def test_main_says_none_without_national_tables(tmp_path, capsys):
    assert run_main(tmp_path, capsys).out.splitlines()[0] == "table_data_year: none"
def test_main_warns_when_the_tables_are_more_than_three_years_old(tmp_path, capsys):
    assert run_main(tmp_path, capsys, "--drug-table", "drug_table.csv", "--start-year", str(YEAR + 3)).err == ""
    err = run_main(tmp_path, capsys, "--drug-table", "drug_table.csv", "--start-year", str(YEAR + 4)).err
    assert err == (f"warning: national tables are {YEAR} data, 4 years before the claims start. Costs are inflated, but use, prices of new "
                   "drugs and practice patterns are not. Look for newer data with: update_tables.py --check\n")
def test_members_have_no_plans_without_a_plans_file():
    assert {m["plans"] for m in runb()[0]} == {None}
def draws(dist, sigma, n=20000):
    g = claimgen.Generator(claimgen.parse(["--members", "1", "--seed", "9", "--cost-dist", dist]))
    return sorted(g.cost(100.0, sigma) for _ in range(n))
import pytest as _pytest
@_pytest.mark.parametrize("dist", ["lognormal", "gamma", "pareto"])
@_pytest.mark.parametrize("sigma", [0.5, 1.0, 1.5])
def test_every_cost_family_keeps_the_median(dist, sigma):
    assert draws(dist, sigma)[10000] == _pytest.approx(100, rel=0.04)
@_pytest.mark.parametrize("sigma", [0.4, 0.8])
def test_gamma_spread_follows_sigma(sigma):
    import statistics
    x = draws("gamma", sigma)
    assert statistics.pstdev(x) / statistics.fmean(x) == _pytest.approx(sigma, rel=0.06)  # gamma with shape 1/sigma^2 has CV sigma
def test_gamma_median_helper_matches_known_values():
    assert claimgen.gamma_median(1.0) == _pytest.approx(0.693147, abs=1e-5)   # exponential: ln 2
    assert claimgen.gamma_median(2.0) == _pytest.approx(1.678347, abs=1e-5)
    assert claimgen.gamma_median(0.25) == _pytest.approx(0.0436738, rel=1e-3)  # checked against 1,000,000 draws
    assert claimgen.gamma_median(50.0) == _pytest.approx(49.667, abs=1e-2)
def test_event_cost_scale_multiplies_every_office_visit_including_linked_ones():
    base = ["--drug-table", "drug_table.csv", "--medical-table", "medical_table.csv", "--no-inflation"]
    one, two = runb(*base)[1], runb(*base, "--event-cost-scale", "office=2")[1]
    pairs = [(a["allowed"], b["allowed"]) for a, b in zip(one, two) if a["place_of_service"] == "11" and a["allowed"] > 1]
    assert len(one) == len(two) and len(pairs) > 1000
    assert all(b == _pytest.approx(2 * a, abs=0.011) for a, b in pairs)
def test_dx_per_claim_works_without_a_dx_count_table(tmp_path):
    import shutil
    for f in ("medical_table.csv", "dx_table.csv"):
        shutil.copy(f, tmp_path / f)
    table = str(tmp_path / "medical_table.csv")
    _, med, _, _, _ = runb("--medical-table", table, "--dx-per-claim", "3")
    assert sum(bool(x["dx_secondary"]) for x in med) / len(med) > .7
    assert {x["dx_secondary"] for x in runb("--medical-table", table)[1]} == {""}

@_pytest.mark.parametrize("k,x,want", [(1, .5, 1 - math.exp(-.5)), (1, 3, 1 - math.exp(-3)), (2, 1.5, 1 - math.exp(-1.5) * 2.5),
                                      (.5, 2, math.erf(math.sqrt(2))), (.5, .25, math.erf(.5)), (7.5, 9, None)])
def test_lower_gamma_share_matches_closed_forms(k, x, want):
    got = claimgen.lower_gamma_share(k, x)
    if want is None:  # no closed form: check it against the share of 200,000 draws
        r = random.Random(4)
        want = sum(r.gammavariate(k, 1) < x for _ in range(200000)) / 200000
        assert got == _pytest.approx(want, abs=.004)
    else:
        assert got == _pytest.approx(want, rel=1e-12)
def test_lower_gamma_share_is_zero_at_zero_and_never_above_one():
    assert [claimgen.lower_gamma_share(k, x) for k, x in ((1, 0), (3, -1))] == [0.0, 0.0]
    assert claimgen.lower_gamma_share(100, 245) == 1.0  # the series alone gives 1.0000000000000784 here
def test_summary_rounds_chronic_meds_to_two_decimals():
    members = [dict(id=c, age=40, sex="F", conds=[(None, ["d"])] if c == "a" else []) for c in "abc"]
    assert claimgen.summarize(SimpleNamespace(years=1), members, [], [])["avg_chronic_meds"] == 0.33
def test_beta_ages_reject_a_spread_too_wide_for_the_mean_but_accept_a_wide_valid_one():
    for sd in ("60", "50"):  # at 50 the Beta shape sum is exactly 0, the edge of what it allows
        with _pytest.raises(SystemExit, match=r"^--age-sd is too large for --mean-age \(Beta distribution is undefined\)$"):
            claimgen.sample_ages(claimgen.parse(["--mean-age", "50", "--age-sd", sd]), random.Random(1))
    ages = claimgen.sample_ages(claimgen.parse(["--members", "2000", "--mean-age", "50", "--age-sd", "40"]), random.Random(1))  # Beta shape sum 0.56
    assert abs(sum(ages) / len(ages) - 50) < 2.5 and 0 <= min(ages) and max(ages) <= 100
