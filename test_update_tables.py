"""Choosing a set of tables, checking for newer data, and updating safely. Nothing here uses the network."""
import csv
import datetime
import json
import shutil

import pytest

import claimgen
import table_sets
import update_price_index
import update_tables as ut

HERE = table_sets.HERE
META = table_sets.info(HERE)
YEAR = META["data_year"]
LAST_PRICE = max(ut.price_years(HERE / "price_index.csv"))
TODAY = datetime.date(YEAR + 2, 6, 1)
OLD = "2001-01-01T00:00:00+00:00"


def ids_for(year):
    """Made-up file ids for a year, except the bundled year, which has its real ones."""
    if year != YEAR:
        return {k: f"HC-{year}{n}" for n, k in enumerate(ut.TITLES)}
    f = META["source_files"]
    real = {**{k: f[k] for k in ("fy", "rx", "cond", "other", "links")}, **dict(zip(ut.EVENTS, f["events"].split(",")))}
    return {k: "HC-" + v[1:].upper() for k, v in real.items()}


def listing(year, keys=tuple(ut.TITLES)):
    rows = "".join(f'<a href="download_data_files_detail.jsp?cboPufNumber={ids_for(year)[k]}">x</a></td>\n<td><div class="contentStyle">'
                   f'{ut.TITLES[k].format(year=year)}</font></div>' for k in keys)
    return f"Results:&nbsp;<b>{len(keys)}</b>{rows}"


@pytest.fixture
def sources(monkeypatch):
    """Stand-ins for MEPS, RxNorm and BLS that have nothing new. Tests change the entries they need."""
    s = dict(pages={YEAR: listing(YEAR)}, modified=dict(META.get("source_modified", {})), rxnorm=META["rxnorm_version"], price_years=[LAST_PRICE, LAST_PRICE + 1])
    monkeypatch.setattr(ut, "get_text", lambda url: s["pages"].get(int(url.split("cboDataYear=")[1][:4]), "Results: 0"))
    monkeypatch.setattr(ut, "last_modified", lambda i: s["modified"].get(i, OLD))
    monkeypatch.setattr(ut.add_rxnorm, "fetch_json", lambda path: {"version": s["rxnorm"]})

    def bls(body):
        data = [dict(year=str(y), period=f"M{m:02d}", value="600") for y in s["price_years"] for m in range(1, 13)]
        return {"status": "REQUEST_SUCCEEDED", "Results": {"series": [{"data": data}]}}
    monkeypatch.setattr(update_price_index, "post_json", bls)
    return s


@pytest.fixture
def local(tmp_path, monkeypatch):
    folder = tmp_path / "local_tables"
    monkeypatch.setattr(table_sets, "LOCAL", folder)
    return folder


def make_set(folder, **meta):
    folder.mkdir(parents=True)
    ut.copy_set(HERE, folder)
    shutil.copyfile(HERE / "price_index.csv", folder / "price_index.csv")
    (folder / "tables.json").write_text(json.dumps({**META, **meta}))
    return folder


def use(folder):
    (folder.parent / "current.json").write_text(json.dumps({"set": folder.name}))
    return folder


# choosing a set

def test_bundled_tables_are_used_when_there_are_no_local_ones(local):
    assert table_sets.find("auto") == table_sets.find("bundled") == table_sets.find(str(YEAR)) == HERE
    with pytest.raises(ValueError, match="--apply"):
        table_sets.find("local")


def test_auto_uses_whichever_set_is_newer(local):
    newer = use(make_set(local / "a", data_year=YEAR + 1))
    assert table_sets.find("auto") == table_sets.find("local") == table_sets.find(str(YEAR + 1)) == newer
    assert table_sets.find("bundled") == table_sets.find(str(YEAR)) == HERE
    older = use(make_set(local / "b", data_year=YEAR - 1))
    assert table_sets.find("auto") == HERE and table_sets.find("local") == older
    same_year = use(make_set(local / "c", updated="9999-01-01T00:00:00+00:00"))
    assert table_sets.find("auto") == same_year


@pytest.mark.parametrize("text", ["", "not json", "[]", '{"set": 5}', '{"set": ""}', '{"set": "gone"}'])
def test_a_broken_pointer_falls_back_to_the_bundled_tables(local, text):
    local.mkdir()
    (local / "current.json").write_text(text)
    assert table_sets.find("auto") == HERE


def test_an_incomplete_local_set_is_not_used(local):
    (use(make_set(local / "a", data_year=YEAR + 1)) / "dx_table.csv").unlink()
    assert table_sets.find("auto") == HERE


def test_a_year_takes_every_table_from_that_year(local):
    a = claimgen.parse(["--tables", "2023", "--drug-table", "drug_table.csv", "--medical-table", "medical_table.csv"])
    assert a.table_dir == HERE / "tables" / "2023"
    assert (a.drug_table, a.medical_table) == (str(a.table_dir / "drug_table.csv"), str(a.table_dir / "medical_table.csv"))
    assert table_sets.prices(a.table_dir) == HERE / "price_index.csv"


def test_age_mix_regions_and_households_come_from_the_chosen_set(tmp_path):
    mine = make_set(tmp_path / "mine")
    (mine / "national_age_bands.csv").write_text("population,band,share\nus,30-39,1\n")
    (mine / "national_region.csv").write_text("region,share\nNowhere,1\n")
    (mine / "household_table.csv").write_text("adults,dependents,share\n1,0,1\n")
    members, *_ = claimgen.build(claimgen.parse(["--members", "30", "--age-dist", "us", "--tables", str(mine)]))
    assert all(30 <= m["age"] < 40 for m in members) and {m["region"] for m in members} == {"Nowhere"}
    assert len({m["household_id"] for m in members}) == 30


def test_your_own_file_of_the_same_name_wins(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "drug_table.csv").write_text("mine")
    assert claimgen.parse(["--tables", "2023", "--drug-table", "drug_table.csv"]).drug_table == "drug_table.csv"
    assert table_sets.resolve("missing/drug_table.csv", HERE) == "missing/drug_table.csv"


def test_an_unknown_set_is_a_clear_error(capsys):
    for value, message in (("1990", "no tables for 1990"), ("nowhere", "nowhere is not auto, bundled, local")):
        with pytest.raises(SystemExit):
            claimgen.parse(["--tables", value])
        assert message in capsys.readouterr().err


def test_mixing_years_gives_a_warning(tmp_path, capsys):
    base = ["--members", "20", "--out", str(tmp_path), "--start-year", "2024"]
    claimgen.main([*base, "--drug-table", str(HERE / "tables" / "2023" / "drug_table.csv")])
    assert f"mixes tables from 2023 and {YEAR}" in capsys.readouterr().err
    claimgen.main([*base, "--tables", "2023", "--drug-table", "drug_table.csv"])
    assert "mixes" not in capsys.readouterr().err


# checking

def test_nothing_new(sources, local, capsys):
    report = ut.check(HERE, TODAY)
    assert (report.updates(), report.failed, report.notes) == ([], [], []) and report.files == META["source_files"]
    assert ut.main(["--check"]) == 0 and "Everything is up to date." in capsys.readouterr().out
    assert not local.exists()  # checking changes nothing


def test_file_ids_are_found_by_title(sources):
    sources["pages"][2031] = listing(2031)
    files, missing = ut.year_files(2031)
    assert missing == [] and files["fy"] == "h20310" and files["events"] == "h20312,h20313,h20314,h20315"


def test_a_new_meps_year_must_be_complete(sources):
    sources["pages"][YEAR + 1] = listing(YEAR + 1, ("rx", "fy"))
    report = ut.check(HERE, TODAY)
    assert report.updates() == [] and "only partly published" in report.notes[0] and report.year == YEAR
    sources["pages"][YEAR + 1] = listing(YEAR + 1)
    report = ut.check(HERE, TODAY)
    assert report.updates() == [f"MEPS {YEAR + 1} data (you have {YEAR})"] and report.year == YEAR + 1


def test_a_revised_file_is_found_by_build_date_and_then_by_its_recorded_date(sources, tmp_path):
    fy = META["source_files"]["fy"]
    sources["modified"].clear()
    old = make_set(tmp_path / "old", built="2026-01-10", source_modified={})
    sources["modified"][fy] = "2026-01-09T00:00:00+00:00"
    assert ut.check(old, TODAY).updates() == []
    sources["modified"][fy] = "2026-01-10T00:00:00+00:00"  # the build may have come first that day, so report it
    assert ut.check(old, TODAY).updates() == [f"revised MEPS {YEAR} files: {fy}"]
    new = make_set(tmp_path / "new", built="2026-01-10", source_modified={fy: "2026-01-10T00:00:00+00:00"})
    assert ut.check(new, TODAY).updates() == []


def test_new_rxnorm_and_price_data(sources):
    sources["rxnorm"] = "later"
    sources["price_years"].append(LAST_PRICE + 2)  # so the year after the last one is over
    assert ut.check(HERE, TODAY).updates() == ["RxNorm release later", f"medical prices for {LAST_PRICE + 1}"]


@pytest.mark.parametrize("page", ["<html>Sorry, try later</html>", "Results: 12", "Results: 0" + listing(YEAR)[12:]])
def test_an_unexpected_meps_page_is_never_up_to_date(sources, page, local, capsys):
    sources["pages"][YEAR + 1] = page
    assert [x.split(":")[0] for x in ut.check(HERE, TODAY).failed] == ["MEPS"]
    sources["pages"][YEAR] = "Results: 0"  # a year we know exists has vanished
    assert ut.main(["--check"]) == 2
    out = capsys.readouterr().out
    assert "could not check MEPS" in out and "up to date" not in out


def test_one_failed_source_does_not_hide_the_others(sources, local, monkeypatch, capsys):
    def down(path):
        raise SystemExit("RxNav request failed")
    monkeypatch.setattr(ut.add_rxnorm, "fetch_json", down)
    sources["price_years"] = []
    sources["modified"][META["source_files"]["rx"]] = "9999-01-01T00:00:00+00:00"
    assert ut.main(["--check"]) == 1
    out = capsys.readouterr().out
    assert "update available: revised MEPS" in out and "could not check RxNorm" in out and "could not check BLS" in out
    assert ut.main(["--apply"]) == 2 and not local.exists()


# updating

@pytest.fixture
def new_prices(sources, monkeypatch):
    sources["price_years"].append(LAST_PRICE + 2)

    def update(argv):
        rows = list(csv.reader(open(HERE / "price_index.csv", newline="")))
        with open(argv[1], "w", newline="") as f:
            csv.writer(f).writerows([*rows, [LAST_PRICE + 1, "600", "12"]])
    monkeypatch.setattr(update_price_index, "main", update)
    real = ut.check
    monkeypatch.setattr(ut, "check", lambda folder: real(folder, TODAY))


def snapshot(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file() and p.suffix in (".csv", ".json")}


def test_apply_switches_to_a_complete_set_and_leaves_the_bundled_files_alone(new_prices, local, capsys):
    before = snapshot(HERE)
    assert ut.main(["--apply"]) == 0
    new = table_sets.newest()
    assert new.parent == local and max(ut.price_years(new / "price_index.csv")) == LAST_PRICE + 1
    assert set(table_sets.info(new)["source_modified"]) == set(ut.file_ids(META["source_files"]))
    assert snapshot(HERE) == before
    assert claimgen.parse(["--drug-table", "drug_table.csv"]).drug_table == str(new / "drug_table.csv")


def test_an_update_is_used_even_when_this_computers_clock_is_slow(new_prices, local):
    current = use(make_set(local / "current", updated="9999-01-01T00:00:00+00:00"))
    assert ut.main(["--apply"]) == 0
    assert table_sets.newest() not in (current, HERE)


@pytest.mark.parametrize("error", [ut.UpdateError("bad"), OSError("disk full"), SystemExit("stopped"), KeyboardInterrupt()])
def test_a_failed_update_keeps_the_current_set(new_prices, local, monkeypatch, capsys, error):
    current = use(make_set(local / "current", updated="9999-01-01T00:00:00+00:00"))

    def fail(*args):
        raise error
    monkeypatch.setattr(ut, "validate", fail)
    if isinstance(error, KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            ut.main(["--apply"])
    else:
        assert ut.main(["--apply"]) == 2 and "were not changed" in capsys.readouterr().err
    assert table_sets.newest() == current
    assert sorted(p.name for p in local.iterdir()) == ["current", "current.json"]


def test_new_meps_data_is_built_with_the_ids_that_were_found(sources, local, monkeypatch):
    pytest.importorskip("pandas")
    import build_national_tables as builder
    seen, cache = [], builder.CACHE

    def build(argv):
        a = builder.parse_args(argv)  # a year that is not in meps_files.json
        seen.append((a.year, a.fy, a.events, builder.CACHE != cache))
        new = ut.Path(a.out_dir)
        ut.copy_set(HERE, new)
        (new / "tables.json").write_text(json.dumps({**META, "data_year": a.year}))
    monkeypatch.setattr(builder, "main", build)
    monkeypatch.setattr(ut.add_rxnorm, "main", lambda argv: None)
    sources["pages"][YEAR + 1] = listing(YEAR + 1)
    new = ut.apply(ut.check(HERE, TODAY), HERE)
    files = ut.year_files(YEAR + 1)[0]
    assert seen == [(YEAR + 1, files["fy"], files["events"], True)] and builder.CACHE == cache
    assert table_sets.newest() == new and table_sets.info(new)["data_year"] == YEAR + 1


def edit(path, change):
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    fields, rows = list(rows[0]), change(rows)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fields)
        w.writeheader()
        w.writerows(rows)


@pytest.mark.parametrize("name,change,message", [
    ("national_region.csv", lambda rows: rows[1:], "do not add up to 1"),
    ("drug_table.csv", lambda rows: [{**r, "rxcui": ""} for r in rows], "RxNorm"),
    ("drug_table.csv", lambda rows: rows[:100], "unusually large changes.*drugs"),
    ("national_benchmarks.csv", lambda rows: [{**r, "value": float(r["value"]) * 2} for r in rows], "unusually large changes"),
    ("price_index.csv", lambda rows: rows[:-1], "missing years"),
    ("price_index.csv", lambda rows: rows[:3] + rows[4:], "missing years")])
def test_bad_tables_are_rejected(tmp_path, name, change, message):
    new = make_set(tmp_path / "new")
    ut.validate(new, HERE)
    edit(new / name, change)
    with pytest.raises(ut.UpdateError, match=message):
        ut.validate(new, HERE)


def test_large_changes_can_be_accepted_but_missing_files_cannot(tmp_path):
    new = make_set(tmp_path / "new")
    edit(new / "national_benchmarks.csv", lambda rows: [{**r, "value": float(r["value"]) * 2} for r in rows])
    ut.validate(new, HERE, allow_large_changes=True)
    (new / "price_index.csv").unlink()
    with pytest.raises(ut.UpdateError, match="incomplete"):
        ut.validate(new, HERE, allow_large_changes=True)
