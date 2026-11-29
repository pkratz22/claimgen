"""Plan design: deductible, coinsurance, copay and out-of-pocket maximum (Synthea-style plan parameters)."""
import csv
import re
from collections import defaultdict

import pytest

import claimgen
import plans


def plan(**kw):
    return plans.Plan(**{"slug": "t", "name": "T", "deductible": 1000.0, "share": 0.8, "copay": 0.0, "max_oop": 1500.0, **kw})


def test_deductible_then_coinsurance_then_out_of_pocket_cap():
    acc = plans.YearAccumulator(plan())
    assert acc.owe(400, False) == 400                # all of it counts toward the deductible
    assert acc.owe(1000, False) == 600 + 400 * 0.2   # rest of the deductible, then 20% of what is left
    assert acc.owe(5000, False) == 420               # 20% would be 1,000 but only 420 is left under the cap
    assert acc.owe(300, False) == 0                  # cap reached: the plan pays everything


def test_copay_replaces_the_deductible_for_visits_and_counts_toward_the_cap():
    acc = plans.YearAccumulator(plan(copay=30.0))
    assert [acc.owe(100, True), acc.owe(20, True)] == [30, 20]  # never more than the claim
    assert acc.owe(500, False) == 500                              # the copay did not touch the deductible
    assert acc.member.oop == 550 and acc.member.deductible == 500


def test_preventive_care_is_free_and_leaves_the_accumulators_alone():
    acc = plans.YearAccumulator(plan())
    assert acc.owe(300, True, preventive=True) == 0 and (acc.member.deductible, acc.member.oop) == (0, 0)


def test_a_plan_with_zero_deductible_and_full_share_costs_the_patient_nothing():
    assert plans.YearAccumulator(plan(deductible=0, share=1.0)).owe(900, False) == 0


def test_family_deductible_is_shared_by_members_of_a_household():
    p = plan(max_oop=5000, family_deductible=1500, family_max_oop=8000)
    family = plans.Ledger()
    a, b = plans.YearAccumulator(p, family), plans.YearAccumulator(p, family)
    assert a.owe(1000, False) == 1000
    assert b.owe(2000, False) == 500 + 1500 * 0.2  # only 500 of the family deductible is left
    assert b.owe(1000, False) == pytest.approx(200)  # family deductible met: coinsurance only


def test_family_out_of_pocket_cap_limits_the_second_member():
    p = plan(deductible=0, share=0.5, max_oop=1000, family_deductible=0, family_max_oop=1200)
    family = plans.Ledger()
    a, b = plans.YearAccumulator(p, family), plans.YearAccumulator(p, family)
    assert [a.owe(2000, False), b.owe(2000, False), b.owe(100, False)] == [1000, 200, 0]


def test_blank_family_limits_default_to_twice_the_individual_limits():
    p = plan()
    assert (p.family_deductible, p.family_max_oop) == (2000, 3000)
    assert plan(family_deductible=1, family_max_oop=2).family_max_oop == 2


def write_plans(path, rows, extra=()):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["slug", "name", "deductible", "share", "copay", "max_oop", "source", *extra])
        w.writerows(rows)


def test_load_plans_reads_the_shipped_file():
    loaded = plans.load_plans("plans.csv")
    assert {p.slug for p in loaded} >= {"bronze", "silver", "gold"}
    gold = next(p for p in loaded if p.slug == "gold")
    assert (gold.deductible, gold.share, gold.copay, gold.max_oop) == (1458.0, 0.8, 0.0, 8700.0)


@pytest.mark.parametrize("rows,message", [([], "no plans"), ([["a", "A", "x", ".8", "0", "100", ""]], "deductible"),
                                          ([["a", "A", "100", "1.2", "0", "100", ""]], "share"),
                                          ([["a", "A", "100", ".8", "0", "100", ""], ["a", "B", "1", ".8", "0", "1", ""]], "duplicate")])
def test_load_plans_rejects_bad_files(tmp_path, rows, message):
    write_plans(tmp_path / "p.csv", rows)
    with pytest.raises(SystemExit, match=message):
        plans.load_plans(tmp_path / "p.csv")
def test_a_non_numeric_plan_names_its_file(tmp_path):
    write_plans(tmp_path / "p.csv", [["a", "A", "x", ".8", "0", "100", ""]])
    with pytest.raises(SystemExit, match=re.escape(f"--plans: {tmp_path / 'p.csv'} needs numeric")):
        plans.load_plans(tmp_path / "p.csv")


@pytest.mark.parametrize("bad", range(5))
def test_load_plans_rejects_any_negative_limit(tmp_path, bad):
    vals = ["100", "0", "100", "200", "300"]  # deductible, copay, max_oop, family_deductible, family_max_oop
    vals[bad] = "-1"
    write_plans(tmp_path / "p.csv", [["a", "A", vals[0], ".8", *vals[1:3], "", *vals[3:]]], ["family_deductible", "family_max_oop"])
    with pytest.raises(SystemExit, match="invalid"):
        plans.load_plans(tmp_path / "p.csv")
def test_next_plan_follows_the_weights_and_never_picks_a_zero_weight_plan():
    import random
    a, b, c = (plan(slug=s) for s in "abc")
    r = random.Random(1)
    assert {plans.next_plan([a, b, c], [1, 0, 0], a, 1, r) for _ in range(50)} == {a}
    picks = [plans.next_plan([a, b, c], [1, 1, 9], a, 1, r) for _ in range(1000)]
    assert picks.count(c) > 800
def test_plan_mix_must_name_plans_in_the_file():
    loaded = plans.load_plans("plans.csv")
    assert [p.slug for p in loaded] == ["bronze", "silver", "gold", "ppo"]
    assert plans.plan_weights(loaded, "gold=3,bronze=1") == [1.0, 0.0, 3.0, 0.0]
    assert plans.plan_weights(loaded, "") == [1.0] * 4
    assert plans.plan_weights(loaded, "gold=.5,bronze=0") == [0.0, 0.0, 0.5, 0.0]
    for bad, match in (("nonsense=1", "nonsense"), ("gold=x", "gold=x"), ("gold=1=2", "must look like"), ("gold=0", "--plan-mix: weights not")):
        with pytest.raises(SystemExit, match=match):
            plans.plan_weights(loaded, bad)
    with pytest.raises(SystemExit, match="weights not usable"):
        plans.plan_weights(loaded, "gold=-1")


def runp(*args):
    return claimgen.build(claimgen.parse(["--start-year", "2023", "--members", "400", "--seed", "5", "--years", "2", "--drug-table", "drug_table.csv",
                                          "--medical-table", "medical_table.csv", "--plans", "plans.csv", *args]))


def plan_paid_share(med, rx):
    rows = med + rx
    return sum(x["paid"] for x in rows) / sum(x["allowed"] for x in rows)


def test_richer_plans_pay_a_larger_share():
    shares = {s: plan_paid_share(*runp("--plan-mix", f"{s}=1")[1:3]) for s in ("bronze", "gold")}
    assert shares["gold"] > shares["bronze"] + 0.1


def test_nobody_pays_more_than_the_out_of_pocket_cap_in_a_year():
    members, med, rx, elig, _ = runp("--plan-mix", "bronze=1")
    cap = next(p.max_oop for p in plans.load_plans("plans.csv") if p.slug == "bronze")
    paid = defaultdict(float)
    for x in med + rx:
        paid[(x["member_id"], (x.get("service_date") or x["fill_date"]).year)] += x["allowed"] - x["paid"]
    assert max(paid.values()) <= cap + 0.05 and min(x["allowed"] - x["paid"] for x in med + rx) >= -0.01


def test_eligibility_names_each_members_plan():
    _, _, _, elig, _ = runp("--plan-mix", "gold=1,silver=1")
    assert {e["plan_id"] for e in elig} == {"gold", "silver"} and all(e["plan_name"] for e in elig)


def test_without_plans_eligibility_has_blank_plan_columns():
    _, _, _, elig, _ = claimgen.build(claimgen.parse(["--members", "50", "--seed", "1"]))
    assert {(e["plan_id"], e["plan_name"]) for e in elig} == {("", "")}


def test_plan_mix_without_plans_is_an_error():
    with pytest.raises(SystemExit):
        claimgen.parse(["--plan-mix", "gold=1"])


def test_plans_flag_needs_a_readable_file():
    with pytest.raises(SystemExit, match="plans"):
        claimgen.build(claimgen.parse(["--members", "20", "--plans", "missing.csv"]))


def test_family_columns_in_the_plans_file_are_read_and_blank_means_twice_individual(tmp_path):
    write_plans(tmp_path / "p.csv", [["a", "A", "100", ".8", "0", "500", "", "150", "700"], ["b", "B", "100", ".8", "0", "500", "", "", ""]],
                extra=["family_deductible", "family_max_oop"])
    a, b = plans.load_plans(tmp_path / "p.csv")
    assert (a.family_deductible, a.family_max_oop, b.family_deductible, b.family_max_oop) == (150, 700, 200, 1000)


def years_of(members):
    return {m["household_id"]: m["plans"] for m in members}


def test_everyone_in_a_household_shares_the_plan_each_year():
    members, _, _, _, _ = runp("--years", "3", "--plan-switch-rate", "0.5")
    assert all(m["plans"] is years_of(members)[m["household_id"]] for m in members)


def test_plans_stay_put_without_switching_and_change_every_renewal_at_rate_one():
    members, *_ = runp("--years", "3", "--plan-mix", "gold=1,silver=1,bronze=1")
    assert all(len({p.slug for p in m["plans"].values()}) == 1 for m in members)
    members, *_ = runp("--years", "3", "--plan-mix", "gold=1,silver=1,bronze=1", "--plan-switch-rate", "1")
    seq = [[m["plans"][y].slug for y in sorted(m["plans"])] for m in members]
    assert all(a != b and b != c for a, b, c in seq)


def test_eligibility_splits_where_the_plan_changes():
    members, _, _, elig, _ = runp("--years", "3", "--plan-mix", "gold=1,silver=1,bronze=1", "--plan-switch-rate", "1")
    by = defaultdict(list)
    for e in elig:
        by[e["member_id"]].append(e)
    assert len(by) == len(members) and all(len(v) == 3 for v in by.values())
    for rows in by.values():
        rows.sort(key=lambda e: e["coverage_start"])
        assert rows[0]["coverage_start"].isoformat() == "2023-01-01" and rows[-1]["coverage_end"].year == 9999
        assert all((b["coverage_start"] - a["coverage_end"]).days == 1 for a, b in zip(rows, rows[1:]))
        assert all(a["plan_id"] != b["plan_id"] for a, b in zip(rows, rows[1:]))  # a switch always changes plan


def test_claims_are_priced_under_the_plan_of_their_year(tmp_path):
    big = "1e12"  # a cap no claim reaches, so "full" means the patient pays everything
    write_plans(tmp_path / "p.csv", [["free", "Free", "0", "1", "0", big, ""], ["full", "Full", "0", "0", "0", big, ""]])
    members, med, rx, _, _ = runp("--plans", str(tmp_path / "p.csv"), "--years", "2", "--plan-switch-rate", "1")
    plan_of = {m["id"]: m["plans"] for m in members}
    for x in med + rx:
        slug = plan_of[x["member_id"]][(x.get("service_date") or x["fill_date"]).year].slug
        free = slug == "free" or (x in med and plans.is_preventive(x))  # preventive visits are free under any plan
        assert (x["paid"] == x["allowed"]) if free else (x["paid"] == 0)


def test_household_family_limits_hold_in_the_output(tmp_path):
    write_plans(tmp_path / "p.csv", [["only", "Only", "100", "0.5", "0", "500", "", "150", "700"]], extra=["family_deductible", "family_max_oop"])
    members, med, rx, _, _ = runp("--plans", str(tmp_path / "p.csv"))
    hh = {m["id"]: m["household_id"] for m in members}
    fam, per = defaultdict(float), defaultdict(float)
    for x in med + rx:
        y = (x.get("service_date") or x["fill_date"]).year
        fam[(hh[x["member_id"]], y)] += x["allowed"] - x["paid"]
        per[(x["member_id"], y)] += x["allowed"] - x["paid"]
    assert max(per.values()) <= 500.05 and max(fam.values()) <= 700.05
    assert any(v > 500.05 for v in fam.values()), "some family should pass one member's cap"


def test_plan_switch_rate_needs_plans():
    with pytest.raises(SystemExit):
        claimgen.parse(["--plan-switch-rate", "0.2"])


def test_a_copay_under_one_dollar_still_applies():
    assert plans.YearAccumulator(plan(copay=0.5)).owe(100, True) == 0.5




def periods(start, end, years=(2023, 2024, 2025)):
    import post
    from datetime import date
    gold = plan(slug="g")
    return post.plan_periods({"plans": {y: gold for y in years}}, date(*start), date(*end))


def test_a_one_day_plan_period_is_kept():
    from datetime import date
    assert periods((2023, 12, 31), (2023, 12, 31))[0][:2] == (date(2023, 12, 31), date(2023, 12, 31))


def test_a_member_who_joins_in_a_later_year_gets_every_year_after():
    from datetime import date
    assert [p[:2] for p in periods((2024, 3, 1), (2025, 12, 31))] == [(date(2024, 3, 1), date(2025, 12, 31))]
