"""Pins every output byte for five flag sets, so structure-only refactors can be proven not to change behavior.
They use tables/2023, which never changes, so new national data cannot break them. Keep that folder.
Regenerate after an intended behavior change: UPDATE_GOLDEN=1 python3 -m pytest test_golden.py
"""
import hashlib
import json
import os
from pathlib import Path

import pytest

import claimgen

GOLDEN = Path(__file__).with_name("golden.json")
SCENARIOS = {
    "legacy": ["--tables", "2023", "--start-year", "2023", "--members", "250", "--seed", "1"],
    "legacy_tail": ["--tables", "2023", "--start-year", "2023", "--members", "250", "--seed", "2", "--years", "2", "--specialty-rate", "0.05", "--cost-dist", "pareto",
                    "--age-dist", "split", "--age-shape-high", "1", "--dedup", "--mean-claim-cost", "180"],
    "national": ["--tables", "2023", "--start-year", "2023", "--members", "250", "--seed", "3", "--years", "2", "--age-dist", "private", "--drug-table", "drug_table.csv",
                 "--medical-table", "medical_table.csv", "--turnover", "0.2", "--adjustment-rate", "0.05", "--claim-lines"],
    "plans": ["--tables", "2023", "--start-year", "2023", "--members", "250", "--seed", "6", "--years", "2", "--drug-table", "drug_table.csv", "--medical-table", "medical_table.csv",
              "--plans", "plans.csv", "--plan-mix", "gold=2,silver=1,bronze=1,ppo=1", "--adjustment-rate", "0.1", "--void-share", "0.4"],
    "mix_export": ["--tables", "2023", "--start-year", "2023", "--members", "250", "--seed", "4", "--age-dist", "bands", "--age-bands", "0-19:.3,20-64:.5,65-99:.2",
                   "--drug-table", "drug_table.csv", "--medical-table", "medical_table.csv", "--dx-mix", "E=.1,I=.2,O=.05,Z=.65",
                   "--event-scale", "er=1.5,inpatient=0.8", "--event-cost-scale", "office=1.2", "--util-shape-scale", "0.7",
                   "--export-pipeline", "G"],
}


def digest(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.rglob("*")) if p.is_file()}


@pytest.mark.parametrize("name", SCENARIOS)
def test_output_is_unchanged(name, tmp_path):
    claimgen.main([*SCENARIOS[name], "--out", str(tmp_path)])
    got = digest(tmp_path)
    if os.environ.get("UPDATE_GOLDEN"):
        gold = json.loads(GOLDEN.read_text()) if GOLDEN.exists() else {}
        GOLDEN.write_text(json.dumps({**gold, name: got}, indent=1, sort_keys=True))
    assert got == json.loads(GOLDEN.read_text())[name]
