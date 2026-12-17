# Contributing to Sift

The most useful contribution is a tiny failing example. Tell us which diagnostic you needed, where it appeared and what you had to retrieve. Recreate the issue with synthetic paths and text. Leave out private commands, transcripts, screenshots containing real data, log IDs, credentials, and full local reports. For sensitive issues use [SECURITY.md](SECURITY.md).

## Develop locally

From a checkout with Python 3.9 or later:

```sh
python3 sift demo
python3 -m unittest -q
python3 measure.py
python3 build.py
python3 build.py --source
python3 benchmarks/coverage.py dist/codex-sift
```

Tests use generated fixtures and temporary state. No Codex account is required. Optional `python3 measure.py --tokens` uses tiktoken and may download its vocabulary. See [benchmark methodology](benchmarks/README.md) and [prior design references](STUDY.md).

On a Mac with Command Line Tools, `python3 macos/install.py --build-only` compiles and verifies a staged app. For local UI testing see the [guide](docs/guide.md). Keep macOS-specific imports out of core commands.

## Send a change

1. Open an issue or describe the workflow in your pull request. Small, focused changes are welcome.
2. Reproduce the failure in an offline test. Include a counterexample where similar output should stay untouched.
3. Keep the default CLI dependency-free. Preserve the child exit status, readable previews, byte-for-byte raw recovery for retained logs and opt-in privacy controls.
4. Check the test suite and report relevant before/after results. Mention OS and Python version. New modules, tests and assets need entries in the explicit source allowlist in build.py.
5. Check the diff for local logs, generated reports and identifiers. Build products belong in dist/ and should stay untracked.

By contributing, you agree to license your contribution under this project's [MIT licence](LICENSE).
