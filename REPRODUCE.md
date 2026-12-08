# Regenerating the evaluation exhibits

## Level A: figures and tables from derived observations

Use the directory containing this document as your working directory. The package contains the data and validation fingerprints needed for all six exhibits. The renderer uses Python 3.12, Matplotlib's noninteractive Agg backend, the bundled DejaVu fonts, NumPy and Pillow. Dependency versions used for the validation run are pinned in `requirements.txt`. TeX is only needed if you choose to typeset the generated table source.

On Linux or macOS:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B scripts/verify_manifest.py
.venv/bin/python -B scripts/regenerate.py --output ../phantomrange-level-a
```

On Windows in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B scripts\verify_manifest.py
.\.venv\Scripts\python.exe -B scripts\regenerate.py --output ..\phantomrange-level-a
```

Use a new output directory for each run. The program verifies the five data file hashes in `reference/published-hashes.json`, runs the archived publication generator, builds the supplement from upstream seed means, and compares the results against the recorded hashes. It exits with an error on a differing input, numeric CSV, table, or rendered pixel array. A change only in PNG container encoding is reported separately. The optional SVG can contain renderer-generated identifiers that vary across runs.

| Output relative to the chosen directory | Inputs in `data/` | Validation |
|---|---|---|
| `figures/d4-setup-r4.png`, `figures/setup-points.csv` | `setup-observations.csv` | 75 stage durations from 25 completed timing jobs in nine selected profiles. Both the plotted numbers and the 4,296 × 1,800 RGBA image are checked. |
| `tables/d4-protocol-r4.tex`, `tables/protocol.csv` | `setup-observations.csv` | Five groups spanning 105 planned jobs, including all statuses. `integrity-job-status.csv` gives their phases, modes, seeds, and record locators. |
| `tables/d4-uncertainty-r4.tex`, `tables/uncertainty.csv` | `uncertainty-compact.csv` | Counts and bound gaps for the three Core seeds of each histogram. The Follow-up rerun of the same instance supplies `nonpower8` seed r13, whose Core timing pass ended with an error. |
| `tables/d4-storage-r4.tex`, `tables/encrypted-storage.csv` | `setup-observations.csv` | Four size/seed rows from the encrypted EMM timing jobs. |
| `tables/d4-query-r4.tex`, `tables/local-query.csv` | `costs-aesgcm-summary.csv` | Four size/backend rows reporting equal-weight averages of two seed means. |
| `supplementary/query-seed-means.tex` and `.csv` | `costs-query-seed-means.csv` | Eight paired seed rows with 16 scheme-specific means. Both complete files are checked. |

For S1, each saved mean represents 48 integer nanosecond observations on a single index. In each cell, the stored binary64 mean resolves a unique integer sum: its rounding interval, multiplied by 48, has width below one nanosecond. The generator checks this condition, recovers the integer sum, and verifies that the resulting fraction rounds back to the stored mean. It retains the historical record-line locators, then passes the resulting rows to the original S1 TeX formatter. Reading and checking all individual timings is a separate Level B operation. The locations recorded in S1 are historical row locators. Its generator reads the local seed-mean CSV.

The historical publication generator supplies the main table/figure formatting and protocol labels. Some fixed descriptive fields, such as the planned seed denominator and public parameter ranges, are encoded in its study specification. The per-job ledger provides the independent record of execution coverage. `publication-manifest.json` in the output records checksums of the local inputs and generated products. `reference/published-hashes.json` provides the independent comparison against the publication files and archived figure-point/table exports.

**Validation run.** The Level A command ran in an isolated copy containing only package inputs and rendering code, using Linux, Python 3.12.14, Matplotlib 3.10.8, NumPy 2.3.5 and Pillow 12.3.0. All 12 checked outputs matched the reference bytes, including Figure 3, its plotted observations, the four TeX tables with their four CSVs, and S1 in CSV and TeX form. The original Windows timings are the inputs to this calculation. The Windows command above gives the equivalent invocation for that platform.

## Level B: analysis of original Windows records

From the repository root, run `python -B scripts/verify_manifest.py` to verify the packaged files, including the four ZIPs in `original-zips/`. Then run `python -I -B raw/reanalyze.py --archives original-zips --output ../raw-reanalysis` with a new output directory. Its nine derived CSVs are the packaged observations used for Level A, and its supplementary CSV and TeX are checked against the same S1 references. [Archive access, checksums and command](RAW_REANALYSIS.md)
