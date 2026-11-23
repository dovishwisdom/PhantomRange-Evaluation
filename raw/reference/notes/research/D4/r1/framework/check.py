"""Windows-friendly bounded unit-test entry point; not performance evaluation."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import platform
import sys
import unittest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    framework = Path(__file__).resolve().parent
    stream = io.StringIO()
    suite = unittest.defaultTestLoader.discover(str(framework / "tests"))
    result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    report = {"scope": "unit/integration tests, not empirical performance conclusions",
              "python": sys.version, "platform": platform.platform(),
              "tests_run": result.testsRun, "failures": len(result.failures),
              "errors": len(result.errors), "skipped": len(result.skipped),
              "successful": result.wasSuccessful(),
              "source_hashes": {str(p.relative_to(framework)).replace("\\", "/"):
                                hashlib.sha256(p.read_bytes()).hexdigest()
                                for p in sorted(framework.rglob("*.py"))}}
    (args.output / "tests.txt").write_text(stream.getvalue(), encoding="utf-8")
    (args.output / "tests.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(stream.getvalue(), end="")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
