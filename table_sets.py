"""Find the national tables to use: the bundled set, or a newer one made on this computer by update_tables.py --apply.
A set is one folder holding every national table for one data year, so a run never mixes years. Local sets live in
local_tables/ (ignored by git, so `git pull` never conflicts with them); current.json there names the one in use.
"""
import json
from pathlib import Path

HERE = Path(__file__).parent
LOCAL = HERE / "local_tables"
POINTER = "current.json"
PRICES = "price_index.csv"
NATIONAL = ("drug_table.csv", "dx_count_table.csv", "dx_table.csv", "household_table.csv", "medical_table.csv",
            "national_age_bands.csv", "national_benchmarks.csv", "national_region.csv")


def read_json(path):
    """The JSON object in a file, or {} when it is missing or unreadable."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def info(folder):
    return read_json(Path(folder) / "tables.json")


def complete(folder):
    """True when the folder has a data year and every national table."""
    return bool(info(folder).get("data_year")) and all((Path(folder) / f).is_file() for f in NATIONAL)


def local():
    """The local set in use, or None when there is none (or it is incomplete)."""
    name = read_json(LOCAL / POINTER).get("set")
    folder = LOCAL / name if isinstance(name, str) and name else None
    return folder if folder and complete(folder) and (folder / PRICES).is_file() else None


def age_key(folder):
    """Sorts sets from oldest to newest: by data year, then by when they were last updated."""
    meta = info(folder)
    return meta.get("data_year", 0), meta.get("updated") or meta.get("built", "")


def newest():
    """The newer of the local and bundled sets, so neither an old local set nor an old download wins."""
    mine = local()
    return mine if mine and age_key(mine) >= age_key(HERE) else HERE


def find(choice="auto"):
    """Folder for a --tables value: auto, bundled, local, a data year, or a folder. ValueError says what is wrong."""
    if choice == "auto":
        return newest()
    if choice == "bundled":
        return HERE
    if choice == "local":
        if local():
            return local()
        raise ValueError("there are no local tables; make them with update_tables.py --apply")
    if choice.isdigit():
        for folder in (newest(), local(), HERE, HERE / "tables" / choice):
            if folder and complete(folder) and info(folder)["data_year"] == int(choice):
                return folder
        raise ValueError(f"there are no tables for {choice}")
    if complete(choice):
        return Path(choice)
    raise ValueError(f"{choice} is not auto, bundled, local, a data year or a folder with a complete set of tables")


def prices(folder):
    """The set's price index, or the newest one when the set has none (tables/<year>/ folders do not)."""
    own = Path(folder) / PRICES
    return own if own.is_file() else newest() / PRICES


def resolve(path, folder):
    """A table path from the command line. The bare name of a national table means the one in the chosen set, unless the
    current folder has your own file of that name. Other bare names fall back to the file shipped with claimgen."""
    if not path:
        return path
    p, shipped = Path(path), HERE / Path(path).name
    if p.name != str(path):
        return path
    if p.exists() and not (shipped.exists() and p.samefile(shipped)):
        return path
    if path in NATIONAL:
        return str(Path(folder) / path)
    return str(shipped) if shipped.exists() else path
