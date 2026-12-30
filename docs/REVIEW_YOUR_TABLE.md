# Check your own evidence table

SPDX-License-Identifier: Apache-2.0 · Copyright 2026 DWS Offshore Fund

`estcheck review` takes the table behind a meta-analysis and answers three questions:

1. Has any study in it been retracted, questioned or corrected?
2. Do any rows come from the same study?
3. Does the pooled result change when those rows are removed or adjusted for?

It runs on your computer. Nothing leaves it unless you add `--live`, which sends the DOIs to Crossref.

## Try it on a real table

```bash
git clone https://github.com/ultiwrite/estcheck-oss.git && cd estcheck-oss
python3 -m venv .venv && source .venv/bin/activate
pip install ".[aletheia]"

estcheck review examples/review/covid_outpatient_trials.csv --measure or \
  --retractions examples/review/notices_excerpt.csv
```

The example holds 60 rows that EstCheck extracted from a 2023 meta-analysis of outpatient COVID-19 trials
([10.1002/jmv.29310](https://doi.org/10.1002/jmv.29310)). One of its trials was
[retracted in October 2025](https://retractionwatch.com/2025/11/20/lancet-journal-retracts-covid-19-metformin-paper-nearly-2-years-after-authors-request-correction),
and 15 rows are extra arms of six trials. The report starts:

> - **Notices:** 1 of 60 rows is retracted (Metformin-TOGETHER35).
> - **Overlap:** 15 rows belong to 6 groups that share a study, so 60 rows count as 51 studies.
> - **Pooled odds ratio:** 0.640 (95% CI 0.524 to 0.782), adjusted for overlap.
> - **Without retracted studies:** 0.640 (95% CI 0.524 to 0.782) becomes 0.633 (95% CI 0.516 to 0.777), adjusted for overlap. The interval still excludes no effect.

The rows were extracted by software and have not been checked against the article by a second person.

## Prepare your table

Save the sheet as CSV with one row per study and a header row. You need a study name and one set of numbers:

| You have | Columns | `--measure` |
|---|---|---|
| Estimate and 95% interval | `effect`, `ci_lo`, `ci_hi` | `or`, `rr`, `hr`, `rd`, `md` or `smd` |
| Event counts | `e1`, `n1`, `e2`, `n2` | `or`, `rr` or `rd` |
| Means and standard deviations | `m1`, `sd1`, `n1`, `m2`, `sd2`, `n2` | `md` or `smd` |
| Effect already on the analysis scale | `yi` with `vi` or `sei` | optional |

- Enter ratios as printed (0.75, not its logarithm). `yi` is the exception: for a ratio it must be the log.
- A column named `OR`, `RR`, `HR`, `RD`, `MD` or `SMD` sets the measure by itself. EstCheck never guesses it from the numbers.
- Column names from R `metafor` (`ai`, `n1i`, `m1i`, ...) and `meta` (`event.e`, `mean.c`, ...) also work.
- Add `doi` and `pmid` where you can. Without them a row cannot be checked for notices.
- `nct`, `cohort`, `year`, `n` and `outcome` help find overlap.
- To record a retraction yourself, add a `retraction_status` column.

If a row cannot be read, the run stops and lists every problem. Skipping the row would change the answer.

## Look up retractions

**From a file.** Crossref publishes the [Retraction Watch data](https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/) as a CSV, updated each working day:

```bash
git clone https://gitlab.com/crossref/retraction-watch-data
estcheck review my_table.csv --measure or --retractions retraction-watch-data/retraction_watch.csv
```

The report records the file's fingerprint and its latest notice date, so a reader can see how current it was.

**Live.** `--live` asks the public Crossref API about each DOI. You can use both.

A row that could not be looked up is listed as **not checked**. It is never counted as clean.

## Read the result

- **Random effects (REML)** is the usual model. It treats every row as an independent study.
- **Hartung-Knapp** gives a more cautious interval, which matters with few studies.
- **Overlap-adjusted (CR2)** allows rows from one study to be correlated. It appears only when rows overlap. The report says so when the conclusion depends on how strong that correlation is.

Retracted studies are removed in one comparison. If the table also has concerns or partial retractions, a second comparison removes those too.

Use `--out report.md` to save the report and `--json result.json` for every number behind it.

## What it cannot tell you

- Two papers on the same patients are missed if they share no DOI, PMID, registration number, named cohort, or author with year and sample size.
- A notice published after your file was downloaded is not in it.
- A retraction or an overlap is a reason to look again. It is not a finding of misconduct, and a stable estimate is not proof that the claim is true.

## Check the arithmetic

`tests/test_r_parity.py` compares the estimators with values computed by R 4.3.3, `metafor` 4.4.0 and `clubSandwich` 0.5.10 on 27 real tables. To recompute the reference values yourself:

```bash
Rscript reproduce/r_parity/generate_reference.R site/data/ananke_case_studies.json tests/fixtures/r_reference.json
```
