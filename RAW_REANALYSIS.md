# Original Windows record reanalysis (Level B)

Level A reproduces the six published exhibits from the derived data distributed with this repository. Level B starts with the individual recorded experiments. Its Python code, configurations, original source verification fixtures and member inventory are included here. Obtain the four original ZIPs from the author through an authorized private channel. The proposed private draft release is `level-b-v1.0.0`, targeting artifact commit `154d1d047896c582fd2c6124838af21509e955b2`. Its assets have not yet been uploaded. Once staged, collaborators with push access can find the draft in the repository’s [Releases](https://github.com/dovishwisdom/PhantomRange-Evaluation/releases). Reviewers with read-only access should request the originals from the author.

| Cohort | Required filename | File members | Expected SHA-256 of the original ZIP |
|---|---|---:|---|
| Pilot | `D4-20261027-194245.zip` | 110 | `8f6753e8a3c309e5ba4145648adb95dda9eadbf07bb1e0fe22a51f761a39106d` |
| Core | `D4-original-core.zip` | 275 | `f7993fee31270f2b43c8cccf767344444e24c26652797bb72da0830ee2ee7a37` |
| Windows instrumentation follow-up | `D4-r2-followup-evidence.zip` | 53 | `a2bafa3ebf6907969dc916c23d337afaf0b06631945ee72a14f999533e89c0a8` |
| AES-GCM | `D4-r2-crypto-20261029-171048.zip` | 149 | `0c7a9e6f1dfc9b1584be0c98df88be9f25b30752b77683d87800855c56f4da79` |

## Running the reanalysis

Place the four ZIPs in `../original-zips/`, next to the checkout. From that directory, run `sha256sum *.zip` (Windows PowerShell: `Get-FileHash -Algorithm SHA256 *.zip`) and compare the four results with the table above. If you also obtained the release checksum file, use `sha256sum -c SHA256SUMS` there. Return to the repository root and choose a new output directory outside the repository. The command uses the Python 3.12 standard library and reads the existing observations.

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

The independent private review used separately retained originals. A subsequent run used author-supplied originals and a fresh checkout of `154d1d047896c582fd2c6124838af21509e955b2` with Python 3.12.14. The command exited 0. It verified all four ZIP hashes and CRCs, all 587 file members and 10,992 query/replay rows. The ledger contained 98 completed jobs, five timeouts, one error and one infeasible job. All nine derived CSVs matched `data/` byte for byte. Both S1 outputs matched their published hashes, including the TeX file before line-ending normalization.

The private review covered archived metadata and file contents. The author permitted the Windows profile paths in the originals. Public distribution and licensing still require a separate decision. [Release readiness](RELEASE_READINESS.md)
