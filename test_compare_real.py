"""compare_real: compare claimgen output with a user's own claims files, read through one loader on both sides."""
import csv
from datetime import date

import pytest

import claimgen
import compare_real as cr


@pytest.fixture(scope="module")
def gen(tmp_path_factory):
    out = tmp_path_factory.mktemp("gen")
    claimgen.main(["--members", "400", "--seed", "3", "--start-year", "2024", "--drug-table", "drug_table.csv",
                   "--medical-table", "medical_table.csv", "--turnover", "0.2", "--adjustment-rate", "0.1", "--out", str(out)])
    return out


def write(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return path


def test_columns_are_found_by_common_names_case_and_spacing_ignored():
    cols = cr.find_columns([" member id ", "Fill Date", "ndc code", "Allowed Amount", "AGE", "Gender"], cr.PHARMACY, {})
    assert cols == {"member_id": " member id ", "date": "Fill Date", "drug": "ndc code", "cost": "Allowed Amount",
                    "age": "AGE", "sex": "Gender"}


def test_map_overrides_detection_and_a_missing_column_is_named_with_what_was_seen():
    cols = cr.find_columns(["mbr", "when", "amt", "rx"], cr.PHARMACY, {"member_id": "mbr", "date": "when", "cost": "amt", "drug": "rx"})
    assert cols["cost"] == "amt"
    with pytest.raises(SystemExit, match=r"no column for date.*--map date=.*seen: mbr, amt"):
        cr.find_columns(["mbr", "amt"], cr.PHARMACY, {"member_id": "mbr", "cost": "amt", "drug": "mbr"})
    with pytest.raises(SystemExit, match="'nope' is not a column"):
        cr.find_columns(["mbr"], cr.PHARMACY, {"member_id": "nope"})


@pytest.mark.parametrize("text,value", [("2024-03-05", date(2024, 3, 5)), ("2024-03-05 00:00:00", date(2024, 3, 5)),
                                        ("3/5/2024", date(2024, 3, 5)), ("20240305", date(2024, 3, 5)), ("", None), ("soon", None)])
def test_dates_in_common_formats(text, value):
    assert cr.parse_date(text) == value


@pytest.mark.parametrize("text,value", [("Female", "F"), ("f", "F"), ("2", "F"), ("MALE", "M"), ("1", "M"), ("Unknown", "U"), ("", "U")])
def test_sex_codes(text, value):
    assert cr.parse_sex(text) == value


def test_comparing_claimgen_with_itself_gives_identical_pharmacy_and_medical_numbers(gen):
    mine = cr.Claims.from_claimgen(gen)
    theirs = cr.Claims.load(pharmacy=[gen / "pharmacy_claims.csv"], medical=[gen / "medical_claims.csv"],
                            members=gen / "members.csv", eligibility=gen / "eligibility.csv")
    assert cr.pharmacy_profile(mine) == cr.pharmacy_profile(theirs) and cr.pharmacy_profile(mine)["members"] > 100
    assert cr.medical_profile(mine) == cr.medical_profile(theirs)
    assert cr.medical_profile(mine)[("op_visits_per_member_yr", "all")] > 1


def test_reversals_net_out_so_a_voided_visit_is_not_counted(tmp_path):
    f = write(tmp_path / "m.csv", ["Member ID", "Service Date", "POS", "Allowed Amount", "Primary Dx"],
              [["A", "2024-02-01", "11", "100", "I10"], ["A", "2024-02-01", "11", "-100", "I10"],
               ["A", "2024-03-01", "11", "$80.00", "E11"], ["B", "2024-03-01", "23", "1,000", "S82"]])
    p = cr.medical_profile(cr.Claims.load(medical=[f]))
    span = ((date(2024, 3, 1) - date(2024, 2, 1)).days + 1) / 365.25
    assert p[("op_visits_per_member_yr", "all")] == pytest.approx(0.5 / span)  # A's February visit was reversed
    assert p[("ed_visits_per_member_yr", "all")] == pytest.approx(0.5 / span)
    assert p[("cost_per_op_visit", "all")] == 80 and p[("cost_per_ed_visit", "all")] == 1000


def test_rows_that_cannot_be_read_are_counted_not_silently_dropped(tmp_path):
    f = write(tmp_path / "p.csv", ["member_id", "fill_date", "ndc", "allowed"],
              [["A", "2024-01-01", "1", "10"], ["B", "not a date", "1", "5"], ["C", "2024-01-02", "1", "abc"]])
    c = cr.Claims.load(pharmacy=[f])
    assert len(c.rx) == 1 and c.skipped == {"pharmacy": 2}


def test_ages_come_from_age_birth_date_or_a_members_file(tmp_path):
    f = write(tmp_path / "p.csv", ["member_id", "fill_date", "ndc", "allowed"], [["A", "2024-06-01", "1", "10"]])
    m = write(tmp_path / "m.csv", ["Member ID", "DOB", "Gender"], [["A", "1990-07-01", "Female"]])
    c = cr.Claims.load(pharmacy=[f], members=m)
    assert c.age_at("A", date(2024, 6, 1)) == 33 and c.age_at("A", date(2024, 7, 1)) == 34 and c.sex["A"] == "F"
    g = write(tmp_path / "g.csv", ["member_id", "fill_date", "ndc", "allowed", "Age"], [["A", "2024-06-01", "1", "10", "51"]])
    assert cr.Claims.load(pharmacy=[g]).age_at("A", date(2030, 1, 1)) == 51  # a plain age column is used as given
    assert cr.Claims.load(pharmacy=[f]).age_at("A", date(2024, 1, 1)) is None


def test_without_eligibility_both_sides_count_only_members_with_claims(gen, tmp_path):
    mine = cr.Claims.from_claimgen(gen, use_eligibility=False)
    theirs = cr.Claims.load(medical=[gen / "medical_claims.csv"], members=gen / "members.csv")
    assert cr.medical_profile(mine) == cr.medical_profile(theirs)
    assert mine.basis == theirs.basis == "members with at least one claim, over the span of claim dates"


def write_pharmacy(path, scale):
    rows = [[m, f"2024-{1 + d % 12:02d}-01", str(100 + d), f"{scale * (5 + d)}", "30"] for m in range(60) for d in range(4)]
    return write(path, ["member_id", "fill_date", "ndc", "allowed", "days_supply"], rows)


def test_main_with_one_file_prints_claimgen_real_and_difference(gen, tmp_path, monkeypatch, capsys):
    write_pharmacy(tmp_path / "p.csv", 1)
    monkeypatch.setattr("sys.argv", ["compare_real", "--gen", str(gen), "--pharmacy", str(tmp_path / "p.csv"), "--csv", str(tmp_path / "out.csv")])
    cr.main()
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split() == ["pharmacy", "claimgen", "real", "diff"]
    assert any(l.startswith("uniq_drugs_per_member") and l.split()[2] == "4.00" for l in lines)
    table = list(csv.DictReader(open(tmp_path / "out.csv")))
    assert {r["source"] for r in table} == {"claimgen", "p.csv"} and {r["kind"] for r in table} == {"pharmacy"}


def test_main_with_several_files_prints_their_range(gen, tmp_path, monkeypatch, capsys):
    files = [str(write_pharmacy(tmp_path / f"p{k}.csv", k)) for k in (1, 2, 3)]
    monkeypatch.setattr("sys.argv", ["compare_real", "--gen", str(gen), "--pharmacy", *files])
    cr.main()
    out = capsys.readouterr().out
    assert out.splitlines()[0].split() == ["pharmacy", "claimgen", "real_min", "real_med", "real_max"]
    row = next(l for l in out.splitlines() if l.startswith("claim_cost_mean")).split()
    assert [float(x) for x in row[2:]] == [6.5, 13.0, 19.5]


def test_main_medical_needs_only_the_required_columns_and_says_its_basis(gen, tmp_path, monkeypatch, capsys):
    f = write(tmp_path / "m.csv", ["patient_id", "Date of Service", "Place of Service", "Allowed Amount"],
              [["A", "3/1/2024", "11", "120"], ["A", "4/1/2024", "21", "9000"], ["B", "5/1/2024", "11", "90"]])
    monkeypatch.setattr("sys.argv", ["compare_real", "--gen", str(gen), "--medical", str(f)])
    cr.main()
    out = capsys.readouterr().out
    assert out.splitlines()[0].split() == ["medical", "claimgen", "real", "diff"]
    assert "basis: members with at least one claim" in out and "ip_stays_per_member_yr" in out


def test_main_needs_a_real_file(gen, monkeypatch):
    monkeypatch.setattr("sys.argv", ["compare_real", "--gen", str(gen)])
    with pytest.raises(SystemExit, match="--pharmacy and/or --medical"):
        cr.main()


def test_bad_map_syntax_is_reported(gen, tmp_path, monkeypatch):
    monkeypatch.setattr("sys.argv", ["compare_real", "--gen", str(gen), "--pharmacy", "x.csv", "--map", "member_id"])
    with pytest.raises(SystemExit, match="FIELD=COLUMN"):
        cr.main()


def test_a_long_file_without_eligibility_gets_a_warning(gen, tmp_path, monkeypatch, capsys):
    f = write(tmp_path / "m.csv", ["member_id", "service_date", "place_of_service", "allowed"],
              [["A", "2015-01-01", "11", "100"], ["B", "2024-12-31", "11", "100"]])
    monkeypatch.setattr("sys.argv", ["compare_real", "--gen", str(gen), "--medical", str(f)])
    cr.main()
    assert "m.csv spans 10.0 years" in capsys.readouterr().err
    short = write(tmp_path / "s.csv", ["member_id", "service_date", "place_of_service", "allowed"], [["A", "2024-01-01", "11", "100"]])
    monkeypatch.setattr("sys.argv", ["compare_real", "--gen", str(gen), "--medical", str(short)])
    cr.main()
    assert "spans" not in capsys.readouterr().err


def test_dedup_keeps_each_members_first_fill_of_a_drug(tmp_path):
    f = write(tmp_path / "p.csv", ["member_id", "fill_date", "ndc", "allowed"],
              [["A", "2024-03-01", "1", "30"], ["A", "2024-01-01", "1", "10"], ["A", "2024-02-01", "2", "20"], ["B", "2024-01-05", "1", "5"]])
    c = cr.Claims.load(pharmacy=[f])
    assert [(r[0], r[5], r[4]) for r in c.rows(dedup=True)] == [("A", "1", 10.0), ("B", "1", 5.0), ("A", "2", 20.0)]
    assert len(c.rows()) == 4


def test_main_uses_mapped_columns(gen, tmp_path, monkeypatch, capsys):
    f = write(tmp_path / "odd.csv", ["mbr", "svc", "rx", "amt"], [["A", "2024-01-01", "1", "10"], ["B", "2024-06-01", "2", "30"]])
    monkeypatch.setattr("sys.argv", ["compare_real", "--gen", str(gen), "--pharmacy", str(f),
                                     "--map", "member_id=mbr", "--map", "date=svc", "--map", "drug=rx", "--map", "cost=amt"])
    cr.main()
    row = next(l for l in capsys.readouterr().out.splitlines() if l.startswith("claim_cost_mean")).split()
    assert row[2] == "20.00"
