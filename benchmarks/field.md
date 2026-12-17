# Two real suites with controlled failures

Would a contributor see the failing test, its source location, the mismatch and the failure count? We ran two installed open-source suites unmodified, changed one expected value in a disposable copy of each, and compared views of the same captured bytes. The failures are intentional. They do not indicate defects in either project.

## Results

Each column counts evidence groups out of four. A group scores one only when every required item is present. The byte budget applies to Sift's first preview, including its receipt. The tail and split views take exactly that many bytes from the original log. Split takes equal parts from the start and end.

| Suite | Budget | Original bytes | Preview bytes | Sift | Tail | Split |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| CPython JSON | 2,400 | 6,920 | 984 | 4 | 4 | 4 |
| CPython JSON | 1,200 | 6,920 | 984 | 4 | 4 | 4 |
| CPython JSON | 512 | 6,920 | 478 | 3 | 3 | 2 |
| Fastify content type | 2,400 | 10,415 | 1,546 | 4 | 1 | 4 |
| Fastify content type | 1,200 | 10,400 | 1,177 | 4 | 1 | 2 |
| Fastify content type | 512 | 10,396 | 485 | 2 | 1 | 2 |

The Python runner puts tracebacks at the end, so a tail worked well. The Node runner reported the bad subtest near the beginning. There the tail preserved only the failure count. Both split views matched Sift at the default budget.

At 512 bytes Sift missed Python's assertion location. It missed both the Node assertion location and the conflicting values. Looking up the omitted details from the saved logs restored all four groups without another test run. For Python, searching for `AssertionError` and then reading lines 71–87 added 58 + 992 bytes, bringing the total to 1,528 bytes. For Node, searching for `not ok` and then reading lines 10–35 added 70 + 1,200 bytes, for 1,755 bytes total. The 1,200-byte initial budget used fewer bytes overall in both examples.

### A single lookup with context

We reran the same suites with surrounding-line search enabled. All table scores stayed the same. Starting from the 512-byte previews, we searched for `AssertionError`, which was visible in both previews. The smallest radius that restored all four groups was three lines on each side for Python and six for Node. The lookup used its default 2,400-byte budget.

| Suite | Initial bytes | Lookup | Lookup bytes | Combined bytes | Two-step total above |
| --- | ---: | --- | ---: | ---: | ---: |
| CPython JSON | 478 | `--find AssertionError -C 3` | 782 | 1,260 | 1,528 |
| Fastify content type | 485 | `--find AssertionError -C 6` | 569 | 1,054 | 1,755 |

The single lookup reduced returned text for both cases. Python still used fewer bytes with a 1,200-byte initial budget. Capping the lookup itself at 512 bytes hid the assertion location in both suites. We found the radii by trying successively larger values offline. The table counts only one lookup at the chosen radius. Trial and error in an actual session would cost more.

Counts exclude JSON serialization and the text of follow-up commands. Paths, timings, receipt format and test runner versions affect the counts. Matching evidence does not establish that a person or model diagnosed the problem correctly. Neither developer time nor cost savings were measured.

## Reproduce in a temporary directory

The sample used Sift 0.9.0 on macOS arm64. The SHA-256 prefix of `codex_sift/logs.py` was `4ab02c0b13a049e1` for the original table and `e6f61b3c9c26af69` for the context rerun. Use locally trusted copies of the following versions.

- [CPython v3.14.2](https://github.com/python/cpython/tree/v3.14.2/Lib/test/test_json) with the standard library test suite and C extension. The SHA-256 prefix for `test_decode.py` was `7905c620f00c028e`.
- [fast-content-type-parse 3.0.0](https://www.npmjs.com/package/fast-content-type-parse/v/3.0.0) with Node v24.8.0. The SHA-256 prefixes were `893356e67ebc0b76` for `index.js` and `bb7b259720c8a8b1` for `test/index.test.js`.

Set `FAST_CONTENT_TYPE_PARSE` to the installed package's directory. Start at the Sift repository root in a fresh POSIX shell. Run the following setup and keep this shell open.

```sh
set -e
: "${FAST_CONTENT_TYPE_PARSE:?Set this to the installed package directory}"
python3 build.py
scratch=$(mktemp -d)
cp dist/codex-sift "$scratch/sift"
cp "$(python3 -c 'import sysconfig; print(sysconfig.get_path("stdlib"))')/test/test_json/test_decode.py" "$scratch/"
mkdir "$scratch/test"
cp "$FAST_CONTENT_TYPE_PARSE/index.js" "$FAST_CONTENT_TYPE_PARSE/package.json" "$scratch/"
cp "$FAST_CONTENT_TYPE_PARSE/test/index.test.js" "$scratch/test/"
cd "$scratch"
export PYTHONDONTWRITEBYTECODE=1 NO_COLOR=1 PYTHON_COLORS=0
export XDG_STATE_HOME="$scratch/state" CODEX_HOME="$scratch/codex"
python3 -B -m unittest -v test_decode test.test_json.test_unicode test.test_json.test_indent
node --test --test-reporter=tap test/index.test.js
set +e
```

Require both clean commands to exit 0. The Python baseline ran 70 tests, and the Node baseline ran 50. Edit only the disposable copies in `$scratch`.

1. In `test_decode.py`, line 26, change the expected integer from 1 to 2. Keep the input unchanged. This affects the C and Python decoder variants.
2. In `test/index.test.js`, line 31, change the expected MIME type from `image/svg+xml` to `image/png`. One failed subtest also fails its parent.

Capture both runs at each budget. Each changed suite should exit 1. Check that exit status even though the JSON object is written successfully.

```sh
for budget in 2400 1200 512; do
  export XDG_STATE_HOME="$scratch/state-$budget"
  python3 ./sift run --json --limit "$budget" -- python3 -B -m unittest -v \
    test_decode test.test_json.test_unicode test.test_json.test_indent > "python-$budget.json"
  test "$?" = 1 || break
  python3 ./sift run --json --limit "$budget" -- node --test --test-reporter=tap \
    test/index.test.js > "node-$budget.json"
  test "$?" = 1 || break
done
```

Score each output with the same rubric. For Python the four groups are both failing test identities, file and assertion line, the unequal integers and a count of two failures. For Node they are the nested failing test, the assertion stack frame rather than the enclosing test declaration, both MIME types and the TAP count of two failures. The following script only prints counts.

```sh
python3 - <<'PY'
import json
import os
import subprocess
import sys
from pathlib import Path

groups = {
    "python": [
        ("TestCDecode.test_bytes", "TestPyDecode.test_bytes"),
        ('test_decode.py", line 26',), ("1 != 2",), ("FAILED (failures=2)",),
    ],
    "node": [
        ("not ok 2 - should parse with suffix",), ("index.test.js:31:14",),
        ("image/png", "image/svg+xml"), ("# fail 2",),
    ],
}

for suite, required in groups.items():
    def score(data):
        return sum(all(part.encode() in data for part in group) for group in required)

    for n in (2400, 1200, 512):
        os.environ["XDG_STATE_HOME"] = str(Path.cwd() / f"state-{n}")
        result = json.loads(Path(f"{suite}-{n}.json").read_text())
        assert result["exit"] == 1 and result["partial"]
        view = result["preview"].encode()
        show = [sys.executable, "./sift", "show", result["id"]]
        raw = subprocess.check_output(show + ["--raw"])
        assert len(raw) == result["raw_bytes"] and score(raw) == 4
        split = raw[:n // 2] + raw[-(n // 2):]
        print(suite, n, len(raw), len(view), score(view), score(raw[-n:]), score(split))
        if n == 512:
            term, span = ("AssertionError", "71:87") if suite == "python" else ("not ok", "10:35")
            hits = subprocess.check_output(show + ["--find", term])
            lines = subprocess.check_output(show + ["--lines", span])
            print("after lookup", len(view + hits + lines), score(view + hits + lines))
            for radius in range(21):
                args = show + ["--find", "AssertionError", "-C", str(radius)]
                context = subprocess.check_output(args)
                if score(view + context) == 4:
                    print("radius", radius, "bytes", len(context), "total", len(view + context))
                    small = subprocess.check_output(args + ["--limit", "512"])
                    print("capped lookup score", score(view + small))
                    break
            else:
                print("No radius recovered all four groups")
PY
```

Use the search results to adjust line ranges if your runner's layout differs. Remove the temporary copies and state after review. Keep raw logs local because tracebacks can include your file paths.
