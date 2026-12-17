# Changes

## 0.9.0

First standalone open-source release of Sift.

- Run a guided, temporary example with `codex-sift demo`.
- Recognize incomplete previews and retrieve original diagnostics using the current source checkout, zipapp or installed CLI.
- Use `--json` for scripts and `--no-store` to opt out of retained logs and counters for a command.
- Test diagnostic coverage alongside output size with a repeatable benchmark.

The core preview, local receipt store, Codex usage reports, handoffs and optional macOS application carry forward from development version 0.8. See [the guide](docs/guide.md) for limits and local data handling.
