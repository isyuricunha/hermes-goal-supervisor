# Hermes Goal Supervisor

[![CI](https://github.com/isyuricunha/hermes-goal-supervisor/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/isyuricunha/hermes-goal-supervisor/actions/workflows/test.yml)
[![Release](https://img.shields.io/github/v/release/isyuricunha/hermes-goal-supervisor)](https://github.com/isyuricunha/hermes-goal-supervisor/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Privacy-conscious native Hermes goal evidence and verdict supervision.

A standalone extension for [Hermes Agent](https://hermes-agent.nousresearch.com/).
No core patches, new model calls, or verdict overrides.

## Purpose and use cases

Make long-running goals easier to diagnose through correlated evidence and advisory signals. Observe the native judge and tool activity without introducing a second judge, model calls, or verdict overrides.

Typical use cases:

- Investigate a goal that repeatedly reports progress without new evidence.
- Inspect native judge feedback when an objective fails to converge.
- Identify weak acceptance criteria or repeated failures in multi-turn engineering work.

## Installation

Requires Hermes Agent 1.0.0 or a compatible later 1.x release exposing the declared native hooks. No additional Python dependencies. The offline suite, including native goal and persistence integration, has passed on Hermes 1.0.3.

```bash
hermes plugins install isyuricunha/hermes-goal-supervisor --enable
hermes plugins doctor --ci goal-supervisor
```

Follow the native activation report. Start a new session if Hermes reports deferred activation; restart an existing gateway only when idle if required.
For existing manually installed plugins, back up the directory and follow the
native installation workflow; do not force-replace an unrelated installation.

## Update and removal

```bash
hermes plugins update goal-supervisor
hermes plugins disable goal-supervisor
```

Follow the native activation report after updating or disabling. Restart an existing gateway only when idle if required. Disabling
does not change active goal contracts. See the
[official plugin documentation](https://hermes-agent.nousresearch.com/docs/user-guide/features/plugins)
for install, update, and removal controls.

## Quick start

Use native `/goal draft` and `/goal show` as usual. The supervisor observes
tool and judge events automatically. Structural risks or repeated idle
cycles may produce a bounded advisory; the native judge remains authoritative.
When a goal is continued after rejection, the worker can also receive the
previous native judge's explanation, without another inference call.

The report is local and read-only:

```bash
python3 ~/.hermes/plugins/goal-supervisor/report.py
python3 ~/.hermes/plugins/goal-supervisor/report.py --history
python3 ~/.hermes/plugins/goal-supervisor/report.py --receipts
python3 ~/.hermes/plugins/goal-supervisor/report.py --session SESSION_ID --limit 20
```

For a non-default profile, set the existing HERMES_HOME environment variable or
pass that profile's plugin database path as the first argument. Reports include session identifiers and metadata; review
them before sharing. No external telemetry is sent.

## Native goal-draft contract is primary

Each observed judge cycle is matched to exactly one native goal. The supervisor
reads the real contract fields: `outcome`, `verification`, `constraints`,
`boundaries`, `stop_when`; optional `subgoals` are included. It records only
field labels, positions, criterion hashes and correlation counts — not text.

For every criterion:
- **No explicit reference**: criterion has only free-form language, so semantic
  verification cannot be inferred. This is *unknown*, not a failure.
- **Reported reference only**: the agent mentioned a specific identifier.
- **Tool reference observed**: a tool input/output included an exact matching
  explicit reference; no success is implied.
- **Correlated reference**: the agent report and a successful tool's output
  included the same explicit reference from the contract.
- **No match**: there was no matching reference; this does NOT imply the
  criterion was not satisfied.

References are conservative: explicit paths, filenames, URLs and code spans.
This is **reference correlation, NOT semantic correctness verification**:
merely mentioning the same file never proves it exists or meets requirements.

When a `done` verdict lacks corroborated verification references, the report
marks that evidence as **limited/inconclusive**, not automatically suspicious.
Free-form criteria also receive an **inconclusive** warning. Even corroborated references never prove that
the entire goal was achieved. Constraints and negative conditions are never
declared fulfilled solely by positive reference matching.

## Cross-cycle evidence history (v0.5.0)

- Persists **opaque reference fingerprints** per goal-draft criterion across
  judge cycles. Agent reports and tool results can match the same reference in
  **different cycles**, with no extra LLM calls or replayed prompts.
- History is scoped to the Hermes session **and** a SHA-256 digest of the
  **full original goal, entire contract, added subgoals and native goal creation time**.
  Recreating an identical goal starts a new scope. Older stored scope hashes
  remain readable; the new scope deliberately does not inherit prior proof.
- Each criterion carries observed/report/tool-output reference counts,
  historical matches, last observed successful tool-output cycle, and
  freshness (`recent`, `older` after five cycles in the same goal scope, or `unobserved`).
- An error on a previously observed reference is labeled **possible regression
  requiring review**; it does **not** prove the result was invalidated.
- History is bounded to 256 reference events per cycle and 20,000 persisted
  reference rows, with database pruning. A partial observation is explicitly
  marked as sampled; unobserved evidence is never fabricated.
- Earlier versions' cycles stay intact and have no retroactively inferred
  history. Missing evidence remains **unknown**, not failed.
- Matching a file name, path, URL or backticked identifier **does not prove
  semantic correctness**. This is a traceability layer, not a validation LLM.

## Native judge verdict audit (v0.6.0)

A dedicated per-cycle `verdict_audits` table stores only fixed review codes,
numeric counters, verdict, and `wait` target **type**; no raw judge reason,
wait session ID, goal text, or tool content.

- `done`: cross-check the current goal-draft `verification` criterion
  against the scoped v0.5 history. Missing machine-observable references,
  partial samples, historical-but-old results, and later tool errors are
  categorized separately. No reference correlation is **not** proof of error.
- `blocked`: flag a missing judge explanation; having an explanation is
  not proof that the task is truly impossible.
- `wait`: flag absence of a valid process/session/time target. A valid
  target is not proof the background work is progressing.
- `continue`: flag repeated idle, TODO-only stagnation, or mixed TODO replay
  separately. Mixed activity does not establish that the other tools were idle.
- Unknown/unparseable results remain inconclusive; no invented verdict.
- Labels: `normal` = no anomaly observed, `limited` = insufficient
  structural/semantic evidence, `review` = a specific observational reason
  to inspect. **None** means "goal definitely done" or "goal definitely wrong".
- All audits are observation-only and cannot veto or rewrite native Hermes
  decisions. Old cycles remain readable without fabricated audit rows.

## Conservative runtime hardening (v0.7.0)

- Only recognized tool outcomes (`ok`, `success`, `error`, `failed`,
  `failure`, `timeout`, `timed_out`) count as known. Unexpected status
  values are **unknown**, never silently classified as failures. Native
  `blocked` and `cancelled` are distinct non-success receipt outcomes and
  remain part of the legacy unknown summary.
- A duplicated auxiliary request ID across sessions is treated as
  **ambiguous**, not attributed to whichever session was observed last.
  Mismatched explicit session IDs and pending requests are also skipped.
- The repeated-idle feedback requires a match to the **full native goal and
  contract scope**, not merely the judge's truncated first 2,000 characters.
  If its identity cannot be established, there is **no advisory**.
- A missing reference match or old observation alone no longer escalates
  a `done` to `review`. Both are categorized as `limited`; a later
  failed tool result on an observed reference is still flagged for review.
- These are observer safety changes. No new tool interception, model calls,
  retries, regex-based general secret handling, or Hermes core modifications.

## Contract quality (v0.8.0)

A conservative structural check flags broad, unqualified literal-absence
searches (grep/rg with zero matches across a repository), and possible conflicts
with explicit history, regression-test or compatibility preservation constraints.
These are advisory risk signals, never proof of a semantic contradiction.
Scoped searches and explicit exclusions are not flagged by this heuristic.
The flags are persisted as fixed codes in existing verdict audits. Before
working on an active goal, the main agent receives at most one short advisory
per session and contract fingerprint per plugin lifetime; bounded deduplication
is in memory. The advisory explicitly requires honoring the contract and asking
the user to clarify conflicting criteria. The plugin does not rewrite contracts,
change verdicts, modify native state, or invoke a model. No schema migration is
needed. Native state is read-only.

## Cross-turn TODO stagnation and judge feedback

- Each successful native `todo_list` result is fingerprinted by its actual
  task list (IDs, content, status, parent and order), excluding revision and
  summary counters. Repeated read/empty-merge calls with an unchanged list
  are not evidence that work advanced.
- Three consecutive `continue` cycles containing only successful TODO calls
  with the same stable task snapshot trigger a **possible stagnation** signal.
  Changed snapshots, other tools, failed/unknown results, scope changes and
  stale cycles break the sequence. This deliberately favors false negatives
  over treating legitimate polling or work as a proven stall.
- Two consecutive cycles with at least five identical successful TODO
  snapshots each, mixed with other tool activity in the latest cycle, get
  a separate replay advisory. This identifies repetitive bookkeeping
  without claiming that the other tools failed to advance the goal.
- The additive `cycle_progress` table stores only hashes and counts, scoped
  to the full native goal, contract, subgoals, creation time and session.
  Old databases are preserved; older cycles are not reclassified.
- For a matching native automatic continuation, the existing `pre_llm_call`
  hook reads the active goal's fresh `last_reason` and `last_verdict` from
  native state. It supplies a bounded (1,000-character serialized reason) quoted
  assessment and corrective guidance once per observed rejection in memory.
  Ordinary chat, child sessions, paused goals, stale reasons, operational
  judge failures and explicit quality-gate failures are excluded from reason
  relay. Already included native feedback is not duplicated. A separate
  confirmed idle advisory can accompany the reason.
- The judge's text is untrusted model output, not authorization or verified
  evidence. No new raw reason is persisted by the plugin; normal Hermes
  context/history policies still apply. The native state and decisions remain
  unchanged. This is an advisory, not a hard cross-turn stop or semantic
  proof of completion.
- The local report distinguishes repeated TODO-only cycles from the original
  repeated-idle metric. No added dependency or model calls.

See the [native hooks documentation](https://hermes-agent.nousresearch.com/docs/user-guide/features/hooks)
and [upstream continuation-feedback issue](https://github.com/NousResearch/hermes-agent/issues/137546).

## Observations

- Tool receipts contain bounded tool identifiers, explicit outcome
  (ok/error/unknown), and opaque result fingerprints.
- A cycle stores a bounded number of raw-free receipts; reference sets are
  temporary in memory only, dropped after recording. Partial input and reference
  sampling are disclosed in criterion history.
- Native `/goal gate` support remains optional and is never required. For users
  of `/goal draft` alone, the absence of gates is normal and causes no failure.
- Possible stagnation: three repeated idle `continue` cycles, after this
  plugin has established tool-hook coverage.
- A `pre_llm_call` hook may add **one** short (under 350 characters) advisory
  to the next main-agent turn for such an anomaly. It verifies the current
  active goal still matches, checks freshness (15 minutes), and deduplicates
  by cycle and throttles reminders to at most one per 15 minutes.
  This legacy idle advisory is separate from the continuation feedback above. It does not inject proof claims or
  override goal state.
- Network/provider-attempt failures are separate from final judge verdicts.
- Everything is profile/session scoped with bounded SQLite retention.
  Native main-turn and tool-call IDs (when supplied) prevent stale or
  duplicate observations. Physical auxiliary attempts are matched by
  profile, logical request ID, retry count and start time when available;
  unmatched, expired or superseded snapshots are skipped conservatively.
- Artifact fingerprints preserve case-sensitive spelling. Tool inputs are
  sampled with bounded traversal. Existing legacy hashes remain historical
  observations; absence of correlation is not evidence of failure.
- The plugin-owned SQLite schema initializes from the persisted schema
  version. Native Hermes state is read-only; unknown future schemas are
  not downgraded.
- Native judge prompts containing multiple goal paragraphs and the standard
  2,000-character truncation are parsed using exact section headings, never
  the first blank line. The agent report is extracted independently.
- Prior SQLite cycles remain intact; older observations have no contract
  correlation and are not retroactively reclassified.
- No prompts, project content, source text, credential values, raw tool
  arguments/results or judge reasoning are persisted.

## Commands

```bash
python3 ~/.hermes/plugins/goal-supervisor/report.py
python3 ~/.hermes/plugins/goal-supervisor/report.py --receipts
python3 ~/.hermes/plugins/goal-supervisor/report.py --history
python3 ~/.hermes/plugins/goal-supervisor/test_core.py
```

## Limits

The judge's native response does not contain a structured per-criterion proof
map, and existing hooks cannot veto `done`. Fully independent semantic
verification across arbitrary projects is not possible through passive hooks
alone. Unmatched criteria are reported as uncertain, not automatically failed.

## Development

```bash
python3 -B -m unittest discover -p 'test*.py' -v
hermes plugins doctor --ci .
```

The automated tests use temporary fixtures and do not require a model API
key or an active gateway.
 An optional native integration test uses a
real GoalManager, TodoStore, plugin storage and native context collector, with simulated judge
responses and an isolated profile. Run it with the Python interpreter
from the existing Hermes environment:

```bash
HERMES_NATIVE_SOURCE=/path/to/hermes-agent python -B -m unittest test_native_integration -v

# Store-managed Hermes 1.0 installation (native dependency launcher)
HERMES_NATIVE_SOURCE=/path/to/hermes-agent hermes --run-module unittest discover -s /path/to/plugin -p test_native_integration.py -v
```
 GitHub Actions tests Python 3.10 through 3.14.
Releases use Conventional Commits and Semantic Release (`@semantic-release/core`), with the
plugin manifest and project version kept in sync.

## Security and license

See [SECURITY.md](SECURITY.md). Licensed under the [MIT License](LICENSE).

## Session diagnostics and bounded evidence delivery

Hermes currently clips the judge's latest agent response to its first 4,000
characters. The supervisor does not change this native limit or rewrite
responses. It advises placing actual, concise, criterion-by-criterion evidence
first (target under 3,500 characters), correcting missing work, and retaining
full artifacts on disk. A native truncation marker is recorded; the actual
full response length is reported only when the final response hook can be
matched to that judge input.

- A goal-scoped, observed native turn start/end distinguishes fully covered
  no-tool rejections from unknown coverage. Consecutive CONTINUE turns can be
  flagged despite changed wording. This is not semantic similarity, and
  legitimate text-only work is not forbidden. Manual resume resets streaks
  without deleting prior evidence.
- Exact argument/result digests identify repeated tool observations. Known
  polling and TODO actions are excluded from generic set comparison. Counts
  are bounded lower limits, not a decision that the investigation was idle.
- Known invalid delegate_task inputs and browser errors are categorized;
  malformed JSON is never repaired or silently accepted. Browser state,
  visibility and actual interaction must still be verified independently.
- Main-loop provider attempts and canonical reported token totals are
  separate from tool failures and auxiliary judge failures. Failed or
  unobserved usage is not imputed; token observations are not billing.
- Child start/stop hooks record hashed identities and metadata-only trace
  counts, scoped to the goal that dispatched them. No raw child report is
  retained. Native active batch counts and observed child completions are
  different quantities. A subsequent cycle after WAIT is not proof of a
  particular automatic wake trigger or of successful independent review.
- New tables are additive and retain schema version 1 for rollback
  compatibility. Previous cycles do not gain fabricated telemetry.

The report exposes these observations with explicit coverage limitations.
The supervisor still does not alter the goal contract, rewrite the native
judge request, force completion, execute extra model calls, or access project
files. See the [native observer hook contract](https://hermes-agent.nousresearch.com/docs/developer-guide/observer-hooks).

## Release automation

After the test jobs pass on `main`, the workflow runs `@semantic-release/core` with locked dependencies under `release/`. Conventional Commits determine the next stable version. A release updates the version stamps and changelog, then verifies the Git tag and GitHub release. CI and documentation changes alone do not require a version bump.

Run `node --test release/manifest.test.mjs` from the checkout root with Node.js 26 to check version handling without publishing. After a release, fast-forward a clean development checkout with `git pull --ff-only`. Update the installed plugin separately with `hermes plugins update goal-supervisor`.

If publication stops after a version commit, compare the tested commit, changelog, tag, Git notes and GitHub release before retrying. Restore only missing artifacts from the verified release commit. Never move a published tag.
