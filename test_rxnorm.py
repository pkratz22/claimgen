"""RxNorm and RxClass lookup (the MDT idea): drug name -> ingredient RxCUI and ATC classes, written into the drug table."""
import csv
import json

import pytest

import add_rxnorm
import claimgen


def concept(*pairs):
    return {"relatedGroup": {"conceptGroup": [{"tty": "IN", "conceptProperties": [{"rxcui": c, "name": n} for c, n in pairs]}]}}


def atc(*codes):
    return {"rxclassDrugInfoList": {"rxclassDrugInfo": [{"rxclassMinConceptItem": {"classId": c, "className": "x"}} for c in codes]}}


SCDS = {"drugGroup": {"conceptGroup": [{"tty": "SBD", "conceptProperties": [{"rxcui": "9", "name": "sertraline 50 MG Oral Tablet [Zoloft]"}]},
                                     {"tty": "SCD", "conceptProperties": [{"rxcui": "312940", "name": "sertraline 50 MG Oral Tablet"},
                                                                          {"rxcui": "312938", "name": "sertraline 100 MG Oral Tablet"},
                                                                          {"rxcui": "251201", "name": "sertraline 200 MG Oral Capsule"},
                                                                          {"rxcui": "861", "name": "sertraline 20 MG/ML Oral Solution"},
                                                                          {"rxcui": "77", "name": "sertraline 100 MG Extended Release Oral Tablet"},
                                                                          {"rxcui": "88", "name": "sertraline 50 MG / zinc 5 MG Oral Tablet"},
                                                                          {"rxcui": "44", "name": "sertraline 80 MG/ML Oral Suspension"},
                                                                          {"rxcui": "56", "name": "3 ML sertraline 100 UNT/ML Pen Injector"},
                                                                          {"rxcui": "55", "name": "1.5 ML sertraline 100 UNT/ML Pen Injector"}]}]}}
ANSWERS = {
    "version.json": {"version": "01-Jan-2026"},
    "drugs.json?name=sertraline": SCDS,
    "drugs.json?name=nonsense": {"drugGroup": {}},
    "rxcui.json?name=sertraline&search=2": {"idGroup": {"rxnormId": ["36437"]}},
    "rxcui/36437/related.json?tty=IN": concept(("36437", "sertraline")),
    "rxclass/class/byRxcui.json?rxcui=36437&relaSource=ATC": atc("N06AB", "N06AB"),
    "drugs.json?name=aspirin-codeine": {"drugGroup": {}},
    "rxcui.json?name=aspirin-codeine&search=2": {"idGroup": {"rxnormId": ["817"]}},
    "rxcui/817/related.json?tty=IN": concept(("1191", "aspirin"), ("2670", "codeine")),
    "rxclass/class/byRxcui.json?rxcui=1191&relaSource=ATC": atc("N02BA", "B01AC"),
    "rxclass/class/byRxcui.json?rxcui=2670&relaSource=ATC": atc("R05DA", "N02AJ"),
    "rxcui.json?name=odd%20name&search=2": {"idGroup": {}},
    "approximateTerm.json?term=odd%20name&maxEntries=1": {"approximateGroup": {"candidate": [{"rxcui": "36437"}]}},
    "rxcui.json?name=nonsense&search=2": {"idGroup": {}},
    "approximateTerm.json?term=nonsense&maxEntries=1": {"approximateGroup": {}},
    "rxcui.json?name=noingredient&search=2": {"idGroup": {"rxnormId": ["5"]}},
    "rxcui/5/related.json?tty=IN": {"relatedGroup": {"rxcui": "5"}},
    "rxclass/class/byRxcui.json?rxcui=5&relaSource=ATC": {},
}


class Fake:
    def __init__(self):
        self.calls = []

    def __call__(self, path):
        self.calls.append(path)
        return ANSWERS[path]


def test_single_ingredient_with_duplicate_atc_codes_collapsed():
    assert add_rxnorm.lookup(Fake(), "sertraline") == {"rxcui": "36437", "ingredient": "sertraline", "atc_classes": "N06AB"}


def test_combination_lists_every_ingredient_and_the_union_of_their_atc_classes():
    assert add_rxnorm.lookup(Fake(), "aspirin-codeine") == {"rxcui": "1191+2670", "ingredient": "aspirin / codeine",
                                                            "atc_classes": "B01AC;N02AJ;N02BA;R05DA"}


def test_falls_back_to_approximate_match_and_reports_a_miss_as_blank():
    assert add_rxnorm.lookup(Fake(), "odd name")["rxcui"] == "36437"
    assert add_rxnorm.lookup(Fake(), "nonsense") == {"rxcui": "", "ingredient": "", "atc_classes": ""}


def test_concept_without_an_ingredient_keeps_its_own_rxcui():
    assert add_rxnorm.lookup(Fake(), "noingredient") == {"rxcui": "5", "ingredient": "", "atc_classes": ""}


@pytest.mark.parametrize("strength,unit,form,expected", [("50", "MG", "TABS", "312940"), ("100", "MG", "TAB", "312938"),
                                                         ("200", "MG", "CAPS", "251201"), ("20", "MG/ML", "SOLN", "861"),
                                                         ("50", "MG", "CAPS", ""), ("75", "MG", "TABS", ""), ("50", "MG", "XYZ", ""),
                                                         ("100", "MG", "TB24", "77"), ("400/5", "MG/ML", "SUSR", "44"),
                                                         ("100", "UNIT/ML", "SOPN", "55"), ("0.083", "%", "NEBU", "")])
def test_product_matches_strength_unit_and_dose_form(strength, unit, form, expected):
    scds = add_rxnorm.clinical_drugs(Fake(), "sertraline")
    assert add_rxnorm.match_product(scds, strength, unit, form) == expected


def test_products_string_gains_the_matched_rxcui_and_unmatched_stay_blank():
    out = add_rxnorm.with_product_codes(Fake(), "sertraline", "50~MG~TABS~000937133=0.750;75~MG~TABS~1=0.250")
    assert out == "50~MG~TABS~000937133~312940=0.750;75~MG~TABS~1~=0.250"
    assert add_rxnorm.with_product_codes(Fake(), "nonsense", "") == ""


def write_table(path):
    rows = [dict(group="G", class_="C", drug=d, drug_share=.5, products=p)
            for d, p in (("sertraline", "50~MG~TABS~000937133=1.000"), ("aspirin-codeine", ""))]
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def test_main_adds_columns_and_the_cache_prevents_repeat_calls(tmp_path):
    table, cache, fake = tmp_path / "t.csv", tmp_path / "cache.json", Fake()
    write_table(table)
    argv = ["--table", str(table), "--cache", str(cache), "--pause", "0"]
    add_rxnorm.main(argv, get=fake)
    rows = list(csv.DictReader(open(table)))
    assert [(r["drug"], r["rxcui"], r["ingredient"]) for r in rows] == [("sertraline", "36437", "sertraline"), ("aspirin-codeine", "1191+2670", "aspirin / codeine")]
    assert rows[0]["products"] == "50~MG~TABS~000937133~312940=1.000" and rows[1]["products"] == ""
    saved = json.load(open(cache))
    assert rows[0]["group"] == "G" and saved["rxnorm_version"] == "01-Jan-2026" and set(saved["drugs"]) == {"sertraline", "aspirin-codeine"}
    first = len(fake.calls)
    add_rxnorm.main(argv, get=fake)
    assert fake.calls[first:] == ["version.json"] and list(csv.DictReader(open(table))) == rows  # idempotent: only the release check


def test_shipped_drug_table_has_rxnorm_for_nearly_every_drug():
    rows = list(csv.DictReader(open("drug_table.csv")))
    assert sum(bool(r["rxcui"]) for r in rows) / len(rows) > 0.9
    sertraline = next(r for r in rows if r["drug"] == "sertraline")
    assert (sertraline["rxcui"], sertraline["ingredient"]) == ("36437", "sertraline") and "N06AB" in sertraline["atc_classes"]


def test_pharmacy_claims_carry_the_drugs_rxnorm_fields():
    _, _, rx, _, _ = claimgen.build(claimgen.parse(["--members", "300", "--seed", "2", "--drug-table", "drug_table.csv", "--age-dist", "us"]))
    table = {r["drug"]: r for r in csv.DictReader(open("drug_table.csv"))}
    assert rx and all((x["rxcui"], x["ingredient"], x["atc_classes"]) == tuple(table[x["drug_name"]][k] for k in ("rxcui", "ingredient", "atc_classes")) for x in rx)
    assert sum(bool(x["rxcui"]) for x in rx) / len(rx) > 0.9


def test_legacy_drugs_and_tables_without_rxnorm_columns_leave_the_fields_blank():
    _, _, rx, _, _ = claimgen.build(claimgen.parse(["--members", "100", "--seed", "1"]))
    assert rx and {(x["rxcui"], x["ingredient"], x["atc_classes"]) for x in rx} == {("", "", "")}
    _, _, rx, _, _ = claimgen.build(claimgen.parse(["--members", "200", "--seed", "1", "--drug-table", "drug_table_custom.csv"]))
    assert rx and {x["rxcui"] for x in rx} == {""}


def test_fetch_json_reads_the_service_and_reports_failures(monkeypatch):
    import io
    import urllib.error

    urls = []

    def fake_open(url, timeout):
        urls.append(url)
        if "bad" in url:
            raise urllib.error.URLError("no route")
        return io.StringIO('{"ok": 1}')
    monkeypatch.setattr(add_rxnorm.urllib.request, "urlopen", fake_open)
    assert add_rxnorm.fetch_json("rxcui.json?name=x") == {"ok": 1} and urls == [add_rxnorm.BASE + "rxcui.json?name=x"]
    with pytest.raises(SystemExit, match="RxNav request failed"):
        add_rxnorm.fetch_json("bad")


def test_shipped_table_has_products_and_most_have_a_clinical_drug_code():
    rows = list(csv.DictReader(open("drug_table.csv")))
    entries = [e for r in rows for e in r["products"].split(";") if e]
    assert entries and all(len(e.split("=")[0].split("~")) == 5 for e in entries)
    assert sum(bool(e.split("=")[0].split("~")[4]) for e in entries) / len(entries) > .6


def test_pharmacy_claims_carry_a_product_consistent_with_their_ndc():
    _, _, rx, _, _ = claimgen.build(claimgen.parse(["--members", "400", "--seed", "2", "--drug-table", "drug_table.csv", "--age-dist", "us"]))
    table = {r["drug"]: r["products"] for r in csv.DictReader(open("drug_table.csv"))}
    for x in rx:
        products = [e.split("=")[0].split("~") for e in table[x["drug_name"]].split(";") if e]
        assert [x["strength"], x["dose_form"], x["ndc"], x["product_rxcui"]] in [[f"{s} {u}".strip(), f, n, c] for s, u, f, n, c in products]
    per_member = {}
    for x in rx:
        per_member.setdefault((x["member_id"], x["drug_name"]), set()).add((x["ndc"], x["strength"]))
    assert all(len(v) == 1 for v in per_member.values())


def test_tables_without_products_keep_the_old_ndc_draw_and_blank_product_fields():
    _, _, rx, _, _ = claimgen.build(claimgen.parse(["--members", "200", "--seed", "1", "--drug-table", "drug_table_custom.csv"]))
    assert rx and {(x["strength"], x["dose_form"], x["product_rxcui"]) for x in rx} == {("", "", "")}


def test_a_new_rxnorm_release_redoes_the_lookups_and_is_recorded(tmp_path):
    table, cache, fake = tmp_path / "t.csv", tmp_path / "cache.json", Fake()
    write_table(table)
    (tmp_path / "tables.json").write_text(json.dumps({"data_year": 2024, "files": ["t.csv"]}))
    argv = ["--table", str(table), "--cache", str(cache), "--pause", "0"]
    add_rxnorm.main(argv, get=fake)
    first = len(fake.calls)
    ANSWERS["version.json"] = {"version": "01-Feb-2026"}
    try:
        add_rxnorm.main(argv, get=fake)
    finally:
        ANSWERS["version.json"] = {"version": "01-Jan-2026"}
    assert len(fake.calls) == 2 * first
    assert json.load(open(tmp_path / "tables.json")) == {"data_year": 2024, "files": ["t.csv"], "rxnorm_version": "01-Feb-2026"}


def test_an_old_style_cache_is_discarded(tmp_path):
    table, cache, fake = tmp_path / "t.csv", tmp_path / "cache.json", Fake()
    write_table(table)
    cache.write_text(json.dumps({"sertraline": {"rxcui": "WRONG", "ingredient": "", "atc_classes": ""}}))
    add_rxnorm.main(["--table", str(table), "--cache", str(cache), "--pause", "0"], get=fake)
    assert list(csv.DictReader(open(table)))[0]["rxcui"] == "36437"
