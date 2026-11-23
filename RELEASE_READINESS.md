# Release readiness

The release candidate consists of the tree identified by its preparation commit and MANIFEST.sha256. Record the full commit and manifest digest with any approved release. The six exhibits can be reproduced from this candidate with the documented Python environment. The original observations were collected on Windows; this candidate was tested on Linux.

| Material | Technical readiness | Decision before public distribution |
|---|---|---|
| Derived CSVs, reference figure and hashes, Level A renderer, verification record and reviewer guides | A clean environment regenerated the twelve reference files. The ledger includes the original failed, timed-out and infeasible jobs. | Confirm redistribution rights for data, code, generated figure and historical material, approve applicable license terms and retain required notices. |
| Level B code and provenance fixtures | The package includes the original analysis entry points and the data-free source and regression inputs required for their integrity checks. | Review rights for the individual source snapshots and fixtures. Source history, the manuscript and research correspondence are outside the candidate. |
| Four original evidence archives | Author-supplied originals reproduced the nine CSVs and both S1 outputs. A content and metadata review found the authorized Windows profile paths in 11 files and identified no additional sensitive material or redistribution notices. The four original ZIPs are included in the [private checkout](original-zips/) with their checksums. [Level B instructions](RAW_REANALYSIS.md) | Confirm rights and terms for public distribution of the original ZIPs. |

Both repositories remain private during manuscript preparation and review. When the paper is published, only the evaluation repository is intended for public access, subject to explicit author approval of the version, rights and licensing. The original research repository will remain private. Review the author and committer contact information in the existing Git history before authorizing public access.

After an authorized public transition, test an unauthenticated checkout of the approved version, verify the manifest, and reproduce Levels A and B using the included ZIPs. Record the version and results before updating the paper to say that the artifacts are publicly available.
