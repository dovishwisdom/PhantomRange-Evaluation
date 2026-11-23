# Original Windows record reanalysis (Level B)

Level A reproduces the six published exhibits from the derived data distributed with this repository. Level B starts with the individual recorded experiments. Its Python code, configurations, original source verification fixtures and member inventory are included here. The four original ZIPs are held separately. A reviewer needs authorized access to all four original files to run the full command below.

| Cohort | Required filename | File members | Expected SHA-256 of the original ZIP |
|---|---|---:|---|
| Pilot | `D4-20261027-194245.zip` | 110 | `8f6753e8a3c309e5ba4145648adb95dda9eadbf07bb1e0fe22a51f761a39106d` |
| Core | `D4-original-core.zip` | 275 | `f7993fee31270f2b43c8cccf767344444e24c26652797bb72da0830ee2ee7a37` |
| Windows instrumentation follow-up | `D4-r2-followup-evidence.zip` | 53 | `a2bafa3ebf6907969dc916c23d337afaf0b06631945ee72a14f999533e89c0a8` |
| AES-GCM | `D4-r2-crypto-20261029-171048.zip` | 149 | `0c7a9e6f1dfc9b1584be0c98df88be9f25b30752b77683d87800855c56f4da79` |

## Running the reanalysis

Use Python 3.12 from the root of this repository. Place the original files in a separate directory and choose a new output directory outside the repository. This command uses the Python standard library and reads the existing observations.

```sh
python -I -B raw/reanalyze.py --archives ../original-zips --output ../raw-reanalysis
```

On Windows PowerShell, substitute `py -3.12` for `python`. Keep both directories private while checking the evidence. The extracted files, execution logs and derived validation reports can contain machine-identifying metadata.

1. The wrapper verifies the ZIP hashes and CRCs. In the fresh extraction it compares all 587 member names, byte lengths and SHA-256 values with the [archive inventory](raw/archive-inventory.json). Windows separators are normalized for extraction paths.
2. The audit checks the original and resolved configurations, execution plans, seeds, per-job checkpoints, stdout/stderr logs, query records and recorded regression results. It preserves the outcome of each scheduled job, including the five timeouts, the checkpoint error and the infeasible case.
3. The analysis recomputes costs from the saved jobs, enumerates worlds for the recorded small assignments and checks larger-instance bounds within the available evidence. It compares the per-seed query replay means against individual AES-GCM latency records. The final comparisons cover all nine derived CSVs and both S1 outputs; S1 TeX is compared with LF line endings. Raw inputs and their hash records are preserved.
4. Successful runs produce the `integrity/`, `derived/` and `supplementary/` results alongside the extracted data. [REPRODUCE.md](REPRODUCE.md) gives the separate commands that generate the published displays from the validated derived inputs.

`raw/reference/` contains only the 51 source, configuration and regression fixture files read or hashed by the historical audit. Their relative file names, algorithms and original bytes are part of the historical source-identity checks. All required reference paths resolve within this repository.

## Verification status and access

An independent private review ran the complete reanalysis using separately retained copies of all four originals. The review reported successful archive and member integrity checks, byte equality for nine derived CSVs and agreement with both published S1 outputs. The archives were unavailable during standalone packaging. The current candidate was checked for command-line availability, required reference file identity, and the missing-input exit before output creation. Complete reanalysis from a fresh checkout of this candidate requires the four original files.

No original or sanitized ZIP accompanies this package. The ordinary Windows profile paths identified during independent review may be retained with author permission. Any distribution of the archives requires separate approval and review for additional sensitive information and redistribution rights. Altered copies would require distinct names, checksums, provenance and reproduction checks.
