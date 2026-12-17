# Changes

## 0.10.0

- Read context use on a draggable Mac ring, pin the terminal-style HUD and copy a handoff instruction.
- Try the offline browser preview with `codex-sift demo --hud sift-hud.html`.
- See remaining tokens in the live browser panel, local report and interactive terminal watcher.
- Mark stale readings, bound reconnect attempts and wait for compatible counters after model changes.
- Build a separate Mac preview with `--stage` or run isolated UI checks with `--self-check`.

## 0.9.0

First standalone open-source release of Sift.

- Run a guided, temporary example with `codex-sift demo`.
- Recognize incomplete previews and retrieve original diagnostics using the current source checkout, zipapp or installed CLI.
- Use `--json` for scripts and `--no-store` to opt out of retained logs and counters for a command.
- Find a match with surrounding lines using `show ID --find TEXT -C 3`.
- Protect in-progress logs during cleanup and reclaim interrupted captures on macOS and Linux.
- Keep history summaries responsive on larger projects and show clear first-run instructions in the local report.
- Test diagnostic coverage alongside output size with a repeatable benchmark.

The core preview, local receipt store, Codex usage reports, handoffs and optional macOS application carry forward from development version 0.8. See [the guide](docs/guide.md) for limits and local data handling.
