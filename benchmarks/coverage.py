"""Run locally with Python 3.9+ and the path to a built Sift zipapp. No real user logs."""
import csv
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

def evidence(blob):
    return {int(n) for n in re.findall(rb"AssertionError: (\d+) != \d+", blob)}

def check(zipapp):
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["failures", "exit", "raw_bytes", "preview_bytes", "preview_hits",
                     "tail_2400_hits", "edges_2400_hits", "raw_hits"])
    with TemporaryDirectory() as directory:
        root = Path(directory)
        env = dict(os.environ, XDG_STATE_HOME=str(root / "state"), CODEX_HOME=str(root / "codex"),
                   PYTHONDONTWRITEBYTECODE="1", PYTHON_COLORS="0", NO_COLOR="1")
        def run(*args):
            return subprocess.run([sys.executable, str(zipapp), *args], cwd=root,
                                  env=env, stdout=subprocess.PIPE)
        for failures in [1, 3, 12, 30]:
            intended = set(range(0, 120, 120 // failures))
            source = "import unittest\nclass Checkout(unittest.TestCase):\n"
            for i in range(120):
                source += f"    def test_total_{i:03d}(self): self.assertEqual({i}, {i + int(i in intended)})\n"
            (root / "test_generated.py").write_text(source, encoding="utf-8")
            result = run("run", "--", sys.executable, "-m", "unittest", "-v", "test_generated")
            preview = result.stdout
            match = re.search(rb"show ([0-9a-f]{12})", preview)
            if result.returncode != 1 or not match:
                raise RuntimeError("Expected a failing suite and a log receipt")
            recovered = run("show", match.group(1).decode(), "--raw")
            raw = recovered.stdout
            if recovered.returncode or evidence(raw) != intended:
                raise RuntimeError("Did not recover the intended assertion set")
            writer.writerow([failures, result.returncode, len(raw), len(preview),
                             len(evidence(preview)), len(evidence(raw[-2400:])),
                             len(evidence(raw[:1200] + raw[-1200:])), len(evidence(raw))])

if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(strict=True))
