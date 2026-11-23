"""Regenerate the paper's evaluation exhibits from packaged, derived observations."""
import argparse
import csv
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
REFERENCES = ROOT / "reference" / "published-hashes.json"
sys.path.insert(0, str(ROOT / "raw"))
from make_query_supplement import DERIVED_PATH, RAW_PATH, standalone_tex


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def seed_supplement(output):
    """Recover S1 from the upstream seed-level means and their recorded line maps."""
    with (DATA / "costs-query-seed-means.csv").open(encoding="utf-8", newline="") as stream:
        records = {(r["job_id"], r["scheme"]): (line, r)
                   for line, r in enumerate(csv.DictReader(stream), 2)
                   if r["cohort"] == "aesgcm" and r["measurement"] == "timing"}
    if len(records) != 16:
        raise ValueError("Expected 16 seed/scheme means")
    output.mkdir()
    rows = []
    for n in (32, 128):
        for backend in ("records", "encrypted"):
            for seed in ("r21", "r22"):
                job = f"{backend}_{n}__{seed}__timing"
                row = dict(N=n, A=4, backend=backend, replicate_id=seed, job_id=job,
                           queries_per_seed=24, replays_per_query=2, measurement="timing",
                           source_derived_csv=DERIVED_PATH, source_raw_csv=RAW_PATH)
                for scheme in ("real_only", "phantomrange"):
                    line, r = records[job, scheme]
                    count = int(r["timing_observations"])
                    if (count != 48 or int(r["query_count"]) != 24 or r["status"] != "ok"
                            or r["source_file"] != RAW_PATH
                            or len(set(r["source_lines"].split(","))) != count):
                        raise ValueError(f"Unexpected query coverage for {job}/{scheme}")
                    # Each source latency is an integer nanosecond count. A
                    # binary64 mean's rounding interval spans <1/48 ns here.
                    average = float(r["mean_local_pipeline_ns"])
                    if not math.isfinite(average) or math.ulp(average) * count >= 1:
                        raise ValueError(f"Ambiguous integer total for {job}/{scheme}")
                    total = round(Fraction.from_float(average) * count)
                    mean = Fraction(total, count)
                    if float(mean) != average:
                        raise ValueError(f"Mean incompatible with 48 integer timings for {job}/{scheme}")
                    row[f"{scheme}_mean_ns_fraction"] = str(mean)
                    row[f"{scheme}_mean_ms"] = format(float(mean / 1_000_000), ".12f")
                    row[f"{scheme}_derived_line"] = line
                    row[f"{scheme}_raw_lines"] = r["source_lines"]
                rows.append(row)

    with (output / "query-seed-means.csv").open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (output / "query-seed-means.tex").write_bytes(standalone_tex(rows).encode("utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="A new directory")
    args = parser.parse_args()
    out = args.output.resolve()
    if out.exists():
        parser.error("Choose a new output directory")
    ref = json.loads(REFERENCES.read_text(encoding="utf-8"))
    for name, expected in ref["inputs"].items():
        if digest(DATA / name) != expected:
            raise ValueError(f"Input checksum mismatch: {name}")

    subprocess.run([sys.executable, "-B", str(ROOT / "scripts/make_publication.py"),
                    "--derived", str(DATA), "--output", str(out)], check=True)
    seed_supplement(out / "supplementary")
    # The archived TeX has LF line endings on all platforms.
    for path in (out / "tables").glob("*.tex"):
        raw = path.read_bytes()
        if b"\r\n" in raw:
            path.write_bytes(raw.replace(b"\r\n", b"\n"))
    # Refresh the historical generator's manifest after LF normalization;
    # use portable paths and include the supplementary outputs.
    manifest = out / "publication-manifest.json"
    record = json.loads(manifest.read_text(encoding="utf-8"))
    record["outputs"] = {path.relative_to(out).as_posix(): digest(path)
                         for path in sorted(out.rglob("*")) if path.is_file() and path != manifest}
    manifest.write_bytes((json.dumps(record, indent=2) + "\n").encode("utf-8"))
    reference_png = "figures/d4-setup-r4.png"
    for name, expected in ref["outputs"].items():
        if name != reference_png and digest(out / name) != expected:
            raise ValueError(f"Output checksum mismatch: {name}")

    with Image.open(out / reference_png) as image:
        figure = ref["figure"]
        if image.size != (figure["width"], figure["height"]):
            raise ValueError("Figure dimensions differ from the paper")
        pixels = hashlib.sha256(image.convert("RGBA").tobytes()).hexdigest()
    same_png = digest(out / reference_png) == ref["outputs"][reference_png]
    if pixels != figure["rgba_sha256"]:
        raise ValueError("Tables, S1 and figure-point CSV matched. Figure pixels differ; compare rendering dependencies.")
    print("Verified all four main tables and CSVs, 75 figure points, and supplementary S1 CSV and LaTeX.")
    print("Figure 3: identical RGBA pixels;", "identical PNG bytes." if same_png else "different PNG encoding.")


if __name__ == "__main__":
    main()
