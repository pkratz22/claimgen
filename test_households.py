"""Households: subscribers, spouses and dependents assembled around members' ages, using MEPS family make-up."""
import collections
import random

import pytest

import claimgen
import households


def people(n=6000, seed=1, *extra):
    a = claimgen.parse(["--members", str(n), "--seed", str(seed), *(extra or ["--age-dist", "private"])])
    return claimgen.make_members(a, random.Random(seed), None)


def formed(n=6000, size=None, *age_args):
    members = people(n, 1, *age_args)
    types, shares = households.load_family_types()
    heads = households.assemble(members, types, shares, size, lambda: random.Random(7))
    by = collections.defaultdict(list)
    for m in members:
        by[m["household_id"]].append(m)
    return members, heads, by


def test_every_member_is_in_one_household_with_one_subscriber():
    members, heads, by = formed()
    assert all(m["household_id"] in heads and m["subscriber_id"] == heads[m["household_id"]]["id"] for m in members)
    assert all(sum(m["relation"] == "Subscriber" for m in v) == 1 for v in by.values())
    assert sum(len(v) for v in by.values()) == len(members) and set(by) == set(heads)


def test_spouses_are_close_in_age_and_dependents_are_much_younger():
    _, heads, by = formed()
    spouse_gaps = [abs(heads[h]["age"] - m["age"]) for h, v in by.items() for m in v if m["relation"] == "Spouse"]
    assert spouse_gaps and max(spouse_gaps) <= households.SPOUSE_GAP
    assert all(sum(m["relation"] == "Spouse" for m in v) <= 1 for v in by.values())
    dep_gaps = [heads[h]["age"] - m["age"] for h, v in by.items() for m in v if m["relation"] == "Dependent"]
    assert dep_gaps and min(dep_gaps) >= households.PARENT_GAP


def test_no_child_is_left_without_an_adult_in_the_household():
    _, heads, by = formed()
    assert all(heads[m["household_id"]]["age"] >= 19 for m in sum(by.values(), []) if m["age"] < 19)


def test_household_sizes_follow_the_national_table():
    _, _, by = formed(8000)
    types, shares = households.load_family_types()
    table_mean = sum((a + d) * s for (a, d), s in zip(types, shares))
    mean = sum(len(v) for v in by.values()) / len(by)
    assert abs(mean - table_mean) < 0.15
    singles = sum(len(v) == 1 for v in by.values()) / len(by)
    assert abs(singles - sum(s for (a, d), s in zip(types, shares) if a + d == 1)) < 0.06


KIDS = ["--age-dist", "bands", "--age-bands", "0-17:.40,18-25:.05,26-64:.45,65-99:.10"]  # enough children for large families


@pytest.mark.parametrize("target", [1.9, 2.5, 3.2])
def test_mean_family_size_target_is_reached_when_the_age_mix_allows(target):
    _, _, by = formed(8000, target, *KIDS)
    assert abs(sum(len(v) for v in by.values()) / len(by) - target) < 0.12


def test_an_unreachable_mean_family_size_reports_the_range():
    with pytest.raises(SystemExit, match=r"outside what this age mix allows \(\d\.\d\d to \d\.\d\d\)"):
        formed(3000, 1.2, *KIDS)  # 40% children cannot live in households averaging 1.2 people


def test_tilt_rejects_an_impossible_size():
    types, shares = households.load_family_types()
    with pytest.raises(SystemExit, match="between"):
        households.tilt_to_mean_size(types, shares, 12)


def test_tilt_with_the_table_mean_leaves_the_shares_alone():
    types, shares = households.load_family_types()
    mean = sum((a + d) * s for (a, d), s in zip(types, shares))
    assert [round(x, 3) for x in households.tilt_to_mean_size(types, shares, mean)] == [round(x / sum(shares), 3) for x in shares]


def test_a_population_of_children_and_young_adults_still_gets_households():
    members = [{"id": f"M{i}", "age": a, "sex": "F"} for i, a in enumerate([2, 5, 21, 24, 30])]
    types, shares = households.load_family_types()
    heads = households.form_households(members, types, shares, random.Random(1))
    assert all(m["household_id"] in heads for m in members)
    assert {m["relation"] for m in members} <= {"Subscriber", "Spouse", "Dependent"}
    only_young = [{"id": f"Y{i}", "age": a, "sex": "M"} for i, a in enumerate([3, 22])]
    assert households.form_households(only_young, types, shares, random.Random(1)) and all("household_id" in m for m in only_young)


def test_households_are_repeatable():
    ids = lambda: [m["household_id"] for m in formed(500)[0]]
    assert ids() == ids()
def test_tilted_weights_hit_the_target_mean_size():
    types, shares = households.load_family_types()
    sizes = [a + d for a, d in types]
    for target in (2.0, 3.1):
        w = households.tilt_to_mean_size(types, shares, target)
        assert sum(x * z for x, z in zip(w, sizes)) == pytest.approx(target, abs=1e-9)


def test_only_young_members_still_get_subscribers_and_dependents():
    types, shares = households.load_family_types()
    only_young = [{"id": f"Y{i}", "age": a, "sex": "M"} for i, a in enumerate([3, 22])]
    households.form_households(only_young, types, shares, random.Random(1))
    assert [(m["age"], m["relation"]) for m in only_young] == [(3, "Dependent"), (22, "Subscriber")]


def test_a_child_with_no_age_compatible_household_still_joins_one():
    types, shares = households.load_family_types()
    members = [{"id": "A", "age": 27.0, "sex": "F"}, {"id": "B", "age": 20.0, "sex": "M"}, {"id": "C", "age": 15.0, "sex": "F"}]
    heads = households.form_households(members, types, shares, random.Random(3))
    child = members[2]
    assert child["relation"] == "Dependent" and child["household_id"] in heads and heads[child["household_id"]]["id"] != "C"


def test_a_member_aged_exactly_26_is_an_adult():
    types, shares = households.load_family_types()
    members = [{"id": "A", "age": 26.0, "sex": "F"}, {"id": "B", "age": 3.0, "sex": "M"}]
    heads = households.form_households(members, types, shares, random.Random(1))
    assert members[0]["relation"] == "Subscriber" and list(heads.values()) == [members[0]]


def test_take_random_takes_at_most_what_the_range_holds():
    pool = households.Pool([{"id": i, "age": float(i)} for i in range(6)])
    got = households.take_random(pool, 2, 4, random.Random(1), k=5)
    assert sorted(m["id"] for m in got) == [2, 3] and len(pool) == 4


def test_pool_window_and_upto_include_their_end_ages():
    pool = households.Pool([{"id": i, "age": a} for i, a in enumerate([1.0, 2.0, 3.0, 4.0])])
    assert pool.window(2.0, 3.0) == (1, 3) and pool.upto(3.0) == 3 and pool.upto(0.5) == 0


def test_mean_family_size_accepts_the_edge_of_the_reachable_range_and_rejects_beyond_it():
    import re
    members = people(3000, 1, *KIDS)
    types, shares = households.load_family_types()
    form = lambda t: households.assemble(members, types, shares, t, lambda: random.Random(7))
    with pytest.raises(SystemExit) as e:
        form(1.0)
    lo, hi = map(float, re.search(r"\((\d\.\d\d) to (\d\.\d\d)\)", str(e.value)).groups())
    for ok in (lo, lo - 0.01, hi, hi + 0.01):
        form(ok)
    for bad in (lo - 0.04, hi + 0.04):
        with pytest.raises(SystemExit):
            form(bad)
