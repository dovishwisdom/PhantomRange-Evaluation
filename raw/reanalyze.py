"""Verify and analyze the four original Windows archives in a fresh directory."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parent


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archives", required=True, type=Path,
                        help="Directory containing all four hash-identified ZIP files")
    parser.add_argument("--output", required=True, type=Path,
                        help="New directory outside this artifact package")
    args = parser.parse_args()
    archives = args.archives.resolve()
    output = args.output.resolve()
    if output == PACKAGE or PACKAGE in output.parents:
        parser.error("Choose an output directory outside the artifact package.")
    if output.exists():
        parser.error(f"Output already exists: {output}")
    catalog = json.loads((HERE / "archive-inventory.json").read_bytes())
    missing = [a["archive_name"] for a in catalog if not (archives / a["archive_name"]).is_file()]
    if missing:
        parser.error("Missing original archives: " + ", ".join(missing))

    def run(script, *arguments):
        # Isolated mode also prevents an ambient PYTHONOPTIMIZE from disabling
        # assertions in the original numerical reanalysis scripts.
        subprocess.run([sys.executable, "-I", "-B", HERE / script, *arguments], check=True)

    extracted = output / "extracted"
    derived = output / "derived"
    integrity = output / "integrity"
    supplement = output / "supplementary"
    run("prepare_inputs.py", "--archives", archives, "--output", extracted)
    observed = json.loads((extracted / "extraction-manifest.json").read_bytes())
    members = {Path(a["archive"]).name: (a["sha256"], a["members"]) for a in observed}
    expected = {a["archive_name"]: (a["sha256"], a["members"]) for a in catalog}
    if expected != members:
        raise ValueError("Extracted members differ from the recorded archive inventory.")

    run("audit_evidence.py", "--evidence-root", extracted, "--repo-root", HERE / "reference",
        "--output", integrity)
    run("analyze_costs.py", "--evidence-root", extracted, "--output", derived)
    run("analyze_uncertainty.py", "--evidence-root", extracted, "--repo-root", HERE / "reference",
        "--output", derived)
    run("make_query_supplement.py", "--queries", extracted / "aesgcm/results/queries.csv",
        "--seed-means", derived / "costs-query-seed-means.csv", "--output", supplement)

    files = [integrity / "integrity-job-status.csv"]
    files.extend(derived / name for name in (
        "setup-observations.csv", "uncertainty-compact.csv", "uncertainty-bounds.csv",
        "uncertainty-posteriors.csv", "costs-aesgcm-summary.csv", "costs-aesgcm-by-seed.csv",
        "costs-query-seed-means.csv", "costs-memory.csv",
    ))
    for f in files:
        if digest(f) != digest(PACKAGE / "data" / f.name):
            raise ValueError(f"Raw-derived file differs from the packaged data: {f.name}")
    published = json.loads((PACKAGE / "reference/published-hashes.json").read_bytes())["outputs"]
    for name in ("query-seed-means.csv", "query-seed-means.tex"):
        content = (supplement / name).read_bytes()
        if name.endswith(".tex"):
            content = content.replace(b"\r\n", b"\n")
        if hashlib.sha256(content).hexdigest() != published["supplementary/" + name]:
            raise ValueError(f"Raw-derived supplementary file differs: {name}")
    print("Verified four archives, their members, nine archived CSVs and Supplementary Table S1.")


if __name__ == "__main__":
    main()
