# Data provenance and interpretation

The original experiments used synthetic records with integer searchable values in public fixed-width atoms. Each instance pairs a Real-only dyadic index and PhantomRange on the same data, atom partition, handles, workload and backend. The author ran the study on Windows 11 with an Intel Core i9-10900F, 32 GB RAM, Python 3.12.0, psutil 7.2.2 and cryptography 50.0.0. Regeneration uses the saved observations.

## Executions and sampling units

The [complete ledger](data/integrity-job-status.csv) has one row per planned job, identified by the pair `cohort`, `job_id`. A row records the five seeds for data, mirrors, queries, handles and disclosure selection, plus the instrumentation mode, final status, deadline, wall time, phase and query-row count.

| Windows cohort | Seeds per parameter cell | Planned | Completed | Timeout | Error | Infeasible | Recorded scheme/query/replay rows |
|---|---|---:|---:|---:|---:|---:|---:|
| Pilot | r1 or r1–r2 | 16 | 13 | 2 | 0 | 1 | 624 |
| Core | r11, r12, r13 | 66 | 62 | 3 | 1 | 0 | 7,936 |
| Follow-up | Four previously used case/seed combinations | 7 | 7 | 0 | 0 | 0 | 896 |
| AES-GCM | r21, r22 | 16 | 16 | 0 | 0 | 0 | 1,536 |
| **Total** | | **105** | **98** | **5** | **1** | **1** | **10,992** |

The comparison unit is the seed pair within each parameter cell. Each instrumentation job rebuilds the index from the same seeded inputs. Query replays within a job reuse that index. The two backends share structural inputs, and follow-up jobs revisit earlier cases and seeds. Core replays 32 queries twice per index. AES-GCM replays 24 queries twice per index across two seeds per size. The AES-GCM implementations use fresh cryptographic keys and nonces. These repetitions characterize the recorded pairs and workloads.

Pilot's `coarse_rejection_censor__r1__timing` and `__memory` jobs reached the two-second external deadline during Setup. Its `infeasible__r1__timing` input failed the histogram feasibility test. In Core, the three allocation-tracked `conditional128` jobs timed out at 30 seconds during PhantomRange Setup. The Core `nonpower8__r13__timing` job encountered a Windows checkpoint file-replacement error after reporting `phantomrange_setup_complete`. The ledger keeps all seven observations. Timeouts censor the elapsed runtime and supply no completed sampler latency. Later successful jobs retain their own cohort and status.

## Measurements

- **Timing and storage.** Pilot and Core use logical indexes. In the AES-GCM cohort both backends encrypt the record store, and the encrypted EMM backend also encrypts postings. SampleMirror time is included in PhantomRange Setup. The worker's wall time also covers startup, validation and output. Local query latency includes token generation, lookup, union, fetch, decryption, unpadding and filtering. Logical pointer occurrences, serialized index bytes and the sum of index/store/public-parameter bytes are separate quantities.
- **Memory.** Allocation-tracked passes measure Python allocations via `tracemalloc`. The supervisor polls RSS on the process ID returned by `Popen`. Windows virtual-environment redirection can separate that PID from the worker doing the computation. The RSS values therefore describe the sampled PID, whose identity was not independently established. They cannot establish per-scheme or whole-worker peak memory.
- **Uncertainty.** Small saved instances support exact enumeration of complete record-to-atom assignments. The fixed eight-record witness is a constructed example. Interpreting a world count as pointwise guessing probability or min-entropy requires uniform valid-mirror sampling, a prior exchangeable conditional on the public parameters, and a positive-probability observation. Larger cases supply count lower bounds. Disclosure selects records by a separately seeded permutation independent of values, restricts the consistent worlds, and renormalizes prior weights. For the record-specific weighted prior the preferred atom of each record receives weight four and all others weight one. Pre-disclosure bounds do not apply to these restricted worlds.
- **Experimental scope.** The encrypted measurements cover only 32 and 128 records with four balanced atoms and two seeds per size. There were no measurements of network latency, concurrent service or production deployment. The larger logical runs address structural and sampling costs. These finite observations do not establish a scaling law or an extra security guarantee.

## Source lineage

The saved audit compared job plans, checkpoints, per-job JSON and CSV exports. The 10,992 reported query/replay correctness flags were checked against the recorded paired outputs. It recounted logical pointers in 31 saved small-instance records, checked 872 computed bound entries and 186 finite conditional posteriors. The 31 records include repetitions and a constructed witness. Individual rows in the distributed CSVs retain original relative source locators. [Raw reanalysis](RAW_REANALYSIS.md) describes how to check individual observations in the packaged original archives.
