# Dynamic Review Report

## Review Target

- **Branch**: `feature/nam-anagram-tone-pipeline` (23 commits ahead of `main`), 68 files, about 14.9k insertions, merge-base `d15649a`.
- **Content**: Phase 1 of the NAM A2 quality evaluation and tone map/recommendation engine.
  - Python package `src/nam_map`: nam_file, runner, stimuli, dsp, gate0, qtech, defects, features, matching, archetypes, recommend, verify, render, store, t3k, web, cli, report, split, pipeline, listening, measure, models.
  - A `tests/` suite, `scripts/spike_a2.py`, `scripts/smoke_m7.py`, the skill `.claude/skills/nam-map/SKILL.md`, `reports/2026-11-28_phase1-measurement.md`, `pyproject.toml`, `uv.lock`, and spec/research/plan docs.
- **Plan/spec**: `.omc/plans/2026-11-27_s1_nam-anagram-tone-pipeline-plan.md` v3 (ralplan consensus, Architect and Critic both APPROVE). The goal is a NAM A2 profile quality evaluator (Gate 0 amp-vs-cab check, Q_tech score) plus a tone map/recommender. It is delivered as an argparse CLI `nam-map`, a Claude skill, a stdlib `http.server` local UI, and per-content-hash JSON/NPZ storage. Milestones are M0 to M7 under TDD.
- **Blind reviewer's inferred intent** (from code alone, plan hidden): a local Python CLI and web tool that measures NAM A2 (SlimmableContainer) amp profiles with synthetic stimuli. It runs a Gate 0 cabinet-leak classifier and a Q_tech technical-quality score, extracts tone features, and recommends profiles per guitar-tone archetype. It also has a TONE3000 download client behind an approval gate, human-listening verification flows (blind trials, Spearman, Gate 0 decisions) and an aggregate-only measurement report.
  - **Match with the stated plan**: YES. The inferred intent matches the stated plan in every major element (Gate 0, Q_tech, features/archetypes/recommendation, TONE3000 client with approval gate, listening verification, aggregate-only report). The blind reviewer found no scope divergence. The divergences it did find are implementation-level (see BL-2, BL-3 and the CQ-9 storage location).

## Executive Summary

The branch covers the plan's M0-M7 scope with a large test suite. Verification found no Critical issues, and no finding was refuted. The two High findings are performance problems, not correctness problems: `list_profiles` re-reads and re-hashes the whole 428-file library on every call (CQ-5), and `recommend()` refits the library and reruns leave-one-out delta-EQ fitting on every call (PERF-2, confidence-capped because it was verified statically only).

The main risks are robustness and honesty of the derived evidence:
- **Silent staleness**: the cache key is a hand-bumped `ENGINE_VERSION` (CQ-2) and `input_fingerprint` is never checked on read (CQ-3).
- **Report rows**: several report rows are hard-coded PASS (CQ-6), and the aggregate-only guarantee is shallow (REP-1).
- **Concurrency and I/O**: unlocked read-modify-write state under a threaded server (CQ-4), an unhandled worker crash in `evaluate_batch` (RUN-1), and TONE3000 transport errors that abort a download run (T3K-1).

There are 20 Medium and 26 Low findings in total. Most are fixable in small to medium effort without touching the engine's numerics.

## Requirement Verification

Statuses are derived from the findings (no finding description begins with an "[Rn]" id, so each status is inferred from the finding's subject matter). ✅ means supporting code with no negative finding. Static review did not run the test suite, so R1 rests on the absence of a negative finding.

| ID | Requirement | Source | Status | Findings |
|----|-------------|--------|--------|----------|
| R1 | Merge bar 1: `uv run pytest` passes in full and `uv run ruff check` and `uv run ruff format --check` pass. | provided | ✅ FULFILLED (not executed by review; ruff/pytest config is minimal) | TEST-15 (minor note) |
| R2 | Tests use no network: conftest.py blocks `socket.socket.connect`; TONE3000 is tested only via `httpx.MockTransport` mirroring real failure semantics. | provided | ⚠️ PARTIAL (guard leaves DNS/UDP open, permanent global patch; t3k test gaps) | TEST-15, TEST-12 |
| R3 | Report contains all 16 acceptance rows, each with exactly one status; rows 2, 3, 5, 6, 7, 10, 13, 16 are unverified (user needed) with partial evidence below. | provided | ⚠️ PARTIAL (rows present, but several statuses hard-coded rather than evidence-derived) | CQ-6 |
| R4 | Committed files contain only aggregates; report generator emits only a field whitelist, a test verifies this; `*.nam`, `*.wav`, `local/` never committed. | provided | ⚠️ PARTIAL (whitelist is top-level and assert-based; free text and per-model min/max can leak at small n) | REP-1, CQ-6 |
| R5 | Input admission (nam_file.py): failed/excluded rules, gear_type handling, sha256 profile ID, group key with fallback. | provided | ⚠️ PARTIAL (batch can abort on RecursionError/OSError instead of failed(reason)) | SEC-3, RUN-1 |
| R6 | Runner: `init_from_nam(sub['model'])`, 48 kHz float32 full-sequence inference under `no_grad`, `set_num_threads(1)` per worker, both submodels measured, ranking at max_value=1.0. | provided | ✅ FULFILLED (operational robustness issues tracked under R5/R27) | PERF-9 (note only) |
| R7 | Stimuli: deterministic seed-fixed synthesis of S1, S2, S3 and feature stimuli; fixtures synthesized in code. | provided | ✅ FULFILLED | BP-15 (note only: writable cached arrays) |
| R8 | DSP: ERB 32 bands, slope, real cepstrum, pyloudnorm; IR band weights and loudness gain from the three 82871 IRs; error if IRs missing. | provided | ⚠️ PARTIAL (ERB band power silently crops IRs longer than nfft) | BL-10 |
| R9 | Gate 0 signal measurement and layered verdict; needs_review excluded from scoring, ranking and map. | provided | ✅ FULFILLED | none |
| R10 | Deterministic tone-group hash split fixed before tuning; same group same side; <20 raises; rule locked by test; split list written only under local/; report states counts. | provided | ⚠️ PARTIAL (split list not persisted; locking test re-implements the formula) | TEST-1, TEST-2 |
| R11 | Gate 0 calibration on tuning set only; real+synthetic positives; grid search; output to local/calibration/gate0.json. | provided | ✅ FULFILLED (performance note only) | PERF-8 (note only) |
| R12 | Gate 0 one-shot scoring with consumed.json ledger; report numbers only from consumed.json records. | provided | ⚠️ PARTIAL (ledger written non-atomically; a crash corrupts it and later reads raise) | STATE-1 |
| R13 | Q_tech: loudness gain, ASR/R_ring/D_dyn, sigmoid calibration, weighted geometric mean, no E_meta, both submodels, rank at 1.0. | provided | ⚠️ PARTIAL (tail_dropout_ratio inf/NaN in initial window; degenerate-output boundaries untested; calibration inputs not freshness-checked) | BL-6, TEST-18, CQ-3 |
| R14 | Calibration ordering and inputs; judgments/sigma/Q_tech/ranks recomputed on read; cache holds only raw measurements keyed by hash and engine version. | provided | ⚠️ PARTIAL (cache key only a hand-bumped constant; input_fingerprint unused; repeated recomputation per request) | CQ-2, CQ-3, PERF-3 |
| R15 | Defect injection: three independent output-stage transforms, constants fixed in code, 9 variants per profile. | provided | ✅ FULFILLED (defects cache shares the CQ-2 key weakness) | CQ-2 (note only) |
| R16 | Defect regression acceptance: strict Q_tech(variant) < Q_tech(original) >= 95%, sigma-floor original counts as failure; neutralization/isolation tests. | provided | ⚠️ PARTIAL (compares log_q, floor rule not implemented, deviation unrecorded; neutralization test weak) | CQ-7, TEST-13 |
| R17 | Features: 96D vector and 72D baseline, z-scored against the library; finite with zero harmonics. | provided | ⚠️ PARTIAL (Space z-score contract mismatch for zero-std columns) | PERF-2 |
| R18 | Matching: mu_r, per-block Ledoit-Wolf, weighted Omega_lin, D combination, baseline Euclidean, decomposition output. | provided | ✅ FULFILLED (refit-per-call cost tracked separately) | PERF-2 (note only) |
| R19 | Delta EQ: 4 peaking biquad bands, +/-4.5 dB bound, `least_squares` on d_post objective, tests for known EQ. | provided | ✅ FULFILLED | none |
| R20 | Archetypes and recommendation: 6 seeds, candidate pool, top 5 by distance only, GoldenRequired with exit code 3. | provided | ✅ FULFILLED | none |
| R21 | Hidden-golden verification: leave-one-out, <10 trials undeterminable, proxy measurement labelled. | provided | ⚠️ PARTIAL (no falsifiable miss/9-trial/zero-trial tests; whole LOO rerun on every recommend) | TEST-3, PERF-2 |
| R22 | Blind trials and listening: 10 trials, 7/10 boundary, Q_tech listening sample, Spearman, recommendation pass rule. | provided | ⚠️ PARTIAL (stale blind grade can yield PASSED; optional gain metadata blocks blind-make; boundary tests thin) | BL-2, BL-7, TEST-3 |
| R23 | Render and local UI: render pipeline and cache key, 127.0.0.1 only, pages, Gate 0 decisions saved to labels.json, all playback via render.py. | provided | ⚠️ PARTIAL (Gate 0 decisions in listening.json, not labels.json; unlocked shared state; recommendation page does not show reference golden / methods side by side; input-handling and header gaps) | CQ-9, CQ-4, UI-1, CQ-11, SEC-4, PERF-7 |
| R24 | TONE3000 client: OAuth2 PKCE, token 0600, search params, approval gate, rate limiter, 429/401/403 semantics, no URL storage. | provided | ⚠️ PARTIAL (transport errors abort download; token host match lacks scheme/port check; approval procedural only; login has no timeout; URL stripping by key suffix; test gaps) | T3K-1, SEC-1, SEC-2, SEC-8, SEC-10, TEST-12 |
| R25 | CLI and skill: argparse subcommands, skill content, import allow-list test, dependency list. | provided | ⚠️ PARTIAL (approve takes `--candidates` not positional; paths ignore `--root`; several subcommands untested; skill not checked against code; label target unvalidated) | CQ-8, CLI-1, TEST-17 |
| R26 | Milestones M0-M7 delivered under TDD with commits per milestone; smoke run on a temp state dir. | provided | ⚠️ PARTIAL (smoke script isolates only the state dir and overwrites real calibration/eval/defects data; untested CLI paths; heartbeat untested) | BL-3, CQ-8, TEST-16 |
| R27 | Fail-fast, no silent substitution; record reasons; do not claim user-dependent items as passed. | provided | ⚠️ PARTIAL (hard-coded PASS rows, unchecked calibration freshness, assert-based invariants, silent IR crop) | CQ-6, CQ-3, CQ-14, BL-10 |

## Findings by Priority

### Critical (P0 — fix immediately)

No findings.

### High (P1 — before next release)

#### CQ-5 — list_profiles re-reads, hashes and parses the whole .nam library on every call
- **Dimensions**: Code Quality, Performance & Scalability, Framework & Language Best Practices, Independent (blind), Testing
- **Location**: `src/nam_map/pipeline.py:148-173`
- **Description**: Every page, audio request, CLI command and render call runs `read_nam` over all 428 files (read, sha256, `json.loads`). Metadata is parsed again by `proxy_groups`/`blind_make`, and render recomputes `profile_id` on cache hits. No test or measurement covers scale.
- **Recommendation**: Index by (path, mtime, size) or cache the profile catalog with metadata in `Profile`; resolve audio by id without a scan; keep metadata; add a scale/perf test.
- **Verification**: verified, confidence 1.0 (3 votes, 0 refutes).

#### PERF-2 — recommend() refits library and reruns leave-one-out hidden-golden with delta-EQ fits every call
- **Dimensions**: Performance & Scalability, Code Quality
- **Location**: `src/nam_map/recommend.py:46-55, 80-108, 111-138`; `matching.py:148-163, 165-198`
- **Description**: Each `recommend` call rebuilds the `Library` and recomputes `hidden_golden` (`least_squares` per candidate) just for verification status, with a weak early-exit bound. The `Space` z-score contract also mismatches for zero-std columns.
- **Recommendation**: Cache the library and hidden-golden result keyed on inputs; tighten the lower bound; set z=0 for zero-std columns or fix the docstring.
- **Verification**: verified, confidence 0.5 (3 votes, 0 refutes).
- **⚠ UNVERIFIED — requires execution**: static-only verification; confirming this requires running a build/test/command, so confidence is capped.

### Medium (P2 — next sprint)

#### RUN-1 — Worker crash (BrokenProcessPool) aborts batch; whole library held in memory
- **Dimensions**: Architecture & Design, Code Quality, Framework & Language Best Practices, Testing, Performance & Scalability, Independent (blind)
- **Location**: `src/nam_map/runner.py:58-111`
- **Description**: `fut.result()` is outside any try, so an OOM-killed or segfaulted spawn worker raises `BrokenProcessPool` and aborts `evaluate_batch` instead of recording failed(reason) per R5. The parent also keeps every parsed `NamFile` in memory, pickles IRs per task, and uses 12 workers with no memory cap on a 15 GB box. Untested.
- **Recommendation**: Catch `BrokenProcessPool`, attribute failure to files and rebuild the pool to continue; add a test with a dying worker; cap workers by memory, parse lazily in workers, pass IRs via initializer; also handle `OSError` from `read_bytes`.
- **Verification**: unverified (medium/low severity — reported without adversarial verification). Merged ids: RUN-1, CQ-1, BP-7, TEST-6, PERF-5, BL-12.

#### CQ-2 — Result cache keyed only by hand-bumped ENGINE_VERSION
- **Dimensions**: Code Quality, Performance & Scalability, Independent (blind)
- **Location**: `src/nam_map/store.py:14, 66-69`
- **Description**: Cached raw measurements and defect results are keyed by profile hash and literal `ENGINE_VERSION='1'`. Changes to stimuli, dsp, qtech, features, defect constants, or reference IRs (`loudness_gain_db`) do not invalidate them, so stale numbers are used silently. `has_result` also raises `KeyError` on a missing `engine_version`.
- **Recommendation**: Derive the cache key from a hash of measurement code/constants and reference IR contents; make `has_result` tolerant of a missing key; apply the same to the defects cache.
- **Verification**: unverified (medium/low severity). Merged ids: CQ-2, PERF-4, BL-11.

#### CQ-3 — Calibration freshness not enforced (input_fingerprint unused)
- **Dimensions**: Code Quality, Architecture & Design
- **Location**: `src/nam_map/pipeline.py:325-357`
- **Description**: Only the Gate 0 threshold fingerprint is compared for Q_tech calibration; `input_fingerprint` is stored but never read. New Gate 0 decisions, relabels or library changes silently leave thresholds and sigmoid parameters stale.
- **Recommendation**: Compare `input_fingerprint` on read and fail or warn on mismatch, forcing recalibration.
- **Verification**: unverified (medium/low severity). Merged ids: CQ-3, CAL-1.

#### CQ-4 — Unlocked read-modify-write shared state under ThreadingHTTPServer; GET /audio mutates state
- **Dimensions**: Code Quality, Architecture & Design, Security, Performance & Scalability, Testing, Framework & Language Best Practices, Independent (blind)
- **Location**: `src/nam_map/listening.py:215-224`
- **Description**: `append_listening`, `blind_answer`, `archetypes._replace`, `decide_gate0` and render cache writes do unserialized read-modify-write with a threaded server. Every audio GET appends a play record, so concurrent requests lose gate0_decision/blind_grade records, inflate and grow `listening.json`, and concurrent renders can write the same WAV. The listening log is also an untyped event log read by four modules.
- **Recommendation**: Add a lock (or file lock/compare-and-swap) around state mutations; do not log plays on GET (or dedupe/separate the log); atomic render writes with a per-key lock; type the listening records with a schema; add concurrency tests.
- **Verification**: unverified (medium/low severity). Merged ids: CQ-4, ARCH-2, REL-1, SEC-5, SEC-6, PERF-6, TEST-7, BP-3, BL-1.

#### PERF-3 — Scalar reads load whole npz arrays and recompute judgments repeatedly per request
- **Dimensions**: Performance & Scalability, Framework & Language Best Practices
- **Location**: `src/nam_map/store.py:81-93` (callers `pipeline.py:205-206, 201-202, 370`; `report.py:111`; `web.py:56-57`)
- **Description**: `Store.load_result` always materialises S2 arrays; `gate0_judgments`, `qtech_scores` and loaders are called multiple times per page/report with no per-request snapshot, causing GB of throwaway reads.
- **Recommendation**: Add a scalars-only load path (lazy npz); compute judgments once per request/report and pass them through.
- **Verification**: unverified (medium/low severity). Merged ids: PERF-3, BP-1, PERF-11.

#### CQ-6 — Report rows hard-coded PASS instead of evidence-derived
- **Dimensions**: Code Quality, Architecture & Design, Testing, Framework & Language Best Practices, Independent (blind)
- **Location**: `src/nam_map/report.py:280-347`
- **Description**: Rows 4, 8, 9, 11, 14, 15 are constant PASS regardless of data; row 15 embeds a historical claim; row 1 ignores missing counts; row 12 trusts a stale `smoke.json`. Tests cannot detect wrongly passing rows.
- **Recommendation**: Derive each status from recorded evidence (counts, test results, timestamped artifacts) or mark user-dependent/unverified; add tests that force each row to fail.
- **Verification**: unverified (medium/low severity). Merged ids: CQ-6, REP-2, TEST-8, BP-9, BL-5.

#### REP-1 — Report aggregate-only guarantee is shallow, assert-based and leaks free text and extremes
- **Dimensions**: Architecture & Design, Framework & Language Best Practices, Testing, Security
- **Location**: `src/nam_map/report.py:51, 100, 129, 132-134`
- **Description**: The whitelist covers only top-level keys via `assert`; calibration uses a denylist; proxy/smoke/hidden data pass through raw; `excluded_reasons` embeds untrusted file strings; percentiles 0/100 expose per-model min/max with n=16. Tests only check the top level and synthetic data.
- **Recommendation**: Recursive whitelist/schema with explicit exceptions; sanitize reasons to categories; drop min/max for small n; test nested leaks and gitignore.
- **Verification**: unverified (medium/low severity). Merged ids: REP-1, BP-8, TEST-9, SEC-7.

#### STATE-1 — consumed.json (one-shot ledger) written non-atomically; persistence bypasses Store
- **Dimensions**: Architecture & Design, Code Quality, Framework & Language Best Practices, Independent (blind)
- **Location**: `src/nam_map/gate0.py:223-266`
- **Description**: `score_once` uses `write_text`, so a crash corrupts the ledger and `_load_consumed` then raises; other state files (approvals, blind answers, duplicate `qtech.save_calibration`) also bypass `Store`.
- **Recommendation**: Use `write_json_atomic` via `Store` for consumed, rehearsal, approvals and others; remove the duplicate `save_calibration`.
- **Verification**: unverified (medium/low severity). Merged ids: STATE-1, CQ-12, BP-4, BL-9.

#### T3K-1 — TONE3000 transport errors abort download instead of per-item failure
- **Dimensions**: Architecture & Design, Security, Framework & Language Best Practices
- **Location**: `src/nam_map/t3k.py:397-446`
- **Description**: Only `StatusError`/`ResponseError` are caught; httpx timeouts/connect errors propagate as a traceback, remaining tones are skipped, and exception text may leak URLs.
- **Recommendation**: Catch `httpx.TransportError` per item as failed(reason), sanitize messages, map to `T3kError` in cli.
- **Verification**: unverified (medium/low severity). Merged ids: T3K-1, SEC-11, BP-6.

#### CQ-8 — t3k/other CLI differs from plan, ignores --root, and lacks wiring tests
- **Dimensions**: Code Quality, Framework & Language Best Practices, Testing
- **Location**: `src/nam_map/cli.py:192-217, 310-316`
- **Description**: `approve` takes `--candidates` with a default instead of positional; token/download/candidates paths ignore `--root`/`--state-dir`; argparse actions are validated late; many subcommands (t3k, gate0 calibrate/score, qtech, defects, verify blind, serve) have no pytest coverage.
- **Recommendation**: Follow the plan's positional form, thread root/state-dir into t3k paths, validate args in subparsers, add CLI tests for untested commands.
- **Verification**: unverified (medium/low severity). Merged ids: CQ-8, BP-12, BP-13, TEST-5.

#### SEC-1 — TONE3000 client: unvalidated model_url, token over cleartext, no size/Retry-After caps
- **Dimensions**: Security, Independent (blind), Performance & Scalability
- **Location**: `src/nam_map/t3k.py:261-267, 288-296, 401`
- **Description**: Bearer is attached on host match only (no scheme/port check); server-supplied URLs are fetched without an allowlist; bodies are unbounded; Retry-After is uncapped; downloads are sequential and non-idempotent.
- **Recommendation**: Require https and exact host:port for the token; allowlist URLs; cap body size and Retry-After with a heartbeat; skip existing files.
- **Verification**: unverified (medium/low severity). Merged ids: SEC-1, BL-4, PERF-10.

#### SEC-10 — OAuth loopback login has no timeout/filtering and is untested
- **Dimensions**: Security, Testing
- **Location**: `src/nam_map/t3k.py:191-225`
- **Description**: The first request with a code or error ends login, there is no deadline, and the port is fixed; state/error/PKCE paths are untested.
- **Recommendation**: Add a deadline, ignore bad-state requests, test login via an injectable `open_browser`.
- **Verification**: unverified (medium/low severity). Merged ids: SEC-10, TEST-4.

#### SEC-2 — t3k approval gate is procedural only
- **Dimensions**: Security
- **Location**: `src/nam_map/t3k.py:366-379, 418-446` (and `cli.py:192-217`)
- **Description**: `approve` is non-interactive and `approvals.json` is unprotected, so a headless agent can approve and download.
- **Recommendation**: Require interactive TTY confirmation or a user-supplied nonce; refuse download non-interactively.
- **Verification**: unverified (medium/low severity).

#### SEC-3 — Untrusted .nam can crash or exhaust batch (RecursionError, unbounded sizes)
- **Dimensions**: Security
- **Location**: `src/nam_map/nam_file.py:56-70` (`json.loads`); `src/nam_map/runner.py:27-31, 66-80, 97-107`
- **Description**: `read_nam` catches only decode errors; deeply nested JSON raises `RecursionError` in the parent; submodel config is unvalidated; no file size cap.
- **Recommendation**: Catch broad errors in `read_nam`, cap file size and validate config dimensions.
- **Verification**: unverified (medium/low severity).

#### ARCH-1 — pipeline.py and verify.py are catch-all modules
- **Dimensions**: Architecture & Design
- **Location**: `src/nam_map/pipeline.py:1-377`
- **Description**: Five responsibilities in `pipeline` with high fan-in; `verify` is a grab bag.
- **Recommendation**: Split into catalog, gate0 policy, qtech scoring and orchestration modules with narrow interfaces.
- **Verification**: unverified (medium/low severity).

#### BL-2 — Stale blind grade can yield PASSED verdict
- **Dimensions**: Independent (blind)
- **Location**: `src/nam_map/recommend.py:154-172` (also `verify.py:278-290, 317-320`)
- **Description**: `_blind_passes` uses the last grade without checking that it belongs to the current trials/goldens/library.
- **Recommendation**: Bind grades to a trial-set fingerprint and invalidate on change.
- **Verification**: unverified (medium/low severity).

#### BL-3 — smoke_m7.py overwrites real calibration/eval/defects data
- **Dimensions**: Independent (blind)
- **Location**: `scripts/smoke_m7.py:40-64` (`cli.main` with `--root local --state-dir smoke-state`)
- **Description**: Only the state dir is isolated; calibration, the evaluate log and the defects freeze write to the real local root.
- **Recommendation**: Isolate the root as well, or use a temp copy.
- **Verification**: unverified (medium/low severity).

#### TEST-1 — Split rule test re-implements formula
- **Dimensions**: Testing
- **Location**: `tests/test_split.py:10-26`
- **Description**: Tests copy the hash formula, so rule changes pass silently.
- **Recommendation**: Pin known keys to expected sides as literals.
- **Verification**: unverified (medium/low severity).

#### TEST-2 — Split list not persisted under local/ and untested
- **Dimensions**: Testing
- **Location**: `src/nam_map/pipeline.py:192-193`
- **Description**: `amp_split` is recomputed each call; there is no record of tuning-side membership.
- **Recommendation**: Persist the split before tuning and test its location/contents.
- **Verification**: unverified (medium/low severity).

#### TEST-3 — Hidden-golden miss and blind gate boundaries untested
- **Dimensions**: Testing
- **Location**: `tests/test_recommend.py:131-142`
- **Description**: No falsifiable miss case; gate boundaries are only partly covered; fakes are unspecced.
- **Recommendation**: Add miss, 9-trial, 0.69 and zero-trial tests with autospec.
- **Verification**: unverified (medium/low severity).

### Low (P3 — backlog)

#### CQ-9 — Gate 0 decisions stored in listening.json instead of labels.json (R23), unbound to thresholds
- **Dimensions**: Code Quality, Architecture & Design, Security
- **Location**: `src/nam_map/pipeline.py:291-314`
- **Description**: `decide_gate0` writes to `listening.json`; decisions are keyed by `profile_id` only, promote needs_review into Q_tech and calibration, shift populations, and docs/comments are stale.
- **Recommendation**: Store decisions per R23 or record the deviation; bind to the threshold fingerprint; fix stale comments.
- **Verification**: unverified (medium/low severity). Merged ids: CQ-9, ARCH-3, SEC-9.

#### SEC-8 — Download URLs stripped from tone.json by key-suffix only
- **Dimensions**: Security, Code Quality
- **Location**: `src/nam_map/t3k.py:385-394, 412-413`
- **Description**: `_strip_urls` drops only keys ending in `url`; signed URLs under other keys are persisted.
- **Recommendation**: Whitelist stored fields rather than blacklisting URL keys.
- **Verification**: unverified (medium/low severity). Merged ids: SEC-8, CQ-10.

#### CQ-11 — Web handler input handling gaps
- **Dimensions**: Code Quality, Framework & Language Best Practices, Independent (blind), Testing
- **Location**: `src/nam_map/web.py:262-309`
- **Description**: Content-Length parse and body read are outside error handling, there is no size cap, non-ValueError exceptions drop the connection, hrefs are not URL-encoded, and escaping/error mapping is untested.
- **Recommendation**: Validate and cap Content-Length, map exceptions to 400/404/500, urlencode hrefs, add tests.
- **Verification**: unverified (medium/low severity). Merged ids: CQ-11, BP-14, BL-14, TEST-11.

#### SEC-4 — Web UI lacks anti-framing headers and requires no Origin on POST
- **Dimensions**: Security
- **Location**: `src/nam_map/web.py:262-283`
- **Description**: No X-Frame-Options/CSP; state-changing buttons are open to clickjacking.
- **Recommendation**: Add frame-ancestors/X-Frame-Options and nosniff; require Origin or Sec-Fetch-Site on POST.
- **Verification**: unverified (medium/low severity).

#### CQ-13 — Dead duplicate model types and cross-module private access
- **Dimensions**: Code Quality, Architecture & Design, Framework & Language Best Practices
- **Location**: `src/nam_map/models.py:56-135`
- **Description**: `Gate0Verdict`, `Gate0Result`, `QtechResult`, `FeatureVector`, `Approval` are used only by tests and diverge from the real types; modules import each other's private helpers; a misleading lazy httpx import.
- **Recommendation**: Delete dead types or use them; make shared helpers public; remove the lazy import.
- **Verification**: unverified (medium/low severity). Merged ids: CQ-13, MODEL-1, BP-16, BP-11.

#### CQ-7 — Defect regression compares log_q, no sigma-floor rule
- **Dimensions**: Code Quality
- **Location**: `src/nam_map/verify.py:190-194`
- **Description**: The R16 floor-equals-failure rule is not implemented; the deviation is unrecorded.
- **Recommendation**: Implement the strict score and floor rule or document the deviation in the report.
- **Verification**: unverified (medium/low severity).

#### CQ-14 — Asserts for runtime invariants; no heartbeat in long verify runs
- **Dimensions**: Code Quality
- **Location**: `src/nam_map/report.py:134`
- **Description**: `assert` is used in report/verify; proxy/hidden/blind-make long loops lack heartbeats.
- **Recommendation**: Raise explicit exceptions; add heartbeats.
- **Verification**: unverified (medium/low severity).

#### CLI-1 — CLI contract rough edges: unvalidated label target, JSON mixed with heartbeats
- **Dimensions**: Architecture & Design
- **Location**: `src/nam_map/cli.py:31, 166-171`
- **Description**: `cmd_label` accepts any sha256; heartbeats on stdout corrupt JSON; blanket 409 mapping.
- **Recommendation**: Validate the label target, send heartbeats to stderr, use distinct error codes.
- **Verification**: unverified (medium/low severity).

#### UI-1 — Recommendation page hides reference golden and stacks methods
- **Dimensions**: Architecture & Design
- **Location**: `src/nam_map/web.py:123-146`
- **Description**: Only a count of goldens is shown; no A/B playback; methods are not side by side.
- **Recommendation**: Show the golden with playback and render methods side by side.
- **Verification**: unverified (medium/low severity).

#### PERF-7 — Render cache-hit and audio serving do avoidable work, no Range/caching
- **Dimensions**: Performance & Scalability
- **Location**: `src/nam_map/render.py:83-118, 134-154`; `web.py:199-207, 262-268`
- **Description**: Re-hashes DI/IR, re-parses `.nam`, double loudness pass, no HTTP caching or Range.
- **Recommendation**: Cache hashes, add Cache-Control/ETag/Range.
- **Verification**: unverified (medium/low severity).

#### PERF-8 — Gate 0 calibration serial with redundant FFTs and quadratic threshold search
- **Dimensions**: Performance & Scalability
- **Location**: `src/nam_map/pipeline.py:212-241`; `gate0.py:118-150`
- **Description**: About 7k convolutions single-threaded; quadratic search.
- **Recommendation**: Reuse FFTs, parallelize, use a sorted sweep.
- **Verification**: unverified (medium/low severity).

#### PERF-9 — Redundant measurement computation for unused 0.5 submodel and invariant input filtering
- **Dimensions**: Performance & Scalability
- **Location**: `src/nam_map/measure.py:38-58` (`pipeline.py:62-73`, `features.py:245-251`)
- **Description**: Features are computed for the unused submodel, and input-side filters are recomputed per profile.
- **Recommendation**: Skip unused features and precompute input-side envelopes.
- **Verification**: unverified (medium/low severity).

#### TEST-12 — t3k test gaps
- **Dimensions**: Testing
- **Location**: `tests/test_t3k.py:142-190, 500-690`
- **Description**: Download-level `AuthError`, token dir mode, path constants, 403 and rate-limit boundary are untested.
- **Recommendation**: Add those tests.
- **Verification**: unverified (medium/low severity).

#### TEST-13 — Weak neutralization test and untested skewed sigmoid
- **Dimensions**: Testing
- **Location**: `tests/test_measure.py:196-224`
- **Description**: Only `<0.95` is asserted on a self-calibrated 10-amp library; skewed quartiles are untested.
- **Recommendation**: Tighten assertions and add a skewed-data test.
- **Verification**: unverified (medium/low severity).

#### TEST-14 — Unspecced fakes, duplicated schema, order-dependent fixtures
- **Dimensions**: Testing
- **Location**: `tests/pipeline_fixtures.py:74-106, 148-161`
- **Description**: Lambda fakes lack spec; the fixture copies the measurement schema; module-scoped fixtures are mutated.
- **Recommendation**: Use autospec, share the schema, use function-scope fixtures.
- **Verification**: unverified (medium/low severity).

#### TEST-15 — Socket guard partial; minimal pytest/ruff config
- **Dimensions**: Testing, Framework & Language Best Practices
- **Location**: `tests/conftest.py:6-33`
- **Description**: The guard leaves DNS/UDP open and is a permanent global patch; pytest strictness and lint rules are minimal.
- **Recommendation**: Autouse fixture guard including `getaddrinfo`; strict pytest options and wider ruff rules.
- **Verification**: unverified (medium/low severity). Merged ids: TEST-15, BP-17.

#### TEST-16 — Heartbeat and NaN JSON untested
- **Dimensions**: Testing
- **Location**: `src/nam_map/pipeline.py:229-241`
- **Description**: `calibrate_gate0`/defects heartbeat is untested; NaN is written as non-standard JSON.
- **Recommendation**: Add tests; use `allow_nan=False` handling.
- **Verification**: unverified (medium/low severity).

#### TEST-17 — Skill doc not checked against code
- **Dimensions**: Testing
- **Location**: `.claude/skills/nam-map/SKILL.md:10-36`
- **Description**: The archetype table and commands may drift.
- **Recommendation**: Test names and commands against `SEED_NAMES` and the parser.
- **Verification**: unverified (medium/low severity).

#### TEST-18 — Qtech degenerate-output boundary tests missing
- **Dimensions**: Testing
- **Location**: `tests/test_qtech.py:166-277`
- **Description**: Silent s2, DC offset, wrong length and drop boundary are untested.
- **Recommendation**: Add boundary tests.
- **Verification**: unverified (medium/low severity).

#### BP-5 — Text I/O without encoding; duplicated JSON read helper
- **Dimensions**: Framework & Language Best Practices
- **Location**: `src/nam_map/store.py:20-39` (also `pipeline.py:120`, `gate0.py:224`, `verify.py:159,184,242,296,314,339`, `report.py:59`, `render.py:118`, `t3k.py:155,378,413-414`)
- **Description**: Locale-dependent reads; the helper is copied nine times.
- **Recommendation**: Shared `read_json` with utf-8.
- **Verification**: unverified (medium/low severity).

#### BP-10 — Incomplete typing, no type checker
- **Dimensions**: Framework & Language Best Practices
- **Location**: `src/nam_map/cli.py:39-52, 58-217` (also `recommend.py:57,80`, `web.py:54-239`, `pipeline.py:62`, `store.py:20`, `models`/`matching` `Space.fit`)
- **Description**: Untyped handlers and dict returns; no mypy/pyright.
- **Recommendation**: Add annotations and a type checker.
- **Verification**: unverified (medium/low severity).

#### BP-15 — Legacy numpy APIs and mutable cached shared state
- **Dimensions**: Framework & Language Best Practices
- **Location**: `src/nam_map/dsp.py:91, 107, 110` (also `qtech.py:170`, `features.py:143,191,212`, `stimuli.py:82-85,118-129`)
- **Description**: `polyfit`/`np.fft`; the `_s3_shapes` cache is writable.
- **Recommendation**: Modern APIs; freeze cached arrays.
- **Verification**: unverified (medium/low severity).

#### BL-6 — tail_dropout_ratio inf/NaN in initial window
- **Dimensions**: Independent (blind)
- **Location**: `src/nam_map/qtech.py:218-232`
- **Description**: An inf initial `prev_max` yields false drops and a NaN ratio.
- **Recommendation**: Initialize from actual window values.
- **Verification**: unverified (medium/low severity).

#### BL-7 — Optional gain metadata blocks blind-make
- **Dimensions**: Independent (blind)
- **Location**: `src/nam_map/verify.py:277-283` (`listening.py:104-109`)
- **Description**: Missing gain raises `ValueError` though it is a diagnostic only.
- **Recommendation**: Allow None gain.
- **Verification**: unverified (medium/low severity).

#### BL-10 — ERB band power truncates long IRs
- **Dimensions**: Independent (blind)
- **Location**: `src/nam_map/dsp.py:64-72, 143`
- **Description**: `nfft=48000` silently crops longer IRs.
- **Recommendation**: Use `nfft=None` or raise.
- **Verification**: unverified (medium/low severity).

#### BL-13 — SHA-256 regex accepts trailing newline
- **Dimensions**: Independent (blind)
- **Location**: `src/nam_map/store.py:16` (also `nam_file.py:15`, `listening.py:26`, `models.py:9`)
- **Description**: `$` matches before a trailing newline.
- **Recommendation**: Use `fullmatch` or `\Z`.
- **Verification**: unverified (medium/low severity).

## Findings by Category

A finding surfaced by several dimensions is counted under each of them, so row totals exceed the 48 merged findings.

| Dimension | Critical | High | Medium | Low | Total |
|-----------|---------:|-----:|-------:|----:|------:|
| Architecture & Design | 0 | 0 | 8 | 4 | 12 |
| Code Quality | 0 | 2 | 7 | 6 | 15 |
| Framework & Language Best Practices | 0 | 1 | 8 | 6 | 15 |
| Testing | 0 | 1 | 9 | 8 | 18 |
| Performance & Scalability | 0 | 2 | 5 | 3 | 10 |
| Security | 0 | 0 | 7 | 3 | 10 |
| Independent (blind) | 0 | 1 | 8 | 5 | 14 |

Merged findings by severity: Critical 0, High 2, Medium 20, Low 26 (total 48).

## Recommended Action Plan

1. **Library catalog and per-call recompute (P1, High) — medium.** Fix CQ-5, PERF-3 and PERF-2 together.
   - Cache a profile catalog indexed by (path, mtime, size).
   - Add a scalars-only npz load path and a per-request judgments snapshot.
   - Cache the library and hidden-golden results.
   - Fix the `Space` zero-std z-score contract.
   - Run the execution check for PERF-2 (execution-gated).
2. **Staleness and freshness (P2) — medium.** Fix CQ-2 and CQ-3 as one bug class ("silent stale derived data").
   - Derive the cache key from a measurement-code and reference-IR hash.
   - Make `has_result` tolerant of a missing key.
   - Enforce `input_fingerprint` on read.
   - Bind blind grades to a trial-set fingerprint (BL-2).
   - Apply the same fingerprint approach to Gate 0 decisions (CQ-9).
3. **Report integrity (P2) — medium.** Fix CQ-6, REP-1, CQ-14 and CQ-7.
   - Derive row statuses from evidence and add forced-fail tests.
   - Use a recursive whitelist.
   - Sanitize reason strings and drop min/max at small n.
   - Replace asserts with explicit exceptions.
   - Implement or document the sigma-floor rule.
4. **Batch robustness (P2) — medium.** Fix RUN-1 and SEC-3: handle `BrokenProcessPool`, `OSError` and `RecursionError`, cap file size and workers, and add a dying-worker test.
5. **State and concurrency (P2) — medium.** Fix CQ-4 and STATE-1: a lock around state mutations, no state change on GET, atomic writes via `Store`, typed listening records, and concurrency tests.
6. **TONE3000 client hardening (P2) — medium.** Fix T3K-1, SEC-1, SEC-10, SEC-2, SEC-8 and TEST-12.
   - Per-item transport failures.
   - https and exact-host token rule, URL allowlist, size and Retry-After caps.
   - Login deadline and tests.
   - TTY approval.
   - Stored-field whitelist.
7. **CLI/plan conformance and tests (P2) — medium.** Fix CQ-8, CLI-1, TEST-17 and BL-3.
   - Positional `approve`, `--root` threading, and tests for the untested subcommands.
   - Heartbeats to stderr.
   - Skill-versus-parser test.
   - Isolate the smoke root.
8. **Test-quality gaps (P2/P3) — small to medium.** Fix TEST-1, TEST-2, TEST-3, TEST-13, TEST-14, TEST-15, TEST-16 and TEST-18: literal split pins, persisted split, miss and boundary tests, autospec, strict pytest, wider ruff.
9. **Structure (P2) — large.** Fix ARCH-1 and CQ-13 by splitting `pipeline.py`/`verify.py` and removing dead model types. Do this after steps 1-5 to limit regression risk.
10. **Web/UI and performance polish (P3) — small.** Fix CQ-11, SEC-4, UI-1, PERF-7, PERF-8 and PERF-9.
11. **Language/numeric hygiene (P3) — small.** Fix BP-5, BP-10, BP-15, BL-6, BL-7, BL-10 and BL-13.

Per CLAUDE.md section 6: treat steps 2, 3 and 5 as bug classes, fix the root cause once and sweep all sites, and convert any residual findings into tracked issues once the declared merge bar is met.

## Adversarially Refuted (excluded)

| Finding | Refutation reason |
|---------|-------------------|
| (none) | 0 findings were refuted. Both High findings were verified (CQ-5 confidence 1.0; PERF-2 confidence 0.5, execution-gated). Medium/Low findings were reported without adversarial verification. |

## Review Metadata

- **Dimensions covered**: Architecture & Design, Code Quality, Framework & Language Best Practices, Testing, Performance & Scalability, Security, Independent (blind).
- **Requirements checked**: 27
- **Raw findings before merge**: 100
- **Total findings reported after merge**: 48
- **Execution-gated (confidence-capped) findings**: 1 (PERF-2)
- **Total refuted**: 0
