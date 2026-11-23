"""Check the distributed files against MANIFEST.sha256 (Python standard library)."""
from hashlib import sha256
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    manifest = root / "MANIFEST.sha256"
    lines = manifest.read_text(encoding="utf-8").splitlines()
    failed = []
    for line in lines:
        expected, name = line.split("  ", 1)
        path = root / name
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != expected:
            failed.append(name)
    if failed:
        raise SystemExit("Missing or changed files:\n" + "\n".join(failed))
    print(f"Verified {len(lines)} package files against {manifest.name}.")


if __name__ == "__main__":
    main()
