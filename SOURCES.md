# Sources and modelling rationale

Status labels used below:
- **Cited**: backed by a published source I am confident exists. Re-check the details before you rely on them.
- **Assumption**: my choice with no source. Replace it when you have real data.
- **Placeholder**: a number I made up to get plausible magnitudes. Not from any source.

The generator itself uses no real claims. `drug_table_custom.csv` is an example made by `make_dummy_data.py` (the national table with jittered numbers). The comparison and calibration tools run on made-up data or your own.

## Inspiration

| Tool | What we borrowed | Status |
|---|---|---|
| Synthea (Walonoski et al., 2018, *JAMIA* 25(3)) | Idea of generating a patient's condition history first, then deriving encounters, meds and costs from it. | Cited |
| Tuva Project Synthetic Data Generator (thetuvaproject.com/synthetic-data) | Output shaped like claims tables. Their generator writes payer-specific layouts (Aetna, Priority Health, HCCI) with deliberate data-quality defects. We copy neither the layouts nor the defects. | Reviewed from the public docs page |
| Medication Diversification Tool, now CodeRx (github.com/coderxio/medication-diversification; Le Grand et al., JAMIA Open 2023) | Same data source for medications: MEPS prescribed-medicine distributions broken down by age and sex. MDT adds RxClass drug groupings and state, and writes Synthea modules. We write flat claims and use MEPS therapeutic classes. | Reviewed from the README and abstract |
| SOA AIT168 (github.com/Society-of-actuaries-research-institute/AIT168-AI-Based-Synthetic-Medical-Claims-Data-Generation) | Not used. A transformer trained on Medicare beneficiary and Part D prescription-event files. The opposite approach to ours (learned rather than table-driven). | Reviewed from the README |
## Population parameters

| Parameter | Method | Why | Status |
|---|---|---|---|
| Age | Beta distribution on 0-100, mean = `--mean-age`, SD = `--age-sd` | Bounded, can be skewed, and mean and SD map directly onto its two parameters. Realized mean varies with sample size. | Assumption |
| Sex | Bernoulli with `--pct-female` | Simplest option. Only M/F is modeled. | Assumption |
| Chronic meds per member | Negative binomial (gamma-Poisson, shape 2) with mean scaled by age so the population average equals `--avg-meds` | Count data with more spread than Poisson, as medication counts are in practice. Shape 2 is a guess. Age weight `0.15 + (age/70)^1.5` is a guess that rises with age. | Assumption |
| Meds to conditions | Conditions are drawn weighted by age/sex prevalence until the member's med count is reached. Each condition brings 1-2 of its own drugs. | Keeps drugs logically tied to a diagnosis (no metformin without diabetes). | Assumption |
| Prevalence by age | `pmax * logistic((age - a50) / s) * sex multiplier`, with a hard minimum age | A smooth rising curve is easy to tune. Hard age limits stop things like pediatric heart failure. | Shape: assumption. `pmax` values: rough orders of magnitude from memory of US public-health statistics (CDC, NHANES). Not verified. |

Consequence: because condition choice is driven by med count, per-condition prevalence in the output is a *result*, not a target. Compare it against real prevalence before trusting it.

`--avg-meds` counts chronic/maintenance drugs. Acute prescriptions (antibiotics) are extra. If too few conditions are eligible (children, small catalog), members fall below the target. The printed `avg_chronic_meds` shows what was achieved.

## Costs

| Choice | Why | Status |
|---|---|---|
| Per-claim cost is lognormal around a per-service median, with spread `--cost-sigma` | Healthcare costs are positive and right-skewed. Log-scale modelling is the standard approach (Mullahy 1998, *J Health Econ* 17(3); Manning & Mullahy 2001, *J Health Econ* 20(4)). Duan (1983, *JASA*) covers retransformation bias. | Cited for the general approach. Sigma default 1.0 is an assumption. |
| Gamma or Pareto tails | `--cost-dist gamma|pareto` (`--tail-alpha` sets pareto shape). Median is kept per service; pareto alpha = tail-alpha / sigma. | Design choice |
| Pharmacy fill spread is half of `--cost-sigma` | Fill prices for one drug vary far less than visit/stay costs. | Assumption |
| `--mean-claim-cost` rescales every allowed amount by one factor | Hits the mean exactly and keeps the shape of the distribution. Relative prices between services stay as modelled. | Design choice |
| Median prices per service and drug (`COST`, `COND[...]["meds"]`) | Visit 110-160, lab 25, ED 900, inpatient stay 14,000 (scaled by length of stay / 5), generics 10-15, brand inhalers/insulin/sacubitril 280-520 per fill. | **Placeholder** |
| Paid = 80% of allowed | Typical-looking plan share. | Assumption |
| Inpatient length of stay = 2 + Poisson(3) days | Simple positive count. | Assumption |

Spend concentration: the sample run (60-year mean age, sigma 1.0) puts about 49% of spend in the top 10% of members. Published US surveys (e.g. AHRQ MEPS) report a much higher share, roughly two-thirds, but I did not verify this. If you need that, raise `--cost-sigma`. The generator does not yet model rare catastrophic cases (cancer, transplant, NICU).

## Claim logic

- A preventive visit each year (CPT 99391-99397 by age). Not verified against current CPT age bands.
- Chronic visits: 1 + Poisson(2) per condition per year, capped at 6. Each has a 70% chance of a condition-specific lab where one is defined.
- ED visit and inpatient admission are annual probabilities per condition, set higher for COPD and heart failure. Placeholders.
- Pharmacy: a 30-day fill roughly every 30 days. Each fill happens with the member's adherence probability, drawn from Beta(6, 2) (mean 0.75). Adherence of about 75% is a rough memory of the literature on chronic-drug adherence. Not verified.
- Acute episodes: Poisson(0.8) per year, plus 1.0 for children under 12. UTI is limited to females.
- Without `--drug-table`, fills use drug names only. NDC and RxNorm codes come from the national drug table.
- One service line is one "claim" unless `--claim-lines` is set. Adjustments are optional (`--adjustment-rate`). There are no denials.

## Known limits

- Conditions are assigned at the start of the period and do not develop during multi-year runs. Members age, so costs shift, but new diagnoses do not appear.
- No pregnancy, cancer, injuries, mental-health inpatient stays or behavioral therapy.
- Ten chronic conditions and four acute ones. Extend `COND` and `ACUTE` in `claimgen.py`.
- Data is synthetic and for testing. Do not use it for epidemiology or pricing.

## National tables (MEPS; the live year is in `tables.json`, currently 2024)
Built by `build_national_tables.py` from AHRQ MEPS public-use files for one data year: the prescribed medicines file, the inpatient, ER, outpatient, office-based and other-medical event files, the medical conditions file, the condition-event link appendix and the full-year consolidated file. The file ids for each year are in `meps_files.json` (2024: HC-254A/C/D/E/F/G/I, HC-255, HC-256; 2023: HC-248A/C/D/E/F/G/I, HC-249, HC-251). All figures use the person-level weight (PERWT24F for 2024), so they estimate the US civilian non-institutionalised population. https://meps.ahrq.gov
Numbers quoted in the sections below come from the 2023 build unless they say otherwise; the 2023 tables are kept in `tables/2023/` for comparison. 2024 against 2023, all ages: office and outpatient visits +7.0%, ER -0.6%, inpatient stays +1.6%, mean medical spend per person +6.4% (CPI medical care rose 2.7%), 99th percentile -4.3%; drug table 303 drugs in 79 classes (2023: 297 in 80), about 20 drugs entering or leaving at the 15-person minimum.
| Table | How it is computed | Caveats |
|---|---|---|
| `drug_table.csv` | Class (Multum TC1S1) prevalence by age band is the weighted share of persons with at least one purchase. Drug share is weighted users. Price is the weighted median of total payment / days supply per drug. Days supply mix is the six most common values. Net/gross is 1 - self-pay share. A drug is "maintenance" if users average 2.5+ fills a year. | Classes with under 30 sampled persons and drugs with under 15 are dropped, so unique drugs per person run about 10% under the national mean. Household-reported. Total payment is what pharmacies were paid by all sources, used as `allowed`. |
| `medical_table.csv` | Events per person-year by age band come from the consolidated file. Cost per event is the weighted median and log-sd of total payment (facility plus physician for hospital events), by band. Nights per stay come from the inpatient file. The gamma shape of the person-level multiplier is fitted to the variance of counts by moments. | Office-based and outpatient visits are separate event types in MEPS. Inpatient has about 1,800 sampled stays, so band-level costs are noisy. |
| `dx_table.csv` | Top 40 three-character ICD-10 codes per event type and age band, weighted by person. | The conditions file flags which event types a condition touched, not which single event. Codes are 3 characters, while built-in condition codes are 5. |
| `national_age_bands.csv` | Weighted age-band shares for everyone and for persons with any private insurance (INSCOV = 1). | The 70+ band is spread uniformly over 70 to 99. |
| `national_benchmarks.csv` | Visits per member-year and annual medical spend percentiles for office, outpatient, ER and inpatient together (excludes Rx, dental, home health, other). | Used only by `compare_medical.py`. |

### Medical model with `--medical-table`
- Each member-year draws a count per event type from Poisson(rate x (1 + COND_UTIL x conditions) / band average x gamma multiplier). Dividing by the band average keeps the national rate, so conditions move events between members and do not add them.
- `COND_UTIL` (0.25 for office, outpatient and ER, 0.6 for inpatient) is a placeholder.
- The dx is one of the member's own conditions with probability min(0.8, 0.25 x conditions), otherwise a draw from the national dx table.
- Inpatient cost scales with (nights / mean nights)^0.7. The exponent is an assumption.
- Check against MEPS (20k members, US age mix, seed 1): ER 0.20 vs 0.20 per person-year, inpatient 0.08 vs 0.08, annual medical mean $4.8k vs $4.7k, median $644 vs $644, top-10% share 0.74 vs 0.73. Office plus outpatient visit days run 13% under MEPS (6.6 vs 7.6) because same-day events count once in the comparison.

## Custom drug tables, calibration and shared pharmacy mechanics
| Choice | Basis | Status |
|---|---|---|
| `drug_table_custom.csv` (example from `make_dummy_data.py`; `build_drug_table.py` builds one from your files) | Same layout as the table `build_drug_table.py` writes: drugs and classes with fewer than 30 members dropped, and no member rows or file names. The shipped file is the national table with prevalence, sex ratio and price scaled by a random 0.7 to 1.3. | Example, from public data only |
| Prevalence in a table from `build_drug_table.py` is conditional on having at least one fill | Claims files contain only members with a claim. With such a table, generated members behave as pharmacy users. The national table is per person. | Limitation |
| Sex split uses one female/male ratio per class (`f_ratio`) | Computed from members with known sex. | Approximation |
| Members draw classes independently, scaled by a gamma multiplier (shape 1.5, mean 1) | Gives over-dispersed drug counts. No comorbidity correlation. Shape 1.5 is an assumption. | Assumption |
| Net/gross: one outcome per member-drug (zero / equal to gross / in between), with class-level probabilities | The probabilities come from the drug table, which for the national table means MEPS payments. `paid` = allowed x ratio. | From the table, not modelled by benefit design |
| Non-maintenance classes get one fill per year | Repeat courses of the same acute drug in a year are not modelled. | Assumption |
| `--age-dist split` | Two-piece generalised normal on a 0.5-year grid, centre solved so the truncated mean equals `--mean-age`. Scale and shape are set per side. | Design choice |
| `calibrate.py` | Moment matching on age-band shares and female share, bisection on `--rx-scale` for unique drugs per member. No ML. | Design choice |

## Structure added after the first national build
| Feature | How it works | Status |
|---|---|---|
| Coverage and `eligibility.csv` (`--turnover`) | Each member leaves with probability 1-(1-t)^years at a uniform random date, and joins part-way through with the same probability. Claims are dropped outside coverage, so exposure scales claims without changing rates. Open coverage ends are written as 9999-12-31. | Design choice. Households and plans are described below. Without `--plans`, `paid` comes from the tables' net/gross mix. |
| `ndc` on pharmacy claims | Top 5 NDC9 per drug from MEPS RXNDC, one chosen per member and drug. Table rows that are category labels (no NDC) are dropped. | MEPS household-reported NDCs. |
| Price level per member and drug | One price draw per member and drug, plus 10% fill-to-fill noise (`FILL_JITTER`). Before, every fill priced independently. | Assumption |
| "Other" events | MEPS other medical expenses (DME, ambulance, supplies) as a fifth event type at POS 99 with placeholder HCPCS codes. Labs are not separate: MEPS folds them into visit costs. | Real rates and costs, placeholder codes |
| Condition link | A member on treatment for a condition gets a visit coded to it with probability 0.85 (one office visit is relabelled, or one is added). Off when `--dx-mix` is set. In a 20k run, 94% of members on a diabetes drug have an E11 claim and 96% on a hypertension drug have I10. | Design choice. The 0.85 is an assumption. |
| Pregnancy and perinatal codes in `--dx-mix` | Weight is zero where impossible and raised for eligible members so the population share holds. | Design choice |
| Providers | A PCP per member, rendering providers drawn from regional pools with Zipf weights, facilities for institutional claims, pharmacies and prescribers for fills. Identifiers have valid NPI check digits and are random, not real providers. Region shares come from MEPS. | Pool sizes (one provider per 120 members) are assumptions |
| `paid_date` | Medical: service or discharge date + 14 days + exponential (mean 20). Pharmacy: 1 to 3 days. | Assumption |
| Claim histories (`--adjustment-rate`, `--void-share`) | Each adjusted claim gets a reversal row (negated amounts) and a replacement at the previous amount x lognormal(0, 0.15), or a void that ends the history. 15% of replacements are adjusted again. Rows carry claim_status (original, reversal, replacement, void), claim_version, original_claim_id and replaces_claim_id; paid_date moves 20 to 90 days per step. Dollars net out by summing rows. The pipeline export and compare_medical count only the live row of each history. Modelled on the original/reversal/replacement/void histories described for Tuva's generator. | Design choice. The 15% chain chance and the amount spread are assumptions, not measured. Replacements change only the amount (not dx, code or provider). |
| Claim lines (`--claim-lines`) | 1 to 9 lines by event type, first line is the claim's own code with about half the money, amounts add up exactly. | Code pools and line counts are placeholders |
| Pipeline export (`--export-pipeline`) | Three compact CSV files: pharmacy (the earliest fill per member and NDC9, with age and sex), medical (member and diagnosis codes separated by ";") and eligibility (member and age). Only live claims are included. `build_drug_table.py` can read the pharmacy file. | Design choice |

## Plan design and RxNorm (added after the Synthea, Tuva and MDT review)
| Feature | How it works | Status |
|---|---|---|
| Plan design (`--plans`, `--plan-mix`) | A member's `paid` is the allowed amount minus what the plan makes them owe. Claims are taken in date order within each calendar year, medical and pharmacy together. Patient owes the deductible first, then (1 - share) of the rest, capped by the out-of-pocket maximum. If a plan has a copay, office, outpatient and ER visits cost the copay instead (skipping the deductible, counting toward the maximum). Preventive visits (Z00 dx or CPT 99391-99397) are free. `patient_pays` = allowed - paid on every row. Parameter names follow Synthea's insurance_plans.csv (Deductible, Default Coinsurance as the plan's share, Default Copay, Max Out of Pocket). | `plans.csv` rows bronze, silver and gold are Synthea's values (Apache-2.0, src/main/resources/payers/insurance_plans.csv, marketplace-style plans). The `ppo` row is a **placeholder** invented to exercise copays. Individual (not family) deductibles; one combined deductible for medical and pharmacy; no separate Rx copay tiers, network status or prior authorisation. With those tiers the plan pays about 58-75% of allowed amounts, below the national empirical mix (86% medical, 75% pharmacy), so supply your own plans for an employer population. |
| RxNorm and ATC (`add_rxnorm.py`) | Each drug name in the table is matched through RxNav (`rxcui.json?name=...&search=2`, then `approximateTerm`), mapped to its ingredient(s) (`related.json?tty=IN`) and to the ATC classes RxClass lists for them. Pharmacy claims carry `rxcui` (ingredient RxCUIs joined with "+"), `ingredient` and `atc_classes`. | 297 of 297 drug names matched, 14 of them loosely (combination products and supplements with no single ingredient, or 'ammonium lactate' to 'lactate'). RxCUIs are ingredient-level, not strength- or package-level: the table has no strengths. `atc_classes` lists every class the ingredient appears in (amlodipine has six), not its indication. NDC-to-RxCUI lookup returned nothing for the sampled NDCs (RxNorm keeps current NDCs only), so NDCs are not validated against RxNorm. |

## Diagnosis codes per claim
| Choice | Basis | Status |
|---|---|---|
| Default count per claim | `dx_count_table.csv`: share of office, outpatient, ER and inpatient events (by age band) linked to 1, 2, ... 6+ conditions in the MEPS condition-event link file (HC-248I), person-weighted. Means are about 1.1 to 1.4. "Other" claims use the office distribution. | MEPS conditions are household-reported, so this is a **lower bound** on codes per claim in billing data. Use `--dx-per-claim` for a higher mean. |
| `--dx-per-claim MEAN` | Count = 1 + Poisson(MEAN - 1), at most 12. | Design choice |
| Which extra codes | Each extra code is one of the member's own conditions (70%, while any are left), otherwise a draw from the national diagnosis mix for that event type and age band. No repeats on a claim. | The 70% is an assumption. Extra codes are not tied to the procedure or to each other (no comorbidity clusters beyond the member's own conditions). |
| Separation | Secondary codes use their own random stream, so primary diagnoses and every other column are identical with or without them. | Design choice |

## Households and plan periods
| Choice | Basis | Status |
|---|---|---|
| Family make-up | `household_table.csv`: share of families (MEPS HC-251 family units with at least one privately insured member, family weight FAMWT23F) by adults (people 26+, at most 2) and dependents (under 26 living with someone 26+, at most 5). Mean 2.27 people. | Per-family, from MEPS. Treats everyone in the family unit as on one policy, which overstates coverage of adult children and unmarried partners. |
| Assembly | Members already have ages from the age mix. A random member 26+ becomes a subscriber and draws a family type; a spouse is a random member within 12 years of age; dependents are random members at least 16 years younger. Children nobody took join a random household (an age-compatible one if found in 10 tries); unplaced 19-25 year olds become their own subscribers. | Design choice. The 12- and 16-year gaps are assumptions. Spouse sex is not constrained. Formed sizes come out about 0.05 under the table because the age mix limits who can be a dependent. |
| `--mean-family-size` | Tilts family-type shares by exp(theta x size), then bisects theta on the formed households so their mean hits the target. Reachable range depends on the age mix, and the error message gives it. | Design choice |
| Family limits | Each plan has family_deductible and family_max_oop (blank means twice the individual limit). Within a household and year, claims are processed in date order; a member owes no more than the remaining individual or family amount, whichever is smaller. | Embedded family deductible, the common design since the ACA. Aggregate (non-embedded) HDHP deductibles are not modelled. |
| Plan per household and year, `--plan-switch-rate` | A household draws one plan from `--plan-mix`; at each renewal (January 1) it moves to a different plan with this probability. Eligibility has one row per member and plan period; claims are priced under the plan of their year. | Design choice. Switching happens only at renewal (no mid-year qualifying events) and does not depend on cost. Assignment ignores age and income. Synthea picks plans by income; MEPS-based income is not modelled here. |

## Product-level drugs
| Choice | Basis | Status |
|---|---|---|
| Products per drug | `products` column of `drug_table.csv`: the five most used strength, unit and form combinations of each drug in MEPS HC-248A (RXSTRENG, RXSTRUNT, RXFORM), person-weighted, each with its most common NDC9. A member gets one product per drug, so `ndc`, `strength` and `dose_form` always agree. | Price and days supply are still per drug, not per strength. Tables without a products column (such as a custom table) keep the old NDC draw and leave the product fields blank. |
| `product_rxcui` | `add_rxnorm.py` lists the RxNorm clinical drugs (SCD) for each name (RxNav `drugs.json`) and picks the single-ingredient one whose strength matches (MEPS units translated, e.g. MCG/ACT to MCG/ACTUAT, 400/5 MG/ML to 80 MG/ML) and whose dose form is exactly one the MEPS form code allows. When several package sizes fit (pens), the smallest RxCUI is used. | 657 of 954 product entries match (63% of use). Misses are mostly topical "%" strengths, products with no strength in MEPS, and salt-strength differences (albuterol 108 MCG/ACT is 90 MCG/ACTUAT in RxNorm). Unmatched products keep their strength and form with a blank code. Spot-checked five codes against RxNav. |

## Keeping current
| Choice | Basis | Status |
|---|---|---|
| Finding new data (`update_tables.py`) | MEPS data years and file ids come from its public file search, matched by exact title, and a year counts only when all nine files are listed. A revised file is found by the server's last-modified date, compared with the date recorded in `tables.json` (or the build date when none was recorded). That date can change when the data did not. | A page that does not look as expected is reported as a failed check, never as up to date. |
| Checks before a switch | Every table present, shares adding up to 1, RxNorm codes for at least 80% of drugs, no missing price years, at least 70% as many drugs as before, every all-ages national benchmark within a factor of 1.3 of the last set, and a short claimgen run. | The limits are assumptions. |
| Inflation to the claim year | allowed x CPI(claim year) / CPI(data year), per claim, before `--mean-claim-cost` and plan pricing. CPI is the BLS CPI-U medical care index (CUUR0000SAM), yearly mean of monthly values (`price_index.csv`, 2015 onward; 2025 has 11 months because BLS did not collect October 2025). Years past the last one grow at the mean yearly rate of the last four steps. Applies only to tables listed in a `tables.json` (national tables), not to a custom table or the built-in placeholder model. | CPI is a price index, not a spending index: it does not capture changes in use or new drugs, which is why a rebuild still matters. Plan deductibles and caps are not inflated. |
| Default `--start-year` is the current year | Output is in today's dollars by default. | Pin `--start-year` for files that do not change from year to year (the tests and golden scenarios pin 2023). |
| Stale-table warning | Printed when claims start more than 3 years after the data year (MEPS itself runs about 2 years behind). | Design choice |
| RxNorm release check | `add_rxnorm.py` keys its cache to the RxNav release (`version.json`) and writes it into `tables.json`. | A rerun after a new monthly release redoes every lookup (about 8 minutes for 300 drugs). |
