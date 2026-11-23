# PhantomRange evaluation

This repository contains the experimental artifacts for *PhantomRange: Symmetric Assignment Ambiguity for Encrypted Range Queries*. The study compares Real-only and PhantomRange dyadic indexes on paired synthetic instances, measuring query correctness, assignment uncertainty, Setup and mirror-sampling time, storage and local query costs.

**Level A** regenerates Figure 3, Tables 1–4 and Supplementary Table S1 from the packaged derived observations. From the repository root, with Python 3.12 in a virtual environment, run:

```sh
python -m pip install -r requirements.txt
python -B scripts/verify_manifest.py
python -B scripts/regenerate.py --output ../phantomrange-level-a
```

Choose a new output directory. The output contains the figure PNG and its measurement-point CSV, the four main tables in TeX and CSV, and S1 in TeX and CSV. The verifier compares the numerical outputs with the reference digests and checks Figure 3's rendered pixels. The recorded Linux validation matched all twelve files byte for byte. [Reproduction instructions, including Windows](REPRODUCE.md) · [Result-to-data map](RESULTS_MAP.md) · [Validation record](validation/level-a.json)

**Level B** reanalyzes the original Windows observations. Use the four original ZIPs from the author and the analysis code in this repository. A fresh checkout reproduced all nine packaged CSVs and both S1 outputs. The guide below gives the current access status and checksum instructions. [Archive identities, commands and availability](RAW_REANALYSIS.md)

The original jobs ran on Windows 11 with Python 3.12.0, an Intel Core i9-10900F and 32 GB of RAM. The ledger retains all 105 scheduled jobs, including five timeouts, one error and one infeasible histogram. The 98 completed jobs yielded 10,992 recorded query/replay rows. Interpret comparisons at the level of a seed pair within each parameter cell. The local AES-GCM measurements cover 32 and 128 records. Network latency was outside their scope, and the identity of the worker behind the polled process RSS could not be confirmed. [Data provenance and limitations](DATA_PROVENANCE.md)

The [file inventory](FILES.tsv) lists each path, its role and its origin. The [SHA-256 manifest](MANIFEST.sha256) identifies the distributed bytes. Licensing and redistributable content require author clearance before public distribution. [Release readiness](RELEASE_READINESS.md)
