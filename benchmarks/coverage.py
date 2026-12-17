"""Run locally with Python 3.9+ and the path to a built Sift zipapp. No real user logs."""

import argparse
import csv
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def evidence(blob):
    return {int(n) for n in re.findall(rb"AssertionError: (\d+) != \d+", blob)}


def check(zipapp):
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(
        [
            "failures",
            "exit",
            "raw_bytes",
            "preview_bytes",
            "preview_hits",
            "tail_2400_hits",
            "edges_2400_hits",
            "raw_hits",
        ]
    )
    with TemporaryDirectory() as directory:
        root = Path(directory)
        env = dict(
            os.environ,
            XDG_STATE_HOME=str(root / "state"),
            CODEX_HOME=str(root / "codex"),
            PYTHONDONTWRITEBYTECODE="1",
            PYTHON_COLORS="0",
            NO_COLOR="1",
        )

        def run(*args):
            return subprocess.run(
                [sys.executable, str(zipapp), *args],
                cwd=root,
                env=env,
                stdout=subprocess.PIPE,
                check=False,
                timeout=60,
            )

        for failures in [1, 3, 12, 30]:
            intended = set(range(0, 120, 120 // failures))
            source = "import unittest\nclass Checkout(unittest.TestCase):\n"
            for i in range(120):
                source += f"    def test_total_{i:03d}(self): self.assertEqual({i}, {i + int(i in intended)})\n"
            (root / "test_generated.py").write_text(source, encoding="utf-8")
            result = run(
                "run",
                "--json",
                "--",
                sys.executable,
                "-m",
                "unittest",
                "-v",
                "test_generated",
            )
            receipt = json.loads(result.stdout)
            preview = receipt["preview"].encode()
            if (
                result.returncode != 1
                or receipt["exit"] != 1
                or not receipt["partial"]
                or not receipt["id"]
                or len(preview) > 2400
                or len(preview) != receipt["preview_bytes"]
            ):
                raise RuntimeError("Expected a bounded preview of the failing suite")
            recovered = run("show", receipt["id"], "--raw")
            raw = recovered.stdout
            if (
                recovered.returncode
                or len(raw) != receipt["raw_bytes"]
                or evidence(raw) != intended
            ):
                raise RuntimeError("Did not recover the intended assertion set")
            writer.writerow(
                [
                    failures,
                    result.returncode,
                    len(raw),
                    len(preview),
                    len(evidence(preview)),
                    len(evidence(raw[-2400:])),
                    len(evidence(raw[:1200] + raw[-1200:])),
                    len(evidence(raw)),
                ]
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zipapp", type=Path, help="Built with python3 build.py")
    args = parser.parse_args()
    if not args.zipapp.is_file():
        parser.error("Missing zipapp. Run python3 build.py and pass dist/codex-sift.")
    check(args.zipapp.resolve(strict=True))
