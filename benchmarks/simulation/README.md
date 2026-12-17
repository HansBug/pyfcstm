# Measuring compiled simulation

Use this comparison to choose an API for a workload. A Python loop that
needs the previous result should measure `bind_step`. A test that already
knows the next thousand inputs can use `run_many`. Independent experiments
with new initial states belong in `run_cases`. A one-shot workload also
pays to construct, validate and pack the inputs and to read the results.

## Run it

Start with a clean checkout, a matching pair of installed wheels and
CPython 3.11. Use a host C compiler and Python development headers. The
extension under test comes from the wheel. The benchmark builds its own
small CPython extension as an independent control. On Windows start in
an MSVC developer shell for the interpreter's architecture. On macOS use
the Xcode command line tools. For the full Linux comparison install GCC
and Clang in addition to the tools in the `compiled` extra.

CMake probes for the direct controls use the system temporary directory.
On Windows, use a short writable `TEMP` path for the MSVC resource compiler.
The control binaries remain in the requested output tree.

Check a source tree quickly with an environment that already contains
the two packages, the compiled extra and the built-in template archives.

```sh
python -m benchmarks.simulation.report --check
python -m benchmarks.simulation.run --profile smoke --output build/simulation-smoke
```

For a measured run, install the release wheels together in a clean
environment and run outside the repository. In the example, `packages`
contains the pure wheel and the matching driver wheel for this interpreter.
The release rehearsal also runs the host profile automatically on the
main platforms. Its `native-comparison-*` artifacts contain the measurements.

```sh
set -eu
repo="$PWD"
packages="$repo/packages"
work=$(mktemp -d)
python3.11 -m venv "$work/venv"
. "$work/venv/bin/activate"
python -m pip install --upgrade pip
set -- "$packages"/pyfcstm-*.whl
test "$#" -eq 1
python -m pip install "$packages"/pyfcstm_native-*.whl "${1}[compiled]" psutil
python -m pip check
mkdir -p "$work/benchmarks" "$work/test/fixtures/simulate_semantics"
cp -R benchmarks/simulation "$work/benchmarks/"
cp -R test/fixtures/simulate_semantics/cases "$work/test/fixtures/simulate_semantics/"
export PYFCSTM_BENCH_COMMIT="$(git rev-parse HEAD)"
cd "$work"
unset PYTHONPATH
python -m benchmarks.simulation.run --profile host --output host
python -m benchmarks.simulation.report --input host
```

For release measurements on Linux, choose three idle logical CPUs on
different physical cores from the process affinity mask. Set the IDs to
match the machine. The runner uses the first three available CPUs if
`--cores` is omitted. It records the actual list. Check for other activity
on sibling threads and retain results affected by contention.

```sh
python -c 'import os; print(sorted(os.sched_getaffinity(0)))'
lscpu -e=CPU,CORE,SOCKET
python -m benchmarks.simulation.run --profile release --cores 2 4 6 --output full
python -m benchmarks.simulation.report --input full
```

Always use a new output directory. The workers create build trees, local
compiler caches and temporary model libraries there. Only run trusted
models and toolchains. Keep work directories private and review logs for
local paths before sharing. Save the commit, installation record and
wheel hashes alongside the CSV and JSON files.

## Workloads and controls

[workloads.py](workloads.py) selects five [semantic fixtures](../../test/fixtures/simulate_semantics/cases/).
They cover ordered regions, arithmetic, latched outputs, shared input
sampling and duplicate events. [run.py](run.py) creates a deterministic
table with seed 18733. Timed feedback loops construct a fresh tuple on
every call. The previous returned scalar selects the next row. The controls
are generated from the same installed C template with the same compiler
and floating-point options. They call the template directly.

| Path | Equal-work control | What gets checked |
| --- | --- | --- |
| Ordinary `cycle` | Python `SimulationRuntime` with history disabled | 2,048 steps, input and event handling, cycle records, values, configuration, Delta and count |
| `bind_step` | [Model-specific CPython extension](direct.c.j2) | Same Python loop, scalar return, committed count and final state |
| `run_many` | [C loop](replay.c.j2) in the same process and in a standalone executable | One continuous, packed trace with a final observation |
| `run_cases` | Both C controls initialize each case and apply its prefix | Per-case counts, end flags and selected final values, including the prefix cost |
| Step records and transitions | Tracing builds of both controls | Per-step values, Delta and ordered transition and event IDs |
| Model changes | [Direct replay](run_build.py) of the configured compiler command | Two distinct models per pair, equal shared-library bytes, zero reconfiguration |

`smoke` runs one pair with a target of 32,768 test steps. `host` runs
three pairs at 262,144 steps on one worker. Both require correctness and
complete measurements. Their timing thresholds are informational.
Only `release` enforces timing. It runs nine pairs on each of three pinned
workers, targeting 1,048,576 test steps per segment. Independent cases
have two extra prefix steps each. Run whole batches until the target is
reached. Every submitted step must be accounted for.

The paired runs alternate ABBA and BAAB. A is the control and B is the
candidate. Each pair uses both timings for each side. The separate C
executable brackets the pair and times its internal loop. Binary I/O and
process startup stay outside the native execution interval. The report
checks the expected model and workload sets, pair counts, step counts,
positive timings and matching output digests.

| Release decision | Comparison count | Both the paired median and the ratio of total times must pass |
| --- | ---: | --- |
| Feedback | 5 | Control time / candidate time ≥ 90% |
| Continuous | 10 | Both C controls ≥ 90% |
| Independent, 256 or 4,096 cases × 16 or 128 steps | 40 | Both C controls ≥ 90% |
| Configured model swap with GCC, Clang and Zig | 15 | Candidate build time / direct build time ≤ 110% |
| Continuous stress and independent stress | 3 | All three controls ≥ 90% |

A failure in any row fails the release comparison even if all averages
look good. Keep the original output when investigating a failure. The
additional 120 small or mixed comparisons use an 8,192-step target, with
batch sizes from 1 to 4,096 and lengths of 1, 16, 128 or a rotation that
includes empty traces. Another 20 comparisons record every step and
transition for 256 cases × 16 steps. Each model runs one batch and a
separate series of 256 batches per timed segment. The series covers
1,048,576 test steps plus the prefixes. All three implementations repeat
the same input and return the final batch for per-case validation after
timing. These additional measurements show
where object handling, recording or the Python call boundary dominate.

## Reading the output

- `environment.json` identifies the installed package, build commit,
  extension digest, model list, interpreter, CPU architecture and workers.
- `summary.csv` contains nanoseconds per committed step or per build,
  paired medians, pooled ratios and the 10th and 90th percentiles.
  Convert ns/step to steps/s with `1e9 / candidate_ns`.
- `feedback-*.csv` contains the four individual times per pair. Use
  `prefix_count` for the shorter Python, ordinary compiled and bound
  comparisons. Their `*_peak_traced_bytes` use separate allocation tracing
  runs. Native allocations are outside the scope of Python tracing.
- `replay-*.csv` separates prepared execution, `pack_ns` and `verify_ns`.
  For the public convenience API, `objects_ns` constructs fresh cases,
  `raw_ns` runs them including validation and packing, and `materialize_ns`
  reads all results. `user_ns` covers those three intervals. Divide the
  case count by `user_ns / 1e9` for end-to-end cases/s. These one-batch
  costs can be repeated on several rows for the same table. Use one
  observation per table. `worker_peak_rss` includes the control arrays
  and is the worker's high-water mark in bytes.
- `observed-*.csv` covers the extra step and transition recording work.
  Its controls reserve 16 transition slots per step for these fixtures.
  This bound is specific to the measuring program.
- `build-*.csv` times a new model using an already configured Ninja tree.
  `startup-*.json` separates fresh-process misses and disk hits. `total_ns`
  spans DSL parsing through the first committed tick. `process_ns` includes
  interpreter startup and imports. `reuse_ns` creates and runs a second
  instance. A cache hit must create no child processes. The independent
  executable build has separate timing.
- `windows.csv` follows one instance for 1,024 consecutive windows of
  1,048,576 feedback calls each. No reset occurs between windows.
  `million.csv` replays 1,000,000 cases in chunks of at most 4,096 with
  2 prefix and 128 test steps each. Both files record RSS, open handles
  and output digests. Input generation and reading the checked result
  table are accounted for separately from simulation execution.
