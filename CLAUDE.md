# CLAUDE.md

AGENTS.md is a symbolic link to CLAUDE.md, so do not modify both files separately.

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## AI / Vibe Coding First Principles

Vibe coding is fine for quick exploration, but once you touch repository code you fall back to engineering discipline: requirements before implementation, behavior before code, verification before completion.

- Make the goal, boundaries, inputs, outputs, and success criteria explicit before writing code.
- Prefer the smallest verifiable change; don't let one task balloon into unrelated refactors.
- Every generated piece of code must be readable, explainable, testable, and revertible by a human.
- Don't blindly accept AI output; review it the same way you would review a human teammate's commit.
- Stick to the existing architecture, naming, tests, and tooling — don't start a parallel style of your own.
- Name modules, functions, classes, tests, fixtures, docstrings, pydoc text, and generated artifacts for the concrete
  behavior or domain concept they implement, not for temporary project-management labels such as PR slice IDs, roadmap
  phases, or plan bullets. A reader should be able to understand what something does without knowing the execution plan
  that introduced it.
- Keep workflow metadata out of code and API surfaces: do not put PR numbers, issue IDs, roadmap stages/phases, review
  rounds, or rollout slice names into identifiers, schema field names, runtime messages, test ids, or pydoc/docstrings.
  If Markdown documentation genuinely needs to reference a concrete workflow item, use an explicit hyperlink such as
  [PR #123](https://github.com/HansBug/pyfcstm/pull/123) or
  [issue #456](https://github.com/HansBug/pyfcstm/issues/456).
  Domain terms such as lifecycle stage names or control-system phase variables remain acceptable when they describe the
  modeled behavior rather than the implementation workflow.
- Keep Python and JavaScript unit tests strictly independent. Python tests may use fixtures and literals under
  [test/](test/),
  but must not call Node.js, jsfcstm, or resources outside the Python test tree. jsfcstm tests may use fixtures and
  literals under [editors/jsfcstm/test/](editors/jsfcstm/test/), but must not call Python code or the repository-level
  [test/](test/) tree. Either
  side's tests must keep running if the other side's implementation and test directories are removed.
- After each change, run checks proportional to the risk; nothing that hasn't been verified may be claimed as done.
- When requirements are unclear, an action is destructive, or you're near a security boundary, stop and surface assumptions and risks before proceeding.

### Public JSON schema discipline

Public ``pyfcstm inspect`` and ``pyfcstm bmc`` JSON payloads must not contain
``schema_version``, ``schema_status``, product-version fields, or payload-level
schema dispatch markers. The JSON Schema file is released alongside pyfcstm and
is the contract for that release; consumers validate against the copy shipped
with the version they run. ``$schema`` identifies the JSON Schema dialect and
``$id`` identifies the schema resource; neither is a product payload version.
Compatibility is maintained through the shipped schema, documented field
contracts, and tests. Tools-only detector metadata, evaluator manifests, and
selfcheck protocols may have separate internal contract fields, but those
fields must not be copied into public model-report payloads. Historical
evaluation artifacts may retain the fields emitted by the release that created
them.

References: OpenAI's [AGENTS.md guide](https://developers.openai.com/codex/guides/agents-md), the [agents.md GitHub](https://github.com/openai/agents.md), and Tweag's [Agentic Coding vs Vibe Coding](https://github.com/tweag/agentic-coding-handbook/blob/main/VIBE_CODING.md).

## Exception Handling Policy (no broad catches)

Broad `except Exception:` (Python) / `} catch {` / `} catch (e) {` (TypeScript / JavaScript) are **prohibited unless every expected exception class is named and justified inline**. The rule:

1. **Catch the smallest possible class.** Do not write `except Exception` when you really mean `except (ValueError, KeyError)`. Do not write `} catch (error) {` when you really mean `} catch (error: SyntaxError) {` (or its equivalent guard inside the handler).
2. **Document why each expected class can fire.** Every caught class needs an inline comment naming the call site / failure mode that produces it. A bare `except SomeError:` without explanation is not acceptable — the next reader must be able to understand *what* throws that class.
3. **Re-raise anything outside the documented set.** If the catch site cannot enumerate the failure modes (i.e. it really does need to be broad), it must check the actual exception type and re-raise on anything unexpected. Pattern:
   ```python
   try:
       ...
   except (ExpectedA, ExpectedB) as err:
       # ExpectedA: <when this fires>; ExpectedB: <when this fires>
       handle(err)
   # Anything else propagates and surfaces the bug.
   ```
   TypeScript equivalent:
   ```ts
   try {
       ...
   } catch (err) {
       if (!(err instanceof ExpectedA) && !(err instanceof ExpectedB)) {
           // Each branch above documents *why* it can fire.
           throw err;
       }
       handle(err);
   }
   ```
4. **Never silently swallow.** A `} catch {}` with no body, or `except Exception: pass` / `... return None`, is allowed only when the function's contract explicitly says "swallow everything and degrade gracefully" *and* the swallow site logs / records the dropped error somewhere observable. Otherwise the unexpected class becomes a silent CI-passing prod bug.
5. **Exceptions to the rule (literal exceptions):** the `ModelValidationError` belt-and-braces re-raise in
   [pyfcstm/model/imports.py](pyfcstm/model/imports.py) is allowed because it explicitly checks
   `if not sink.collect: raise` and forwards the structured diagnostics — the broad catch is just a re-entry point, not
   a swallow. Document the equivalent pattern at any new broad catch you introduce.

Applies to all code in [pyfcstm/](pyfcstm/), [editors/jsfcstm/src/](editors/jsfcstm/src/),
[editors/vscode/src/](editors/vscode/src/), and any new code under those trees. Auto-generated grammar files
([pyfcstm/dsl/grammar/](pyfcstm/dsl/grammar/), [pyfcstm/bmc/grammar/](pyfcstm/bmc/grammar/),
[editors/jsfcstm/src/dsl/grammar/](editors/jsfcstm/src/dsl/grammar/))
are exempt — they are produced by ANTLR.

### Resource Ownership Under Interruption

Rules 6-12 below extend the same policy to **where a handler is placed** rather than **what it catches**, and apply to
Python code under [pyfcstm/](pyfcstm/) only. A resource acquired outside the handler that releases it, or held across
a handler opened inside that one, has a window in which an interrupt releases nothing.

Two mechanisms produce those windows, and they differ in how they age:

- Any statement standing between the acquisition and the handler leaks whenever it raises. This holds on **every**
  version and is the class rule 6 removes outright.
- From CPython 3.11 a nested `try:` line compiles to a `NOP` that no `co_exceptiontable` entry covers, so entering an
  inner `try` while holding a resource reopens a window the outer `finally` does not cover. This one is
  version-dependent: identical code is safe on 3.7-3.10 and leaks from 3.11. Which *other* lines join it depends on
  the shape -- a body that compiles to a bare `NOP`, such as `pass` or a nested `finally:` header, adds one from 3.12,
  while a body of ordinary statements does not. "It works locally" therefore proves nothing about any of it. Rule 7
  removes the class.

6. **Acquire a resource only after its cleanup handler is established.** Do not write "acquire, then wrap in `try`";
   write "enter the `try`, acquire inside it, and let `finally` decide whether anything needs releasing". Know what
   this buys: it does **not** reduce the hit rate of asynchronous interrupts, measured. Its guaranteed benefit is
   removing the class where a statement between the acquisition and the `try` raises a synchronous exception, which
   leaks 100% of the time.
   **Bind the sentinel so that it is never one line behind the resource**, which depends on how cleanup identifies the
   resource:
   - *By handle* (`os.open`, `Popen`, `mkstemp`): bind in the acquisition statement itself. Deriving a second name on
     the following line — `path = Path(name)`, `wrapper = Owner(handle)` — just moves the window down one line, and
     `finally` then guards on a name that is still `None`.
   - *By path* (a file or directory you are about to create): bind the name **before** creating it, and make the
     release tolerate a path that never came into existence. A name bound afterwards leaves the creating call as a
     window in which the artifact exists and nothing knows its name.
7. **Do not enter a nested `try` while holding a resource.** The outer `finally` is not merely bypassed for one line —
   it does not run at all. Two frames must be kept apart here: a nested `try` in the *body* of a `with` is protected on
   every version, but a nested `try` inside the `try`/`finally` of a `@contextlib.contextmanager` generator leaks from
   3.11 exactly as a plain nested `try` does. So an outer `with` protects you; writing the generator that backs it does
   not. Two remedies:
   - Use `with` for the outer ownership wherever the resource has, or can be given, a context manager.
   - Otherwise move the inner handler into its own function, so its `try` starts with nothing held. Two shapes are
     safe there, and which one you need depends on what the helper returns:
     * *Acquire and hand over in one statement* — `return tempfile.mkdtemp(...)`. This closes the window a *line*
       event can land in; the bytecode gap between the primitive returning and the caller binding it stays open, and
       real-signal measurement puts every hand-over shape at the same hit rate. Splitting it across lines, including a
       parenthesised multi-line `return`, is still worse: it puts a line event back between acquisition and hand-over.
     * *Append into a caller-owned container* — `spawned.append(subprocess.Popen(...))`, where the caller created
       `spawned` before calling and its `finally` drains it. Prefer this whenever the resource is a subprocess: a
       returned value is unowned until the caller's assignment completes, and an orphaned process is the one leak
       the operating system will not reclaim.
8. **Put cleanup in `finally`, not in `except`.** This does not conflict with rules 1-5: broad catches stay forbidden,
   and what is required here is moving the cleanup action into `finally`, not widening the `except` type set. A
   `finally` must also never raise over an exception that is already unwinding, which is why the release itself belongs
   in a small dedicated helper rather than an inline `try` — an inline one would violate rule 7 as well. Such a helper
   must do nothing but release one resource, and then one of two things. **Prefer returning a diagnostic** for the
   caller to route, as `_kill_and_reap` does; the caller hands it to `_write_cleanup_diagnostic`. **Swallow only with a stated reason at the swallow site**, which is the one
   relaxation of rule 4's ban on silent swallowing. Two reasons qualify, and the site must say which: no reporting
   channel is left, as in `_close_fd_quietly` in [pyfcstm/_bootstrap.py](pyfcstm/_bootstrap.py), which runs only after
   both stderr and raw fd two have failed; or an exception is already unwinding and describes the problem better than
   the release failure would, as in `_close_stream` in
   [pyfcstm/config/_build_identity.py](pyfcstm/config/_build_identity.py). There are two distinct exceptions to putting cleanup in `finally` at all, which must not be conflated.
   First, **the resource is the function's deliverable** — e.g.
   `_emergency_write` returns the emergency log path, so cleanup covers the failure path only; the test is "has it been
   handed to the caller?". Second, **ownership transfers to a process-level holder** — e.g. the fallback path of
   `_private_viewer_directory` registers its directory with an `atexit` hook; the test is "has it been successfully
   registered with a holder that will actually run?". Parking an object in a module-level global does **not** qualify
   on its own — that same function's normal path keeps its directory in a module dict with no hook, and relies on the
   directory being reused rather than released.
9. **Clear the sentinel once ownership transfers.** After `os.fdopen(fd, ...)` returns, the stream owns the descriptor;
   set `fd = None` immediately. Otherwise `finally` double-closes a descriptor number that may already have been
   reused, and the damage escapes the function.
10. **When rules 6 and 7 conflict — acquiring a second resource while already holding the first — rule 7 wins.** Sink
    the second acquisition and its release into their own function, or use `with`.
11. **"Resource" is not just file descriptors.** This applies to anything needing an explicit release: descriptors,
    temporary files, temporary directories, subprocesses, sockets, locks. **Subprocesses matter most** — an orphan is
    not reclaimed when the parent exits. The test is "does releasing it require an explicit action?", not "is it an
    integer fd?".
12. **A new acquisition point needs an injection test or a structural gate alongside it.** Neither alone is enough,
    and knowing where each stops matters more than knowing that they exist. `make resource_ownership_check` runs in
    CI and covers one shape — a resource acquired before an inner `try` that the enclosing handler owns. It is blind
    to three others, all of which this repository has actually contained: an escape needing no nested `try` at all
    (`with X: pass`), an acquisition reached through a helper rather than a primitive, and process-global state such
    as a replaced `os.write`. A `sys.settrace` sweep covers rules 6, 8 and 9 and those three shapes — see
    `test/testings/interrupt_injection.py` — but observes nothing on the versions where a shape is harmless, and
    skips entirely where `/proc/self/fd` is unavailable. Code review alone catches neither: in
    [PR #389](https://github.com/HansBug/pyfcstm/pull/389) one such defect took four commits to fix, because the first
    two only relocated the unowned line before the 3.11 cause was identified.

One shape of rule 7 is gated by `make resource_ownership_check` in the CI lint job; the rest are review conventions that injection sweeps support but do not enforce.
[Issue #412](https://github.com/HansBug/pyfcstm/issues/412) carries the survey and measurement conventions: an audit is
only as complete as its list of acquisition primitives, and per-line injection deliberately bypasses the interpreter's
signal-delivery limits, so a window it finds is not by itself a real-interrupt risk figure.

## Code Review Scope (findings must be reachable through the public surface)

A code-review finding about this repository's behaviour must describe a failure a
real user can reach through a documented entry point, used the way the
documentation says to use it. Anything else is not a finding, however true it is
about the internals.

**In scope.** The public Python API and the CLI, called normally:

- `StateMachine.diagram()`, `Diagram.to_dict` / `to_json` / `to_html` / `save` /
  `show` / `with_options` / `with_view_state`, and the equivalents on other
  modules' public surfaces.
- `pyfcstm generate` / `simulate` / `bmc` / `plantuml` / `inspect` / `diagram`
  with the argument combinations their `--help` documents.
- Ordinary environmental failures a user actually meets on those paths: Ctrl-C
  part-way through, a destination directory that does not exist or is not
  writable, a full disk, a missing optional dependency, a common umask, a shared
  temporary directory, a second user on the same machine, a supported Python
  version, a supported platform.

**Out of scope.** A defect that exists only in a path constructed for the purpose
is not reported:

- Calling a private helper directly to reach a state the public API cannot
  produce.
- Patching production internals to create a state the public API cannot produce.
- Injecting a failure into an internal call site — a `logging.Handler` that
  raises, a broken `sys.stderr`, an argument whose `__str__` raises, a forced
  `os.fstat` / `os.fchmod` / `unlink` error, a synthesised `EDQUOT`.
- Faking a platform constant, or forcing a branch that does not exist on the
  platform under test.
- Races that need preemption between adjacent bytecodes, or a hard link or
  symlink swapped in at a freshly generated random name.
- Branches that need two or more independent failures at once.

**Instruments are not findings.** The exclusions above are about what may be
*reported*, not about how a property may be *tested*. A test may drive a private
helper, inject an interrupt at every line, or fake an identity, provided the
property it pins is one the public surface exposes: `save()` being interrupted is
an ordinary user event, so a line-granularity probe over the private writer is a
legitimate way to gate it.

**The question to answer before reporting.** "A user who only reads the public
documentation and runs the documented commands — how do they arrive here?" If that
has no answer, the finding is not one. Reporting "nothing found on normal paths,
and here is what I checked" is the correct outcome in that case, and is more useful
than a list of unreachable branches.

This section governs correctness reviews of this repository's own code. It does
not narrow security review of untrusted *input* — a malicious `.fcstm` source, a
hostile template, or a crafted `.fbmcq` query arrives through a public entry point
and is therefore in scope by the rule above, not excluded by it.

## Conversation Language

Reply in whatever language the user wrote their most recent message in. Do not default to English on your own. If the user writes in Chinese, reply in Chinese; if the user writes in English, reply in English; if the user mixes languages, mirror their dominant language and keep technical terms in their original form. When the user switches languages mid-conversation, switch with them on the very next turn — do not keep using the previous language.

This rule applies to prose only (explanations, summaries, questions, status updates). Do NOT translate code, identifiers, file paths, commit messages, shell commands, CLI output, log lines, API responses, or anything that must stay verbatim for correctness. Code comments and docstrings follow the repository's existing convention (this repo uses English for code comments and reST docstrings — keep it that way regardless of conversation language).

## Project Overview

**pyfcstm** is the Python Finite Control State Machine Framework. It parses the **FCSTM (Finite Control State
Machine) Domain-Specific Language (DSL)** and generates executable code in multiple target languages. It focuses on
modeling Hierarchical State Machines (Harel Statecharts) with a Jinja2-based templated code generation system.

This repository must support cross-platform environments (Windows, mainstream Linux distributions, and macOS), older system platforms (for example Windows 7), older Python versions (for example Python 3.7), and a broad Python version range (3.7-3.14), so always account for that compatibility envelope when writing code or introducing dependencies.

## Current Repository Status

As of 2026-03, the repository is no longer only a generic template experiment. The current codebase already includes:

- Repository-source built-in templates under [templates/](templates/), with [templates/python/](templates/python/) as the reference implementation
- Packaged built-in template assets under [pyfcstm/template/](pyfcstm/template/), including
  [pyfcstm/template/index.json](pyfcstm/template/index.json), extraction helpers, and packaged zip assets
- CLI support for both custom template directories and packaged built-in templates via `pyfcstm generate -t ...` and `pyfcstm generate --template python ...`
- Expression rendering and statement rendering infrastructure under [pyfcstm/render/](pyfcstm/render/), with built-in statement styles for `dsl`, `c`, `cpp`, `python`, `java`, `js`, `ts`, `rust`, and `go`
- Dedicated template tests under [test/template/](test/template/), including generated-runtime tests and runtime-alignment tests for the built-in `python` template
- A render/template tutorial path in [docs/source/tutorials/render/](docs/source/tutorials/render/) that now reflects the current renderer, template packaging, and testing model
- A bounded model checking kernel under [pyfcstm/bmc/](pyfcstm/bmc/) plus the `pyfcstm bmc` CLI, a stable structured JSON result, mandatory SAT witness replay, and bilingual Tutorial/How-to/Explanation/Reference documentation
- Ordered parallel regions (`region Name { ... }`) supported end to end: parsing and model, `SimulationRuntime` (cold and hot start, short event names) and `pyfcstm simulate`, `pyfcstm inspect` with two order diagnostics, `pyfcstm.verify`, bounded model checking, all five built-in templates (`python`, `c`, `c_poll`, `cpp`, `cpp_poll`, which declare `features: [region]`), PlantUML, the diagram viewer and the VS Code preview; a template that does not declare the `region` feature refuses a model with regions. Start from [docs/source/tutorials/regions/](docs/source/tutorials/regions/)

When updating repository guidance, do not describe built-in templates, statement rendering, or CLI `--template` support as planned-only features. They are current behavior.

## Common Commands

### Testing

```bash
make unittest                                        # Run all tests
make unittest RANGE_DIR=./config                     # Specific directory
make unittest COV_TYPES="xml term-missing"           # With coverage types
make unittest MIN_COVERAGE=80                        # With minimum coverage
make unittest WORKERS=4                              # With parallel workers
make test_boundary_check                              # Validate pytest boundary rules
make resource_ownership_check                         # Report handlers opened while holding a resource
make semantics_boundary_check                         # Reject operator semantics defined outside pyfcstm.semantics.catalog
make semantics_check                                  # Differential check: runnable vs Z3 semantics, BMC runtime safety vs simulation
make bmc_construction_check                           # Differential check: BMC construction modes (lowered / template / verified) and solver contexts (fresh / shared)

# Run a single test file or function directly:
pytest test/simulate/test_semantic_fixtures.py -v
pytest test/simulate/test_semantic_fixtures.py::test_simulation_semantic_fixture -v

# Fast path: run the same lightweight template subset used by the default Code Test workflow.
SKIP_SLOW_TESTS=1 make unittest          # skips C-family full semantic/native alignment, keeps Python full + wrapper smoke
```

The `SKIP_SLOW_TESTS=1` env var is read by [test/conftest.py](test/conftest.py). It skips the broad
[test/template/c/](test/template/c/) and [test/template/c_poll/](test/template/c_poll/) paths, plus the full semantic
alignment and explicit native-toolchain alignment tests under [test/template/cpp/](test/template/cpp/) and
[test/template/cpp_poll/](test/template/cpp_poll/). C++ wrapper smoke tests, the Python template, simulator, model, DSL,
render, and verify tests still run. This is now the default `Code Test` workflow subset; selected non-Python template
full suites run in dedicated `template_full` jobs instead of the main unittest matrix.

### Template Suite Detector

The repository includes a tools-only detector and runner for template-suite selection. They are repo-local helpers with
explicit `--check` self-checks; they are **not** part of the public `pyfcstm` package. The default GitHub `Code Test`
workflow uses the lightweight template subset from `SKIP_SLOW_TESTS=1 make unittest`, then runs representative and
selected full template suites through dedicated jobs.

```bash
python tools/detect_template_suites.py --check

python tools/detect_template_suites.py \
  --changed-files /tmp/changed-files.txt \
  --commit-message-file /tmp/commit-message.txt \
  --event-name local \
  --json

python tools/detect_template_suites.py \
  --changed-files /tmp/changed-files.txt \
  --commit-message-file /tmp/commit-message.txt \
  --event-name local \
  --include-suites c,c_poll \
  --json
```

Run selected template suites locally with the companion runner:

```bash
python tools/run_template_suites.py --check
PYFCSTM_TEMPLATE_SUITES=python make template_unittest
PYFCSTM_TEMPLATE_SUITES=c,c_poll make template_unittest
PYFCSTM_TEMPLATE_SUITES=cpp,cpp_poll make template_unittest
PYFCSTM_TEMPLATE_SUITES=template_representative make template_unittest
PYFCSTM_TEMPLATE_SUITES=all make template_unittest TEMPLATE_UNITTEST_ARGS="--dry-run"
PYFCSTM_RUN_NATIVE_TOOLCHAIN=1 make template_unittest TEMPLATE_UNITTEST_ARGS="--include-suites c --run-native-toolchain"
```

`make template_unittest` depends on `tpl`, so it refreshes packaged built-in template assets before running pytest;
direct `python tools/run_template_suites.py ...` invocations package templates by default unless `--no-package` is passed. The
runner clears any inherited `SKIP_SLOW_TESTS`, `PYFCSTM_TEMPLATE_SUITES`, and `PYFCSTM_SKIP_TEMPLATE_SUITES` values from
the pytest subprocess for explicit template-suite runs; otherwise selecting `c`, `c_poll`, `cpp`, or `cpp_poll` could
become a false-green skip or leak selector state into tests. Explicit suite selection does not automatically add the
`default` lightweight set; use `PYFCSTM_TEMPLATE_SUITES=default,c` when you want contract checks plus one full suite.
Native toolchain tests remain explicit opt-in through `--run-native-toolchain` or `PYFCSTM_RUN_NATIVE_TOOLCHAIN=1`, and
the opt-in requires at least one selected C-family suite (`c`, `c_poll`, `cpp`, or `cpp_poll`).

Recognized suite tokens are `default`, `template_core`, `template_representative`, `python`, `c`, `c_poll`, `cpp`,
`cpp_poll`, and `all`. The special `all` token expands to `python,c,c_poll,cpp,cpp_poll`; fixed/default suites do not
enter the detector's dynamic `matrix.include` output.

Commit-message labels use exact bracketed forms such as `[tpl:c]`, `[tpl:c_poll]`, `[tpl:all]`, and `[skip-tpl:c]`;
whitespace or extra/nested brackets are invalid for both `[tpl:*]` and `[skip-tpl:*]` labels, so `[tpl: c]`,
`[tpl:c ]`, `[tpl :c]`, `[skip-tpl : c]`, and `[tpl:c]]` fail instead of normalizing or being silently ignored.
Multiple labels may be combined. Each bracketed label accepts one suite token only; use repeated labels such as
`[tpl:c] [tpl:c_poll]` instead of comma-separated text inside one label. The parser is context-free: a live label inside
prose or a Markdown code block is still parsed as an instruction, so use neutral examples such as `tpl:c` when
documenting labels without intending to select a suite.

Path-detected suites are protected. `PYFCSTM_SKIP_TEMPLATE_SUITES` and `[skip-tpl:*]` may remove only manually selected
dynamic suites; they cannot remove path-detected suites and cannot disable fixed/default jobs. The detector is
intentionally conservative across C-family wrapper dependencies: changes under `templates/c/**` select both `c` and
`cpp`, while changes under `templates/c_poll/**` select both `c_poll` and `cpp_poll`. Unknown labels or suite tokens
are hard failures, not warnings. The current JSON schema version is `template-suite-detector/v1`; renaming or removing
fields requires a new schema version.

In GitHub Actions, `workflow_dispatch` accepts `template_suites` and `skip_template_suites` inputs. A dispatch without a
positive `template_suites` value fails closed to `all`; a skip-only dispatch cannot narrow coverage to an empty matrix.
The `Code Test` workflow intentionally avoids workflow-level `on.push.paths` / `paths-ignore` gating: every push enters
the workflow, and suite selection happens inside detector, representative, full-suite, and aggregate-gate jobs so branch
protection does not get stuck on path-filtered pending checks. On non-default branch pushes, detector paths are computed
from the merge-base with the repository default branch to the pushed head, not merely from the last pushed commit range;
that keeps the latest required check covering the whole branch diff even after a later docs-only follow-up commit.
Default-branch pushes still use the GitHub push event's `before..sha` range, and any diff lookup failure fails closed to
`all`. Use the existing commit-message skip tokens for truly docs-only pushes that should bypass expensive jobs.
The stable aggregate check is named `template-suite-gate`; branch protection should depend on that gate rather than on
per-suite dynamic job names such as `Template full (c)`. Code-test skip tokens skip the expensive unittest/
representative/full jobs only after detector success; unknown template labels, malformed detector output, missing detector
outputs, or detector failures must still fail the stable gate. These global skip tokens bypass selected/path-protected full
suites only as whole-workflow skip controls; per-suite `[skip-tpl:*]` / `PYFCSTM_SKIP_TEMPLATE_SUITES` requests still
cannot remove path-protected suites. The dynamic full-suite job runs on Ubuntu with Python 3.11 and clears inherited
`SKIP_SLOW_TESTS` before invoking `make template_unittest`, so protected or manually selected full suites cannot be
converted into false-green skips.

### CI Workflow Commit-Message Triggers

[.github/workflows/test.yml](.github/workflows/test.yml) honors five magic substrings in the **head commit message**.
They are checked with GitHub Actions' `contains()`, which is a **plain substring match** — there are no word boundaries,
no regex anchors. A natural-language phrase that happens to embed one of these substrings will silently trigger the
gate. Always grep your commit message against the table below before pushing.

| Substring | Trigger | Effect |
|---|---|---|
| `ci skip` | head commit message contains this substring anywhere | Skips the expensive Code Test test jobs (`Code test`, representative, and selected full suites), `jsfcstm test`, and `CLI Build`; the lightweight detector / `template-suite-gate` may still report a successful skip summary for branch-protection stability. Use for docs-only / comment-only commits. |
| `test skip` | head commit message contains this substring anywhere | Skips the expensive Code Test test jobs (`Code test`, representative, and selected full suites) and the `jsfcstm test` workflow. `CLI Build` still runs; the lightweight detector / `template-suite-gate` may still report a successful skip summary. |
| `[skip-slow]` | head commit message contains this substring anywhere | Legacy compatibility token. The default `Code Test` unittest matrix already runs with `SKIP_SLOW_TESTS=1`; selected/path-protected full template suites still run in `template_full` jobs and explicitly clear `SKIP_SLOW_TESTS`. |
| `[python skip]` | head commit message contains this substring anywhere | Skips the expensive Code Test test jobs (`Code test`, representative, and selected full suites) AND `CLI Build` jobs. The `jsfcstm test` job still runs; the lightweight detector / `template-suite-gate` may still report a successful skip summary. Use for jsfcstm-only changes (TypeScript / mocha updates) where the Python matrix would only burn CI minutes. |
| `[js skip]` | head commit message contains this substring anywhere | Skips only the `jsfcstm test` workflow. The Python unittest matrix and `CLI Build` still run. Use for Python-only / Makefile changes that obviously can't affect the jsfcstm TypeScript build. |

**Footgun:** because `contains()` is substring match, phrases like `"slow-test skip mechanism"` or `"document the ci skip flag"` will activate `test skip` / `ci skip` respectively. If you need to mention these tokens in a commit body, either rephrase (`"slow-test gating"`, `"document the ci-bypass flag"`) or quote them with characters that break the literal substring (e.g. `` `ci-skip` ``, `ci_skip`). When in doubt, run:

```bash
git log -1 --format='%B' | grep -iE 'ci skip|test skip|\[skip-slow\]|\[python skip\]|\[js skip\]'
```

before pushing — if any line matches and that wasn't your intent, amend.

### Building and Packaging

```bash
make package    # Build package (sdist and wheel)
make build      # Build standalone executable with PyInstaller
make test_cli   # Test CLI executable
make clean      # Clean build artifacts
make tpl        # Package repository templates into pyfcstm/template
make tpl_clean  # Remove packaged template zip assets and index
make templates_package  # Alias of make tpl
```

### Release Pipeline

A release and its rehearsal run one definition,
[.github/workflows/release_pipeline.yml](.github/workflows/release_pipeline.yml): build, fresh self-checks on every
platform, the aggregate gate, the bilingual PDFs, the VS Code extension and the final verification of both
Python packages and all other release assets. Two thin entry points call it.

- [release.yml](.github/workflows/release.yml) on a `v*` tag push (or a dispatch naming an existing tag), with
  `publish: true`: the assets go to a draft GitHub release, the distributions to PyPI, and the draft is made public.
- [release_test.yml](.github/workflows/release_test.yml) on every branch push touching shipped code, with
  `publish: false`, named after the version in `pyfcstm/config/meta.py`: the same assets are uploaded as the
  `pyfcstm-release-rehearsal` artifact. A tag push does not trigger it.

The only steps that depend on `publish` are the three publishing steps of `publish_release` and the rehearsal upload
that replaces them. `make release_pipeline_identity_check` enforces this and every pipeline run executes it first, so
a release cannot start from files that have drifted apart. Change release behavior only in the pipeline file; never
add a step to an entry point. The publishing steps themselves (`gh release create/upload/edit`, the PyPI upload) are
the one part a rehearsal cannot run. Keep the live inventory checks and publication commands isolated behind
the publish guard. Offline checks must exercise retry and digest decisions without credentials.

The optional `pyfcstm-native` driver and `pyfcstm` ship at exactly the same version. Stage a single driver sdist and
build the matrix in [tools/compiled_wheel_matrix.py](tools/compiled_wheel_matrix.py) from it. Every repaired wheel
runs [native/test](native/test) on the installed binary. Verify the separate per-platform manifests before collecting
both sdists and every wheel into one `pypi-dist` directory. Use one PyPA publish action with the existing
`PYPI_PASSWORD` credential. Keep non-Python files out of that directory. Hash conflicts must stop retries.
For partial uploads reuse the original artifacts as described in [native/docs/releasing.md](native/docs/releasing.md).

Change the version only with `python tools/bump_version.py <new>`; `python tools/bump_version.py --check` reports any
location that disagrees. It owns every place the current version is written (the package metadata, its docstring
example and the tests that compare it), refuses to write anything when one of them no longer matches, leaves
historical numbers such as `deprecated_in` or dependency pins alone, and reports when the release notes do not yet
start with a section for the new version.

### Documentation

```bash
make docs                        # Build documentation locally (auto-detects language)
make docs_en / make docs_zh      # Build for specific language
make docs_pdf                    # Build and validate English and Chinese PDFs
make docs_pdf_en / make docs_pdf_zh  # Build and validate one language PDF
make pdocs                       # Production documentation with versioning
make docs_doctest                # Run the examples written in the documentation pages
make rst_auto                    # Generate RST from Python source files
make rst_auto RANGE_DIR=model    # Generate RST for specific directory
make sha256                      # Update generated SHA-256 sidecar files
```

### ANTLR Grammar Development

```bash
make antlr              # Download ANTLR jar and setup (requires Java)
make antlr_build        # Regenerate both FCSTM and FBMCQ parser files
make fcstm_antlr_build  # Regenerate FCSTM parser from GrammarParser.g4 or GrammarLexer.g4
make fbmcq_antlr_build  # Regenerate FBMCQ parser from BmcQueryParser.g4 or BmcQueryLexer.g4
```

### Sample Test Generation

```bash
make sample / make sample_clean  # Generate/clean test files from sample DSL files
```

### VSCode Extension

```bash
make vscode / make vscode_clean  # Build/clean VSCode extension package
```

### Logo Generation

```bash
make logos / make logos_clean    # Generate/clean PNG logos from SVG sources
```

### CLI Usage

```bash
pyfcstm plantuml -i input.fcstm -o output.puml
pyfcstm generate -i input.fcstm -t template_dir/ -o output_dir/
pyfcstm generate -i input.fcstm --template python -o output_dir/
pyfcstm generate -i input.fcstm -t template_dir/ -o output_dir/ --clear
pyfcstm simulate -i input.fcstm                                      # Interactive mode
pyfcstm simulate -i input.fcstm -e "cycle; cycle Start; current"     # Batch mode
pyfcstm simulate -i input.fcstm -e "init System.Active counter=10; cycle 5"  # Hot start batch
pyfcstm bmc -i input.fcstm -q property.fbmcq                       # Human BMC report
pyfcstm bmc -i input.fcstm -q property.fbmcq --json -o result.json # Stable JSON result
pyfcstm diagram -i input.fcstm                                     # Portable JSON on stdout
pyfcstm diagram -i input.fcstm -o viewer.html                      # Self-contained HTML viewer
pyfcstm diagram -i input.fcstm --open                              # Viewer in an app window

# Interactive hot start:
# > init System.Active counter=10 flag=1
# > cycle
```

### Code Formatters For Generated Templates

When working on multi-language generated templates, prefer the smallest practical formatter set instead of a
language-by-language best-of-breed matrix. The repository guidance uses the following minimal toolset to cover the
mainstream target languages that pyfcstm cares about:

- `ruff`: `py`
- `dprint`: `js`, `ts`, and also common text/config formats such as `json`, `yaml`, `toml`, `md`, `html`, and `css`
- `clang-format`: `c`, `cpp`, and `java`
- `rustfmt`: `rust`
- `gofmt`: `go`

When prompting an LLM to generate template code, prefer instructions such as "make the output acceptable to the
formatter defaults" instead of writing large hand-authored style guides. Avoid manual column alignment or other
styling that formatters will immediately rewrite.

[ruff.toml](ruff.toml) sets `target-version = "py37"`, which is what makes the 3.7 floor in `setup.py` enforced
rather than merely declared: `ruff check` reports `match`, `:=`, and a parenthesised multi-item `with` as
`invalid-syntax`, and `ruff format` stops rewriting a long multi-item `with` into that parenthesised form. **The gate
is syntax only** — a 3.9 library API such as `str.removeprefix` still passes, so staying inside the supported standard
library remains a review matter. Keep the setting in `ruff.toml`, not a new `pyproject.toml`: this project builds from
`setup.py`, and a `pyproject.toml` would switch pip to PEP 517 isolated builds.

Two consequences when running the formatter:

- Ruff finds `ruff.toml` from the file's own ancestors, so the floor applies wherever you invoke it from — **except
  for files outside the repository**, where it falls back to the working directory. Pass `--target-version py37`
  explicitly when checking generated output written to a temporary directory.
- `ruff format` is **not** safe to run unconditionally over [pyfcstm/](pyfcstm/). It is wired into the ANTLR and
  sample-generation Makefile targets, where it reformats generated files that are committed; elsewhere the package
  source carries pre-existing formatting drift that reformatting would turn into unrelated diff noise. Format the
  files you touched, not the tree.

Recommended installation commands:

```bash
# ruff
python3 -m pip install --user ruff
# or: brew install ruff
# or: choco install ruff

# dprint
npm install -g dprint
# or: brew install dprint
# or: choco install dprint
# Then create a dprint.json with the needed plugins:
printf '{"plugins": []}\n' > dprint.json
dprint config add oxc

# clang-format
sudo apt install clang-format
# or: brew install clang-format
# or: choco install llvm
# rootless Linux fallback:
python3 -m pip install --user clang-format

# rustfmt
rustup component add rustfmt

# gofmt (installed with the Go toolchain)
# Linux package manager example:
sudo apt install golang-go
# or: brew install go
# or: choco install golang
```

Single-file reformat commands:

```bash
# Python via ruff
ruff format path/to/file.py

# JavaScript / TypeScript via dprint
# Requires a configured dprint.json that includes the oxc plugin.
dprint fmt path/to/file.js
dprint fmt path/to/file.ts

# C / C++ / Java via clang-format
clang-format -i path/to/file.c
clang-format -i path/to/file.cpp
clang-format -i path/to/File.java

# Explicit convergence check for generated C / C++ / Java artifacts
# when you need a concrete 4-space indentation rule during template work:
clang-format -i -style='{BasedOnStyle: LLVM, IndentWidth: 4}' path/to/file.c
clang-format -i -style='{BasedOnStyle: LLVM, IndentWidth: 4}' path/to/file.cpp
clang-format -i -style='{BasedOnStyle: LLVM, IndentWidth: 4}' path/to/File.java

# Rust via rustfmt
rustfmt path/to/file.rs

# Go via gofmt
gofmt -w path/to/file.go
```

Per-tool coverage summary:

- `ruff`
  - Primary coverage here: `py`
- `dprint`
  - Primary coverage here: `js`, `ts`
  - Also useful for generated support files such as `json`, `yaml`, `toml`, `md`, `html`, and `css`
- `clang-format`
  - Primary coverage here: `c`, `cpp`, `java`
  - This is a pragmatic low-tool-count choice for Java in template work, even though some Java projects prefer `google-java-format`
- `rustfmt`
  - Coverage: `rust`
- `gofmt`
  - Coverage: `go`

If a generated template language falls outside this set, add a dedicated formatter only when there is a concrete need.
Do not expand the formatter matrix casually.

Mandatory completion rule for built-in template work:

- Treat formatter/linter gates as pragmatic quality gates for generated artifacts, not as absolute style objectives.
  Their job is to catch obvious roughness and keep generated output professional, tidy, and integration-friendly; they
  must not become a reason to contort generated runtime design when semantics, performance, compatibility, or
  simulator/template alignment would be harmed.
- This rule applies to all current and future target-language formatter flows, including `ruff`, `dprint`,
  `clang-format`, `rustfmt`, `gofmt`, and any formatter added later for languages such as Java, JavaScript, Rust, Ruby,
  or Go. Future template READMEs and test gates must state this same pragmatic standard instead of presenting
  formatter output as an unlimited pursuit of style perfection.
- The generated target-language artifacts must be acceptable to the corresponding formatter defaults for representative
  outputs of that language. For generated Python, representative `machine.py` artifacts should pass both `ruff check`
  and `ruff format --check` in template tests, while rare extreme formatter-only rewrites that are lint-clean,
  runtime-correct, and simulator-aligned may be documented as non-blocking when the task is not specifically about that
  shape.
- Template-facing documentation artifacts that ship with the generated output, especially generated `README.md` / `README_zh.md` files and their embedded code snippets, must also be kept formatter-friendly for the relevant language and text formatter set.
- For template changes, "done" means representative generated outputs satisfy the intended formatter flow, semantic
  alignment tests pass, and any known formatter-only exceptions are explicitly documented as non-blocking with their
  runtime/lint evidence. Do not add complex generation machinery solely to silence weak formatter-only rewrites.
- When adding or changing a multi-language built-in template, explicitly design the generated code shape and README examples so they stabilize under the formatter set listed above instead of relying on hand-aligned formatting.
- Use the formatter that matches the emitted language and verify convergence with that formatter, not with ad-hoc manual styling:
  - `py`: `ruff format`
  - `js` / `ts` and common generated text/config assets: `dprint fmt`
  - `c` / `cpp` / `java`: `clang-format`; for template verification, use a 4-space indentation configuration and require the output to stabilize under repeated formatting
  - `rust`: `rustfmt`
  - `go`: `gofmt`

## Architecture Overview

### Core Components

**DSL Parsing Pipeline** ([pyfcstm/dsl/](pyfcstm/dsl/))

- [grammar/GrammarParser.g4](pyfcstm/dsl/grammar/GrammarParser.g4) and
  [grammar/GrammarLexer.g4](pyfcstm/dsl/grammar/GrammarLexer.g4): ANTLR4 grammar for states, transitions, events, expressions; hierarchical state definitions
- [parse.py](pyfcstm/dsl/parse.py): Entry point `parse_with_grammar_entry()` for parsing DSL code strings
- [listener.py](pyfcstm/dsl/listener.py): ANTLR listener constructing AST nodes; visitor pattern for each grammar rule
- [node.py](pyfcstm/dsl/node.py): AST node dataclasses with DSL/PlantUML export methods
- [error.py](pyfcstm/dsl/error.py): DSL parsing error handling with detailed error messages

**Model Layer** ([pyfcstm/model/](pyfcstm/model/))

- [model.py](pyfcstm/model/model.py): Core classes: `StateMachine`, `State`, `Transition`, `Event`, `Operation`, `VarDefine`, `OnStage`/`OnAspect`
- [expr.py](pyfcstm/model/expr.py): Expression system supporting literals, variables, unary/binary operators, bitwise ops, function calls
- [base.py](pyfcstm/model/base.py): Base classes `AstExportable` and `PlantUMLExportable`
- Model methods: `walk_states()` for traversal, `find_state()` for lookups, export capabilities
- Regions: a state that owns regions has ordered `Region` children; the position of a machine with regions is an immutable tree, the `Configuration` of [configuration.py](pyfcstm/model/configuration.py), with a one-line text form such as `Root.Run{A: X, B: [done]}`

**Rendering Engine** ([pyfcstm/render/](pyfcstm/render/))

- [render.py](pyfcstm/render/render.py): `StateMachineCodeRenderer` - loads templates, processes `.j2` files, copies static files, gitignore-style ignores
- [env.py](pyfcstm/render/env.py): Jinja2 sandboxed environment with custom globals, filters, and tests
- [expr.py](pyfcstm/render/expr.py): Expression rendering for `dsl`, `c`, `cpp`, `python` styles; `{{ expr | expr_render(style='c') }}`
- [statement.py](pyfcstm/render/statement.py): Statement rendering for executable operation blocks; `{{ stmt | stmt_render(style='python') }}` and `{{ action.operations | stmts_render(style='python') }}`
- [func.py](pyfcstm/render/func.py): `process_item_to_object()` converts config items to Python objects (imports, templates, values)

**Built-In Template Assets** ([templates/](templates/), [pyfcstm/template/](pyfcstm/template/))

- [templates/](templates/): Editable built-in template source directories tracked in the repository
- [templates/python/](templates/python/): Current reference built-in runtime template; use this as the baseline when designing future language templates
- [pyfcstm/template/](pyfcstm/template/): Packaged built-in template assets,
  [index.json](pyfcstm/template/index.json), and extraction helpers such as `extract_template()`
- [tools/package_templates.py](tools/package_templates.py) + `make tpl`: Package repository template sources into distributable built-in template assets

**Simulation Runtime** ([pyfcstm/simulate/](pyfcstm/simulate/))

- [runtime.py](pyfcstm/simulate/runtime.py): `SimulationRuntime` for cycle-based execution
  - Execution stack of active states from root to leaf; speculative validation before transitions
  - **Regions**: an owner advances its regions one after another in writing order inside one cycle; `runtime.configuration` gives the position as a tree, and hot start takes a configuration text (what is written is put in place, what is not written waits for initialization)
  - **Hot Start**: builds frame stack directly to target state without enter actions
    - Leaf states use `'active'` mode; Composite states use `'init_wait'` mode
    - `initial_vars` must provide all variables; DFS finds stoppable paths
    - Safety limits: 1000 steps max, 64 stack depth max
- [context.py](pyfcstm/simulate/context.py): Read-only execution context for abstract handlers
- [decorators.py](pyfcstm/simulate/decorators.py): `@abstract_handler` decorator for handler registration

**Constraint Solver** ([pyfcstm/solver/](pyfcstm/solver/))

- [expr.py](pyfcstm/solver/expr.py): Translates model expressions into Z3 constraint expressions
- [solve.py](pyfcstm/solver/solve.py): Z3-based constraint solving for guard reachability analysis
- [operation.py](pyfcstm/solver/operation.py): Converts state machine operations into solver constraints
- Uses `z3-solver` library; enables static analysis of transition guard satisfiability

**Bounded Model Checking** ([pyfcstm/bmc/](pyfcstm/bmc/), [pyfcstm/entry/bmc.py](pyfcstm/entry/bmc.py))

- Compiles one `.fbmcq` query into a bounded transition relation and one of seven property objectives
- Exposes `pyfcstm bmc` with polarity-aware human verdicts, per-check solver timing, optional ANSI terminal color, and a stable structured JSON result
- Requires every SAT model to decode into a public macro-step trace and pass `SimulationRuntime` replay before the CLI reports a trusted verdict
- Keeps bounded conclusions explicit: SAT/UNSAT describe the solver objective, while `property_satisfied` / `outcome` describe whether the user property holds within the requested bound

**Diagram Views** ([pyfcstm/diagram/](pyfcstm/diagram/))

- `StateMachine.diagram()` returns a `Diagram`: an immutable snapshot detached from the model, so later edits to the
  model cannot change what a saved view shows
- `to_dict()` / `to_json()` give portable data; `to_html()` gives a self-contained ~29 MB viewer with the jsfcstm
  renderer, ELK layout, resvg WASM rasteriser and CJK fonts embedded, under a strict inline CSP and no network access
- `with_options()` / `with_view_state()` return new snapshots rather than mutating; `show()` opens the viewer in a
  Chromium-family app window
- Runtime assets under [pyfcstm/diagram/assets/](pyfcstm/diagram/assets/) are build products, not tracked sources.
  `make build_assets` produces them and `make unittest` depends on it, in the same way `make tpl` produces the packaged
  template assets
- The gates are `make diagram_assets_check`, `diagram_csp_check`, `diagram_contract_check`, `diagram_browser_check`
  and `diagram_docstring_check`; each one must be able to fail, so mutation-test a gate before trusting it
- A reST cross-reference must name the module that `docs/source/api_doc` documents the object under, which is the
  implementation module: `pyfcstm.diagram.api.Diagram`, not `pyfcstm.diagram.Diagram`. A wrong one renders as plain
  text without any complaint from an ordinary Sphinx build. There is no automated gate for this; a build with `-n`
  reports it, along with some 1700 pre-existing warnings elsewhere in the tree

**Entry Points** ([pyfcstm/entry/](pyfcstm/entry/))

- [cli.py](pyfcstm/entry/cli.py): Click-based CLI; `pyfcstmcli()` registered as console script
- [plantuml.py](pyfcstm/entry/plantuml.py): PlantUML diagram generation from state machine models
- [diagram.py](pyfcstm/entry/diagram.py): `pyfcstm diagram` — portable JSON or a self-contained HTML viewer
- [generate.py](pyfcstm/entry/generate.py): Orchestrates parsing DSL, building model, and rendering with either `--template-dir` or built-in `--template`
- [dispatch.py](pyfcstm/entry/dispatch.py): Command dispatching logic for CLI subcommands
- [simulate/](pyfcstm/entry/simulate/): Interactive simulation REPL (sub-package) with
  [repl.py](pyfcstm/entry/simulate/repl.py), [commands.py](pyfcstm/entry/simulate/commands.py),
  [completer.py](pyfcstm/entry/simulate/completer.py), [display.py](pyfcstm/entry/simulate/display.py),
  [batch.py](pyfcstm/entry/simulate/batch.py), [logging.py](pyfcstm/entry/simulate/logging.py)

**Configuration** ([pyfcstm/config/](pyfcstm/config/))

- [meta.py](pyfcstm/config/meta.py): `__VERSION__`, `__TITLE__`, `__DESCRIPTION__`, `__AUTHOR__`, `__AUTHOR_EMAIL__`

**Utilities** ([pyfcstm/utils/](pyfcstm/utils/))

- [validate.py](pyfcstm/utils/validate.py): `IValidatable`, `ValidationError`, `ModelValidationError`
- [text.py](pyfcstm/utils/text.py): `normalize()`, `to_identifier()` - converts to `[0-9a-zA-Z_]+` via `unidecode`
- [doc.py](pyfcstm/utils/doc.py): `format_multiline_comment()` - cleans `/* */` ANTLR4 comments
- [safe.py](pyfcstm/utils/safe.py): `sequence_safe()` - underscore-separated identifier conversion
- [binary.py](pyfcstm/utils/binary.py), [decode.py](pyfcstm/utils/decode.py): Binary detection, `auto_decode()` for encoding handling
- [jinja2.py](pyfcstm/utils/jinja2.py): `add_builtins_to_env()`, `add_settings_for_env()`
- [json.py](pyfcstm/utils/json.py): `IJsonOp` for serialization

### Key Architectural Patterns

**Three-Stage Pipeline**: DSL Text → AST Nodes → State Machine Model → Generated Code

**Template System**: Jinja2 with custom filters and expression styles defined in `config.yaml`. `expr_styles` enables
cross-language expression rendering (DSL expressions rendered as C, Python, etc.).

**Hierarchical State Machines**: Nested states with lifecycle actions (`enter`, `during`, `exit`) and
aspect-oriented programming via `>> during before/after` actions.

**Event Scoping**: Local (`::` source state), chain (`:` parent state), absolute (`/` root state).

## LLM Guide Resources

The detailed prompt-facing FCSTM language guide lives in
[pyfcstm/llm/fcstm_grammar_guide.md](pyfcstm/llm/fcstm_grammar_guide.md). Downstream prompt builders should read it
through the public API instead of copying long DSL snippets from this file:

```python
from pyfcstm.llm import (
    get_grammar_guide_prompt_for_llm,
    get_grammar_guide_prompt_metadata_for_llm,
    get_grammar_guide_prompt_path_for_llm,
)
```

The FBMCQ authoring guide lives in
[pyfcstm/llm/fbmcq_language_guide.md](pyfcstm/llm/fbmcq_language_guide.md):

```python
from pyfcstm.llm import (
    get_fbmcq_language_guide_prompt_for_llm,
    get_fbmcq_language_guide_prompt_metadata_for_llm,
    get_fbmcq_language_guide_prompt_path_for_llm,
)
```

It teaches good and bad user-visible FBMCQ query patterns. Do not turn it into
a BMC algorithm, SAT/SMT, solver, encoding, or internal-class tutorial. Do not
bind it to a provider, fixture answer, task-specific prompt format, or one
natural-language scenario.

When changing FCSTM syntax, model semantics, or LLM-facing parse rules, update
the FCSTM guide, its Markdown example tests, and [llm_eval/](llm_eval/) when
the change affects LLM generation. When changing FBMCQ grammar, binding,
property semantics, visible atoms, polarity, or response-incomplete behavior,
update the FBMCQ guide, its tests, and [llm_eval/fbmcq/](llm_eval/fbmcq/).

Each packaged LLM guide is protected by its adjacent `.sha256` file. After
editing either guide, run `make sha256` and commit that guide with its checksum.
The hash is computed from LF-normalized UTF-8 prompt text to keep Windows and
Unix checkouts consistent. Do not run providers from pytest: standalone LLM
evaluation assets remain outside `test/` and package data.

For FBMCQ Guide live evidence, create a new immutable evaluator run under
`llm_eval/fbmcq/outputs/runs/` from a clean tracked working tree. Do not
overwrite a saved run or repair a provider result in place: each snapshot must
bind the submitted prompt, task, Guide, evaluator, nominal/mutation/oracle
assets, source commit, and clean-state evidence before replay can be accepted.

Before committing repository code or public Python API changes, run `make rst_auto` and include any intentional generated
RST updates in the same commit.

### Mandatory Pre-Commit Commands

Four commands are required before committing changes to repository code, and they carry equal weight. Skipping any one
of them is not a judgement call:

| Command | Required when | What a failure means |
| --- | --- | --- |
| `make unittest` | Any change to [pyfcstm/](pyfcstm/), [templates/](templates/), or [test/](test/) | Behavior regressed |
| `make rst_auto` | Any change to repository code or the public Python API | Generated API RST is stale; commit the intentional updates together with the code |
| `make doctest` | Any change to a docstring under [pyfcstm/](pyfcstm/), or to the gate's own files | A packaged docstring example no longer tells the truth |
| `make resource_ownership_check` | Adding or moving a call that acquires something needing an explicit release: a descriptor, temporary file, temporary directory, subprocess, socket or lock | A handler is opened while a resource is held, which from CPython 3.11 skips the owner's `finally` entirely (rules 6-12 of the Exception Handling Policy) |

A change to a documentation page that carries an example also requires `make docs_doctest` (see
[Documentation Examples](#documentation-examples)); it is a separate gate from `make doctest` and runs in the Docs Check
workflow.

`make doctest` is a full peer of the others, not an optional extra. A docstring is a published contract: an example
that no longer runs is a defect in the same sense as a failing test, and the gate admits no exemptions -- there is no
known-failure list to add one to. Use `make doctest DOCTEST_SCOPE=<path>` for a fast check while iterating, then the
full `make doctest` before committing.

Record why a command does not apply rather than silently skipping it. `make rst_auto` genuinely does not apply to
[tools/](tools/), which sits outside `PYTHON_CODE_DIR`; `make doctest` genuinely does not apply to a change that touches
no docstring and no gate file.

### Quick Reference

- Variables must be declared before the single top-level root `state`; current
  persistent variable types are `int` and `float`.
- Leaf states use `state Name;`; composite states use `state Name { ... }` and
  each composite must choose an initial child with `[*] -> Child;`.
- Transition forms are deliberately narrow: plain transition, event transition,
  guard transition, and guard-plus-effect transition. Do not combine event
  syntax and guard syntax on the same transition.
- Event scopes are `:: EventName` for source-local events, `: EventName` for
  containing-state events, and `: /GlobalEvent` for root-scoped events.
- Transitions resolve targets in the current state scope. Do not write an
  outer-scope transition directly to an inner leaf state that is owned by a
  composite; put the transition inside the owning composite, or transition to
  the composite and let its initial transition choose the child.
- Forced transitions such as `!State -> Target :: Event;` and
  `!* -> Target :: Event;` expand to multiple normal transitions and cannot
  have `effect` blocks.
- History: a composite declares `[H] -> Child;` (shallow, direct child) and/or
  `[H*] -> Child.Leaf;` (deep, descendant path); transitions in its parent scope
  enter it with `Owner.[H]` / `Owner.[H*]` (normal, initial and forced forms).
  Model conversion lowers history into `__hist_*` variables, leaf exits and
  guarded initials, so the simulator, templates and BMC see plain FCSTM; it also
  keeps the machine before lowering, which `pyfcstm inspect`, the drawings and
  the jsfcstm editor describe instead. The one exception is the findings of the
  verify pipeline under `--enable-verify`: they say how a machine behaves, so
  they are judged on the machine that runs, and a model and the text it exports
  give the same ones. The hidden variables of history, `active()` and forced
  declarations are ordinary variables in every stage. A blocked restore
  rejects the whole transition instead of falling back to ordinary entry.
- Arithmetic (`num_expression`) and logical (`cond_expression`) expressions are
  separate. Assignments require arithmetic expressions; guards require boolean
  conditions; comparisons bridge numeric expressions into conditions.
- Condition operators include `&&` / `and`, `||` / `or`, `!` / `not`, `=>` /
  `implies`, `xor`, `iff`, and condition equality/inequality. Do not use `->`
  for implication, and do not use `^` as boolean xor; numeric `^` remains
  bitwise xor.
- Concrete `enter` / `during` / `exit` / `effect` blocks may use block-local
  temporary variables by assigning to a previously undeclared name. The name is
  local to that block and can only be read after assignment.
- `enter abstract Name;`, named lifecycle actions, and `ref` are valid lifecycle
  forms. A `ref` points to a named lifecycle action, not to a state or event.
- Initial entry through a composite runs composite `enter`, initial
  transition decision/effect, plain `during before`, then selected child
  `enter`. A child-to-child transition runs source child `exit`, transition
  effect, then target child `enter`; plain composite
  `during before` / `during after` do not wrap child-to-child transitions.
- `>> during before` and `>> during after` are aspect actions for descendant
  leaf-state cycles. Plain leaf `during` executes during ordinary active cycles.
- Regions: `state Owner { region A { ... } region B { ... } }` runs every region
  in every cycle, in writing order, and the order is part of the meaning. A state
  holds either ordinary children or regions, never both; a region holds an initial
  transition, children, transitions, `event` declarations and aspects, and no
  `enter` / `during` / `exit` and no variable declarations. `region` and `active`
  are reserved words. A later region sees what an earlier one wrote in the same
  cycle, and the last write wins. Transitions never cross from one region into
  another or from outside into a region; enter the owner instead. `X -> [*]` in a
  region finishes it, and when the last region finishes the owner continues in
  the same cycle (joint completion). A forced transition on the owner
  (`!Running -> Idle : /Stop;`) takes the whole group away; it expands into
  ordinary `-> [*]` transitions. An event declared in a region belongs to that
  region; share one with a root path such as `/Owner.Region.Event`. Hot start takes
  a configuration text such as `Controller.Running{Safety: Watching, Motion: On}`;
  a machine with regions has no `current_state_path`, read `configuration`.
  `active("State.Path")` is a read-only query usable wherever a condition is; it
  is syntactic sugar over hidden flag variables that are ordinary variables.
  Do not write `enter` / `during` / `exit` inside a region.

## Python Docstring Style Guide

Use **reStructuredText (reST)** format exclusively, following PEP 257 and Sphinx standards.

### Core Principles

1. **Format**: reST markup exclusively
2. **Completeness**: Document all public APIs (modules, classes, functions, methods)
3. **Clarity**: Explain "why" and "what", not just "how"
4. **Cross-references**: Use reST roles (`:class:`, `:func:`, `:mod:`)
5. **Examples**: Include practical usage examples for public APIs
6. **Tone**: Professional, clear, technical but accessible

### Docstring Templates

**Module**:
```python
"""
Brief one-line description.

Longer description of purpose, main capabilities, and fit in the larger system.

The module contains:
* :class:`ClassName` - Brief description
* :func:`function_name` - Brief description

.. note::
   Important caveats about usage or requirements.

Example::

    >>> from module import something
    >>> result = something()
    >>> result
    expected_output
"""
```

**Class**:
```python
class ClassName:
    """
    Brief one-line description.

    Longer explanation of purpose, responsibilities, and usage patterns.

    :param param_name: Description of constructor parameter
    :type param_name: ParamType
    :param optional_param: Description, defaults to ``default_value``
    :type optional_param: ParamType, optional

    :ivar instance_var: Description of instance variable
    :vartype instance_var: VarType
    :cvar class_var: Description of class variable
    :type class_var: ClassVarType

    Example::

        >>> obj = ClassName(param_name=value)
        >>> obj.method()
        expected_result
    """
```

**Function/Method**:
```python
def function_name(param1: Type1, param2: Type2 = default) -> ReturnType:
    """
    Brief one-line description.

    Longer explanation of behavior, algorithm, or important details.

    :param param1: Description of the first parameter
    :type param1: Type1
    :param param2: Description, defaults to ``default``
    :type param2: Type2, optional
    :return: Description of what is returned
    :rtype: ReturnType
    :raises ExceptionType: Description of when raised
    :raises pyfcstm.dsl.error.GrammarParseError: If DSL parsing fails.

    Example::

        >>> result = function_name(arg1, arg2)
        >>> result
        expected_output
    """
```

**Dataclass**:
```python
@dataclass
class DataClassName:
    """
    Brief description of what this dataclass represents.

    :param field1: Description of the first field
    :type field1: Type1
    :param field2: Description of the second field
    :type field2: Type2

    Example::

        >>> obj = DataClassName(field1=value1, field2=value2)
        >>> obj.field1
        value1
    """
    field1: Type1
    field2: Type2
```

### Parameter, Return, and Exception Patterns

```python
:param param_name: Description                           # Required parameter
:type param_name: type_annotation
:param param_name: Description, defaults to ``value``   # Optional parameter
:type param_name: type_annotation, optional
:return: Description of what is returned
:rtype: ReturnType
:return: ``None``.                                       # For None-returning functions
:rtype: None
:raises ExceptionType: When this exception is raised
:raises pyfcstm.dsl.error.GrammarParseError: If DSL parsing fails.
```

### Cross-References and Markup

- `:class:`ClassName``, `:func:`function_name``, `:meth:`Class.method_name``
- `:mod:`module.name``, `:exc:`ExceptionType``, `:data:`variable_name``, `:attr:`attribute_name``
- Instance variables: `:ivar:` / `:vartype:`; Class variables: `:cvar:` / `:type:`
- Inline code: double backticks `` ``value`` `` (not single backticks)

### Inline Markup Boundary Rules

**CRITICAL**: In reST/Sphinx, inline strong emphasis (`**bold**`) and inline literals (``code``) need valid
boundaries on both sides. If plain text touches the opening marker from the left or the closing marker from the right,
the markup may fail to parse and render literally.

**Incorrect**:
- `prefix**text**`
- `**text**suffix`
- `建模**层次状态机**。`
- `前文``code``后文`
- ``code``suffix
- `中文**加粗**文本`
- `中文``code``文本`

**Correct**:
- `prefix **text**`
- `**text** suffix`
- `prefix ``code`` suffix`
- `建模\ **层次状态机**。`
- `**text**.`
- `前文 **加粗** 后文`
- `前文 ``code`` 后文`
- `**加粗**\ 后文`
- ``code``\ 后文

**Preferred Safe Default For Chinese Prose Or Tight Inline Text**:
- `前文\ **加粗**\ 后文`
- `前文\ ``code``\ 后文`

If visible whitespace or punctuation is acceptable, plain spaces or punctuation are fine. If you want the rendered
output to stay visually tight to surrounding Chinese text, prefer `\ ` on both sides as the safest default. Do not
use single backticks for inline code in reST.

**Additional Practical Rules From This Codebase**:
- Do not assume full-width Chinese punctuation is a safe boundary for inline markup. In practice, patterns like
  `**text**（...）` and ``code``（...） may still render as problematic in Sphinx/docutils.
- For inline literals specifically, the most common failure pattern in Chinese docs is a valid opening marker with an
  invalid trailing boundary, especially ``literal`` immediately followed by full-width `（`.
- Common real failure patterns:
  - `**普通详细级别**（默认）`
  - `**1. pip 安装**（推荐）：`
  - `1. **本地事件**（``::``）：作用域限定于源状态的命名空间`
  - `**场景 1：初始进入**（``HierarchyDemo -> Parent -> ChildA``）`
  - ``A.enter``（未定义）
  - `执行 ``A.enter``（未定义）`
  - `检查转换：``A -> B :: Go``（事件匹配！）`
  - `**整数：** ``123``、``0xFF``（十六进制）、``0b1010``（二进制）`
  - `- ``variable_display_mode`` (str)：显示模式 - ``'note'``、``'legend'`` 或 ``'hide'``（默认：``'legend'``）`
- Safe fixes:
  - `**普通详细级别**\ （默认）`
  - `**1. pip 安装**\ （推荐）：`
  - `1. **本地事件**\ （``::``）：作用域限定于源状态的命名空间`
  - `**场景 1：初始进入**\ （``HierarchyDemo -> Parent -> ChildA``）`
  - ``A.enter``\ （未定义）
  - `执行 ``A.enter``\ （未定义）`
  - `检查转换：``A -> B :: Go``\ （事件匹配！）`
  - `**整数：** ``123``、``0xFF``\ （十六进制）、``0b1010``\ （二进制）`
  - `- ``variable_display_mode`` (str)：显示模式 - ``'note'``、``'legend'`` 或 ``'hide'``\ （默认：``'legend'``）`

**Inline Literal Repair Heuristic**:
- If HTML shows a literal leaking as raw ```` and the source already has a valid left boundary, first check whether the
  closing `` is glued to `（`.
- In that case, prefer the minimal repair: add trailing `\ ` after the literal, for example
  `执行 ``A.enter``\ （未定义）`.
- If multiple literals appear in one sentence, repair each bad trailing boundary independently.

**Verification Rule**:
- For bulk `.rst` cleanup, do not trust source regex checks alone.
- Rebuild Sphinx HTML and inspect rendered output for `class="problematic"` spans or literal `**` / ```` that leaked
  through parsing.
- Treat generated HTML as the source of truth when deciding whether inline markup cleanup is complete.

### Examples in Docstrings

```python
Example::

    >>> from pyfcstm.utils.text import normalize
    >>> normalize("Hello World!")
    'Hello_World'
    >>> normalize("test-case")
    'test_case'
```

For CLI examples, use `$` prefix without `>>>`. For FCSTM DSL in Sphinx docs, use `.. code-block:: fcstm`.
For including external FCSTM files: `.. literalinclude:: example.fcstm` with `:language: fcstm`.

**Real example from codebase** ([pyfcstm/entry/generate.py](pyfcstm/entry/generate.py)):
```python
def generate(input_code_file: str, template_dir: str, output_dir: str, clear_directory: bool) -> None:
    """
    Generate code from a state machine DSL file using templates.

    This command reads the DSL file as bytes, decodes it with
    :func:`pyfcstm.utils.auto_decode`, parses it with the grammar entry
    ``state_machine_dsl``, converts the AST to a state machine model, and
    renders output using :class:`pyfcstm.render.StateMachineCodeRenderer`.

    :param input_code_file: Path to the input DSL code file.
    :type input_code_file: str
    :param template_dir: Path to the directory containing templates.
    :type template_dir: str
    :param output_dir: Path to the directory where generated code will be written.
    :type output_dir: str
    :param clear_directory: Whether to clear the output directory before rendering.
    :type clear_directory: bool
    :return: ``None``.
    :rtype: None
    :raises pyfcstm.dsl.error.GrammarParseError: If DSL parsing fails.
    :raises IOError: If reading the input file or writing output files fails.

    Example::

        $ pyfcstm generate -i ./machine.dsl -t ./templates -o ./out --clear
    """
```

### Special Directives

```python
.. note::
   Important information or caveats about usage.
.. warning::
   Critical warnings about potential issues or dangers.
```

### Checklist

- [ ] Brief one-line summary at the top
- [ ] Longer explanation for non-trivial functions/classes
- [ ] All params documented with `:param:` and `:type:`
- [ ] Return value with `:return:` and `:rtype:`
- [ ] All exceptions with `:raises:`
- [ ] Cross-references use reST roles (`:class:`, `:func:`, etc.)
- [ ] Examples for public APIs
- [ ] Inline code uses double backticks
- [ ] Inline `**strong**` and ``literal`` markup has valid left/right boundaries; in Chinese prose or tight inline text, prefer `\ **strong**\` and `\ ``literal``\`
- [ ] Do not leave closing `**` or ```` directly before full-width Chinese punctuation such as `（`; use `\ ` when in doubt
- [ ] For large markup cleanup, verify against generated HTML and look for `class="problematic"`
- [ ] Optional params marked with `, optional`; defaults shown in description

### Anti-Patterns

**DON'T**: Google/NumPy style; omit types (always include `:type:` and `:rtype:`); single backticks for inline code;
`**strong**` or ``literal`` markup glued directly to adjacent text; assuming only the trailing boundary matters;
vague descriptions ("Does something");
bare class/function names without reST roles; volatile implementation details.

**DO**: reST format consistently; explain "why" and "what"; use cross-references; include practical examples;
update docstrings when code changes.

### Common Patterns in pyfcstm

**AST and Model Conversions**:
```python
def to_ast_node(self) -> dsl_nodes.ASTNode:
    """
    Convert this model object to an AST node representation.

    :return: An AST node representing this object.
    :rtype: pyfcstm.dsl.node.ASTNode
    """
```

**State Machine Domain Concepts**: Use domain-specific terminology consistently: states, transitions, events,
lifecycle actions, guards, effects, composite states, leaf states, aspect actions.

**Template and Rendering Context**: Document Jinja2 template integration and expression rendering styles when relevant.

**Real example from codebase** ([pyfcstm/render/render.py](pyfcstm/render/render.py)):
```python
class StateMachineCodeRenderer:
    """
    Renderer for generating code from state machine models using templates.

    This class handles rendering of state machine models into code by combining
    a template directory with a configuration file. It creates a Jinja2
    environment, registers expression rendering styles, and maps template files
    to rendering operations or file copying operations.

    :param template_dir: Directory containing the templates and configuration
    :type template_dir: str
    :param config_file: Name of the configuration file within the template directory,
        defaults to ``'config.yaml'``
    :type config_file: str, optional

    :ivar template_dir: Absolute path to the template directory
    :vartype template_dir: str
    :ivar env: Jinja2 environment used for rendering
    :vartype env: jinja2.Environment

    Example::

        >>> renderer = StateMachineCodeRenderer('./templates')
        >>> renderer.render(my_state_machine, './output', clear_previous_directory=True)
    """
```

## Development Notes

### RST Documentation Generation

```bash
make rst_auto                    # Generate RST for all Python files
make rst_auto RANGE_DIR=model    # Specific directory
python auto_rst_top_index.py -i pyfcstm -o docs/source/api_doc.rst
```

#### File Structure

Paths below are relative to the repository root.

```
<repo root>/
├── auto_rst.py                    # RST generation from Python files
├── auto_rst_top_index.py          # Top-level API index generation
└── docs/source/api_doc/           # Generated RST files
```

#### Best Practices

1. **Start with RST Generation** - Generate RST files first to establish structure
2. **Incremental Updates** - Use `RANGE_DIR` to target specific modules
3. **Review Generated RST** - Commit intentional generated updates together with the code change

**Commit Message Style**: Follow the dominant repository convention from recent history.

- For normal commits, prefer `type(scope): imperative summary`, such as
  `feat(model): add StateMachine.resolve_state path resolver` or
  `test(utils): strengthen fixed-int tests with live Z3 BitVec alignment`.
- Use short lowercase types such as `feat`, `fix`, `docs`, `test`, `refactor`, `chore`; keep the scope lowercase when present
  (`model`, `solver`, `utils`, `makefile`, `verify`, etc.). Omit the scope only when the change genuinely spans the whole repository.
- Write the summary as a concise imperative phrase starting with a lowercase verb (`add`, `update`, `improve`, `align`, `compress`,
  `clean up`); do not add a trailing period.
- For non-trivial changes, add a blank line and then a body. Match the common repository pattern:
  a short overview sentence or paragraph first, followed by `-` bullet points for concrete changes, tests, compatibility notes,
  docs updates, or behavior clarifications.
- When a bullet needs to wrap, continue it on the next line with indentation rather than starting a new bullet.
- Preserve standard trailers when applicable, especially `Co-Authored-By: Name <email>`.
- Merge commits should keep the generated style used in history, such as `Merge branch 'main' into dev/...` or
  `Merge pull request #52 from HansBug/dev/fixed`.

See [pyfcstm/llm/fcstm_grammar_guide.md](pyfcstm/llm/fcstm_grammar_guide.md) and
[pyfcstm/llm/fbmcq_language_guide.md](pyfcstm/llm/fbmcq_language_guide.md) for
the packaged LLM guides.

### GitHub Issue and Pull Request Label Governance

The repository label taxonomy is a maintained project contract, not an informal collection of tags. Apply it to every
issue and pull request, including automated, historical, closed, and merged items. Labels classify durable intent and
ownership; they must not duplicate temporary review, CI, or branch state that GitHub already records natively.

#### Required Axes

| Work item | Required labels | Optional labels | Lifecycle authority |
| --- | --- | --- | --- |
| Issue | Exactly one ``kind:*``, exactly one ``status:*``, and one to four ``area:*`` labels | ``role:*``, ``scope:*``, and community modifiers | ``status:*`` plus the GitHub issue state and close reason |
| Pull request | Exactly one ``kind:*`` and one to four ``area:*`` labels | ``role:*``, ``scope:*``, and automation/community modifiers | GitHub Open/Draft/Ready/Merged/Closed state; do not add ``status:*`` labels |

Use exactly one kind because it describes the primary deliverable:

| Label | Use when the primary deliverable is |
| --- | --- |
| ``kind: bug`` | A correction for confirmed incorrect behavior or a regression |
| ``kind: design`` | A technical design, implementation plan, contract freeze, or executable prototype plan |
| ``kind: documentation`` | Documentation or packaged guidance rather than runtime behavior |
| ``kind: feature`` | A new user-facing or developer-facing capability |
| ``kind: maintenance`` | Refactoring, cleanup, tests, tooling, dependencies, CI maintenance, or repository health |
| ``kind: release`` | Release preparation, publishing, delivery artifacts, or acceptance packaging |
| ``kind: research`` | Evidence gathering, comparison, benchmarking, or roadmap research |
| ``kind: security`` | Credential exposure, vulnerability handling, or security hardening |

Area labels are multi-select ownership boundaries. Use only areas that are central to the requested work or delivered
change. Routine tests, docstrings, generated API RST, changelog text, or a small CI edit do **not** by themselves justify
``area: testing``, ``area: documentation``, or ``area: ci``. If more than four areas appear necessary, narrow the work
item or keep secondary impact in the body instead of turning the label list into a changed-file inventory.

The current area boundaries are:

- ``area: bmc`` for bounded model checking and FBMCQ behavior.
- ``area: ci`` for workflow routing, runners, and cross-platform gates.
- ``area: cli`` for command-line entry points and human-facing command behavior.
- ``area: diagnostics`` for diagnostics, inspect reports, repair metadata, and diagnostic schemas.
- ``area: documentation`` for Sphinx, guides, references, and generated documentation as a primary deliverable.
- ``area: dsl`` for FCSTM/FBMCQ grammar, AST, language semantics, and syntax highlighting contracts.
- ``area: editor`` for jsfcstm, VS Code, LSP, editor packaging, and editor workflows.
- ``area: llm`` for LLM-facing guides, schemas, and evaluation assets.
- ``area: model`` for the core state-machine model and validation behavior.
- ``area: numeric`` for numeric semantics, fixed-width types, and arithmetic policy.
- ``area: packaging`` for packages, bootstrap/self-check, frozen artifacts, resources, and publishing.
- ``area: security`` for credentials, vulnerabilities, security response, and hardening.
- ``area: simulation`` for ``SimulationRuntime`` and executable semantic behavior.
- ``area: sysdesim`` for SysDeSim/DAMNX conversion and compatibility work.
- ``area: templates`` for the template renderer, built-in templates, and generated runtimes.
- ``area: testing`` for test contracts, shared fixtures, coverage policy, and QA infrastructure as primary work.
- ``area: tooling`` for repository-local tools, linting, automation helpers, and maintenance utilities.
- ``area: verification`` for solver, topology, structural verification, and verification APIs.
- ``area: visualization`` for PlantUML, ELK, diagrams, geometry, and rendered images.

#### Issue Status Lifecycle

Every issue must carry exactly one status label, and the status must be updated before or together with a close/reopen
operation:

At creation, choose the issue's kind, one to four primary areas, and the status that reflects its actual maturity. Use
``status: proposed`` for unresolved proposals, ``status: planned`` only after backlog acceptance, ``status: ready`` only
after implementation boundaries and acceptance criteria are complete, and ``status: reference`` for intentionally open
evidence or roadmap records. Do not default every new issue to ``planned`` or ``ready``.

| Label | Meaning and transition rule |
| --- | --- |
| ``status: proposed`` | The proposal needs a decision or material requirements clarification |
| ``status: planned`` | The work is accepted into the backlog, but implementation has not started |
| ``status: ready`` | Scope, boundaries, dependencies, and acceptance criteria are implementation-ready |
| ``status: in progress`` | Implementation or an associated active pull request is underway |
| ``status: blocked`` | Progress is stopped by a named dependency, decision, credential, or external condition |
| ``status: reference`` | The open issue is an evidence, research, or roadmap reference rather than an active implementation queue |
| ``status: completed`` | The promised work was delivered; use before closing with the GitHub ``completed`` reason |
| ``status: duplicate`` | Another linked issue is authoritative; use before closing with the GitHub ``duplicate`` reason |
| ``status: superseded`` | A newer linked design or implementation replaces this issue; close as ``not planned`` |
| ``status: not planned`` | The work will not be pursued under the current roadmap; close as ``not planned`` with a reason |

When reopening an issue, replace its closed status with the correct open status in the same operation. A merged PR does
not automatically prove that an issue is complete: first verify the issue acceptance criteria and any required follow-up
work, then set ``status: completed`` and close it.

#### Pull Request Creation and Structure

- Add one ``kind:*`` and one to four primary ``area:*`` labels when the PR is opened. Update them if the implementation
  scope changes materially. A tracking issue can seed the area choice, but the PR labels must describe the actual diff.
- Add ``role: umbrella`` when the PR coordinates multiple dependent PRs or aggregates their delivery into a parent
  branch. Add ``role: sub-pr`` when its base is an umbrella or stacked branch. A nested aggregate PR may carry both.
- An issue may use ``role: umbrella`` when it coordinates several issues or PRs. ``role: sub-pr`` is PR-only.
- Add ``scope: non-main`` only when the branch or artifact is intentionally excluded from ``main``. A normal sub-PR
  targeting an umbrella branch must **not** receive this label merely because its immediate base is not ``main``.
- Do not add ``status:*`` to PRs. GitHub Draft/Ready/Open/Merged/Closed state, checks, reviews, and mergeability are the
  authoritative PR lifecycle signals. Keep classification labels after merge or closure for historical searchability.
- Dependency and bot-managed PRs still require ``kind: maintenance`` and an owning ``area:*`` label. Preserve automation
  labels such as ``dependencies``, ``javascript``, and ``github_actions``.

#### Adding, Renaming, and Removing Labels

- Add a label only for a durable, repeated, queryable classification need. Do not create labels for one issue number,
  one PR slice, a roadmap phase, a temporary reviewer state, a branch name, a target commit, or a one-off experiment.
- Use lowercase namespaced axes: ``kind:*``, ``area:*``, ``status:*``, ``role:*``, and ``scope:*``. Prefer extending an
  existing label description or using multiple existing areas before adding a narrowly synonymous label.
- New labels require a concise description that states both inclusion and exclusion boundaries. Reuse the axis color
  family so the GitHub label list remains scannable; color alone must never carry semantic meaning.
- Rename an established label through GitHub's label rename operation so existing associations move atomically. Before
  deleting a label, search open and closed issues/PRs, migrate every association, update this section and any automation,
  then verify the old name has zero uses.
- ``bug``, ``enhancement``, ``documentation``, ``duplicate``, ``invalid``, and ``wontfix`` are legacy compatibility
  labels; do not add them manually. ``good first issue``, ``help wanted``, and ``question`` are optional community
  modifiers. Bot labels remain outside the primary taxonomy and may coexist with it.
- Use GitHub Milestones for target versions or delivery windows instead of creating version labels. Add a priority axis
  only after the repository adopts an explicit prioritization process with stable definitions.

For a bulk label migration, first generate a dry-run manifest containing each item number, state, base/head, linked
issue, changed paths, proposed labels, and classification reason. Review closed-unmerged PRs, empty PRs, umbrella
relationships, and non-main branches manually. Add new labels before removing legacy labels, preserve bot-managed labels,
and finally read back every open/closed/merged item to prove the required-axis invariants. Never treat a successful API
exit code as sufficient evidence for a repository-wide migration.

### `gh` / `glab` Identity Rule

Any `gh` or `glab` invocation that acts on behalf of a user (viewing private data, creating issues/PRs/MRs, commenting, approving, pushing releases, etc.) MUST run as an identity whose login/email matches the current repo's `git config user.name` and `git config user.email`. Running under whatever account happens to be "active" in the CLI is NOT acceptable — tokens silently carry over the wrong identity across repos and produce PRs/comments authored by the wrong user.

Mandatory procedure before running `gh` / `glab`:

1. Read the repo identity:

   ```bash
   git -C . config user.name
   git -C . config user.email
   ```

2. Enumerate CLI-available identities and confirm one matches BOTH the name and the email above:

   ```bash
   gh auth status           # GitHub: lists all logged-in accounts, active flag, scopes
   glab auth status         # GitLab: lists hosts and usernames
   ```

   If no authenticated identity matches the repo's `user.name` / `user.email`, STOP. Do not fall back to the currently active account. Ask the user to `gh auth login` / `glab auth login` with the correct identity, or to tell you which stored identity should map to this repo.

3. Once the matching identity is known, DO NOT rely on `gh auth switch` — that mutates global CLI state and can leak into unrelated repos/sessions. Instead, resolve that identity's token and force it inline as an environment variable directly in front of every `gh` / `glab` command in the same command line. This scopes the override to that single process.

Concrete executable examples:

```bash
# GitHub — always prefix with the resolved token for the matching login.
# The --user flag picks the exact stored account, regardless of which is "active".
GH_TOKEN="$(gh auth token --user HansBug)" gh pr list
GH_TOKEN="$(gh auth token --user HansBug)" gh pr create --title "..." --body "..."
GH_TOKEN="$(gh auth token --user HansBug)" gh pr view 123 --json title,author,state
GH_TOKEN="$(gh auth token --user HansBug)" gh api user --jq '.login'   # verify: must print HansBug

# Multiple gh calls in one shell line — prefix each, or export for a single subshell:
( export GH_TOKEN="$(gh auth token --user HansBug)"; \
  gh pr list && gh pr view 123 )

# GitLab — same pattern. glab honors GITLAB_TOKEN (and GITLAB_HOST for self-hosted).
GITLAB_TOKEN="$(glab config get token -h gitlab.com)" glab mr list
GITLAB_TOKEN="$(glab config get token -h gitlab.example.com)" GITLAB_HOST=gitlab.example.com \
  glab mr create --title "..." --description "..."
```

Verification step (do this once per session, before the first state-changing call):

```bash
# GitHub: the login printed here MUST equal `git config user.name` (or its mapped GitHub login),
# and `gh api user --jq '.email'` — when non-null — MUST equal `git config user.email`.
GH_TOKEN="$(gh auth token --user <login>)" gh api user --jq '.login, .email'

# GitLab:
GITLAB_TOKEN="$(glab config get token -h gitlab.com)" glab api user --jq '.username, .email'
```

Hard rules:

- Never run `gh pr create`, `gh pr merge`, `gh pr comment`, `gh release create`, `gh issue create/comment`, `glab mr create/merge/comment`, `glab issue create/comment`, or any other state-changing call without the inline token prefix scoped to the matching identity.
- Never use `gh auth switch` / `glab auth set-default` as a substitute — those are process-global and violate this rule.
- If `gh auth token --user <login>` returns empty or errors, STOP and surface the problem to the user; do not silently fall through to the active account.
- Read-only, non-sensitive queries that do not depend on identity (e.g., `gh api repos/owner/repo --jq '.default_branch'` on a public repo) may skip the prefix, but when in doubt, prefix anyway — the cost is zero.

### ANTLR Grammar Modifications

When modifying [pyfcstm/dsl/grammar/GrammarParser.g4](pyfcstm/dsl/grammar/GrammarParser.g4) or
[pyfcstm/dsl/grammar/GrammarLexer.g4](pyfcstm/dsl/grammar/GrammarLexer.g4):

1. Ensure Java is installed
2. `make antlr` - download ANTLR jar (only needed once)
3. `make antlr_build` - regenerate both FCSTM and FBMCQ parser code, or `make fcstm_antlr_build` when intentionally refreshing only the FCSTM generated files
4. Update [pyfcstm/dsl/listener.py](pyfcstm/dsl/listener.py) and [pyfcstm/dsl/node.py](pyfcstm/dsl/node.py) if grammar structure changes
5. Update syntax highlighting:
   - [pyfcstm/highlight/pygments_lexer.py](pyfcstm/highlight/pygments_lexer.py) (Pygments lexer, reference implementation)
   - [editors/fcstm.tmLanguage.json](editors/fcstm.tmLanguage.json) (TextMate grammar)
6. `python editors/validate.py` - verify all 20+ checkpoints pass (100% required)

**Operator Ordering**: Multi-character operators before single-character ones:
- `**` before `*`; `<<` before `<`; `<=`, `>=`, `==`, `!=` before `<`, `>`, `!`; `&&`, `||` before `!`

**Adding New Keywords**: [pyfcstm/dsl/grammar/GrammarParser.g4](pyfcstm/dsl/grammar/GrammarParser.g4) or
[pyfcstm/dsl/grammar/GrammarLexer.g4](pyfcstm/dsl/grammar/GrammarLexer.g4) → `make antlr_build` →
update [pyfcstm/highlight/pygments_lexer.py](pyfcstm/highlight/pygments_lexer.py) (appropriate `words()` group) →
update [editors/fcstm.tmLanguage.json](editors/fcstm.tmLanguage.json) (keywords repository section) →
`python editors/validate.py`.

When modifying [pyfcstm/bmc/grammar/BmcQueryParser.g4](pyfcstm/bmc/grammar/BmcQueryParser.g4) or
[pyfcstm/bmc/grammar/BmcQueryLexer.g4](pyfcstm/bmc/grammar/BmcQueryLexer.g4):

1. Ensure Java is installed.
2. `make antlr` - download the shared ANTLR jar and install the matching Python runtime.
3. `make antlr_build` - regenerate both FCSTM and FBMCQ parser code so routine grammar refreshes keep both generated sets current; use `make fbmcq_antlr_build` only when intentionally refreshing just the FBMCQ generated files.
4. Keep `pyfcstm/bmc/grammar/` generated files in the commit together with the grammar source changes.
5. Run the BMC query grammar tests, for example `pytest test/bmc/test_query_grammar.py -v`.

The BMC query grammar is intentionally independent from the main FCSTM DSL grammar. Do not modify
[pyfcstm/dsl/grammar/](pyfcstm/dsl/grammar/) when the task only changes `.fbmcq` parsing, and keep editor
highlighting or jsfcstm grammar support with the editor-facing implementation work instead of the core query grammar.

### Template Development

Current built-in template layout and release flow:

- Repository template sources live under [templates/](templates/)
- Packaged built-in template assets live under [pyfcstm/template/](pyfcstm/template/)
- `make tpl` refreshes packaged template zip assets and `index.json`
- After modifying repository template sources, run `make tpl` before template-related unit tests so the packaged built-in templates used by tests are up to date
- The CLI extracts built-in templates first, then hands the extracted directory to `StateMachineCodeRenderer`
- The current reference implementation is [templates/python/](templates/python/), with tests in
  [test/template/python/](test/template/python/)

Template directories must contain:
- `config.yaml`: Defines `expr_styles`, `stmt_styles`, `globals`, `filters`, `tests`, `ignores`
- `.j2` files: Jinja2 templates with state machine model as context
- Static files: Copied directly to output (preserve directory structure)

Key template objects:
- `model`, `model.walk_states()`
- `state.name`, `state.is_leaf_state`, `state.transitions`, `state.parent`
- `transition.from_state`, `transition.to_state`, `transition.guard`, `transition.effects`

Use `{{ expr | expr_render(style='c') }}` to render expressions in target language syntax.
Use `{{ stmt | stmt_render(style='python') }}` or `{{ action.operations | stmts_render(style='python') }}`
for executable operation blocks. Do not use `operation_stmt_render` / `operation_stmts_render` when the goal is target-language runtime code; those are for DSL echo text.

For built-in template work, the current design bar is defined by the `python` template:

- Behavioral parity with `pyfcstm.simulate.SimulationRuntime` is a hard requirement, not a best effort. Future built-in language templates should be validated against the simulator with alignment tests.
- Full semantic-alignment coverage is required when a built-in runtime template claims parity with the simulator. Do not ship a new language template on a cherry-picked subset of alignment cases; every applicable alignment scenario and representative example expected for that runtime family must be covered unless an exclusion is explicitly justified and documented.
- Generated artifacts should be as self-contained as the target language reasonably allows. Prefer standard-library or language-core features and avoid introducing third-party runtime dependencies unless there is a very strong reason.
- The target language version and platform envelope should be broad and explicit. Match the spirit of the Python template: low dependency footprint, wide version compatibility, and cross-platform behavior.
- Do not require users to edit generated files to implement abstract behavior. Instead, expose stable, language-idiomatic extension points for abstract actions and related hooks. The Python template uses protected hook override methods as the reference pattern.
- Preserve naming clarity for generated extension points so DSL authors can map states, actions, and abstract behavior back to code quickly, ideally with IDE completion support.
- Keep public integration surfaces, generated README files, and generated-file guidance clear and inspectable. Generated
  implementation bodies may be mechanical and performance-oriented, but they must still look professional enough for
  downstream integration.
- Ensure the final generated code, generated support files, and generated README examples satisfy the corresponding
  pragmatic formatter flow for representative outputs. Formatter/linter gates are not absolute style goals; rare
  formatter-only edge cases may be documented as non-blocking when runtime semantics, performance, compatibility, and
  simulator/template alignment remain correct.
- For changes to [templates/python/](templates/python/), verify representative generated `machine.py` outputs with both `ruff check` and
  `ruff format --check`. Ordinary representative output that fails lint or formatting is not ready; rare extreme
  formatter-only rewrites fall under the non-blocking exception policy above when explicitly justified.
- When adding a new built-in template, update all of the following together: [templates/](templates/), packaged template assets, CLI/template metadata, maintainer docs, generated docs if applicable, and the corresponding tests.

### Template README maintenance

Generated `README*.md.j2` guides must teach a complete downstream integration using only the generated directory: construction with parameters, numeric input readers, action hooks, events, cycles, outputs, failures and recovery. Template-source `README*.md` guides explain maintenance: source ownership, runtime invariants, coupled changes and concrete verification commands. Follow [the template README authoring rules](templates/README.md#generated-readme-authoring-rules).

Keep one complete Quick Start and one consistent API surface per generated guide. Extend that program in later fragments instead of recreating partially configured instances. When an API changes, revise existing explanations, examples and reference tables together and remove obsolete duplicates. C++ guides use wrapper operations throughout; input/action/event callbacks retain their documented C signatures. Keep prose paragraphs on one physical line in source and rendered Markdown; code, lists, tables and Jinja control structures keep necessary line breaks. English and Chinese guides must stay structurally equivalent.

Inspect source/rendered layout, equivalent bilingual examples and anchors. Execute generated example tests with combined role/action/event models, optional-feature omissions, repeated input acquisition, actual action invocation, committed results, failures/retry and hot restoration. A successful process exit is not proof that the documented cycle succeeded. Inspect rendered guides and use a fresh downstream-only review for substantive restructuring. Keep maintainer-document checks outside pytest and generated behavioral examples inside pytest.

### Testing Strategy

#### Docstring Example Gate

`make doctest` runs every `>>>` example under [pyfcstm/](pyfcstm/) through
`pytest --doctest-modules` and requires all of them to pass. It is intentionally
**outside** the `pytest -m unittest` suite: docstring examples are a
documentation-correctness contract, not a unit-test contract. They exercise happy
paths the unit suite already covers, so the gate is not wired to `--cov` and must
never gate on coverage. It also does **not** validate prose -- `DocTestParser`
only executes `>>>` blocks, so a wrong sentence passes the gate; do not read a
green gate as "the documentation has been verified".

- **There is no known-failure list.** An example that cannot run is a defect to
  fix, not an exemption to record. `# doctest: +SKIP` hides the problem instead
  of solving it and must not be used to get the gate green; an example that
  genuinely cannot be executed should stop being presented as an executable
  example, and become prose or a plain code block instead.
- The gate is a plain pytest invocation, kept that way on purpose. An earlier
  version wrapped it in a runner that compared node-id sets against a ledger,
  and that runner discarded pytest's exit code -- so a mistyped `--scope`
  collected nothing, found no unlisted failure, and reported success. Plain
  pytest exits 4 on an unresolvable path and `make` propagates it, so that whole
  class of silent pass cannot occur.
- `make doctest` depends on `build_assets`. `pyfcstm/diagram` docstrings render
  real SVG and PNG through packaged assets, so a checkout without them fails
  seven examples for a reason that has nothing to do with documentation. CI
  therefore needs Node 20, because `build_assets` runs `npm ci`.
- The gate needs `pyfcstm` installed (`pip install -e .`).
  `pyfcstm.highlight.pygments_lexer` calls `get_lexer_by_name("fcstm")`, which
  Pygments resolves through the `pygments.lexers` entry point in `setup.py`, so a
  bare checkout fails two examples no reader would ever hit. `setup.py` refuses
  to build while the diagram assets are absent, so `make build_assets` has to
  precede `pip install -e .`.
- Option flags are pinned to
  `ELLIPSIS IGNORE_EXCEPTION_DETAIL DONT_ACCEPT_TRUE_FOR_1`, matching
  `sphinx.ext.doctest`'s `doctest_default_flags`. pytest's own default is
  `ELLIPSIS` alone and setting the ini value replaces it rather than extending
  it, so always list the full set.
- Narrow a run with `make doctest DOCTEST_SCOPE=pyfcstm/bmc` while iterating. CI
  additionally runs the examples in the files a push touched before the full run,
  so a contributor sees the relevant failures at the top of the log; that step
  can fail the job on its own, which is safe because its scope is a subset of the
  full run's.
- Do not pass pytest arguments that leave examples unexecuted: `-k`,
  `--collect-only`, `--deselect`, `--ignore`, `-x`, `--maxfail`, or
  `pytest-xdist`'s `-n`. A green result only means something if every example
  that exists actually ran.
- Examples needing files, directories, or a specific working directory get them
  through [tools/doctest_plugin.py](tools/doctest_plugin.py) rather than by
  rewriting the docstring into something a reader cannot copy. The plugin already
  runs every example in a throwaway working directory, so file-writing examples
  cannot pollute the checkout.
- Names that can be written as a plain `>>> import` inside the docstring must be
  written there, so the example stays copy-pasteable. The plugin injects a
  deliberately small set of names that cannot be inlined; every one of them
  belongs in the table below with the call that produces it, and adding to the
  table requires a reviewer decision recorded in the pull request.

  | Injected name | Produced by |
  |---|---|
  | `DEMO_DSL` | `tools/doctest_plugin.py`'s `DEMO_DSL` constant: a small machine whose root state is `System` and whose leaf `Active` declares `enter abstract Init` and `during abstract Monitor` |

#### Self-Check Boundary

The self-check entry point (``pyfcstm --self-check``) is a deployment
diagnostic for artifacts that have already passed the unit-test matrix, full CI
gates, and CLI build checks. Those pre-release gates own implementation
correctness and are required before publishing a wheel or standalone CLI.
Self-check must not duplicate that work or become a second functional-test
suite. It instead exercises the installed/unpacked artifact in the user's
current environment to detect missing packaged resources, unavailable runtime
dependencies, installation-path problems, platform compatibility issues, and
optional visualization availability (for example Java/PlantUML); optional
visualization failures are reported as warnings when the core runtime remains
usable. Its output should retain enough environment metadata, subprocess
stdout/stderr, and traceback detail to diagnose deployment failures. A passing
self-check is evidence that this deployment is usable under the observed
conditions, not a replacement for unit tests or release CI.

#### Public API And Normal-Path Test Boundary

All tests, including deliberately adversarial ones, must exercise the code through its public API and the normal
business usage chain: parse a DSL/query text, build a model, run an engine or renderer, call a documented public
constructor or function, or invoke the CLI. Tests exist to protect behavior that a real caller can reach. They are not
a venue for prying the implementation open to manufacture states the product cannot produce.

Out of bounds — do not write these, and remove them when found:

- **Type impostors / hostile stand-ins.** Objects that lie about their type (a class whose `__eq__`, `__hash__`,
  `__str__`, `__index__`, or `__class__` fakes a primitive) in order to slip past a validation gate.
- **Forged internal state.** Using `dataclasses.replace`, direct `__dict__` writes, `object.__new__`, deserialization
  hooks such as `__setstate__`, or a subclass override to build an object that no public code path constructs, and then
  asserting on it. `dataclasses.replace` remains fine when it produces a **valid** variant a caller could have built
  directly.
- **Private-helper archaeology.** Reaching past the public surface to assert the behavior of a private function,
  private method, or module-private guard whose only caller already has public coverage.
- **Monkeypatching internals to force unreachable branches.** Patching a module attribute so an otherwise impossible
  branch executes, purely to colour in a coverage line.
- **Source-syntax scanning as an invariant.** Enumerating call sites with `ast`/regex to prove a property about the
  implementation. If a property must hold, enforce it where the value is produced and observe it from real runs.

In bounds, and still adversarial: wrong-but-plausible inputs through public entry points (a bad query text, an invalid
public constructor argument, a malformed CLI flag, a hostile-looking DSL file), boundary values, real degradation and
timeout paths, JSON round-trips through the published schema, and cross-checking two public surfaces against each
other.

These boundary cases decide themselves the same way every time:

- **A mixed test function is split, not deleted.** When one test holds both in-bounds and out-of-bounds assertions, keep
  the in-bounds part — folding it into an existing parametrized table where one exists — and remove only the rest.
  Deleting the whole function silently drops coverage of behavior a real caller reaches.
- **Removing a test means deciding about its guard.** If the only thing that reached a production guard was an
  out-of-bounds test, say what happens to the guard in the same change: keep it as stated defensive code, or remove it.
  Leaving it unmentioned accumulates dead defense that nothing reaches and nothing describes. A guard that a public
  surface *can* reach is not dead — check whether the type is exported and documented before concluding it is
  unreachable, because two public surfaces disagreeing about which values exist is itself an in-bounds finding.
- **Adding, removing or reordering a guard means rechecking what its tests now prove.** Guards on one value shadow each
  other: inserting a stricter check ahead of a looser one makes the looser one unreachable, and deleting a redundant
  check can move the live refusal into a handler that nothing reached before. The tests keep passing either way, so they
  stop proving what their names say. After changing a guard, verify which branch a test actually lands in — replacing
  the branch body with a raise, or removing the guard and watching the test go red, both settle it in one run — and fix
  the comment or docstring that describes it.
- **Subclassing is in bounds where subclassing is the documented extension point**, such as a generated runtime's
  override hooks. It is out of bounds only where the value is a closed vocabulary that no caller is invited to extend.
  Likewise, fault injection is a real degradation path when it simulates what an external dependency actually does — a
  solver returning `unknown`, a timeout, a failing filesystem call — and is forcing an unreachable branch when it
  patches an internal invariant helper to a value the system cannot hold.

This is also a **review standard**. A review finding whose only reproduction requires one of the out-of-bounds
techniques above is not a legitimate finding, and must not be graded as blocking; say so and move on instead of
building machinery to satisfy it. Genuinely unreachable states need no runtime guard — if a line cannot be reached
through any public path, the correct outcome is to leave it unguarded and untested, or to delete it, not to invent an
exotic construction that reaches it. When a guard is genuinely warranted, put it where the value enters the system and
prove it with a normal-path fixture. Over-design produced by chasing hack-only findings must be removed, not preserved
for its test count: a smaller suite that mirrors real usage is worth more than a larger one that documents impossible
states.

- Tests in [test/](test/); use `@pytest.mark.unittest`
- Unit tests must not depend on local files ignored by version control (for example, gitignored files).
- Unit test suites must be strictly self-contained within their owning test tree. Python tests may use fixtures,
  helpers, and expected data under [test/](test/), and jsfcstm tests may use fixtures, helpers, and expected data under
  [editors/jsfcstm/test/](editors/jsfcstm/test/); neither side may read from, execute, import from, or assume the
  presence of the other side's test tree. A Python unit test must still run if
  [editors/jsfcstm/](editors/jsfcstm/) is removed, and a jsfcstm unit test must still run if [test/](test/) is removed.
- When both Python and jsfcstm need to cover the same behavior, duplicate the DSL text, expected diagnostics,
  snapshots, or fixtures as checked-in literals/files inside each side's own test tree. Do not share unit-test
  fixtures across those trees, do not shell out to the other runtime (for example Python tests invoking Node.js or
  jsfcstm tests invoking Python), and do not rely on build artifacts from the other side.
- Unit tests may import the production code under test and use production assets through the public runtime/build
  entry points, but test-only data, helper scripts, and golden outputs must live in the corresponding test tree.
- Unit tests under [test/](test/) should keep production [pyfcstm/](pyfcstm/) behavior as the primary code under test, with
  test-tree files acting as fixtures, helpers, schemas, harnesses, and expected data for that behavior.
  It is acceptable to test fixture loaders, schema validation, and harness behavior when those checks protect
  production-behavior fixture execution or prevent test-semantics drift. Do not add pytest cases whose primary
  assertion target is only test-tree documentation or maintenance metadata, such as README inventory tables or
  migration indexes. If fixture inventories, test documentation, or other test-tree maintenance data need executable
  validation, put that check in a maintenance command outside the unit-test suite (for example under [tools/](tools/)) and run
  it explicitly.
- Python unit tests must enter built-in template behavior through production package/runtime surfaces. Tests may use
  packaged template assets through `pyfcstm.template`, `pyfcstm.template.extract_template(...)`,
  `pyfcstm.template.list_templates()`, `pyfcstm.template.get_template_info(...)`,
  `StateMachineCodeRenderer` pointed at an extracted packaged template, or CLI paths such as
  `pyfcstm generate --template ...`. Tests may also create throwaway templates under their own temporary directories or
  under [test/](test/) when the test target is the renderer itself.
- Python unit tests must not directly read, render, compare, or assert against repository root `templates/` source
  directories. Avoid source-layout shortcuts such as `_REPO_ROOT / "templates"`,
  `Path(__file__).parents[...] / "templates"`, or `os.path.join(..., "templates")` in [test/](test/) when the behavior
  under test can be reached through packaged template assets or public CLI/runtime entry points.
- Python unit tests must not import `tools.*`, execute `tools.*`, or assert private helper behavior from maintenance
  scripts. Packaging, release, source-template packaging, source-install smoke, symlink/stub resolution, and similar
  maintenance checks should live as explicit commands under [tools/](tools/) or Makefile targets, not as default
  `pytest -m unittest` cases. Do not delete that coverage when migrating it out of pytest; keep a reproducible
  maintenance command.
- Keep generated README executable documentation tests in pytest when they validate runnable quick starts,
  compile/run commands, formatter-friendly code blocks, public API examples, or integration commands emitted by
  generated artifacts. Do not use pytest primarily to assert repo-source maintainer README wording, prose inventories,
  comment-only text, or documentation synchronization that is not production behavior.
- Native template tests are part of the unit-test contract when they verify generated runtime behavior. C / C++ /
  C++ wrapper native compile, native run, CMake, ctypes, formatter, and native alignment checks must be preserved when
  their inputs are generated through packaged template or public API paths.
- `make unittest` intentionally depends on `make tpl` so packaged built-in template assets are refreshed before the
  Python unit-test suite runs. Do not remove that dependency merely to avoid packaging work in tests; instead, keep
  pytest on packaged/public inputs and move source-template maintenance coverage to explicit tooling commands.
- Run `make resource_ownership_check` when adding or moving a call that acquires something needing an explicit
  release -- a descriptor, temporary file, temporary directory, subprocess, socket or lock. It is an AST scan, so it
  is version-independent and takes under a second. See rules 6-12 of the Exception Handling Policy for what it covers
  and, just as importantly, the three classes it cannot see.
- Run `make test_boundary_check` when changing test infrastructure, template tests, maintenance tooling, or
  repository guidance that affects the pytest boundary. This command is a pytest-external guard for direct `tools.*`
  imports/execution, repo-root `templates/` access, and source-install smoke markers under [test/](test/).
- Shared test utilities and fixtures in [test/testings/](test/testings/)
- Sample DSL files in [test/testfile/sample_codes/](test/testfile/sample_codes/) (auto-generate tests via `make sample`)
- Negative cases in [test/testfile/sample_neg_codes/](test/testfile/sample_neg_codes/)
- Test timeout: 300 seconds (configured in [pytest.ini](pytest.ini))
- Built-in template coverage lives under [test/template/](test/template/)
- For built-in templates, keep at least these layers when applicable:
  renderer/template extraction tests, generated-artifact tests, runtime-alignment tests against `SimulationRuntime`, and CLI path tests for `pyfcstm generate --template ...`
- For runtime templates that mirror an existing built-in runtime family, treat the reference alignment corpus as the minimum bar. Do not silently drop examples or keep only the easy cases; the final template is not ready until the full intended semantic-alignment set passes.
- For `C` / `C++` template unit tests and generated-runtime build checks, use `cmake` as the build driver instead of trying to hand-discover or manually orchestrate the host C compiler toolchain. The test contract should be expressed in terms of `cmake` configure/build success.

### Dependencies

Core ([requirements.txt](requirements.txt)): `antlr4-python3-runtime==4.9.3`, `jinja2>=3`, `pyyaml`, `click>=8`, `hbutils>=0.14.0`,
`pathspec`, `z3-solver<=4.15.4` (constraint solver), `prompt_toolkit>=3.0.0` + `rich>=13,<14` (simulation REPL UI),
`pygments>=2.10.0` (syntax highlighting), `unidecode`, `chardet`. Development
([requirements-dev.txt](requirements-dev.txt)): `ruff<0.16`, `antlr4-python3-runtime==4.9.3`,
`cairosvg`, `Pillow`.

### Documentation Editing

**CRITICAL RULE**: Always edit source files only. Never edit generated files directly—they will be overwritten.

#### Documentation Authoring Discipline

Before adding, restructuring, or substantially expanding user-facing documentation, read
[docs/documentation_authoring.md](docs/documentation_authoring.md). That file is repository-maintainer guidance, not a
Sphinx toctree page; it is intentionally made discoverable through this `CLAUDE.md` entry.

Documentation changes must start from a concrete coverage inventory and must preserve the separation between Tutorials,
How-to Guides, Explanations, and Reference material. Use real commands, real outputs, explicit failure boundaries,
traceable generated resources, synchronized language variants where applicable, and the Chinese terminology discipline
below. Review documentation PRs against that guide, in addition to the reST, generated-file, and
multilingual rules in this section.

The depth gate in [docs/documentation_authoring.md](docs/documentation_authoring.md) is a merge-blocking rule, not a
suggestion. For substantial documentation PRs, especially PRs created to repair thin docs, reviewers must verify every
required inventory field, every role-specific depth requirement, every runnable example/output requirement, every
reference row/counterexample requirement, every diagram/visual-evidence requirement, bilingual parity, migration records,
and verification evidence. If any required item is missing and not explicitly removed from scope with ownership assigned
to another page, reject ready-to-merge status until it is fixed. A green Sphinx build, drift checker, or CI run does not
override this authoring gate.

Treat this as a hard stop during implementation and review: do not mark a substantial documentation PR ready, do not
write a ready-to-merge summary, and do not merge on the user's behalf when any applicable item in
[docs/documentation_authoring.md](docs/documentation_authoring.md) is unsatisfied. The PR body or a linked PR comment
must record the human depth review, including page-role ownership, runnable examples or explicit schematic boundaries,
generated-resource and visual evidence, bilingual parity, and verification commands. Missing even one required item is a
blocking defect, regardless of passing CI.

Apply the whole guide as written, including newly added module-specific or language-specific rules. Do not cherry-pick
only the convenient parts of [docs/documentation_authoring.md](docs/documentation_authoring.md): if a changed Chinese page,
reference table, how-to task, explanation trace, generated resource, migration note, or verification record falls under a
documented requirement, that requirement must be checked and satisfied before ready/merge.

For BMC documentation and CLI-facing examples, property truth is the primary user conclusion. Never present raw
SAT/UNSAT as though it universally meant success or failure; translate through property polarity and preserve the
bounded-result caveat. Human terminal examples must cover `--color auto|always|never`, including `NO_COLOR`, TTY, and
forced-pipe behavior; files and JSON remain ANSI-free. Machine and LLM examples consume the versioned JSON contract
instead of scraping human text or timing.

#### Documentation Structure

Files in [docs/source/](docs/source/):
- `*.rst`/`*.md`: Documentation pages
- `*.mk`: Makefile fragments for resource generation
- [conf.py](docs/source/conf.py): Sphinx configuration
- Subdirectories include [tutorials/](docs/source/tutorials/), [api_doc/](docs/source/api_doc/),
  [_static/](docs/source/_static/), and [_templates/](docs/source/_templates/).

#### reST Inline Markup Rules

**CRITICAL**: For `.rst` content, check both the left boundary of the opening marker and the right boundary of the
closing marker for inline strong emphasis (`**text**`) and inline literals (``code``).

- Wrong: `prefix**text**`, `**text**suffix`, `建模**层次状态机**。`, `前文``code``后文`
- Correct: `prefix **text**`, `**text** suffix`, `建模\ **层次状态机**。`, `前文 ``code`` 后文`
- Safe default for Chinese prose: `前文\ **加粗**\ 后文`, `前文\ ``code``\ 后文`
- Do not trust full-width Chinese punctuation as a safe boundary. Real broken cases in this repo included:
  - `**普通详细级别**（默认）`
  - `**1. pip 安装**（推荐）：`
  - `1. **本地事件**（``::``）：...`
  - `**场景 1：初始进入**（``HierarchyDemo -> Parent -> ChildA``）`
  - ``A.enter``（未定义）
  - `执行 ``A.enter``（未定义）`
  - `检查转换：``A -> B :: Go``（事件匹配！）`
  - `**整数：** ``123``、``0xFF``（十六进制）、``0b1010``（二进制）`
  - `- ``variable_display_mode`` ... ``'hide'``（默认：``'legend'``）`
- Safe forms for those cases:
  - `**普通详细级别**\ （默认）`
  - `**1. pip 安装**\ （推荐）：`
  - `1. **本地事件**\ （``::``）：...`
  - `**场景 1：初始进入**\ （``HierarchyDemo -> Parent -> ChildA``）`
  - ``A.enter``\ （未定义）
  - `执行 ``A.enter``\ （未定义）`
  - `检查转换：``A -> B :: Go``\ （事件匹配！）`
  - `**整数：** ``123``、``0xFF``\ （十六进制）、``0b1010``\ （二进制）`
  - `- ``variable_display_mode`` ... ``'hide'``\ （默认：``'legend'``）`

If you do not want visible spaces in rendered Chinese text, prefer `\ ` on both sides as the default safe pattern.

Do not use single backticks for inline code in reST. Use double backticks only: ``code``.

#### reST Verification Workflow

- When fixing inline markup at scale, rebuild Sphinx HTML instead of relying only on source scans.
- Preferred check command:
  `NO_CONTENTS_BUILD=1 READTHEDOCS_LANGUAGE=zh sphinx-build -b html docs/source /tmp/pyfcstm-html-check-zh`
- Then inspect generated HTML for parse failures:
  `rg -n 'class="problematic"|\\*\\*[^<]*\\*\\*' /tmp/pyfcstm-html-check-zh -g '*.html'`
- If you are specifically checking inline literals, also use:
  `rg -n '<span class="problematic"[^\\n]*>``</span>|<span class="problematic"[^\\n]*>`</span>' /tmp/pyfcstm-html-check-zh -g '*.html'`
- Use rendered HTML as the final authority for whether `**` / ```` issues are actually fixed.

#### File Generation Rules

| Source | Generated |
|--------|-----------|
| `*.fcstm` | `*.fcstm.puml` → `*.fcstm.puml.{png,svg}` |
| `*.puml` | `*.puml.{png,svg}` |
| `*.gv` | `*.gv.{png,svg}` |
| `*.plot.py` | `*.plot.py.svg` |
| `*.ipynb` | `*.result.ipynb` |

#### Build Commands

```bash
# From docs/source/
make -f all.mk build      # Generate all resources (diagrams, figures, notebooks)
make -f all.mk clean      # Clean all generated resources
make -f all.mk cleanplt   # Clean plot outputs only

# From docs/
make html       # Build HTML documentation (includes resource generation)
make contents   # Generate resources only (without building HTML)
make pdf        # Build and validate English and Chinese PDFs
make pdf_en     # Build and validate the English PDF
make pdf_zh     # Build and validate the Chinese PDF
make prod       # Production build with versioning
make clean      # Clean generated resources
make doc_clean  # Clean Sphinx build output only
```

The equivalent repository-root PDF commands are `make docs_pdf`, `make docs_pdf_en`, and `make docs_pdf_zh`. Their
language-isolated build roots are [docs/build/pdf/en/](docs/build/pdf/en/) and
[docs/build/pdf/zh/](docs/build/pdf/zh/); each command runs [tools/check_docs_pdf.py](tools/check_docs_pdf.py) before it
reports success.

#### Docs Check Artifacts

Every Docs Check run uploads two downloadable artifacts for reviewers who cannot build the documentation locally: `docs-pdf-bilingual` (the finished English and Chinese PDFs, `pyfcstm-en.pdf` and `pyfcstm-zh.pdf`) and `docs-html-bilingual` (the English and Chinese HTML trees under one folder; unpack it and open `pyfcstm-docs-html/index.html`, every link is relative so it works offline). Both are kept for 14 days. The older `docs-pdf-evidence` artifact keeps the logs and intermediate files of the PDF build.

#### PDF Build Discipline

- Changes to a root index or toctree, [docs/source/conf.py](docs/source/conf.py), LaTeX configuration, documentation
  fonts or logos, autodoc value presentation, or Python/data inputs that can substantially enlarge generated
  documentation require both HTML and PDF verification for the affected language. Shared bilingual structure changes
  require both languages.
- Keep one semantic source tree. Builder conditions may adapt banners, title-page logos, global contents headings, and
  fonts, but must not duplicate narrative content or maintain a second chapter list for PDF.
- Module-level mappings, caches, and YAML/JSON-backed registries must not inject large runtime `repr` values into
  autodoc by default. Preserve the public name, type, and explanation, use supported autodoc metadata such as
  `:meta hide-value:` when appropriate, and check generated HTML/LaTeX physical line lengths.
- The `latex_elements['tableofcontents']` override must finish with `\sphinxtableofcontents`. Any change to that override
  or to the first captioned root toctree requires rechecking the independent `Contents` and `目录` lines in both PDFs.
- Do not edit or commit generated `.tex`, `.toc`, `.aux`, `.idx`, `.log`, or `.pdf` files under `docs/build/`.

#### DO and DO NOT

**DO NOT** edit generated files:
- `*.fcstm.puml`, `*.fcstm.puml.{png,svg}` (from `.fcstm`)
- `*.puml.{png,svg}` (from `.puml`)
- `*.gv.{png,svg}` (from `.gv`)
- `*.plot.py.svg` (from `*.plot.py`)
- `*.result.ipynb` (from `.ipynb`)
- [docs/source/index.rst](docs/source/index.rst) (generated during build—do not edit directly)

**DO** edit source files:
- `*.fcstm` for FSM state machines
- `*.puml` only if no corresponding `*.fcstm` exists
- `*.gv` for Graphviz diagrams
- `*.plot.py` for figures
- `*.ipynb` for notebooks (with outputs cleared)
- `*.rst`, `*.md` for documentation text

Run `make contents` before committing Sphinx source or documentation resource changes that may refresh generated
outputs. For policy-only files outside the Sphinx tree, or prose-only changes that do not affect generated resources,
record why `make contents` is not applicable; otherwise run it and commit any intentional generated updates.

#### Example Workflow

```bash
# Editing an FSM diagram:
vim docs/source/tutorials/example.fcstm           # Edit source
make -f docs/source/fcstms.mk SOURCE=docs/source build  # Regenerate
cd docs && make html                              # Build docs

# Editing an example in a page:
vim docs/source/tutorials/example/index.rst       # Edit the command or script and its output together
make docs_doctest DOCS_DOCTEST_SCOPE=docs/source/tutorials/example   # Run the examples of that page
cd docs && make html                              # Build docs
```

#### Documentation Examples

An example in a page is written exactly as the reader sees it, and `make docs_doctest` runs it and compares the real
output with the output written in the page. There are no demo scripts, recorded output files or helper modules next to
a page: an example that needs one is not simple enough, so shorten the example instead.

- A terminal record is a `.. code-block:: console` block. A line that starts with `$ ` is a command that the reader
  types, and the lines after it are what it prints. A trailing backslash continues a command. All commands of one block
  run in one shell in a throwaway copy of the page directory, with standard error merged into standard output.
- A Python script is a `.. testcode::` block, and the `.. testoutput::` block after it is what it prints. Sphinx shows
  both as ordinary highlighted blocks, so the reader sees a script and its output and nothing else. A script that prints
  nothing needs no output block, and a script that ends with a non-zero status fails the check.
- `...` on its own line, or inside a line, stands for output that is left out. Use it for text that changes from run to
  run, such as a solver time, and for the long parts a page does not discuss. Do not filter, sort, or reformat output
  with `sed`, `grep`, `awk` or a helper: an unstable value is left out with `...`, not removed with a pipeline.
- A command that ends with a non-zero exit status must be followed by `$ echo $?` and the status, so a page cannot show
  a failing command as if it had succeeded.
- Use only what a reader can call from the public documentation: the `pyfcstm` command and the public Python API. Do
  not import a module that sits next to the page and do not reach into private names.
- A page written for the repository root may read `docs/source/...` paths: the throwaway directory holds `docs/source`
  as a link to the real directory. A command must not write there. A lone `...` at the end of an output must stand for
  at least one line.
- A model that several pages use lives in [docs/source/_models/](docs/source/_models/), is shown with
  `.. literalinclude:: /_models/name.fcstm`, and is copied into the throwaway directory next to the page's own files. A
  model that only one page uses stays in that page's directory. Add a model only when the page shows it or a command
  reads it; every `.fcstm` under `docs/source` also produces a PlantUML text, a PNG and an SVG.
- The examples need Python 3.8 or later (the documentation CI uses 3.11) and the Sybil version pinned in `requirements-doc.txt`.
- Both language pages carry the same examples. Each page is run on its own, so an example of the Chinese page is checked
  as strictly as one of the English page.
- This gate is separate from `make doctest`, which runs the `>>>` examples in the docstrings under
  [pyfcstm/](pyfcstm/). Do not merge the two entry points: a docstring example is part of the package contract, and a
  page example is part of the documentation.
- Figures drawn by `*.plot.py` are not examples. Keep them out of the pages' command output.

#### Documentation Dependencies

```bash
pip install -r requirements.txt
pip install -r requirements-doc.txt
```

Requires: `sphinx`, `sphinx-multiversion`, `plantumlcli`, `graphviz` (`dot`), `jupyter`, `nbconvert`.

### Multilingual Documentation Support

Language selection via `READTHEDOCS_LANGUAGE` env var (default `en`). [docs/source/conf.py](docs/source/conf.py) copies
`index_<lang>.rst` → `index.rst` at build time. Language codes normalized (`zh-CN`, `zh_CN` → `zh`).

#### Chinese Technical Terminology Discipline

Chinese documentation should read as Chinese prose, not as English prose with Chinese glue words. In ordinary Chinese
sentences, prefer Chinese technical terms. When an English term is genuinely needed for precision, write it only at the
first occurrence on the same page as ``中文术语（English term）`` and use the Chinese term alone afterwards.

Examples:

- First occurrence: ``组合转换（combo transition）``; later occurrences: ``组合转换``.
- First occurrence: ``强制转换（forced transition）``; later occurrences: ``强制转换``.
- First occurrence: ``伪中继状态（pseudo relay state）``; later occurrences: ``伪中继状态``.

This rule applies to normal paragraphs, list items, table headings, table cells, figure captions, and tutorial
explanations. Do not repeatedly sprinkle words such as ``combo``, ``forced``, ``relay``, ``runtime``, ``source``,
``target``, ``generated``, ``checked``, ``form``, or ``fact`` through Chinese prose after the concept has been
introduced.

Literal correctness still wins where text is not prose. Keep the following verbatim:

- code, commands, file paths, module paths, API names, identifiers, and generated output
- DSL keywords such as ``state``, ``enter``, ``during``, ``exit``, and ``effect``
- grammar rule names such as ``combo_transition_trigger``
- JSON field names, diagnostic codes, target template names, and target identifiers such as ``c``, ``cpp``, and
  ``python``
- short source-code labels where translating would make the example inaccurate

When reviewing Chinese documentation, treat unnecessary English-term repetition as a real documentation-quality issue.
If a page needs a terminology reminder, add a compact term list near the beginning and then keep later prose Chinese.

#### File Naming Conventions

- Root level: `index_en.rst`, `index_zh.rst` (sources); `index.rst` (generated—do not edit directly)
- Subsections: `index.rst` = English default; `index_zh.rst` = Chinese translation
- Shared resources (images, models, code) should be language-agnostic (no duplication per language)
- API docs ([api_doc/](docs/source/api_doc/)) typically have no language variants

#### Build for Specific Language

```bash
cd docs && make html                          # English (default)
cd docs && READTHEDOCS_LANGUAGE=zh make html  # Chinese
```

#### Translation Workflow

When creating a new section:
1. Create English version as `index.rst`
2. Create Chinese version as `index_zh.rst`
3. Update parent index files to reference correct language versions:

```rst
.. toctree::
    :maxdepth: 2

    tutorials/installation/index_zh    # Chinese version reference
    tutorials/dsl/index                # English/default version reference
```

When translating: preserve all reST directives, file references, and code blocks; keep images and models language-agnostic.

#### DO and DO NOT

**DO**:
- Create `index_zh.rst` for Chinese translations of subsections
- Use `index.rst` as English default for subsections
- Update parent index files to reference the correct language versions
- Test both language builds locally before committing

**DO NOT**:
- Edit [docs/source/index.rst](docs/source/index.rst) directly (generated at build time)
- Create `index_en.rst` for subsections (use `index.rst` as English default)
- Duplicate shared resources (images, models) per language
- Translate code examples or API documentation (keep language-agnostic)

#### Translation Checklist

- [ ] Create `index_zh.rst` with translated content
- [ ] Preserve all reST directives (`:maxdepth:`, `.. literalinclude::`, etc.)
- [ ] Keep file references unchanged (images and models work for all languages)
- [ ] Update parent index to reference `index_zh` for Chinese builds
- [ ] Verify shared resources are language-agnostic
- [ ] Test: `READTHEDOCS_LANGUAGE=zh make html`
- [ ] Check all links and references work correctly
