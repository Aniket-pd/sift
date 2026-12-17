# How much evidence survives?

See also [two open-source suites with controlled failures](field.md) for a comparison at three budgets.

A smaller preview is useful only if it still helps you find the failure. This check compares the default Sift preview with two common ways to trim the same log at the same 2,400-byte limit. It uses Python's unittest runner on generated tests. No external projects or accounts are needed.

```sh
python3 build.py
python3 benchmarks/coverage.py dist/codex-sift
python3 measure.py
```

## Baseline

A sample run of the 0.9.0 zipapp on macOS, Python 3.14.2. Each row uses a suite of 120 tests with distinct failing assertions distributed through the suite. We count distinct expected assertion values visible in the first response. Exit status is 1 in each case. Every original failure must remain recoverable by ID.

| Failures | Sift | Last 2,400 bytes | First and last 1,200 bytes | Recovered raw log |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 1 | 1 | 1 | 1 |
| 3 | 3 | 3 | 3 | 3 |
| 12 | 12 | 5 | 3 | 12 |
| 30 | 30 | 5 | 3 | 30 |

Numbers depend on the runner's output format, Python version, executable path in the receipt and log size. More diverse failures can exceed the budget. The test counts assertion messages, not complete stack traces, test names, root causes or successful fixes. A useful answer may still require a lookup. These data are synthetic and cannot establish time saved, model accuracy or billing changes.

## Other checks

`measure.py` exercises short output, Python, Go, XCTest, JavaScript and a pytest failure hidden in captured output. It checks that a key piece of evidence survives and reports byte counts. With the optional tiktoken package, `python3 measure.py --tokens` estimates the text alone using o200k_base. Actual model prompts, follow-up queries, cache reuse and usage accounting differ.

For a field comparison, pick an unfamiliar failure with a known diagnosis. Record the exact revision and command, the original status, the evidence required and whether each tool identified it. Include the cost of each follow-up search and any reruns. Report misses and setup time alongside successes. Publish only sanitized examples with permission.
