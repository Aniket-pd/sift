# Sift field guide

[Quick start](../README.md) · [Terminal logs](#keep-terminal-output-out-of-the-conversation) · [Use with Codex](#use-with-codex) · [Privacy](#privacy-and-cleanup)

The core command works without Codex. Examples assume `codex-sift` is on PATH. Run source-only build commands from the repository root. Session monitoring, history and recommendations use local Codex files and may change as Codex changes.

## Watch a Codex task

On macOS 13 or later, install the optional menu-bar app from this repository root with Xcode or its command line tools. Quit an older copy of Sift Live before updating.

```sh
python3 macos/install.py --project /path/to/checkout --start
```

**Keeping picker access across updates.** For a local development build, pass `--identity <certificate-fingerprint>` on the first install. Use the 40-character fingerprint of your Apple Development certificate from `security find-identity -v -p codesigning`. The installer reuses the installed signing certificate for later builds and verifies the previous designated requirement before replacing the app. Use `python3 macos/install.py --build-only` to check a rebuild without replacing the installed Mac app or CLI. Keep your signing identity local.

Without a certificate, the first build uses ad hoc signing. Its identity can change on every rebuild. After switching from ad hoc to certificate signing, macOS can show an enabled switch for the old build while the ring says **Needs access**. Remove the old Sift Live entry in **Privacy & Security → Device Control and Data Access** (or **Accessibility**), then add the current `~/Applications/Sift Live.app` and approve it. The installer never edits system permissions.

Click **Sift** in the Mac menu bar. The percentage estimates context use from the latest request input divided by the reported window. Click **Open context report** to see the history. **Choose project…** switches to another checkout root. A warning shows a short suggestion for eight seconds without taking keyboard focus. The suggestion stays in the menu until the condition changes. Use **Mute alerts for 30 minutes** or **Quit Sift** at any time. Reopen `~/Applications/Sift Live.app` to resume the last project. Installation adds no login item.

### Live HUD in the Codex Mac app

<img src="images/ring.png" width="30" alt="31 percent used"> When Codex is in front, the circular button shows the estimated percentage of context used. Green indicates normal usage. Amber and red call for attention, including at 80% and 90% usage. Gray means waiting, inactive or offline. An unfinished task without new activity for 30 minutes shows its last reading and stops recommending changes.

Click the ring to open the HUD. Check the project name before acting. Sift follows the latest main thread in the chosen checkout, which can differ from the visible chat. **Details** reveals usage and verification. **Pin** keeps the HUD open while you type in the same Codex window. The extra space above the composer is an estimate. **Handoff** copies an instruction to paste in the intended chat. The note is saved only when the command runs. **Report** opens the local report. Click the ring again or use the close button to dismiss the HUD.

For a separate local build, run `python3 macos/install.py --stage "dist/Sift Live Preview.app"` with an unused destination. This creates an ad hoc signed app with separate settings and leaves the installed CLI alone. Use `python3 macos/install.py --self-check --snapshots ./hud-preview` for synthetic screenshots in a new or empty directory.

The ring floats above Codex and leaves the app and model picker unchanged. By default Sift estimates the composer position from window bounds. Drag the ring to save a manual position. This mode needs no Accessibility or screen recording access.

**Follow the model picker**

1. Choose **Sift → Follow model picker…** in the Mac menu bar. If prompted, choose **Request Access** and enable **Sift Live** in **System Settings → Privacy & Security → Accessibility**. Only grant this broad permission if you trust the local build.
2. Return to Codex with the composer visible. **Aligned** means the ring follows the button, including when a side panel moves it. Sift leaves a six-point gap on the left and uses the right side when the left is too narrow.
3. Sift automatically checks the composer row if the first search misses a button. The ring tooltip and menu show the current state. On Macs with **Device Control and Data Access**, use that pane under **Privacy & Security** to review access. If a local rebuild shows **Needs access** with an old switch still on, reauthorize the new build.
4. If the menu stays on **Searching**, you can optionally choose **Point to model picker…**. Hold the pointer over the model name for four seconds without clicking. This selects a visible button for the current window even if its label is unfamiliar. Repeat if Codex recreates that button. When a control isn't exposed to Accessibility, Sift keeps the manual position.

Drag the ring or turn off **Follow model picker** to stop tracking. **Reset ring position** restores the default estimate. Toggle **Show ring in Codex** to hide it, or use **Open live HUD** from the menu. You can revoke Accessibility access in System Settings. A new local build may need fresh approval.

The optional tracker checks the foreground Codex window's accessibility hierarchy and examines identifiers and labels of button-sized controls near its bottom. It reads the pointer position once when you ask it to identify a button. It never clicks, takes screenshots, writes to Codex, or saves control labels. The matching rules depend on the Mac app's accessibility support. The app may change them between releases.

To keep the readings visible in a chat, choose **Sift → Start panel and copy HUD link** and open that link in the Codex in-app browser. Use **Copy in-app HUD link** to reopen a running panel. **Stop in-app panel** leaves the ring and menu running. Restarting Sift or changing projects invalidates the link. Copy a fresh link after either change.

Both views follow the most recently updated main thread in the selected checkout. Switching visible tabs alone does not select a thread. To monitor one specific conversation, quit the Mac watcher and run `codex-sift watch --session <unique-prefix> --panel` from the checkout, then open the printed link in Codex.

### Terminal watcher

On any platform with the CLI installed, run one watcher per checkout. From that checkout, use one of these commands.

```sh
codex-sift watch
codex-sift watch --once --json
codex-sift watch --session abcdef
```

Interactive terminals show a segmented meter and estimated tokens remaining. Set `NO_COLOR=1` to disable color. Use `--once` for a plain snapshot or `--json` for scripts.

The continuous watcher checks for new events every two seconds and follows the most recently updated local main thread in the project. With multiple Codex chats open, use a unique thread prefix to pin the CLI watcher. Stop with Ctrl+C. The CLI uses the terminal bell for alerts. The unpinned report follows the watcher and marks the monitor paused after 25 seconds without updates. A report generated with `report --session` stays on that thread.

**What Sift measures.** Each new Codex turn resets request, tool, fresh input, output, repeat read and retry counts. The cache percentage covers up to ten recent requests on the same model. Fresh input equals input minus cached tokens. The chart covers the whole thread. Tool counts use completed actions when available and fall back to recorded calls. A retry is another run of the same failed command in the same directory. Read matching uses recorded selections and resets after a visible edit. External changes, compound shell commands, custom tools and truncated logs can affect the estimates.

**When to act.** These defaults are practical reminders. Sift shows one suggestion at a time and suppresses the same warning level for ten minutes within a monitored thread.

| Signal | Suggested response |
|---|---|
| Context reaches 80% or 90% | Finish related work and save a handoff before switching tasks. |
| Cache reuse below 70% after at least four samples and 10,000 fresh tokens this turn | Check for repeated large inputs. |
| Same selection read four times since a recorded edit | Reuse the earlier result or check a diff. |
| Same command fails twice or four times | Inspect the first error and change approach. |
| Test command fails, or a turn ends with edits after a check | Review the failure or rerun the relevant checks. |
| At least 12 requests with no check and either 25,000 fresh tokens, 10,000 output tokens or 30 tools | Review progress and verify changes. |

**Verification.** Sift recognizes selected test summaries including unittest, pytest, Go, TAP, Jest, Rust and XCTest. It keeps missing evidence unknown and marks results from before recorded edits. A passing check only covers the tests that ran. You still decide whether the task meets your goal. Sift never starts a new thread, changes the model, runs a test or sends a message on your behalf.

## Automatic task detection

After you send a request, Sift reads local Codex events and shows the task type in the menu bar dropdown, the live report and `watch`. It works offline without model calls, editor access or a training step. No prompt text or file content is written to the classification results.

The rules recognize English requests across programming languages. They look for the primary action and its object. For example, “add pagination and run tests” indicates a feature, while “add tests for pagination” indicates testing. A short continuation can inherit the previous completed turn's task in the same thread. When the prompt is unclear, recorded edits, searches and checks can supply evidence as work proceeds. These signals can change a tentative label.

The available automatic types are **feature, bugfix, refactor, test, review, research, docs, design, explain, maintenance** and **workflow**. Maintenance covers operations such as Git and dependency updates. Workflow covers app actions such as opening a report. Use **Other** for a manual category outside this list.

High, medium and low describe rule strength. They are not probabilities. Ambiguous requests, multiple goals, pasted material and missing events can cause mistakes. **Unclassified** means Sift has insufficient evidence. Choose **Task type** in the Mac menu to override the latest turn, then **Automatic** to restore detection. A correction applies to that turn, without retraining the classifier. Turn outcomes always come from you.

## Preview a prompt before sending

Use **Sift → Preview copied prompt** to evaluate the text you copied. This reads the clipboard once, only on that menu action. For automatic previews, choose **Sift → Preview focused Codex drafts** and confirm. This separately opts into reading unsent text in any foreground Codex project. It requires picker tracking and macOS Accessibility access. Switch it off from the same menu.

While aligned, Sift samples a focused multiline text area immediately above the recognized picker. After three matching samples a blue dot indicates a preview. Hover or click the ring to see the draft recommendation. Warnings remain visible separately. The preview clears on a changed or empty field, loss of focus or lost alignment. If Codex does not expose a matching editor, use the copied prompt option. This check relies on accessibility roles and geometry, so a different multiline editor in the same position could match.

Both options use the bundled CLI locally. Mac previews accept up to 8 KiB. The CLI reads up to 8 KiB on standard input and returns only structured labels and advice. Avoid putting private prompts in shell history.

```sh
printf '%s' 'Fix a typo in the README' | python3 sift preview
printf '%s' 'Study these repositories and apply the findings' | python3 sift preview --json
```

Preview uses the prompt and visible model catalog in isolation. It cannot tell which thread you intend. Check the live context and cache before switching in a long chat. A preview never updates the live task, ratings, history or web panel.

## Automatic model and effort suggestions

After Codex records a request, hover over the ring for a short suggestion or click it for the reason. The Mac menu, in-app HUD, live report and `watch` show the same recommendation. It applies to your **next request**. Sift never switches settings or resubmits a prompt. In the Mac app, a clear suggestion to change settings can appear once per turn, at most once every five minutes. Existing alerts take priority. Use **Mute alerts for 30 minutes** to silence them.

Sift reads visible model identifiers, supported effort levels and context windows from the local Codex `models_cache.json`. It makes no API calls. The catalog can lag the model picker. Only use settings the picker offers. A missing catalog or uncertain task produces a wait message. Use **Task type** to correct a guess.

| Task | Starting preference |
|---|---|
| Explanation, writing, routine repository work | Luna at low effort |
| App actions or visual design | Terra at low or medium |
| Implementation, refactoring, tests or research | Sol at medium |
| Debugging, reviews, complex dependencies or repeated failed tests | Astra at high |

These are rules of thumb. Sift chooses the newest visible version within each family and the closest supported effort. When a family is unavailable it can suggest an effort for the current model. Sift treats a narrow wording correction as light work and combined investigation and implementation as complex. A missing dependency, a permissions issue or a network problem can pause model advice. On a first recognized failure, Sift prefers a supported effort step on the current model when it supports high or above. Repeated test failures can raise Astra from high to xhigh. A passing check clears that count. Check the underlying error first. In a long thread with at least 16,000 input tokens and 80% cache reuse across two or more requests, Sift generally keeps the current model for routine work and shows a separate **New chat** choice. A model switch may require fresh input. A context capacity check can also defer a change.

**Personalization.** Rate completed turns through **Turn outcome**. Once two settings each have at least three rated, completed turns for the same task type and scope in this checkout, Sift compares the fraction marked solved. The leading setting needs at least 80% solved. Ties favor lower total fresh input plus output per solved turn, including tokens from partial and failed attempts. Low-confidence task guesses, turns with detected setup blockers and the current turn are excluded. Complexity and failure signals take priority. Ratings are observational and task difficulty varies. Sift cannot guarantee a particular result or token saving.

## Compare models and reasoning effort

Sift Live shows the active model and effort. In the Mac menu, choose **Turn outcome** when the turn ends. Choose **Open context report** and follow **Model history** to compare configurations. The history is a snapshot. Reopen the report from Sift to include new turns or labels.

- **Models** compares completed turns in this checkout. Fresh input and output are medians per turn. Checks count the most recent visible, conclusive test command per turn when still current. The solved fraction uses only your explicit ratings. A blank denominator means there is no evidence. Interrupted and unfinished work remains in **Turns**.
- **Switches** compares the first recorded request of adjacent measured turns in each thread. Select a change and then a turn ID to see both configurations and the first request's fresh and cached input. Changing both model and effort counts as a model change. Gaps and unknown or mixed configurations are excluded. Filter by the later turn's activity or task type.
- **Turns** shows the inferred or corrected task for each measured turn. Select its ID for the reason and observed activity. Filter on task, activity or source. History reconstructs past labels each time you open a fresh report. Manual labels take priority. One task may span several turns.

```sh
codex-sift history --limit 10
codex-sift label TURN_ID --task bugfix --outcome solved
codex-sift history --task bugfix --json
codex-sift label TURN_ID --task clear --outcome clear
```

Replace `TURN_ID` with the ID from **Turns** or the CLI. Outcomes are `solved`, `partial` and `failed`. Use `label --help` for task choices. Use `--task clear` alone to restore automatic detection while keeping the outcome. The CLI reads all matching main threads unless you supply `history --session PREFIX`. JSON includes `task`, `task_source`, `task_confidence` and `task_reason` alongside measured usage. The text limit only controls how many recent turns are printed.

These are observations from your workload. A difference in token use can reflect task difficulty, history length or cache state. Compare similar work and validate outcomes before choosing a default. Sift does not switch models or estimate subscription charges.

## Use with Codex

Install one small Python executable in your home directory. No shell profile changes or package downloads are needed.

```sh
python3 build.py --install
export PATH="$HOME/.local/bin:$PATH"
cd /path/to/your/project
codex-sift enable
```

The PATH change applies to this shell. The last command appends a short, marked block to the project's `AGENTS.md`. Check the diff and start a new Codex chat in that project. You can also just ask an existing chat to use Sift on a specific check. An example request follows.

> Run the test suite through codex-sift run -- and inspect only the lines you need if a test fails.

This is a project instruction. It does not intercept every tool call, manipulate live model requests or change Codex settings. Use the explicit command when you need to be certain it ran. The instruction itself adds a small amount of context.

To remove the instruction, run `codex-sift disable` from the same checkout. This removes only the original managed block. If you edited the block, Sift asks you to review it manually. When the managed block was the entire file, disable leaves an empty file so it never removes a pre-existing AGENTS.md.

## Keep terminal output out of the conversation

```sh
codex-sift run -- npm test
codex-sift run --limit 1400 -- go test -v ./...
codex-sift filter < build.log
```

Sift waits for the command to finish. It combines stdout and stderr, returns the child's exit status, and leaves short output intact. For long logs it prioritizes failure messages, source locations, nearby context and summaries, with a 2,400-byte preview budget by default. It can also fold a repetitive block of passing checks before that limit. The number of pass lines is a heuristic. The command's exit status and actual test summary are the authoritative signals.

Use the 12-character ID from the preview to inspect lines without running the program again. Replace the example ID below.

```sh
codex-sift show a1b2c3d4e5f6 --lines 42:55
codex-sift show a1b2c3d4e5f6 --find "expected" -C 3
codex-sift show a1b2c3d4e5f6 --raw > original.log
```

Search uses a case-insensitive literal substring. With `-C 1` through `-C 20`, a marker identifies matching lines and overlapping ranges are merged. A lookup has its own byte budget. Use `--limit 6000` to see more. Long context lines can be shortened.

Use this for **noninteractive diagnostics**. Skip it for servers, password prompts, programs needing a terminal, binaries, or pipelines that require exact stdout. No shell is added. Run arguments are passed directly to the program. The filter reads stdin and cannot report an upstream process's exit status. When output is ambiguous, use the full log. Preview lines may be cropped or omitted. For individual lines above 128 KiB, preview and search sample the two ends. Use `--raw` for the complete bytes.

## Read the local report

```sh
codex-sift status
codex-sift status --json
codex-sift report --open
```

- **Latest request input** shows the input tokens of the last recorded model request. A single user prompt can cause many requests. The session totals include repeated input.
- **Cache reuse** is the cached share of input across the most recent ten requests or fewer. Cached input is already included in input. Reasoning is already included in output. A high cache hit rate can make staying in a conversation efficient.
- **Peak fresh input** jumps to the largest single request after subtracting cached input. Hover or use the arrow keys to inspect the series.
- **Command output kept local** compares bytes captured by Sift with bytes in its previews across this project. It excludes instruction overhead, subsequent lookups and downstream Codex truncation. These counts do not establish billing, quota consumption or total session savings.

Sift looks for local rollout files under `$CODEX_HOME/sessions` or `~/.codex/sessions`. It prefers `CODEX_THREAD_ID` in the current checkout and otherwise uses the most recently modified matching session. To choose a particular thread, pass `--session` with a unique ID prefix of at least six characters. Sift reads local session metadata and token counters. It does not export chat messages or tool results into the dashboard. Rollout formats can change, and cloud-only or ephemeral sessions may lack local data.

## Start a fresh thread deliberately

Ask Codex to save a Sift handoff before changing tasks. You can also write one yourself.

```sh
codex-sift handoff --goal "Keep retry limits configurable" \
  --done "The zero-retry regression passes" --file "src/settings.js" \
  --keep "Support existing config files" --next "Check missing and null values"
codex-sift report --open
```

Review the handoff in the dashboard before copying it into a new chat in the same project. Alternatively, ask the new chat to run `codex-sift handoff` and read its output. The note is explicit and capped at 4,096 bytes. Only the latest note is retained. It does not include a chat transcript or automatically change threads. A handoff can lose context, so save constraints, failed attempts and the next verification step. Keep the original conversation available.

## Privacy and cleanup

Sift stores files outside the checkout under `${XDG_STATE_HOME:-~/.local/state}/codex-sift/<project-key>/`. The key derives from the absolute Git checkout path or, outside Git, the current directory.

| Local data | Retention |
|---|---|
| Raw logs for shortened outputs | Pruned on subsequent captures or reads after 24 hours, 50 logs or approximately 64 MiB. The newest unexpired log may exceed the size cap. Run `clean` to remove saved logs now. |
| Command ledger | Local byte counts, timestamps, exit status, duration and hashes. No command arguments or log bodies. Repeat detection searches the latest 256 KiB. Usage totals include the entire ledger. |
| Live monitor | The watcher parses local events, including command results, in memory. It replaces a private `live.js` file with counters, chart values, model and effort, local turn ID, timestamps and labels. The last reading remains after exit. |
| Optional in-app panel | Only the panel option opens a server. It binds to `127.0.0.1` on a temporary port and serves the HUD and current readings only. The temporary link in `panel.url` grants local access while the watcher runs. Keep it private. The panel excludes prompts, file paths, raw logs, handoffs and thread IDs. |
| Model history | Rebuilt on demand from local Codex rollout files. The private report includes model names, effort, timestamps, hashed identifiers, activity, counts and ratings. No prompt text or raw command output is added to history. Optional user labels live in `ratings/` until cleared. Removing a rollout removes its turn from the next report. |
| Handoff and report | Local files until replaced or deleted. `handoff --clear` removes the note and refreshes an existing report. |

For a one-off preview, use `run --no-store -- …` or `filter --no-store`. This skips project storage and counters. The operating system can still buffer the preview input in a temporary file. A terminated command can leave an unfinished capture in project storage in the default mode. On macOS and Linux, later captures, reads and `clean` remove abandoned files after the process releases its lock. Legacy capture files without locks are left alone until they age past the retention window.

Raw logs can contain secrets. Do not wrap secret-printing commands. Do not put secrets in a handoff, which is stored in plaintext, included in your local dashboard and may appear in shell history. On POSIX systems, Sift creates the project state directory with mode 0700 and private files with mode 0600. Review any material before sharing it. The report is private.

## Uninstall and local data

1. Stop Sift Live and terminal watchers. If you opted into project instructions, run `codex-sift disable` in each checkout. Review the diff.
2. Run `codex-sift clean` per checkout to discard stored logs. Run `codex-sift handoff --clear` if you want to remove the saved note. The command ledger, reports, ratings and last monitor reading can remain. To identify a project's state directory, use `codex-sift report` and inspect the printed file path. This regenerates the report. Review and back up any needed data before removing that specific project directory. Codex session files are separate.
3. For a source-only trial, discard the clone when you are done. With `build.py --install`, remove your installed `~/.local/bin/codex-sift` file. For an isolated wheel installation, use the same package manager and environment you installed with, for example `python3 -m pip uninstall codex-sift`.
4. On macOS, remove the optional Sift Live app from your user Applications folder and revoke any access you granted it in System Settings.
