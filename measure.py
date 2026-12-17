"""Optional developer benchmark. Use generated, non-sensitive test logs only."""

import argparse
import tempfile
from io import BytesIO
from pathlib import Path

from codex_sift.logs import LIMIT, capture
from codex_sift.store import Store


def samples():
    yield "tiny", b"1 test passed\n", b"passed"
    tests = "".join(
        f"test_{i:03} (tests.Example.test_{i:03}) ... ok\n" for i in range(75)
    )
    yield "python", (tests + "\nRan 75 tests in 0.513s\nOK\n").encode(), b"Ran 75 tests"
    go = [f"--- PASS: TestParseHeader/{i} (0.00s)\n" for i in range(250)]
    go.insert(
        78,
        "--- FAIL: TestParseHeader/colon\n    header_test.go:21: expected '09:00', got '09'\n",
    )
    yield "go", ("".join(go) + "FAIL\n").encode(), b"header_test.go:21"
    xcode = [
        f"CompileSwift normal arm64 Compiling ViewModel{i}.swift\n" for i in range(1200)
    ]
    xcode.insert(
        150,
        "Sources/Views/Title.swift:74:30: error: missing argument for parameter 'tone'\n",
    )
    yield (
        "swift",
        ("".join(xcode) + "** BUILD FAILED **\n").encode(),
        b"missing argument",
    )
    cases = [f"PASS component {i} mounts without side effects\n" for i in range(100)]
    cases.insert(
        42,
        "FAIL settings.test.ts\nExpected: 0\nReceived: 3\n    at settings.ts:35:21\n",
    )
    yield "js", "".join(cases).encode(), b"settings.ts:35"
    noisy = (
        "===== FAILURES =====\n_____ test_total _____\nE   assert 5 == 6\n"
        "------- Captured stderr call -------\n"
        + "".join(f"ERROR log.py:{i} retry\n" for i in range(1000))
        + "===== short test summary info =====\n"
        "FAILED tests/test_cart.py::test_total - assert 5 == 6\n"
        "1 failed, 120 passed in 0.84s\n"
    )
    yield "pytest", noisy.encode(), b"tests/test_cart.py::test_total"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--tokens",
        action="store_true",
        help="Use optional tiktoken and its o200k_base vocabulary",
    )
    args = p.parse_args()
    if args.tokens:
        import tiktoken

        encoder = tiktoken.get_encoding("o200k_base")

    with tempfile.TemporaryDirectory() as tmp:
        store = Store(base=Path(tmp))
        for name, raw, needle in samples():
            output = BytesIO()
            capture(store, [], LIMIT, stdin=BytesIO(raw), stdout=output)
            preview = output.getvalue()
            if needle not in preview:
                raise ValueError(f"Missing key line for {name}")
            print(f"{name:8} {len(raw):7} → {len(preview):4} bytes", end="")
            if args.tokens:
                full, short = (
                    len(encoder.encode_ordinary(s.decode())) for s in (raw, preview)
                )
                print(
                    f"   {full:6} → {short:4} estimated tokens ({100 * (1 - short / full):.1f}% less)",
                    end="",
                )
            print()


if __name__ == "__main__":
    main()
