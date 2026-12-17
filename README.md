# Sift

[![Tests on Linux and macOS](https://github.com/Aniket-pd/sift/actions/workflows/checks.yml/badge.svg)](https://github.com/Aniket-pd/sift/actions/workflows/checks.yml)

**Run a noisy test once. Get the failure first. Look up the missing line when you need it.**

Sift is a local command-line tool for developers and coding assistants. It picks out diagnostics, keeps the exit status, and gives shortened logs a 12-character ID. The original output stays on your machine for follow-up searches.

[Quick start](#try-it-in-30-seconds) · [How it compares](benchmarks/README.md) · [Codex & macOS](docs/guide.md) · [Contribute](CONTRIBUTING.md) · [MIT](LICENSE)

## Try it in 30 seconds

Python 3.9+ with the standard library. No account, API key or package install required. Download the [single-file CLI and checksums](https://github.com/Aniket-pd/sift/releases/latest) and run `python3 codex-sift demo`, or try the source checkout below.

```sh
git clone https://github.com/Aniket-pd/sift.git
cd sift
python3 sift demo
```

The demo filters a generated test log for a shopping cart. The preview tells you **what failed**. A search reveals **why**. Here is an abbreviated example with a sample ID.

```text
181│ tests/test_cart.py:28: AssertionError: expected $90, got $100
187│ FAILED tests/test_cart.py::test_discount
188│ 1 failed, 180 passed in 0.47s

$ codex-sift show a1b2c3d4e5f6 --find coupon
184│ coupon SAVE10 expired yesterday
```

The demo cleans up its temporary log and ID. For a real run, use the ID printed by that run.

## Try the context ring

<img src="docs/images/hud.png" width="312" alt="Sift Live showing 31% context used, 178,296 tokens left and 29 passing tests in a sample project">

The optional **Sift Live** HUD estimates how much of the current Codex context window remains. Click the ring to see cache reuse, test results and retries. Pin the HUD while typing or copy a handoff instruction before switching chats.

Try the [offline demo](https://github.com/Aniket-pd/sift/releases/download/v0.10.0/sift-hud-demo.html) in your browser, or generate it locally. It uses sample data and needs no account.

```sh
python3 sift demo --hud sift-hud.html
```

Open the new HTML file and move the slider to 80% or 90%. For real sessions, see the [Mac installation and terminal watcher guide](docs/guide.md#watch-a-codex-task).

## Use it in your project

Run these from the Sift repository to install a single file. The PATH change lasts for this shell.

```sh
python3 build.py --install
export PATH="$HOME/.local/bin:$PATH"
codex-sift --version
```

Then run a noninteractive command from your own project.

```sh
codex-sift run -- python3 -m unittest -v
codex-sift run --limit 1600 -- npm test
codex-sift filter < build.log
```

Short output passes through. When a log gets shortened, Sift shows a partial preview with numbered lines. In the same checkout, substitute your ID below.

```sh
codex-sift show a1b2c3d4e5f6 --lines 175:188
codex-sift show a1b2c3d4e5f6 --find 'AssertionError' -C 3
codex-sift show a1b2c3d4e5f6 --raw > original.log
```

- **Use `run` for tests and builds.** It combines stdout and stderr and returns the child exit code. It waits until the command finishes. Skip servers, interactive prompts, terminal UIs and pipelines that depend on separate streams.
- **Use `filter` for existing text.** It has no access to an upstream process's status.
- **Look up a failure in context.** Add `-C 3` to a search for up to three adjacent lines on each side. A `>` marks matches. Raise the lookup budget with `--limit` if needed.
- **Check the summary and exit code.** Selection is heuristic. A missing diagnostic may be outside the preview. Use `--raw` for the original combined bytes. The default preview budget is 2,400 bytes.

## Does a shorter preview keep the right lines?

We introduced one controlled mistake each into temporary copies of two open-source test suites. We looked for four things in the first response — the test identity, the location, the mismatch and the failure count.

| Suite | Original | Sift preview | Details in Sift | Details in last 2,400 bytes |
| --- | ---: | ---: | ---: | ---: |
| CPython JSON | 6,920 B | 984 B | 4/4 | 4/4 |
| Fastify content type | 10,415 B | 1,546 B | 4/4 | 1/4 |

Taking the first and last 1,200 bytes also kept all four details in both suites. At 512 bytes, Sift missed details in both. A targeted lookup recovered them. [Repeat the experiment](benchmarks/field.md) or [compare generated failures](benchmarks/README.md).

## Scripts and coding agents

```sh
codex-sift run --json -- python3 -m unittest -v
codex-sift filter --no-store < build.log
```

`--json` emits a single object with `exit` (null for stdin), `partial`, `id` (null without a saved log), `preview`, `raw_bytes` and `preview_bytes`. Byte counts refer to the original bytes before decoding. JSON replaces invalid UTF-8 in the preview. The budget applies to the text preview. JSON adds escaping and metadata. A failing child still produces a nonzero status, so check the status before parsing in scripts.

For an assistant with a terminal, try this instruction in your project:

> Run verbose tests with `codex-sift run -- <command>`. Check the exit status. Use `codex-sift show ID --find TEXT` or a small line range if the cause is missing. Avoid commands that reveal secrets.

Optional [Codex integration](docs/guide.md#use-with-codex) adds a reversible instruction to your project's AGENTS.md. The [local dashboard](docs/guide.md#read-the-local-report), session handoffs and macOS menu-bar app are separate features. Sift is independent of OpenAI.

## What stays on disk?

By default Sift keeps original logs for shortened commands and local usage counters. It prunes logs on later reads and captures, normally after 24 hours, 50 logs or about 64 MiB. The latest unexpired log can exceed the cap. `codex-sift clean` removes saved raw logs for this project. The [retention guide](docs/guide.md#privacy-and-cleanup) covers counters and optional session features.

Use `--no-store` on `run` or `filter` to skip saved logs and ledger entries. This disables recovery. Temporary buffering can still use disk. Sift does not redact secrets. Child commands retain their permissions and network access. Anything copied into an assistant may leave your machine.

## Uninstall

If you ran `codex-sift enable`, use `codex-sift disable` in each affected project first. To remove retained logs, run `codex-sift clean` in each checkout. For the single-file installation above, remove only the Sift executable you installed at `~/.local/bin/codex-sift`. Other installation methods and [local data](docs/guide.md#uninstall-and-local-data) have separate cleanup steps.

## Help us catch a missed failure

If Sift hid the one line you needed, [share a small synthetic example](CONTRIBUTING.md). We care about how quickly you can diagnose a failure, including any extra lookups. See the [reproducible benchmark](benchmarks/README.md) and [release notes](CHANGELOG.md).
