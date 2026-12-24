# claimgen
[![tests](https://github.com/pkratz22/claimgen/actions/workflows/tests.yml/badge.svg)](https://github.com/pkratz22/claimgen/actions/workflows/tests.yml)

Synthetic members, medical claims and pharmacy claims with population-level targets. `claimgen.py` uses only the Python standard library (Python 3.9 or newer) and runs on Windows, macOS and Linux.

Commands below use `python3`. On Windows, use `py` instead.

```
python3 claimgen.py --members 5000 --years 2 --age-dist private --pct-female 0.52 --drug-table drug_table.csv --medical-table medical_table.csv --dedup --seed 42 --out out
```
Writes `members.csv`, `eligibility.csv`, `medical_claims.csv` and `pharmacy_claims.csv` to `--out` (plus `medical_claim_lines.csv` and `pipeline/` on request) and prints the achieved population stats.
Sources and modelling choices: [SOURCES.md](SOURCES.md). Tests: see [Install](#install).

## Install
The generator and `update_tables.py --check` need only Python. Building tables from MEPS also needs pandas and numpy: `python3 -m pip install -r requirements.txt`.

For the tests, use a virtual environment.

macOS and Linux:
```
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```
Windows:
```
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```
The tests take about 2 minutes. GitHub Actions also runs them on every push, on Windows, macOS and Linux with Python 3.9 and 3.13 (`.github/workflows/tests.yml`).

## Get the latest data
The download includes a full set of tables, so claimgen works offline. To see whether newer data is available, without changing anything:
```
python3 update_tables.py --check
```
It checks MEPS (new years and revised files), RxNorm (drug codes) and BLS (medical prices). If a source cannot be read, it says so instead of reporting that everything is up to date. The exit code is 0 when up to date, 1 when there are updates, and 2 when it found none but could not check everything.

There are two ways to update:
- **`git pull`** gets the latest tables published with claimgen.
- **`python3 update_tables.py --apply`** builds them on your computer from the original sources. New or revised MEPS data needs the packages in `requirements.txt`, and looking up drug codes takes about 10 minutes for each new RxNorm release.

`--apply` writes a full set to `local_tables/`, which git ignores, so it never conflicts with `git pull`. It switches to the new set only after checking it, so a failed update changes nothing. Unusually large changes stop the update; if you have confirmed they are right, add `--allow-large-changes`.

By default, claimgen uses whichever is newer: your local tables or the bundled ones. To choose, use `--tables bundled`, `--tables local`, a data year (`--tables 2023`) or a folder. To go back to the bundled tables for good, delete `local_tables/`. For the same files every time, set `--tables` to a fixed year or folder and set `--start-year`. Keep a copy of any set you need to reuse, because a later update can revise the same data year.

Between updates, costs are moved from the data year to each claim's year with the CPI for medical care (`--no-inflation` turns this off), and claimgen warns when claims start more than three years after the data year. Plan values in `plans.csv` do not update themselves.

## Files
| File | Purpose |
|---|---|
| `claimgen.py` | the generator |
| `plans.py`, `plans.csv` | plan design: deductible, coinsurance, copay and out-of-pocket maximum per plan. Plans are Synthea's three private tiers plus one placeholder PPO; edit or replace the file |
| `add_rxnorm.py` | adds RxNorm ingredient codes and ATC classes to `drug_table.csv` through the NLM RxNav web service (needs network; cached for each RxNorm release) |
| `households.py`, `household_table.csv` | households: subscriber, spouse and dependents assembled around members' ages, with family make-up from MEPS |
| `post.py` | stages after generation: coverage dates, regions, providers, run-out dates, adjustments, claim lines, pipeline export |
| `drug_table.csv`, `medical_table.csv`, `dx_table.csv`, `dx_count_table.csv`, `household_table.csv`, `national_age_bands.csv`, `national_region.csv`, `national_benchmarks.csv` | national averages from AHRQ MEPS (data year in `tables.json`, currently 2024), built by `build_national_tables.py` (needs `pip install -r requirements.txt`) |
| `tables.json` | what the live tables are: data year, MEPS file ids, build date, RxNorm release, and which files it covers |
| `meps_files.json` | MEPS file ids for the data years published with claimgen (`update_tables.py` finds newer ones itself) |
| `update_tables.py` | checks for newer data and updates your tables (see [Get the latest data](#get-the-latest-data)) |
| `table_sets.py` | picks the set of tables to use |
| `price_index.csv`, `update_price_index.py` | CPI for medical care by year (BLS), used to move costs from the data year to each claim's year |
| `tables/2023/` | the 2023 tables, for comparison (`--tables 2023`) and the exact-output tests |
| `build_drug_table.py` | builds a custom drug table from your own pharmacy claims files |
| `drug_table_custom.csv`, `make_dummy_data.py` | an example custom drug table (the national table with jittered numbers, no NDC or RxNorm columns), written by `make_dummy_data.py custom-table` |
| `compare_real.py` | compare generated claims with your own pharmacy and medical claims files (any layout; standard library only) |
| `compare_medical.py` | medical: compare generated claims with the national benchmarks and, optionally, your own cohort (`--cohort DIR`) |
| `calibrate.py` | tune pharmacy flags to your own pharmacy file and print the command |
| `calibrate_medical.py` | tune medical flags to your own cohort (`--cohort DIR`) and print the command |
| `flag_docs.py` | regenerates the flag reference below from the code |

## Flag reference
<!-- flags:start -->
### population and output

| Flag | Default | What it does |
|---|---|---|
| `--members MEMBERS` | `1000` | number of members to generate |
| `--years YEARS` | `1` | number of consecutive calendar years of claims; members age one year each year |
| `--start-year START_YEAR` | this year | first calendar year of claims (default: this year). Pin it to get the same files next year |
| `--no-inflation` | none | keep costs in the national tables' data-year dollars instead of moving them to each claim's year with the CPI for medical care (price_index.csv) |
| `--tables SET` | `auto` | national tables to use. auto: the newer of the bundled tables and your local ones from update_tables.py. bundled or local: that set. A data year such as 2023, or a folder: that set. Sets the age mix, regions, households and prices, and the --drug-table and --medical-table files when given by name only. Pin it, with --start-year, to get the same files after an update |
| `--pct-female PCT_FEMALE` | `0.51` | share of members who are female (0 to 1) |
| `--seed SEED` | none | random seed; the same flags and seed always give the same files |
| `--out OUT` | `out` | output folder for members.csv, medical_claims.csv and pharmacy_claims.csv (created if missing) |

### age mix

| Flag | Default | What it does |
|---|---|---|
| `--age-dist AGE_DIST` | `beta` | shape of the age distribution. beta: smooth, set by --mean-age and --age-sd. split: --mean-age is hit exactly and each tail is set separately by --age-scale-* and --age-shape-*. bands: explicit shares from --age-bands (--mean-age is ignored). us: US civilian population age mix from MEPS. private: privately insured age mix from MEPS, closest to an employer population (us and private ignore --mean-age and need national_age_bands.csv) Choices: beta, split, bands, us, private. |
| `--mean-age MEAN_AGE` | `42` | target mean age in years. Used by beta and split; ignored by bands, us and private |
| `--age-sd AGE_SD` | `22` | beta: standard deviation of age in years. split: default for --age-scale-low and --age-scale-high |
| `--age-scale-low AGE_SCALE_LOW` | none | split only: spread of ages below the centre, in years (default --age-sd) |
| `--age-scale-high AGE_SCALE_HIGH` | none | split only: spread of ages above the centre, in years (default --age-sd) |
| `--age-shape-low AGE_SHAPE_LOW` | `2` | split only: lower-tail shape. 2 is a normal tail, below 2 is heavier (more very young members), above 2 is lighter and boxier |
| `--age-shape-high AGE_SHAPE_HIGH` | `2` | split only: upper-tail shape. 2 is a normal tail, below 2 is heavier (more very old members), above 2 is lighter |
| `--age-bands AGE_BANDS` | none | bands only: shares by age range, for example "0-19:.2,20-39:.35,40-59:.3,60-99:.15". Ranges are inclusive and shares are normalised; ages are uniform within a range |

### pharmacy claims

| Flag | Default | What it does |
|---|---|---|
| `--drug-table DRUG_TABLE` | none | drug_table.csv (national, from build_national_tables.py; or custom, from build_drug_table.py). Draws drug classes by age and sex, prices, days supply and net/gross like the table's source. When set, --avg-meds, --specialty-rate and --cost-sigma no longer affect pharmacy claims. Prevalence is per person, so some members have no drugs |
| `--rx-scale RX_SCALE` | `1.0` | with --drug-table only: multiplier on every class probability, so 1.2 gives about 20 percent more drugs per member |
| `--avg-meds AVG_MEDS` | `2.0` | without --drug-table only: mean number of chronic (maintenance) drugs per member, spread by age through the 10 built-in conditions |
| `--specialty-rate SPECIALTY_RATE` | none | without --drug-table only: share of adults on one specialty drug ($1k to $15k per fill). Raises the spend tail; children get 30 percent of this rate |
| `--dedup` | none | keep one pharmacy row per member and drug (the earliest fill) |

### medical claims

| Flag | Default | What it does |
|---|---|---|
| `--medical-table MEDICAL_TABLE` | none | medical_table.csv from build_national_tables.py (dx_table.csv must be in the same folder). Draws office, outpatient, ER and inpatient events from national rates, costs, length of stay, diagnoses and net/gross by age. Without it, medical claims come only from the built-in conditions, with placeholder costs |
| `--event-scale EVENT_SCALE` | `` | with --medical-table only: multiply national event rates, for example "office=1.2,er=1.5,inpatient=0.8" (types: office, outpatient, er, inpatient; omitted types stay at 1) |
| `--event-cost-scale EVENT_COST_SCALE` | `` | with --medical-table only: multiply national cost per event, same format as --event-scale |
| `--dx-per-claim MEAN` | none | with --medical-table: mean number of diagnosis codes per claim, at least 1 (1 plus a Poisson draw, up to 12). Default: the national distribution from MEPS (about 1.1 to 1.4, from dx_count_table.csv). Extra codes go in dx_secondary, taken from the member's own conditions first, then the national diagnosis mix; the primary dx does not change |
| `--dx-mix DX_MIX` | `` | with --medical-table only: target share of events by diagnosis group, for example "E=.1,I=.2,M=.2,Z=.5". Groups are the ICD-10 first letter, with D_neo (D00-D49) and D_other. Shares are normalised and unlisted groups get none. Each event picks a group, then one of the member's own conditions in it (70 percent of the time) or a national code. Without it, dx follow the national mix and the member's conditions |
| `--util-shape-scale UTIL_SHAPE_SCALE` | `1.0` | with --medical-table only: multiplier on the gamma shape of the per-member utilisation draw. Below 1 concentrates events and spend in fewer members; above 1 spreads them evenly |

### coverage, structure and export

| Flag | Default | What it does |
|---|---|---|
| `--turnover TURNOVER` | none | yearly share of members who leave, and the same share who join part-way through (0 to 1). Claims exist only inside a member's coverage dates; eligibility.csv lists them. 0 keeps everyone covered the whole period |
| `--adjustment-rate ADJUSTMENT_RATE` | none | share of medical claims that are adjusted after payment (0 to 1). An adjustment adds a reversal row with negated amounts and a replacement row with a changed amount, and 15 percent of replacements are adjusted again. Every row carries claim_status, claim_version, original_claim_id (the first claim) and replaces_claim_id (the row it cancels or replaces) |
| `--void-share VOID_SHARE` | `0.3` | with --adjustment-rate: share of adjustments that are voids (a void row cancels the claim and nothing replaces it) instead of reversal plus replacement |
| `--plans CSV` | none | plan design file (plans.csv layout: slug, name, deductible, share, copay, max_oop). Each member gets a plan, and paid is the allowed amount minus a deductible, coinsurance, copay and out-of-pocket maximum applied claim by claim within each calendar year, medical and pharmacy together. Preventive visits are free. Replaces the empirical net/gross mix |
| `--plan-mix MIX` | none | with --plans: plan shares by slug, for example "gold=.5,silver=.3,bronze=.2" (default: equal across the file) |
| `--plan-switch-rate PLAN_SWITCH_RATE` | none | with --plans: yearly chance that a household moves to a different plan at renewal (January 1). Eligibility then has one row per plan period. Default 0: households keep their plan |
| `--mean-family-size PERSONS` | none | target mean household size (persons per subscriber). Default: the MEPS family make-up for privately insured families (about 2.3). Households are formed repeatedly until the target is met; how far it can move depends on the age mix (large families need many children, and children must live somewhere), and the error message gives the reachable range |
| `--claim-lines` | none | also write medical_claim_lines.csv: each medical claim split into line items whose amounts add up to the claim |
| `--export-pipeline NAME` | none | also write three compact files for other tools into OUT/pipeline: NAME_pharmacy_claims.csv (one row per member and NDC, with age and sex), NAME_medical_claims.csv (member and diagnosis codes) and NAME_eligibility.csv (member and age) |

### cost shape

| Flag | Default | What it does |
|---|---|---|
| `--cost-dist COST_DIST` | `lognormal` | family of the per-claim cost spread around each service or drug median. pareto gives the heaviest tail. Tables carry their own spread per service or drug; the family still applies Choices: lognormal, gamma, pareto. |
| `--cost-sigma COST_SIGMA` | `1.0` | spread of per-claim cost in lognormal-sigma units (higher gives a heavier tail). Pharmacy uses half. Ignored for services and drugs that come from a table |
| `--tail-alpha TAIL_ALPHA` | `2.0` | pareto only: shape at --cost-sigma 1 (alpha = tail-alpha / sigma). Lower is a heavier tail; must be above 1 |
| `--mean-claim-cost MEAN_CLAIM_COST` | none | rescale every allowed amount by one factor so the mean allowed amount per claim (medical and pharmacy together) equals this, in USD |
<!-- flags:end -->

## Publish new bundled tables (maintainers)
MEPS publishes a data year about two years after it ends (2024 data came out in 2026).
1. Run `python3 update_tables.py --apply`. It prints the new set's folder.
2. For a new data year, copy the bundled tables and `tables.json` to `tables/<old year>/`, and add the new set's `source_files` (in its `tables.json`) to `meps_files.json`. Keep `tables/2023/`, which the exact-output tests use.
3. Copy the files in the new set's folder over the bundled ones, and run `python3 make_dummy_data.py custom-table`.
4. Delete `local_tables/`, run the tests, update the numbers in this README and SOURCES.md, and commit.

## Compare with your own claims
```
python3 compare_real.py --gen out --pharmacy my_rx.csv --medical my_medical.csv
```
Prints each metric for claimgen and your file side by side with the difference (several files of one kind show their range), plus `--csv` for every metric. The comparison uses no extra packages.

- **Columns** are found by common names: claimgen's own, and names such as `Member ID`, `Date of Service`, `Fill Date`, `NDC`, `Allowed Amount`, `Place of Service`, `Primary Dx`, `DOB`, `Gender`. Name any others with `--map FIELD=COLUMN`, for example `--map cost="Paid Amount" --map date=SVC_DT`. A missing column stops with the list of columns it found.
- **Fields.** Pharmacy needs member, date, drug (NDC or name) and cost; days supply, age or birth date and sex are optional. Medical needs member, date, place of service and cost; diagnosis, age or birth date and sex are optional. Ages and sex can also come from `--members FILE`.
- **Same definitions on both sides.** Your files and claimgen's output go through one loader. Reversals and voids net out by summing amounts, and a visit is a member, date and setting whose amounts sum above zero.
- **Exposure.** Without `--eligibility FILE` (member, coverage start, coverage end), rates count members with at least one claim over the span of claim dates, on both sides. A file covering several years needs eligibility or a cut to the years you want; the tool warns when a file spans more than two.
- **Like for like.** Generate claimgen data for the same year and population you are comparing (`--start-year`, `--age-dist`, `--pct-female`). Compare `allowed` with your allowed amounts; for plan-paid amounts use `--map cost=...` on your side and generate with `--plans`. Use `--dedup` when your pharmacy file keeps one row per member and drug.

**Keep real claims out of git.** They can hold personal health information. `.gitignore` skips common output folders, `private/`, and any CSV, Excel or Parquet file that is not part of claimgen, but check `git status` before every commit. `private/` is a good place for your own files.

More tools for your own data. A cohort is a folder of CSV files in claimgen's output layout (described at the top of `compare_medical.py`). To try these on made-up data first, run `python3 make_dummy_data.py cohort dummy_cohort`:
```
python3 compare_medical.py --gen out --cohort dummy_cohort   # medical claims vs MEPS and the cohort
python3 calibrate_medical.py --cohort dummy_cohort           # about 90 seconds
python3 calibrate.py YOUR_PHARMACY_FILE.csv --drug-table drug_table_custom.csv
python3 build_drug_table.py --real YOUR_PHARMACY_FOLDER --out private/my_drug_table.csv
```

## Quality gates
These optional tools need a Unix shell (macOS, Linux, or WSL on Windows). The tests above run everywhere.

`pytest.ini` makes the coverage tools run pytest. With [crapper, dryer and mutator](https://github.com/unclebob) cloned in `~/ub-tools`. `gates.sh` names the project's files, so the tools never scan mutmut's `mutants/` folder:
```
./gates.sh                                   # crapper (CRAP per function, all under 10) and dryer (duplicates at 0.8)
~/ub-tools/mutator/mutator --test-command ".venv/bin/python -m pytest -q -x" claimgen.py   # mutator, per file
```
mutmut 3 also runs, configured in `setup.cfg`. It needs Python 3.10 to 3.13 and pytest below 9. Keep its environment outside the project folder, or crapper and dryer will scan it:
```
python3.13 -m venv ~/.venvs/claimgen-mutmut && ~/.venvs/claimgen-mutmut/bin/pip install -r requirements-dev.txt mutmut "pytest<9"
~/.venvs/claimgen-mutmut/bin/mutmut run              # about 2.5 hours from scratch on 16 cores; later runs redo only changed functions
~/.venvs/claimgen-mutmut/bin/mutmut results          # survivors; `mutmut show NAME` prints the change
```
A rerun keeps cached results for functions whose code did not change, even when tests did. After adding tests, rerun the old survivors by name. `# pragma: no mutate (reason)` marks lines where no mutation can change output. Random-draw comparisons go through `post.chance` and `post.below` for the same reason.

`test_golden.py` pins every output byte for five flag sets, using `tables/2023/` so that new data cannot break it. After an intended behavior change, update it with `UPDATE_GOLDEN=1 .venv/bin/python -m pytest test_golden.py` (macOS and Linux) or `$env:UPDATE_GOLDEN=1; .venv\Scripts\python -m pytest test_golden.py; Remove-Item Env:UPDATE_GOLDEN` (PowerShell).

## License
MIT, see [LICENSE](LICENSE).
