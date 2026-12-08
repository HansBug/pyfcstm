.. _sec-reference-bmc-results:

BMC CLI and Result Protocol Reference
=====================================

This page freezes the process and data contract of ``pyfcstm bmc``.  It covers
one FCSTM model and one FBMCQ query per invocation, the human report, the
structured JSON envelope, witness decoding, runtime replay, exit status,
errors, and the downloadable reference schema.  It is a bounded result
protocol: a successful bounded verdict is not an unbounded proof.

The source facts for this page are :mod:`pyfcstm.entry.bmc`, the
``bmc_cli.schema.json`` maintained beside this page's reST source,
:mod:`pyfcstm.bmc.witness`, and the entry behavior tests.  The schema is authoritative for
JSON types and required keys; the entry module is authoritative for process
ordering, streams, file effects, and exit status.

The schema is versioned by the release it ships with, not by its own field.  Its
``$id`` names a path on the ``main`` branch, which moves, and neither the schema nor
the JSON output carries a version number.  Validate against the copy that shipped
with the ``pyfcstm`` you are running: ``additionalProperties: false`` promises that
*this* version emits no undeclared field, not that the field set is the same across
versions.  A release may add one.  The bounded-model-checking explanation surface added
``explanation`` to the two definitions that close themselves to unknown fields --
``feasibility`` and ``notCheckedFeasibility`` -- and made it required in both, so an
earlier copy of this schema rejects the output of this one at either.  Everything
else it added is a definition that copy does not have at all, which no consumer was
validating against.

Use the local contents below to look up the option surface, output transaction,
verdict matrix, human report, JSON envelope, witness, replay, errors, or
consumer rules.  For ``.fbmcq`` syntax and contextual legality, use
:doc:`../bmc_query/index` instead.

.. contents:: On this page
   :local:
   :depth: 2

The following comments are synchronization markers for the CLI reference
checker.  The English and Chinese pages intentionally carry identical marker
lines.

.. cli-ref-command: name=bmc
.. cli-ref-option: command=bmc option=-i
.. cli-ref-option: command=bmc option=--input-code
.. cli-ref-option: command=bmc option=-q
.. cli-ref-option: command=bmc option=--query-file
.. cli-ref-option: command=bmc option=-o
.. cli-ref-option: command=bmc option=--output
.. cli-ref-option: command=bmc option=--json
.. cli-ref-option: command=bmc option=--timeout-ms
.. cli-ref-option: command=bmc option=--max-bound
.. cli-ref-option: command=bmc option=--max-group-reentries
.. cli-ref-option: command=bmc option=--cone-slicing
.. cli-ref-option: command=bmc option=--runtime-safety
.. cli-ref-option: command=bmc option=--no-runtime-safety

.. cli-ref-option: command=bmc option=--solver-profile choices=default,logic,tactic default=default
.. cli-ref-option: command=bmc option=--explain-infeasibility choices=none,formal,proof default=none
.. cli-ref-option: command=bmc option=--color choices=auto,always,never default=auto
.. cli-ref-option: command=bmc option=--help
.. cli-ref-boundary: command=bmc stdout stderr exit-status side-effects success-signal failure-taxonomy human json atomic-output witness replay dual-check response-cause packaging property-verdict color timing llm-consumption

Invocation and frozen option surface
------------------------------------

Both installed entry forms have the same behavior:

.. code-block:: text

   pyfcstm bmc -i machine.fcstm -q property.fbmcq [OPTIONS]
   python -m pyfcstm bmc -i machine.fcstm -q property.fbmcq [OPTIONS]

.. list-table:: Options
   :header-rows: 1
   :widths: 22 18 20 40

   * - Option
     - Value
     - Required/default
     - Exact behavior
   * - ``-i, --input-code``
     - Path text
     - Required
     - Loads one FCSTM model with the import-aware model loader.  There is no
       stdin form.
   * - ``-q, --query-file``
     - Path text
     - Required
     - Reads and auto-decodes one FBMCQ query file.  Inline query text, stdin,
       and multiple-query files are not CLI inputs.
   * - ``-o, --output``
     - Path text
     - Unset; stdout
     - Writes the completed human or JSON report to this UTF-8 file instead of
       stdout.  It atomically replaces an existing file and does not create a
       missing parent directory.
   * - ``--json``
     - Flag
     - False; human
     - Selects the structured JSON envelope.  There is deliberately
       no overlapping ``--format`` option.
   * - ``--timeout-ms``
     - Integer, ``>= 1``
     - Unset; no Z3 timeout
     - Establishes one total budget shared by every staged Z3 ``check()`` in
       the public solve.  It does not limit loading, parsing, expansion,
       formula construction, witness decoding, or replay.
   * - ``--max-bound``
     - Integer, ``>= 1``
     - Unset; no CLI cap
     - Creates ``BmcOptions(max_bound=N)``.  A query bound above ``N`` is
       rejected before relation construction as a controlled compile error.
       It does not rewrite or clamp the query bound.
   * - ``--max-group-reentries``
     - Integer, ``>= 1``
     - Unset; the engine default of ``16``
     - Creates ``BmcOptions(max_group_reentries=N)``.  Only a model with regions
       is affected: it bounds how many times one state may re-enter its own
       group inside one cycle.  A model that needs more is refused while the
       relation is built, as a controlled compile error with exit ``2`` and a
       ``Hint:`` that names this option.
   * - ``--cone-slicing``
     - Boolean flag
     - Disabled
     - Remove unobserved integer writes whose evaluation is known total;
       preserve control flow, initial values and dependencies of partial arithmetic.
   * - ``--runtime-safety / --no-runtime-safety``
     - Boolean flag
     - Enabled
     - Before the property, checks whether a runtime error -- division or
       modulo by zero, a math domain error, a complex power, or a rejected
       ``int`` writeback -- is reachable within the bound.  A reachable error is
       reported as ``runtime_error`` and the property is not evaluated.  The
       check always runs on the model without cone slicing.
       ``--no-runtime-safety`` skips it and evaluates the property over the
       executions that raise no error.
   * - ``--solver-profile``
     - ``default``, ``logic``, or ``tactic``
     - ``default``
     - Selects the solver for the main staged checks. Explanation, conflict
       cores and proof checks always use default. Case-sensitive; unknown
       values exit ``2``.
   * - ``--explain-infeasibility``
     - ``none``, ``formal``, or ``proof``
     - ``none``
     - Requests the optional scenario-infeasibility explanation at the given
       depth.  ``none`` performs no additional solver work and leaves
       ``explanation`` null with ``refinement_status`` as ``not_requested``.
       ``formal`` publishes the classification and a sound source core;
       ``proof`` additionally builds a step-by-step proof and publishes it when
       every step was checked, and degrades to ``formal`` when no rule in the
       catalog closes the core.  The achieved depth is always reported, so a
       caller can tell the two apart.  The depth never changes the mandatory
       verdict.
   * - ``--color``
     - ``auto``, ``always``, or ``never``
     - ``auto``
     - Controls ANSI decoration only for human output. ``auto`` requires a TTY,
       honors ``NO_COLOR``, and disables color for ``TERM=dumb``; ``always``
       may explicitly force color through a pipe. JSON and ``--output`` files
       are always ANSI-free.
   * - ``-h, --help``
     - Flag
     - Optional
     - Prints Click help and exits ``0`` without loading either input.

Zero and negative values for either numeric option are Click usage errors.
Missing required options and unknown options are also usage errors; all exit
``2``.  Paths are passed through as supplied and are also reproduced as
strings in JSON; the CLI does not canonicalize them to absolute paths.

Solver profiles and fallback
----------------------------

``default`` uses the generic ``z3.Solver()``, preserving the existing check
order and default human-readable output. ``logic`` applies Z3 probes in order:
``is-qflia``, ``is-qflra``, ``is-qflira``, ``is-qfnia``, ``is-qfnra``,
``is-nira``. Classification includes initialization, environment constraints
and the response suffix. A match selects ``SolverFor``; no match falls back
to the generic solver. Integer ``x / 3``, for example, may match no probe.

``tactic`` combines ``simplify``, ``propagate-values``, ``solve-eqs`` and
``smt``. It can change search order and the witness chosen, which still must
pass runtime replay. This combination does not supply the assumption cores
required by this project's explanation path, so all explanation and proof
checks keep the generic solver.

Python callers use ``solve_bmc_property(formula, solver_profile="logic")``;
``build_bmc_output`` accepts the same keyword. Invalid values raise
``BmcBuildError`` in the solve API or ``ClickErrorException`` in the file
entry point. Profiles do not change property semantics, but strategies can
have different costs or inconclusive outcomes. For ``unknown`` or ``timeout``,
inspect the reason and rerun with ``default`` for comparison; an inconclusive
answer is never a safety proof.

The three additional result fields belong to this release's JSON contract;
existing verdict, witness and replay fields keep their meaning. Timings and
statistics must be treated separately when comparing results, rather than
requiring byte-identical measurements.

Measured comparison
~~~~~~~~~~~~~~~~~~~

The repository's `recorded solver comparison
<https://github.com/HansBug/pyfcstm/blob/dev/bmc-solver-profile/benchmarks/bmc/solving/outputs/runs/cd24a68e137b/report.md>`_
uses Linux x86_64, CPython 3.10.1 and Z3 4.15.4, with 51 queries, four
arms and five fresh-process repetitions (1,020 samples). Every arm agrees
on verdicts, with all 260 SAT samples passing replay and no unknown or
timeout answers. Different strategies may still select different valid
witnesses.

.. list-table:: Solve-time comparison against default
   :header-rows: 1

   * - Profile
     - Median of query p50 times
     - Median improvement
     - Worst query regression
   * - ``default``
     - 12.036 ms
     - Reference
     - Reference
   * - ``logic``
     - 11.730 ms
     - 2.54%
     - 46.88%
   * - ``tactic``
     - 11.105 ms
     - 7.74%
     - 409.44%

Neither optional profile meets both pre-registered adoption criteria:
at least 15% median improvement and at most 10% regression on every query.
Both remain opt-in; benchmark your own workload before selecting either.
The worst regressions were ``pump_supervisor_hooks/forbid`` for logic
(4.245 to 6.235 ms) and ``ratio_estimator/reach`` for tactic
(5.711 to 29.092 ms). The current default median was 0.72% above the older
baseline's 11.950 ms. These are observations from one environment, not
performance guarantees; timings include solver setup and staged checks.

Execution and output transaction
--------------------------------

One invocation follows this fixed order:

#. Load the import-aware FCSTM model.
#. Read and decode the FBMCQ file.
#. Compile exactly one query, applying ``--max-bound`` when supplied.
#. Solve the primary property objective.
#. When the primary result is UNSAT, check ``S_assume`` and, only when needed,
   ``S_init`` and ``K_N``.  Do not interpret an UNSAT objective as a property
   verdict until the admissible scenario is known to be feasible.
#. If the scenario is feasible and the property exposes a non-false
   incomplete-horizon formula, solve that diagnostic formula under the same
   total deadline.
#. If a SAT model is selected, decode it with the result-bound decoder into a
   role-aware trace and replay it through ``SimulationRuntime`` with
   ``abstract_handlers=None``.  The raw-model ``decode_bmc_witness`` API omits
   the result-bound ``model_role`` and ``verdict`` fields.
#. Compute the final exit code, construct the entire report once, then write it
   to stdout or atomically replace ``--output``.
#. Exit with the same code recorded by JSON ``exit_code``.

No report is emitted before solve, mandatory SAT decode, and mandatory SAT
replay finish.  The CLI has no ``--no-replay`` or ``--no-incomplete-check``
escape hatch.  Abstract action calls are recorded, but the CLI does not inject
user handlers that mutate replay state or variables.

.. list-table:: Output routing and file effects
   :header-rows: 1
   :widths: 18 18 18 23 23

   * - Branch
     - stdout
     - stderr
     - ``--output``
     - Existing target
   * - Report-bearing verdict, no ``-o``
     - Complete report
     - Empty
     - Not used
     - Unchanged
   * - Report-bearing verdict with ``-o``
     - Empty
     - Empty
     - Complete report
     - Atomically replaced, even for exit ``1``, ``3``, or ``4``
   * - Controlled input/compile error
     - Empty
     - Concise Click error
     - Not created or modified
     - Preserved
   * - Click usage error
     - Empty
     - Usage and error text
     - Not created or modified
     - Preserved
   * - Internal solve/decode/replay failure
     - Empty
     - Internal-error banner and traceback
     - No partial report
     - Preserved
   * - Output write failure
     - Empty
     - Concise Click error
     - No successful payload
     - Original target is preserved when replacement was not completed

Atomic output means: check the destination, create a temporary file in the
target directory, encode as UTF-8 with ``\n`` newlines, write, flush, ``fsync``,
close, and call ``os.replace``.  Parent directories are not created.  A new
file receives the mode any other new file would receive under the caller's
umask, and an existing file keeps its mode.  On write or replacement failure
the temporary file is removed; if removal also fails, the write error is still
the one reported and the removal failure is logged as a warning.  Atomic
replacement is a same-filesystem file operation, not a multi-file transaction
or a directory durability guarantee.

Exit status and verdict matrix
------------------------------

Exit priority is replay mismatch ``4`` first, a reachable runtime error ``5``
second, inconclusive ``3`` third, then the bounded property verdict ``0`` or
``1``.  A deterministic negative result
is not a process/protocol error: it still emits a complete report.

.. list-table:: Process exit status
   :header-rows: 1
   :widths: 10 30 30 30

   * - Exit
     - Meaning
     - Report behavior
     - Repair/consumer action
   * - ``0``
     - The bounded property is satisfied and any mandatory SAT replay matched.
     - Complete human/JSON report.
     - Consume ``result.outcome``; do not generalize beyond the bound.
   * - ``1``
     - A deterministic bounded negative verdict.
     - Complete report.
     - Consume ``result.outcome``; do not generalize beyond the bound.
   * - ``2``
     - No result was produced: a Click usage error, or a controlled input,
       compile, read, or write error, including a build limit of the model.
     - Error on stderr; no report.
     - Fix the option, the file, the query, or raise the limit named by the
       ``Hint:`` line.
   * - ``3``
     - Solver ``unknown``/``timeout``, feasibility inconclusive, scenario
       infeasible, response horizon ``incomplete``, or a runtime-safety check
       that returned ``unknown``/``timeout``.
     - Complete report.  Scenario-infeasible and inconclusive feasibility
       branches have null ``witness``/``replay``; a SAT suffix may have both.
     - Inspect ``result.outcome`` before choosing a larger timeout or bound.
   * - ``4``
     - SAT decoded successfully and replay returned a structured result with
       ``replay.ok == false``.
     - Complete result, witness, replay, and mismatches.
     - Treat the formal/runtime alignment as untrusted and inspect mismatches.
   * - ``5``
     - A runtime error is reachable within the bound; the property was not
       evaluated.  The error prefix decoded and replay reproduced the error.
     - Complete result, error-prefix witness, and replay.
     - Fix the failing operation or constrain its inputs, then rerun.

.. list-table:: Complete report-bearing branch matrix
   :header-rows: 1
   :widths: 17 14 18 22 12 17

   * - Property/objective branch
     - Primary status
     - ``result.outcome``
     - ``witness`` / ``replay``
     - Exit
     - Interpretation
   * - Witness polarity: ``reach``, ``exists_always``, ``cover``; objective SAT
     - ``sat``
     - ``witness_found``
     - object / object, replay ok
     - ``0``
     - Required bounded witness found.
   * - Witness polarity; objective UNSAT
     - ``unsat``
     - ``no_witness``
     - null / null
     - ``1``
     - No witness within the bound.
   * - Counterexample polarity: ``forbid``, ``invariant``, ``must_reach``,
       ``response``; objective SAT
     - ``sat``
     - ``property_violated``
     - object / object, replay ok
     - ``1``
     - Bounded counterexample found.
   * - Counterexample polarity, non-response; objective UNSAT
     - ``unsat``
     - ``property_satisfied``
     - null / null
     - ``0``
     - No counterexample within the bound.
   * - Response objective UNSAT; suffix check UNSAT or unnecessary
     - ``unsat``
     - ``property_satisfied``
     - null / null
     - ``0``
     - No complete-window violation and no uncovered tail trigger.
   * - Response objective UNSAT; suffix check SAT
     - ``unsat``
     - ``incomplete``
     - object / object, replay ok
     - ``3``
     - The detached ``incomplete_suffix`` model supplies finite-prefix evidence; it does not establish a property verdict.
   * - Response objective UNSAT; suffix check unknown or timeout
     - ``unsat``
     - ``incomplete``
     - null / null
     - ``3``
     - The suffix check produced no model, so the bounded tail cannot support a definitive satisfaction verdict.
   * - Any primary objective unknown
     - ``unknown``
     - ``unknown``
     - null / null
     - ``3``
     - Solver gave no definitive result; ``reason`` explains why when available.
   * - Any primary objective timeout
     - ``timeout``
     - ``timeout``
     - null / null
     - ``3``
     - The shared solve budget was exhausted before a conclusive primary result.
   * - Any primary SAT; decode succeeds; replay returns mismatches
     - ``sat``
     - Polarity-derived value
     - object / object, replay not ok
     - ``4``
     - Replay trust gate overrides the property exit code.
   * - Runtime-safety check SAT; replay reproduces the error
     - ``unknown``
     - ``runtime_error``
     - object / object, replay ok
     - ``5``
     - The ``runtime_error_prefix`` model is the evidence; the property was not
       evaluated and the primary search did not run.
   * - Runtime-safety check unknown or timeout
     - ``unknown``
     - ``runtime_safety_unknown`` or ``runtime_safety_timeout``
     - null / null
     - ``3``
     - Whether a runtime error is reachable is undecided, so no property
       verdict is published.

Human report
------------

Human output reports the bounded property verdict before exposing solver
mechanics.  Its first line is polarity-aware and identifies whether the
result is a witness, a counterexample, a bounded guarantee, an empty scenario,
or an inconclusive check:

.. code-block:: text

   BMC <kind> <= <bound>: PROPERTY HOLDS WITHIN BOUND; WITNESS FOUND
   BMC <kind> <= <bound>: GOAL UNREALIZABLE WITHIN BOUND; NO WITNESS
   BMC <kind> <= <bound>: PROPERTY DOES NOT HOLD WITHIN BOUND; COUNTEREXAMPLE FOUND
   BMC <kind> <= <bound>: PROPERTY GUARANTEED WITHIN BOUND; NO COUNTEREXAMPLE
   BMC <kind> <= <bound>: PROPERTY INCONCLUSIVE; PRIMARY CHECK UNKNOWN
   BMC <kind> <= <bound>: PROPERTY INCONCLUSIVE; PRIMARY CHECK TIMED OUT
   BMC <kind> <= <bound>: PROPERTY INCONCLUSIVE; RESPONSE HORIZON INCOMPLETE
   BMC <kind> <= <bound>: SCENARIO FEASIBILITY UNKNOWN; PROPERTY NOT EVALUATED
   BMC <kind> <= <bound>: SCENARIO FEASIBILITY TIMED OUT; PROPERTY NOT EVALUATED
   BMC <kind> <= <bound>: SCENARIO FEASIBILITY NOT CHECKED; PROPERTY NOT EVALUATED
   BMC <kind> <= <bound>: SCENARIO INFEASIBLE; PROPERTY NOT EVALUATED
   BMC <kind> <= <bound>: RUNTIME ERROR REACHABLE WITHIN BOUND; PROPERTY NOT EVALUATED
   BMC <kind> <= <bound>: RUNTIME SAFETY CHECK UNKNOWN; PROPERTY NOT EVALUATED
   BMC <kind> <= <bound>: RUNTIME SAFETY CHECK TIMED OUT; PROPERTY NOT EVALUATED
   BMC <kind> <= <bound>: EVIDENCE/REPLAY MISMATCH; RESULT UNTRUSTED

The first report block then contains ``Scenario``, ``Property verdict``,
``Semantic interpretation``, and ``Primary search``.  ``Property verdict`` is
the direct bounded conclusion:
``SATISFIED WITHIN BOUND`` means the requested property outcome was established,
``NOT SATISFIED WITHIN BOUND`` means a required witness was absent or a
counterexample was found, ``NOT EVALUATED`` means scenario feasibility did not
permit a property verdict, and ``INCONCLUSIVE`` means the bounded search did
not finish with a property verdict.  The parenthetical text preserves whether
the evidence was a witness, a missing witness, a counterexample, or an
exception state.  A
response query also contains ``Response horizon``; non-response queries omit
that line.  ``Conclusion`` states the quantifier-aware user result.  When
there is SAT evidence, ``Evidence`` identifies ``PRIMARY WITNESS``,
``PRIMARY COUNTEREXAMPLE``, or ``INCOMPLETE SUFFIX`` and reports replay.  An
empty scenario reports ``Failure boundary`` as ``KERNEL``, ``INITIALIZATION``,
``ASSUMPTIONS``, or ``NOT LOCALIZED``; this is a cumulative boundary, not an
unsat core and not proof that one source clause is internally contradictory.
For a checked feasibility timeout, ``Scenario`` is ``TIMED OUT``; for a checked
feasibility unknown it is ``UNKNOWN``.  If the shared budget expires before the
assumptions stage starts, it is ``NOT CHECKED``.  An open response horizon is a
valid SAT suffix result rather than a solver exception, and its ``Evidence``
includes a ``Horizon reason`` explaining that the response obligation extends
beyond the current bound.

For the shared-budget case, the matching property line is
``Property verdict: NOT EVALUATED (SCENARIO FEASIBILITY NOT CHECKED)``.  A
feasibility check that actually starts and times out instead keeps
``NOT EVALUATED (SCENARIO FEASIBILITY TIMED OUT)``.

``Semantic interpretation`` states the logical meaning without requiring the
reader to combine the solver status with the property polarity.  It explicitly
separates an unsatisfiable scenario from an unsatisfiable property objective:
the former means that no admissible execution exists and the property was not
evaluated; the latter is meaningful only after the scenario is feasible.  For a
counterexample-polarity objective, an unsatisfiable counterexample objective is
therefore reported as every admissible execution satisfying the property within
the bound.  For a witness-polarity objective, it is reported as no satisfying
execution existing within the bound.  This is still a bounded statement, not
an unbounded theorem.

``GOAL UNREALIZABLE WITHIN BOUND`` is reserved for a witness-polarity objective
whose feasible bounded scenario contains no satisfying execution.  Its
separate ``Property verdict: NOT SATISFIED WITHIN BOUND (NO WITNESS)`` line
records the same bounded negative verdict as ``property_satisfied: false``;
the headline identifies the evidence form and does not claim that a concrete
counterexample trace was found.  ``PROPERTY GUARANTEED WITHIN BOUND`` is
reserved for a counterexample-polarity objective with no bounded counterexample.

``Solver`` then shows the primary status and elapsed milliseconds; the
configured shared timeout budget, response horizon status/time, solver reasons,
and low-level diagnostics appear when applicable.  SAT results add a compact
trace whose rows show ``source -> target [case; events; calls]``.  Event and
call previews retain the first three values and report the omitted count.
Replay mismatches show every path and message.  ``PROPERTY GUARANTEED WITHIN
BOUND`` means that the scenario is feasible and every admissible execution in
the stated bound has no counterexample; it is not an unbounded theorem.

The final paragraph always states the bounded-result limitation and points to
``--json`` for the complete witness, runtime trace, mismatches, and stable
diagnostics.  Sections have exactly one blank line and the report has one
trailing newline.  With ``--color auto``, terminals use green for a witness or
bounded guarantee, red for a missing witness, counterexample, or replay
mismatch, yellow for an empty/unknown/incomplete scenario and the bounded
caveat, and cyan for report labels.  Color never enters JSON or files.  Scripts
and LLM integrations must consume ``--json`` rather than parse human wording,
ANSI, or live timing.

Explanation block
~~~~~~~~~~~~~~~~~

``--explain-infeasibility formal`` or ``proof`` appends an explanation block to
the human report.  ``BmcSolveResult.__str__()`` and ``to_text()`` render the same
block from the same helper, so a reader sees identical text whichever surface
they read.  A real invocation against an infeasible scenario produces the block below.  The two commands that write the model and its query keep ``effect.fcstm`` and ``needs_effect.fbmcq`` in the working directory for the later examples of this page:

.. code-block:: console

   $ echo 'def int retries = 0; state Controller { event Purge; state Idle; state Purging; [*] -> Idle; Idle -> Purging :: Purge effect { retries = retries + 1; } }' > effect.fcstm
   $ printf 'init state("Controller.Idle") where retries == 0;\nassume at 1: var("retries") == 5;\ncheck reach <= 1: active("Controller.Purging");\n' > needs_effect.fbmcq
   $ pyfcstm bmc -i effect.fcstm -q needs_effect.fbmcq \
       --explain-infeasibility formal --color never
   ...
   Explanation: PARTIAL FORMAL DOMAIN EXPLANATION
   Classification: assumptions conflict with the feasible prefix

   Why no execution exists:
     1. The listed source groups are jointly unsatisfiable in assumptions_prefix. A more specific value/state derivation is not available for this expression shape.
   Derivation: STRUCTURAL ONLY

   Conflict constraints:
     1. needs_effect.fbmcq:2:1-2:34
        assume at 1: var("retries") == 5;
     2. needs_effect.fbmcq:1:1-1:50
        init state("Controller.Idle") where retries == 0;
     3. effect.fcstm:1:1-1:21
        def int retries = 0;
     4. generated transition constraint at step 0

   The displayed core is sufficient for UNSAT and proven subset-minimal.
   Core scope: assumptions_prefix
   Reduction: subset_minimal
   Reason: subset-minimal source core published with a structural_only derivation

   Solver: UNSAT in ... ms
   ...
   $ echo $?
   3

``Explanation`` names the depth that was achieved and how complete it is.
``Classification`` is the reader-facing sentence for the machine
``classification`` field.  ``Why no execution exists`` is the narrative; here it
is a single structural sentence, and ``Derivation: STRUCTURAL ONLY`` says that no
more specific value or state derivation was built.  Each conflict-constraint entry
gives an authored member's location and its own source text on two lines, or a
generated support group naming the leading segment of its category -- ``domain``,
``transition``, ``initial``, ``assumption`` or ``definedness`` -- and the frame or
step it constrains.  A generated group takes one line, plus a second indented line
listing any builder metadata that is not already in the position, which the
tracked case groups do carry.

The category segment is used rather than the aggregate formula the group belongs
to because the aggregate vocabulary is too small: it offers ``domain``,
``transition``, ``initial`` and ``environment``, while the groups the builder
emits need five nouns, and two of those are not aggregate names.  An assumption
group's aggregate is ``environment``, a word that appears nowhere else in the
report, and a definedness group's aggregate is ``initial`` or ``environment``
depending on which stage emitted it, naming neither the group nor anything stable
across the two.  ``Core scope`` and ``Reduction`` describe what was proven and how
far minimization got, and ``Reason`` states how the core was published.  The same
run asked for ``proof`` ends on a ``Reason`` that says why no proof was reached;
that run is shown below.

An additional line appears when a deeper depth was requested than was achieved,
so a caller who asked for ``proof`` and received ``formal`` is told both:

.. code-block:: text

   Explanation depth: requested proof, achieved formal

Every core reports its scope and its reduction, whether or not minimality was
proven; the sentence above the scope is what distinguishes the two.  The block
above carries no granularity, member count, labelled minimality line or elapsed
explanation time: those belong to the proof block shown below, which also carries
the reasoning in numbered steps.


Classification and core reduction
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``classification`` names which part of the scenario the conflict lies in.  The
list is closed, and the report prints the reader-facing phrase rather than the
machine value:

.. list-table::
   :header-rows: 1
   :widths: 38 62

   * - ``classification``
     - Printed phrase
   * - ``kernel_conflict``
     - the model's own domain and transition rules conflict
   * - ``initialization_self_conflict``
     - initialization is internally inconsistent
   * - ``initialization_domain_conflict``
     - initialization conflicts with the frame domain
   * - ``initialization_kernel_conflict``
     - initialization conflicts with the transition relation
   * - ``assumptions_self_conflict``
     - the assumptions are internally inconsistent
   * - ``assumptions_domain_conflict``
     - the assumptions conflict with the frame domain
   * - ``assumptions_prefix_conflict``
     - assumptions conflict with the feasible prefix

The two families differ in what the reader should change.  An
``initialization_*`` conflict means the ``init`` clause cannot be satisfied at
all, or cannot be satisfied and then continued; an ``assumptions_*`` conflict
means the ``assume`` clauses are the ones that leave nothing admissible.  A
``kernel_conflict`` implicates neither, and points at the model itself.

``reduction`` says how far minimization got before the core was published:

.. list-table::
   :header-rows: 1
   :widths: 26 74

   * - ``reduction``
     - Meaning
   * - ``raw``
     - The solver's own core, sound for UNSAT but not shrunk.
   * - ``partial_minimized``
     - Some members were proven removable and dropped, but the budget ran out
       before every remaining member had been tested.
   * - ``subset_minimal``
     - Every remaining member was tested and none can be dropped.

``subset_minimality`` is the claim itself, ``proven`` or ``not_proven``, and only
``subset_minimal`` carries ``proven``.  The distinction matters to a reader
deciding what to edit: a ``raw`` core may contain members that are not part of
the conflict at all.


Proof block
~~~~~~~~~~~

The block appears at all only when there is something to explain: the scenario
must be infeasible and a depth above ``none`` must have been requested.  A
feasible scenario has no conflict, and ``none`` asked for no explanation, so
neither prints a headline -- looking for one there and finding nothing is the
expected result rather than a missing field.

When the block does appear, its headline is built from two facts rather than
chosen from a list, and the rule covers every case:

**When something was produced**, the headline names the depth that was *achieved*
and how complete it is -- ``COMPLETE`` or ``PARTIAL``, then ``FORMAL DOMAIN
EXPLANATION`` or ``VERIFIED DOMAIN PROOF``.

**When nothing was produced** -- ``achieved_mode`` of ``none`` -- there is no
achieved depth to name, so the headline names the depth that was *requested*,
followed by ``NOT ACHIEVED``.

The runs below cover both halves of the rule.  The first commands write a second small model and its query (``effect.fcstm`` and ``needs_effect.fbmcq`` come from the example above); the files stay in the working directory for the later examples of this page:

.. code-block:: console

   $ echo 'def int retries = 0; def int pressure = 0; state Controller { event Purge; state Idle; state Purging; state Vented; [*] -> Idle; Idle -> Purging :: Purge; Purging -> Vented; }' > latch.fcstm
   $ printf 'assume at 1: var("retries") == 1;\nassume at 1: var("retries") == 2;\ncheck reach <= 2: active("Controller.Vented");\n' > two_values.fbmcq
   $ pyfcstm bmc -i latch.fcstm -q two_values.fbmcq \
       --explain-infeasibility proof --color never
   ...
   Explanation: COMPLETE VERIFIED DOMAIN PROOF
   ...
   $ echo $?
   3
   $ pyfcstm bmc -i latch.fcstm -q two_values.fbmcq \
       --explain-infeasibility formal --color never
   ...
   Explanation: COMPLETE FORMAL DOMAIN EXPLANATION
   ...
   $ echo $?
   3
   $ pyfcstm bmc -i effect.fcstm -q needs_effect.fbmcq \
       --explain-infeasibility proof --color never
   ...
   Explanation: PARTIAL FORMAL DOMAIN EXPLANATION
   Explanation depth: requested proof, achieved formal
   ...
   Reason: the formal explanation is structural_only, but no rule in the catalog closes this core.
   ...
   $ echo $?
   3

The last two commands give the solver a budget of one millisecond. Whether the work finishes inside that budget depends on the speed and the load of the machine, so the documentation checks do not run them. These are two recorded runs:

.. code-block:: bash

   pyfcstm bmc -i latch.fcstm -q two_values.fbmcq \
       --explain-infeasibility proof --color never --timeout-ms 1
   pyfcstm bmc -i latch.fcstm -q two_values.fbmcq \
       --explain-infeasibility formal --color never --timeout-ms 1

.. code-block:: text

   Explanation: PROOF EXPLANATION NOT ACHIEVED
   ...
   Explanation: FORMAL EXPLANATION NOT ACHIEVED
   Reason: component probe did not start: budget exhausted before the probe started; ...
   ...
   (both commands end with exit status 3)

Applying the rule to the pairing not shown: a proof that was built but reported
``partial`` would open on ``PARTIAL VERIFIED DOMAIN PROOF``, since ``proof`` is
what was achieved and ``partial`` is how complete it is.

No run is shown for it because the current implementation does not produce it,
and that is a stronger statement than the corpus lacking a case.  Of the nine
places that build a ``BmcInfeasibilityExplanation``, exactly one sets
``achieved_mode="proof"``, and it sets ``status="complete"`` alongside: a proof
either closes or the result degrades to ``formal``.  So the pairing is admitted
by the frozen delivery table and named by the rule, but nothing emits it today.
Read the row as the rule's answer for a shape the depth ladder reserves, not as
an output you should expect to see.

The middle case is the one that surprises: a request for ``proof`` that degrades
shows a ``FORMAL`` headline, because ``formal`` is what was achieved.  The last
case shows ``PROOF`` in the headline while no proof exists, because nothing was
achieved and the request is all there is to name.

``Explanation depth:`` appears only when the headline leaves the pair ambiguous,
which is exactly the degrading case -- the headline names the achieved depth and
the line supplies the requested one.  It is absent from the ``NOT ACHIEVED``
shape, where the headline already names the request, and absent when the request
was met.  A consumer should therefore compare ``requested_mode`` with
``achieved_mode`` in JSON rather than looking for that line, which is present
only in one of the three shapes.

``COMPLETE`` at ``formal`` depth means the formal explanation produced everything
it promises -- a classification and a source core -- not that a proof was found.
Reading it as "the tool is done" is the mistake this table exists to prevent.

The last row is the one to read carefully.  When ``achieved_mode`` is ``none``
nothing was produced to name, so the headline reports the *requested* depth with
``NOT ACHIEVED`` -- meaning a request for ``proof`` that reaches nothing shows
``PROOF EXPLANATION NOT ACHIEVED``, even though no proof exists.  A request that
degrades to ``formal`` is the other case: something was produced, so the achieved
depth names it and a ``FORMAL`` headline appears.  Either way the
``Explanation depth:`` line reports the difference, and it is the reliable field
to branch on.


``--explain-infeasibility proof`` builds a proof and publishes it when every step
was checked.  The block opens on ``COMPLETE VERIFIED DOMAIN PROOF`` rather than
``PARTIAL FORMAL DOMAIN EXPLANATION``, and the reasoning is numbered rather than
summarized.  Against ``latch.fcstm`` and a query that pins one variable to two
values at the same frame:

.. code-block:: console

   $ pyfcstm bmc -i latch.fcstm -q two_values.fbmcq \
       --explain-infeasibility proof --color never
   ...
   Explanation: COMPLETE VERIFIED DOMAIN PROOF
   Classification: the assumptions are internally inconsistent

   Why no execution exists:
     1. At frame 1, retries must equal 1.
     2. At frame 1, retries must equal 2.
     3. Therefore one value cannot be two things at once. No execution satisfies these query requirements, and the property was not evaluated.

   Conflict constraints:
     1. two_values.fbmcq:1:1-1:34
        assume at 1: var("retries") == 1;
     2. two_values.fbmcq:2:1-2:34
        assume at 1: var("retries") == 2;

   The displayed core is sufficient for UNSAT and proven subset-minimal.
   Core scope: assumptions_component
   Core granularity: source_group
   Core size: 2
   Reduction: subset_minimal
   Subset minimality: proven

   Proof strength:
     Input constraints: subset-minimal
     Reasoning graph: dependency-pruned
     Every reasoning step: checked against the encoded model semantics

   Review surfaces:
     assumption  two_values.fbmcq:1:1-1:34
     assumption  two_values.fbmcq:2:1-2:34
     No automatic repair has been selected.

   Explanation time: ... ms

   Solver: UNSAT in ... ms
   ...
   $ echo $?
   3

Three differences from the formal block are contractual rather than cosmetic.
The heading names a *verified* proof, so every step behind those sentences was
checked by one of the methods below.  ``Why no execution exists`` is the proof
read in dependency order, one specific sentence per step, ending on the
contradiction, where the formal block above has one structural sentence and a
``Derivation: STRUCTURAL ONLY`` line.  And the ``Reason:`` line is absent: no line
between ``Subset minimality`` and ``Proof strength`` is one, because a complete
proof has nothing to explain about why it stopped early, whereas the formal block
always says what it could not do.  The proof block also adds ``Core granularity``,
``Core size``, ``Subset minimality``, the ``Proof strength`` and ``Review surfaces``
sections, and ``Explanation time``, which varies from run to run.

The closing sentence reports that no execution exists and that the property was
therefore *not evaluated*.  An empty scenario and a violated property are
different findings; a reader must not take this block as a counterexample.


Proof vocabulary
~~~~~~~~~~~~~~~~

Each proof step is a node.  ``kind`` says what the node is for:

.. list-table::
   :header-rows: 1
   :widths: 20 80

   * - ``kind``
     - Meaning
   * - ``input``
     - Restates one core member as a normalized fact.  Exactly one member, and
       every subset-minimal member has exactly one input node.
   * - ``derived``
     - Produces a new fact from facts already established.
   * - ``contradiction``
     - The single root, showing that the established facts cannot hold together.

``rule_id`` names which rule produced the node's conclusion.  The catalog is
closed; a query that needs a reading outside it degrades to ``formal`` rather
than inventing one.

The ``Reachable`` column records whether any query is currently known to produce
a node carrying that rule.  No rule is unreachable: each one fires for some query a
user can write.  Three of them waited on a fourth for a while, and what unblocked
them is set out in :doc:`/explanations/bmc_solving/index`.

The rules whose conclusion is not the contradiction itself are the ones that produce
a ``derived`` node, so a published proof over such a conflict is a chain rather than
a fan: input nodes for the subset-minimal members, one derived node per step, and the
single contradiction root.  A conflict no chain reaches still publishes the fan, and
a consumer accepts both shapes.

.. list-table::
   :header-rows: 1
   :widths: 26 14 60

   * - ``rule_id``
     - Reachable
     - What it concludes
   * - ``source_fact``
     - yes
     - An input node's own fact, taken from the core member it restates.
   * - ``case_condition_entailment``
     - yes
     - The same transition case with its condition discharged.  A case's assignment
       holds where the case applies, so the condition has to be established from the
       members before the assignment can be used -- and the solver does that, against
       the members' own constraints rather than their published facts.  The node cites
       the members that entail it and records ``solver_entailment``; the condition key
       is removed rather than emptied, because the evaluation rule reads keys.
   * - ``transition_assignment``
     - yes
     - What a transition's effect assigns to a variable at the next frame.  A step
       relation publishes that assignment as ``transition_case``, the binding proves
       it equivalent to one requirement of the group, and
       ``case_condition_entailment`` supplies the unconditional form this rule reads.
   * - ``equality_substitution``
     - yes
     - The result of substituting a known value into another fact, for an operand
       still standing as a symbol.
   * - ``arithmetic_evaluation``
     - yes
     - The value an arithmetic step leaves in a variable.  It consumes an
       ``arithmetic_expression`` fact, which ``transition_assignment`` produces.
   * - ``interval_intersection``
     - yes
     - That no value satisfies every bound required at one slot.
   * - ``state_domain_exhaustion``
     - yes
     - That a frame has no state left it could be in.
   * - ``definedness_failure``
     - yes
     - That an operation cannot stay defined on the value required of it.
   * - ``incompatible_equalities``
     - yes
     - That one slot is required to hold two different values.
   * - ``boolean_complement``
     - yes
     - That the same requirement is both demanded and ruled out.  Reached through an
       event assumption: ``assume event("Root.A.Go", 0) == true`` beside
       ``assume event("Root.A.Go", 0) == false`` publishes two ``proposition`` facts
       that agree on ``identity`` and differ in ``holds``.  The step is part of the
       identity, so the same event at two steps is two subjects rather than one.
       An opposition written over states does **not** reach it, and does not need
       to: ``assume at 1: active("Root.A")`` with ``assume at 1: !active("Root.A")``
       publishes two ``state_membership`` facts differing in ``excluded``, which
       ``excluded_state_selected`` below closes.  State assertions stay where they
       are rather than moving to ``proposition``, because the rule that exhausts a
       frame's state domain reads those exclusions and would lose its only premise
       source.
   * - ``excluded_state_selected``
     - yes
     - That a frame is required to be in a state it also rules out.  The two
       premises are one published fact kind read two ways: a state requirement that
       holds reads as an equality on the frame's slot, and one that is excluded reads
       as an exclusion.  Neither of the earlier rules applies -- an equality on a
       slot is not a second equality, and one state is not a domain.
   * - ``preceding_value_entailment``
     - yes
     - That a variable held the same value at the frame before the one a requirement
       states it at.  A step that only carries a variable forward says nothing a fact
       can restate, so this asks the solver what the members force instead, and cites
       the ones that force it.  The direction is backwards because the requirement
       that states the value is one member, which is what the citation seam can
       record; a value carried forward from a derived step would stand for however
       many members its subtree used.

Six of these rules are exercised by the checked-in benchmark corpus under
``benchmarks/bmc/infeasibility/cases/handwritten/``, and its report records which
case produced which rule.  The checked-in report was measured before
``boolean_complement`` became reachable, so it records five of them; the case that
reaches the sixth is ``event_conflict.fbmcq``, in the same corpus.  The rules of the
arithmetic chain, together with ``excluded_state_selected`` and
``preceding_value_entailment``, are reached by the queries
:doc:`/explanations/bmc_solving/index` sets out, not yet by a corpus case.  Read the
measured ratio there rather than from this page: it is a property of that corpus
at a given revision, not of the tool.

``verification_method`` says who agreed with the step, and the division is the
proof's trust boundary rather than a label:

.. list-table::
   :header-rows: 1
   :widths: 26 74

   * - ``verification_method``
     - What was checked
   * - ``core_binding``
     - The normalized fact was re-encoded and checked against the core member in
       both directions: ``group => fact`` and ``fact => group`` must each be
       refuted.  Either direction coming back unknown, timing out, or failing to
       hold keeps the proof out of ``complete``.  Used by input nodes only.
   * - ``core_binding_unit``
     - The member's group holds one requirement per case, so it is a conjunction and
       no single fact can imply the whole of it.  The fact was re-encoded and checked
       against **one** requirement of that conjunction in both directions, and the
       node names which one through ``unit_index`` beside ``unit_count``.  A fact
       equivalent to two requirements identifies neither, so the binding is refused
       rather than resolved.  Used by input nodes only.
   * - ``rule_checker``
     - An independent checker re-derived the conclusion from the premises without
       reusing the code that constructed it.  Used by derived and root nodes.
   * - ``solver_entailment``
     - The step's rule and side conditions were discharged by the solver rather
       than by a checker, because the question is about the core members'
       constraints and not about the published facts a checker sees.  The node's
       ``item_ids`` name the members the solver used, and they are a subset of the
       published core.  Used by derived and root nodes.

A proof also states what it claims about its own shape.  ``input_minimality`` is
``subset_minimal``: the inputs are exactly the subset-minimal core, one node per
member, and a missing, extra, or duplicated input is refused rather than
published.  ``graph_minimality`` is ``dependency_pruned``: every node published
is reachable from the root.  ``verification_status`` is ``verified``, which is
the only value it takes -- an unverified graph is not published at all.


Explanation types
~~~~~~~~~~~~~~~~~

A Python caller reads the same content through frozen dataclasses rather than by
parsing the report:

.. list-table::
   :header-rows: 1
   :widths: 34 66

   * - Type
     - What it carries
   * - :class:`~pyfcstm.bmc.BmcInfeasibilityExplanation`
     - ``requested_mode``, ``achieved_mode``, ``status``, ``reason``,
       ``classification``, ``elapsed_ms``, and the core, narrative and proof.
   * - :class:`~pyfcstm.bmc.BmcConflictCore`
     - ``scope``, ``granularity``, ``items``, ``reduction`` and
       ``subset_minimality``.
   * - :class:`~pyfcstm.bmc.BmcCoreItem`
     - One core member: its stable id, semantic role, constraint reference and
       normalized fact.
   * - :class:`~pyfcstm.bmc.BmcConstraintRef`
     - Which stage and formula a member came from.
   * - :class:`~pyfcstm.bmc.BmcSourceRef`
     - Where in which document a member was written.
   * - :class:`~pyfcstm.bmc.BmcConflictNarrative`
     - ``derivation_status``, ``headline`` and ``reasoning_steps``.
   * - :class:`~pyfcstm.bmc.BmcReasoningStep`
     - One sentence, with the core items and proof nodes it reads.
   * - :class:`~pyfcstm.bmc.BmcConflictProof`
     - ``scope``, ``root_id``, ``nodes``, ``input_minimality``,
       ``graph_minimality`` and ``verification_status``.
   * - :class:`~pyfcstm.bmc.BmcProofNode`
     - ``stable_id``, ``kind``, ``rule_id``, ``premise_ids``, ``conclusion``,
       ``item_ids``, ``human_text`` and ``verification_method``.

.. code-block:: python

    from pyfcstm.bmc import BmcConflictProof, BmcProofNode, solve_bmc_property

    result = solve_bmc_property(
        model, query_text, infeasibility_explanation="proof"
    )
    explanation = result.feasibility.explanation
    if explanation is not None and explanation.proof is not None:
        proof: BmcConflictProof = explanation.proof
        for node in proof.nodes:
            assert isinstance(node, BmcProofNode)
            print(node.stable_id, node.rule_id, node.verification_method)

The same object is reachable in JSON at
``result.feasibility.explanation``, whose ``proof`` key is ``null`` at any depth
below ``proof`` and at ``proof`` depth whenever the attempt degraded.


Explanation status and degradation
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``requested_mode`` is what the caller asked for and ``achieved_mode`` is what was
produced.  ``status`` says how complete the achieved depth is:

.. list-table::
   :header-rows: 1
   :widths: 22 78

   * - ``status``
     - Meaning
   * - ``complete``
     - The achieved depth produced everything it promises.
   * - ``partial``
     - Some of it was produced.  ``reason`` says what stopped there.
   * - ``unknown``
     - A check the depth depends on came back neither way.
   * - ``timeout``
     - The explanation budget ran out before the depth was reached.

Not every pairing of depth, status and payload exists.  The full set is a
fourteen-row matrix that the public constructor enforces, and rather than restate
it here -- an earlier revision of this page tried and got it wrong -- the two
facts a reader needs are these:

* ``complete`` means the depth delivered what it promises, so an
  ``achieved_mode`` of ``none`` is never ``complete``.  Constructing that pairing
  raises ``achieved_mode 'none' cannot be complete; it is partial, unknown or
  timeout``.
* ``reason`` is the exception, and it is worth knowing because it is the field a
  degraded result explains itself through: ``complete`` never carries one --
  there is nothing to explain -- and ``partial``, ``unknown`` and ``timeout``
  always do.  This holds across all fourteen signatures and all three achieved
  depths.
* Every other payload field is not something to infer.  Read ``classification``,
  ``core``, ``narrative`` and ``proof`` for presence rather than predicting it
  from ``status``; each is documented above and each is nullable.

:class:`~pyfcstm.bmc.BmcInfeasibilityExplanation` refuses a combination outside
the matrix with a message naming what is wrong, so a consumer that builds one
learns immediately, and a consumer that only reads results never needs the matrix
at all.

A request for ``proof`` that degrades therefore reports ``achieved_mode`` as
``formal``, and ``reason`` names the cause.  Against a model whose transition effect
increments ``retries`` and a query that assumes another value (``effect.fcstm`` and
``needs_effect.fbmcq`` above):

.. code-block:: console

   $ pyfcstm bmc -i effect.fcstm -q needs_effect.fbmcq \
       --explain-infeasibility proof --color never
   ...
   Explanation: PARTIAL FORMAL DOMAIN EXPLANATION
   Explanation depth: requested proof, achieved formal
   ...
   Reason: the formal explanation is structural_only, but no rule in the catalog closes this core.
   ...
   $ echo $?
   3

Degradation is not failure: the formal block still names the classification, the
subset-minimal core and every source location.  For some conflicts it says *more*
than a proof would -- see the boundary notes in
:doc:`/explanations/bmc_solving/index`.


Direct Python result text
-------------------------

``BmcSolveResult`` uses the same semantic vocabulary when it is printed
directly with ``str(result)`` or ``result.to_text()``.  The summary appears
before the canonical field table, so a Python caller can immediately see the
polarity, bounded conclusion, scenario status, response horizon, and available
model role without interpreting raw ``SAT``/``UNSAT`` fields:

For programmatic human-facing reports, ``result.property_verdict`` returns the
same canonical ``Property verdict`` line without parsing ``str(result)``.  It
is derived from ``result.outcome`` and preserves the evidence distinction in
parentheses; it is presentation text, not an additional JSON payload field.

The script below prints the result for ``effect.fcstm`` from the example above:

.. testcode::

   from pyfcstm.bmc import compile_bmc_query, solve_bmc_property
   from pyfcstm.model import load_state_machine_from_text

   model = load_state_machine_from_text(open("effect.fcstm").read())
   query = 'check reach <= 2: active("Controller.Purging");'
   print(solve_bmc_property(compile_bmc_query(model, query)))

.. testoutput::

   BmcSolveResult: PROPERTY HOLDS WITHIN BOUND; WITNESS FOUND
   Scenario: FEASIBLE
   Property verdict: SATISFIED WITHIN BOUND (WITNESS FOUND)
   Semantic interpretation: A satisfying witness execution exists within the bound; this is existential evidence, not a universal guarantee.
   Primary search: WITNESS = SAT
   Conclusion: At least one admissible execution satisfies the reach objective within 2 macro-steps.
   Evidence:
     Model role: PRIMARY WITNESS
     Model evidence: SAT model available.

   Details:
   BmcSolveResult
   field... value
   ...

The same mapping is used for ``NO WITNESS``, ``COUNTEREXAMPLE FOUND``,
``PROPERTY GUARANTEED``, scenario infeasibility, feasibility unknown/timeout,
primary unknown/timeout, and incomplete response horizons.  A solve result does
not own runtime replay; ``BmcReplayResult`` remains the separate object that
prints replay success or mismatch details, and the CLI combines both objects to
produce ``RESULT UNTRUSTED`` when necessary.

Inconclusive results also place the actionable cause in ``Evidence``.  A
feasibility result identifies the ``ASSUMPTIONS`` stage and prints its
``UNKNOWN``/``TIMED OUT`` status and solver reason, or explicitly says that the
stage was not checked because the shared timeout budget was already exhausted.
Primary ``unknown``/``timeout`` results print ``Primary reason``; incomplete
response results print ``Horizon reason`` for an open, unknown, timeout,
disabled, or not-checked suffix check.  This information is part of the public text
presentation used by both the CLI and ``str(result)``/``result.to_text()``; it
is not restricted to the low-level ``Details`` table.

JSON envelope
-------------

JSON is UTF-8, pretty-printed with two-space indentation, recursively sorted
keys, non-ASCII characters preserved, and one trailing newline.  Every object
in the schema rejects undeclared keys where ``additionalProperties`` is false.
Raw Z3 models and complete SMT formulas are deliberately excluded.

.. list-table:: Top-level JSON fields
   :header-rows: 1
   :widths: 20 22 15 43

   * - Field
     - Type/allowed value
     - Always present
     - Meaning
   * - ``input``
     - object
     - Yes
     - ``model_path`` and ``query_path`` are the supplied path strings.
   * - ``property``
     - object
     - Yes
     - Compiled property identity: ``kind``, ``polarity``, ``bound``, optional
       ``case_label``, and response-only ``response_window``.
   * - ``result``
     - object
     - Yes
     - Canonical ``BmcSolveResult`` summary.
   * - ``witness``
     - object or null
     - Yes
     - Role-aware trace for a CLI-selected primary or suffix model; null when
       no model role is available.
   * - ``replay``
     - object or null
     - Yes
     - Runtime replay result for a selected model role; null otherwise.
   * - ``exit_code``
     - one of ``0, 1, 3, 4``
     - Yes
     - Exact process exit mirror for report-bearing branches.  Usage and
       stderr-only failures do not produce an envelope.

``property.kind`` is one of ``reach``, ``forbid``, ``invariant``,
``must_reach``, ``exists_always``, ``response``, or ``cover``.
``property.polarity`` is ``witness`` or ``counterexample``.  ``bound`` is an
integer of at least 1.  ``case_label`` is string or null.  ``response_window``
is a positive integer for response and null for other kinds.

.. list-table:: ``result`` fields
   :header-rows: 1
   :widths: 24 24 52

   * - Field
     - Type/values
     - Contract
   * - ``node``
     - exactly ``bmc_solve_result``
     - Canonical node discriminator.
   * - ``kind``, ``polarity``
     - same closed sets as ``property``
     - Identity copied from the solved formula.
   * - ``status``
     - ``sat``, ``unsat``, ``unknown``, ``timeout``
     - Primary objective solver status, not directly a universal success flag.
   * - ``property_satisfied``
     - boolean or null
     - Polarity-aware bounded verdict; null for inconclusive results.
   * - ``witness_found``
     - boolean
     - True exactly for SAT witness-polarity objectives.
   * - ``counterexample_found``
     - boolean
     - True exactly for SAT counterexample-polarity objectives.
   * - ``incomplete``
     - boolean
     - True for primary unknown/timeout or unresolved response horizon.
   * - ``outcome``
     - ``property_satisfied``, ``property_violated``, ``witness_found``,
       ``no_witness``, ``incomplete``, ``timeout``, ``unknown``,
       ``scenario_infeasible``, ``feasibility_timeout``,
       ``feasibility_unknown``, ``runtime_error``, ``runtime_safety_unknown``,
       ``runtime_safety_timeout``
     - Stable consumer-facing classification; use this with ``exit_code``.
   * - ``reason``
     - string or null
     - Raw reason only for primary unknown/timeout; null for SAT/UNSAT.
   * - ``cone_slicing``
     - Object; present only when slicing was requested
     - ``enabled`` is true; ``retained_count`` counts retained persistent variables;
       ``dropped_variables`` lists the attempted removals; ``skipped_reason`` is
       null, ``abstract_actions`` or ``no_removable_variables``; ``fallback``
       reports a full-model retry. Skips have no dropped variables. The entire
       field is absent when slicing is disabled.
   * - ``solver_profile``
     - ``default``, ``logic``, or ``tactic``
     - Requested main solver profile; defaults to ``default``.
   * - ``solver_logic``
     - ``QF_LIA``, ``QF_LRA``, ``QF_LIRA``, ``QF_NIA``, ``QF_NRA``, ``NIRA``, or null
     - Fragment selected by ``logic``. Null means fallback to default when
       no probe matches; always null for ``default`` and ``tactic``.
   * - ``solver_context``
     - ``fresh`` or ``shared``
     - Where the solvers of this call actually ran: ``fresh`` is a new Z3
       context shared by the call's solvers, ``shared`` is the context the
       formula was built in. A query outside linear arithmetic reports
       ``shared`` even when ``fresh`` was requested. ``fresh`` makes the
       returned witness and Z3 search counters depend only on the model,
       query, options and Z3 version.
   * - ``solver_statistics``
     - Object from non-empty string keys to finite non-negative numbers
     - Z3 statistics immediately after the primary check; empty if it did
       not start. Keys vary by version/profile; absence is not zero.
       ``rlimit count`` and ``num allocs`` are context-wide cumulative values,
       not this query's work. Manual result constructors default to an empty object.
   * - ``elapsed_ms``
     - finite number, ``>= 0``
     - Primary check wall time; inherently nondeterministic.
   * - ``timeout_ms``
     - positive integer or null
     - One total timeout budget shared by every staged check in this invocation.
   * - ``has_model``
     - boolean
     - True exactly when a primary SAT model existed; the raw model is absent.
   * - ``incomplete_status``
     - status enum or null
     - Separate incomplete-horizon check status.
   * - ``incomplete_reason``
     - string or null
     - Inconclusive secondary-check reason; null for secondary SAT/UNSAT.  The
       CLI always enables this check when the formula exposes it.
   * - ``has_incomplete_model``
     - boolean
     - True exactly for a secondary SAT model; the raw model is absent.
   * - ``incomplete_elapsed_ms``
     - finite number or null
     - Secondary check time, when that check actually ran.
   * - ``total_elapsed_ms``
     - finite number, ``>= 0``
     - End-to-end Python-side public-solve interval, including staged-result construction.
   * - ``feasibility``
     - object
     - Stage evidence for ``K_N``, ``S_init`` and ``S_assume``.  A checked
       ``unknown``/``timeout`` never becomes ``scenario_infeasible``.
   * - ``available_model_roles``
     - array of closed role strings
     - ``primary_witness``, ``primary_counterexample``,
       ``incomplete_suffix`` or ``runtime_error_prefix``.
   * - ``runtime_safety``
     - object or null
     - Null when the check was switched off.  Otherwise ``status`` is
       ``safe``, ``violated``, ``unknown``, ``timeout`` or ``not_applicable``
       (no operation can raise); ``sites`` counts the operations checked;
       ``elapsed_ms`` is the check's solver time; ``reason`` is set only for
       ``unknown``/``timeout``; ``error`` is the first failing operation as
       ``step`` (null for a variable initializer), catalog ``kind`` and
       ``location``.
   * - ``diagnostics``
     - array of strings
     - Solver/formula diagnostics; may contain nondeterministic
       ``incomplete_elapsed_ms=...``.

Golden tests should fix or range-check ``elapsed_ms`` and the secondary timing
diagnostic rather than exact-comparing live time.  Key sets, enums, nullability,
and all other stable values remain suitable for exact checks.

Feasibility and model roles
---------------------------

``result.outcome == "scenario_infeasible"`` means ``S_assume`` was proven
unsatisfiable.  It is not a property failure: ``property_satisfied`` is
``null``, no model role is available, and response suffix solving is skipped.
When ``S_assume`` is satisfiable, a primary SAT model is classified as either
``primary_witness`` or ``primary_counterexample``.  A response primary UNSAT
followed by a SAT ``Psi_q`` check is classified as ``incomplete_suffix``; its
trace is useful for replaying the finite prefix but its detached verdict stays
``incomplete``.

``timeout_ms == null`` means no Z3 timeout is installed.  A finite value is a
single total budget shared by primary, feasibility, localization, and suffix
checks; a later check is not started after the budget is exhausted.

The schema preserves the evidence boundary for localized infeasibility.  An
``infeasible_stage == "initialization"`` result requires a checked SAT
``kernel`` prefix and checked UNSAT ``initialization`` evidence.  An
``infeasible_stage == "assumptions"`` result requires a SAT ``kernel`` prefix
(which may be inferred), checked SAT ``initialization`` evidence, and checked
UNSAT ``assumptions`` evidence.  ``origin == "inferred"`` therefore records a
SAT fact implied by a trusted stronger result; it cannot replace a solver check
needed to distinguish the first infeasible stage.

For a current result with a non-empty ``available_model_roles`` array, both the
``witness`` and ``replay`` objects must use the role-aware shape and carry
exactly the same role as the result.  An empty role array requires both objects
to be ``null``.  This keeps the external envelope from combining evidence from
different model channels even when each individual object is structurally
valid.  Current and legacy-compatible objects are distinguished by their field
sets, not by a payload version field.

Runtime safety and error prefixes
---------------------------------

The runtime-safety check asks whether some admissible execution reaches an
operation that the runtime rejects.  Every guard check and action block is an
evaluation point, taken in the order the simulator evaluates them: the
lazy, declaration-order choice at the source state, the eager candidate checks
that speculative validation performs at every nested choice, and blocks on
paths that later fail and never become a case.  An error at step ``k`` needs
a valid prefix of ``k`` steps and the assumption instances up to ``k``; nothing
is assumed about later frames, which the runtime never produces.

When an error is reachable, the result carries ``runtime_error_prefix`` as its
only model role.  Its witness holds the completed steps before the failing one
and, in ``verdict.runtime_error``, the failing step's events and inputs next to
the error site.  Replay runs the prefix, runs one more cycle, and must raise an
error of the same kind at the same step, from the same kind of operation
(guard or action); anything else is a replay mismatch with exit ``4``.

.. code-block:: fcstm

   input int d;
   state Root {
       [*] -> A;
       state A;
       state B;
       state C;
       A -> B : if [d == 1];
       A -> C : if [10 / d > 1];
   }

With ``check reach <= 2: active("Root.B");`` the second guard divides by
``d`` whenever the first one fails, so ``d == 0`` is an error:

.. code-block:: console

   $ echo 'input int d; state Root { [*] -> A; state A; state B; state C; A -> B : if [d == 1]; A -> C : if [10 / d > 1]; }' > division.fcstm
   $ echo 'check reach <= 2: active("Root.B");' > division.fbmcq
   $ pyfcstm bmc -i division.fcstm -q division.fbmcq --color never
   BMC reach <= 2: RUNTIME ERROR REACHABLE WITHIN BOUND; PROPERTY NOT EVALUATED
   Scenario: NOT CHECKED
   Property verdict: NOT EVALUATED (RUNTIME ERROR REACHABLE)
   ...
   Evidence:
     Runtime error: division_by_zero at step 1
     Runtime error location: guard g1 in transition Root.A::1::A->C
     Model role: RUNTIME ERROR PREFIX
     Model evidence: SAT error-prefix model available.
     Replay: runtime error reproduced: transition guard evaluation failed: division by zero

   Runtime safety check: VIOLATED in ... ms over 1 operation(s)
   Solver: NOT RUN
   Solver reason: property not evaluated: runtime safety violated
   Feasibility: kernel=not_checked, initialization=not_checked, assumptions=not_checked
   ...
   $ echo $?
   5

The process exits ``5``.  In JSON the same error appears three times, each
with its own role (abridged to the fields that carry it):

.. code-block:: json

   {
     "result": {"outcome": "runtime_error", "runtime_safety": {"status": "violated", "sites": 1,
       "error": {"kind": "division_by_zero", "location": "guard g1 in transition Root.A::1::A->C", "step": 1}}},
     "witness": {"model_role": "runtime_error_prefix", "verdict": {"runtime_error": {
       "events": [], "inputs": {"d": 0}, "kind": "division_by_zero",
       "location": "guard g1 in transition Root.A::1::A->C", "step": 1}}},
     "replay": {"runtime_error": {"kind": "division_by_zero",
       "message": "transition guard evaluation failed: division by zero"}}
   }

Changing the first guard to ``d == 0`` protects the division: the check
reports ``safe`` and the property is evaluated as usual.

.. list-table:: Runtime-error examples and boundaries
   :header-rows: 1
   :widths: 34 26 40

   * - Model fragment
     - Query
     - Report
   * - ``A -> B : if [d == 1]; A -> C : if [10 / d > 1];``
     - ``check reach <= 2: active("Root.B");``
     - Exit ``5``; ``division_by_zero at step 1`` in
       ``guard g1 in transition Root.A::1::A->C``.
   * - ``def float x = sqrt(0 - 1); state Root;``
     - ``check reach <= 1: active("Root");``
     - Exit ``5``; ``math_domain at initialization`` in ``initializer for x``;
       the trace line is ``init: RUNTIME ERROR math_domain (initializer for x)``
       and ``verdict.runtime_error.step`` is null.
   * - ``def int x = 0;`` and ``enter { x = x / 2; }``, with
       ``init cold havoc *;`` and ``assume at 0: var("x") == 7;``
     - ``check reach <= 2: terminated();``
     - Exit ``5``; ``writeback_non_integral at step 0`` in
       ``writeback of x after action block state_enter in state Root.A``:
       ``7 / 2`` is ``3.5``, which an ``int`` rejects.
   * - The first row with ``d == 0`` in the first guard
     - The same query
     - ``runtime_safety.status`` is ``safe``; the division is never evaluated
       and the property is evaluated as usual.
   * - The first row with ``--no-runtime-safety``
     - The same query
     - ``runtime_safety`` is null and the property is evaluated over the
       executions that raise no error: exit ``0`` with a witness.

Witness fields
--------------

Role-aware traces keep ``frames[*].vars`` and abstract-call ``snapshot``
limited to control/output values. ``initial.parameters`` contains the complete
fixed configuration. Each non-ended step has complete numeric ``inputs`` in
model declaration order, including unread inputs. Absorb steps have empty
``inputs`` and ``input_reads``. The latter is a duplicate-free, ordered subset
of the step inputs covering case/selection-guard and explicit assumption reads;
it is provenance, not an independently replayed simulator read log.

Replay uses ``ReplayInputPattern`` and validates the complete input and parameter
name sets before execution. It compares inputs with the cycle result,
``last_inputs`` and committed history, alongside the existing frame/event/call
checks. It never fills missing witness inputs with zeros or random samples.

The selected witness trace is present for a primary or suffix model. CLI-emitted
traces use the role-aware shape with root ``model_role`` and ``verdict`` fields;
the raw-model ``decode_bmc_witness`` API emits the legacy-compatible shape
without those fields. In the role-aware shape, ``model_role`` is at the trace
root, never nested under ``solver``. The required root fields are described
below.

.. list-table:: Witness root and nested records
   :header-rows: 1
   :widths: 24 25 51

   * - Path/record
     - Fields
     - Meaning and constraints
   * - ``witness.property``
     - ``kind``, ``polarity``, ``bound``, ``case_label``, ``response_window``
     - Same property shape as the envelope.
   * - ``witness.solver``
     - ``model_status``, ``primary_status``, ``incomplete_status``, timing and
       reason fields
     - The selected model status is SAT.  For ``incomplete_suffix``, primary is
       UNSAT and incomplete is SAT; completed SAT/UNSAT checks have null reason.
   * - ``witness.model_role`` and ``witness.verdict``
     - closed role and detached verdict objects
     - The role/verdict combination is validated together; suffix replay cannot
       be promoted to a property verdict.
   * - ``witness.initial``
     - ``mode``, ``state``, ``sentinel``, ``vars``, ``parameters``
     - Replay initialization metadata.  State may be null; sentinel is
       ``init``, ``terminated``, or null; vars is a JSON-stable map.
   * - ``witness.frames[]``
     - ``index``, ``state_id``, ``state``, ``sentinel``, ``terminated``, ``vars``
     - Decoded symbolic frames.  Sentinel frames have null state id/path;
       ``terminated`` agrees with the sentinel.
   * - ``witness.steps[]``
     - ``index``, ``source_frame``, ``target_frame``, ``case_label``,
       ``case_kind``, ``progress``, ``source_state``, ``target_state``,
       ``delta``, ``gamma``, ``input_events``, ``event_reads``,
       ``abstract_calls``, ``consumed_events``, ``unconsumed_events``,
       ``inputs``, ``input_reads``
     - One decoded macro-step.  Source/target states may be null for sentinels.
       Event consumption is ordered; unconsumed events equal replay inputs minus
       consumed events.
   * - ``witness.diagnostics``
     - array of strings
     - Decode diagnostics.

For models with regions the frame, step, initial and call records also carry the
optional fields described in :ref:`the part on models with regions
<bmc-results-region-fields>`; they never appear for models without regions.

Each event object has ``path`` (qualified event path), ``reason`` (decode
provenance), and boolean ``model_value``.  Replay ``input_events`` contain only
true events with reason ``case_positive``, ``explicit_true_assumption``, or
``property_support``.  Debug ``event_reads`` use
``negative_case_read``, ``explicit_false_assumption``, or ``model_debug`` and
are not replay inputs.

Each abstract call record has ``ordinal``, ``action_name``, ``stage``, ``role``,
``state``, ``active_leaf``, nullable ``named_ref``, and pre-call variable
``snapshot``.  ``active_leaf`` is the runtime state path where the call
executed: the active leaf state when one is active, otherwise the call's host
state path.  Entering or leaving a composite state, or running a plain
``during`` action declared on one, has no active leaf, so ``active_leaf``
equals ``state`` there.  ``named_ref`` is the named ``ref`` action at the
callsite, or null when the callsite is not a named ``ref``: only a callsite
names its own call, so a chain starting from an anonymous ``ref`` stays null
however many named actions it passes through.
The CLI records these calls during replay but supplies no user
handler behavior.  JSON-stable maps permit null, booleans, finite numbers,
strings, arrays, and nested string-keyed objects; non-finite numbers and raw
Python/Z3 objects are not public JSON values.  The schema's reusable
``stringMap`` is deliberately broad, while the current witness emitters
constrain frame/runtime ``vars`` and call ``snapshot`` values to finite integers
or floats.  Consumers may rely on schema validity but should not manufacture a
trace and assume every schema-wide value is accepted by the Python constructors.

Replay fields and trust boundary
--------------------------------

``replay.ok`` is true exactly when ``mismatches`` is empty.  The complete
replay object contains:

.. list-table:: Replay records
   :header-rows: 1
   :widths: 25 28 47

   * - Path/record
     - Fields
     - Meaning
   * - ``replay``
     - ``ok``, ``runtime_trace``, ``mismatches``
     - Structured alignment verdict, runtime observations, and all mismatches.
   * - ``runtime_trace.frames[]``
     - ``index``, ``state``, ``terminated``, ``vars``
     - Public runtime frame after replay; unlike witness frames it has no
       symbolic ``state_id`` or sentinel field.
   * - ``runtime_trace.steps[]``
     - ``index``, ``input_events``, ``consumed_events``,
       ``unconsumed_events``, ``abstract_calls``, ``delta``
     - Actual runtime event accounting, committed-only Delta result, and recorded abstract calls.
   * - ``mismatches[]``
     - ``path``, ``expected``, ``actual``, ``message``, ``tolerance``
     - One comparison failure.  Expected/actual are JSON values; tolerance is a
       non-negative number or null.

Replay is a runtime-alignment oracle for the decoded bounded trace.  It is not
an independent unbounded proof, and success does not validate arbitrary user
abstract-handler implementations because the CLI uses ``abstract_handlers=None``.
Only a returned ``BmcReplayResult`` with mismatches produces exit ``4``.  The
simulator may refuse a step of a decoded witness that the solver model allowed:
its search reaches a structural safety limit (for example more than 64 nested
owners), or, when ``--no-runtime-safety`` skipped the check, it will not evaluate
an expression such as a modulo by zero.  That refusal is itself a mismatch: its
path is ``steps[<index>]`` and ``actual`` holds the simulator error class and
message, so the report is complete and the exit is ``4``.  Any other exception
before a replay result exists is an internal failure, has exit ``70``, prints a
traceback, and emits no partial JSON/human report.

.. _bmc-results-region-fields:

Models with regions
-------------------

A model with ``region`` blocks has no single current state, and one macro-step
runs several branches in writing order.  The result protocol describes this
with a small set of *optional* fields.  Every one of them is absent for a model
without regions, so a consumer written for the earlier shape keeps working; the
schema marks none of them required.  The examples use the models next to this
page (``region_job.fcstm``, ``controller.fcstm``, ``region_calls.fcstm``,
``region_nested.fcstm``, ``region_safety.fcstm``, ``region_reentry.fcstm`` and
``region_plain.fcstm``) and every example runs the real command or script. Each query is first written into a ``.fbmcq`` file with ``echo``, and the JSON results stay in the working directory for the scripts that follow.

.. literalinclude:: /_models/region_job.fcstm
   :language: fcstm
   :caption: region_job.fcstm, the model behind the witness examples

The five results that the scripts below read are produced first. ``controller.fcstm`` is the shared controller model:

.. code-block:: console

   $ echo 'check reach <= 6: active("Job.Next");' > job_next.fbmcq
   $ pyfcstm bmc -i region_job.fcstm -q job_next.fbmcq --json -o job.json
   $ echo 'check cover <= 3: case("Controller.Idle::transition::Controller.Running::0");' > ctrl_case.fbmcq
   $ pyfcstm bmc -i controller.fcstm -q ctrl_case.fbmcq --json -o ctrl.json
   $ echo 'init state("Job.Run{Work: Busy}"); check reach <= 1: true;' > hot.fbmcq
   $ pyfcstm bmc -i region_job.fcstm -q hot.fbmcq --json -o hot.json
   $ echo 'check reach <= 2: called("Root.Run.B.B1.BEnter");' > calls.fbmcq
   $ pyfcstm bmc -i region_calls.fcstm -q calls.fbmcq --json -o calls.json
   $ echo 'check reach <= 2: active("Root.Busy");' > plain.fbmcq
   $ pyfcstm bmc -i region_plain.fcstm -q plain.fbmcq --json -o plain.json

.. list-table:: Fields that exist only for models with regions
   :header-rows: 1
   :widths: 30 17 53

   * - Path
     - Type (schema)
     - Presence and meaning
   * - ``witness.frames[].configuration``
     - string, ``minLength`` 1
     - The text of the whole configuration at that frame, for example
       ``Job.Run{Prep: Wait, Work: Busy}``.  Absent on the sentinel frame 0 of a
       cold start (it has no configuration yet) and in every model without
       regions.
   * - ``witness.initial.configuration``
     - string, ``minLength`` 1
     - The configuration a hot start began with, ``[init]`` for a region that
       waits.  Absent for cold and terminated starts.
   * - ``witness.steps[].local_cases``
     - array of ``localCase``
     - The cases the step ran, in execution order.  Absent without regions.
   * - ``local_cases[].scope``
     - string or ``null``
     - Path of the owner or region the case ran in; ``null`` for a case that ran
       outside every region.
   * - ``local_cases[].kind``
     - ``initial``, ``transition`` or ``fallback``
     - Closed set.  ``fallback`` is "the state kept its place" (a ``during`` in
       a region that did not move).
   * - ``local_cases[].label``
     - string, pattern ``^[^:]+::[^:]+::[^:]+::[0-9]+$``
     - ``source::kind::target::ordinal``.  A region that finishes has the target
       ``__region_done__``; a cold start has the source ``__init__``.
   * - ``witness.steps[].abstract_calls[].configuration``
     - string, ``minLength`` 1
     - The whole machine at the moment of the call (the position a handler
       receives as ``ctx.configuration``).
   * - ``replay.runtime_trace.frames[].configuration``
     - string, ``minLength`` 1
     - The configuration the simulator was in after replaying the step.  Frame 0
       of a cold start is the root state, for example ``Job``.

``case_label`` and ``witness.property.case_label`` are not new fields, but they
change meaning slightly: for a model with regions, ``case_label`` is the label
of the case that ran *outside every region* (the case whose ``scope`` is
``null``), or ``null`` when the step ran none.  The script reads the result of
``controller.fcstm`` with the property ``cover`` of
``Controller.Idle::transition::Controller.Running::0``:

.. testcode::

   import json

   witness = json.load(open("ctrl.json"))["witness"]
   for step in witness["steps"]:
       print("step %d: case_label=%s" % (step["index"], step["case_label"]))
       for case in step["local_cases"]:
           print("    %s %s %s" % (case["scope"], case["kind"], case["label"]))

.. testoutput::

   step 0: case_label=__init__::initial::Controller.Idle::0
       None initial __init__::initial::Controller.Idle::0
   step 1: case_label=Controller.Idle::transition::Controller.Running::0
       None transition Controller.Idle::transition::Controller.Running::0
       Controller.Running initial Controller.Running::initial::Controller.Running.Safety.Watching::0
       Controller.Running initial Controller.Running::initial::Controller.Running.Motion.Off::0
   step 2: case_label=None
       Controller.Running.Safety transition Controller.Running.Safety.Watching::transition::__region_done__::1
       Controller.Running.Motion transition Controller.Running.Motion.Off::transition::__region_done__::0
       Controller.Running transition Controller.Running::transition::Controller.Idle::0

Step 1 is the case that left ``Idle`` (scope ``null``), so ``case_label`` names it
and the two ``initial`` cases of the owner follow in writing order.  Step 2 ran
only inside the owner and its regions, so ``case_label`` is ``null``.  A
consumer that looked up ``case_label`` on every step must handle ``null`` for
these steps.

The ``local_cases`` of ``region_job.fcstm`` over six steps show the writing
order and the three kinds:

.. testcode::

   import json

   witness = json.load(open("job.json"))["witness"]
   for step in witness["steps"]:
       print("step %d: case_kind=%s" % (step["index"], step["case_kind"]))
       for case in step["local_cases"]:
           print("    %s %s %s" % (case["scope"], case["kind"], case["label"]))

.. testoutput::

   step 0: case_kind=initial
       None initial __init__::initial::Job.Run::0
       Job.Run initial Job.Run::initial::Job.Run.Prep.Wait::0
       Job.Run initial Job.Run::initial::Job.Run.Work.Idle::0
   step 1: case_kind=transition
       Job.Run.Prep fallback Job.Run.Prep.Wait::fallback::Job.Run.Prep.Wait::0
       Job.Run.Work transition Job.Run.Work.Idle::transition::Job.Run.Work.Busy::0
   step 2: case_kind=fallback
       Job.Run.Prep fallback Job.Run.Prep.Wait::fallback::Job.Run.Prep.Wait::0
       Job.Run.Work fallback Job.Run.Work.Busy::fallback::Job.Run.Work.Busy::0
   step 3: case_kind=transition
       Job.Run.Prep fallback Job.Run.Prep.Wait::fallback::Job.Run.Prep.Wait::0
       Job.Run.Work transition Job.Run.Work.Busy::transition::__region_done__::0
   step 4: case_kind=transition
       Job.Run.Prep transition Job.Run.Prep.Wait::transition::Job.Run.Prep.Ready::0
   step 5: case_kind=transition
       Job.Run.Prep transition Job.Run.Prep.Ready::transition::__region_done__::0
       Job.Run transition Job.Run::transition::Job.Next::0

Step 5 reads: ``Prep`` finished first (it is written first), then the owner
``Job.Run`` continued to ``Job.Next``.  ``case_kind`` belongs to the step: step 1
(one region fell back, one moved) has ``transition`` and step 2 (every region
fell back) has ``fallback``.

.. testcode::

   import json

   witness = json.load(open("job.json"))["witness"]
   for frame in witness["frames"]:
       print("frame %d: %s" % (frame["index"], frame.get("configuration")))

.. testoutput::

   frame 0: None
   frame 1: Job.Run{Prep: Wait, Work: Idle}
   frame 2: Job.Run{Prep: Wait, Work: Busy}
   frame 3: Job.Run{Prep: Wait, Work: Busy}
   frame 4: Job.Run{Prep: Wait, Work: [done]}
   frame 5: Job.Run{Prep: Ready, Work: [done]}
   frame 6: Job.Next

.. testcode::

   import json

   for name in ("job", "plain"):
       witness = json.load(open(name + ".json"))["witness"]
       print(name, "frame keys:", sorted(witness["frames"][1]))
       print(name, "step keys:", sorted(witness["steps"][0]))
   print("case_label of step 0:", witness["steps"][0]["case_label"])

.. testoutput::

   job frame keys: ['configuration', 'index', 'sentinel', 'state', 'state_id', 'terminated', 'vars']
   job step keys: ['abstract_calls', 'case_kind', 'case_label', 'consumed_events', 'delta', 'event_reads', 'gamma', 'index', 'input_events', 'input_reads', 'inputs', 'local_cases', 'progress', 'source_frame', 'source_state', 'target_frame', 'target_state', 'unconsumed_events']
   plain frame keys: ['index', 'sentinel', 'state', 'state_id', 'terminated', 'vars']
   plain step keys: ['abstract_calls', 'case_kind', 'case_label', 'consumed_events', 'delta', 'event_reads', 'gamma', 'index', 'input_events', 'input_reads', 'inputs', 'progress', 'source_frame', 'source_state', 'target_frame', 'target_state', 'unconsumed_events']
   case_label of step 0: __init__::initial::Root.Idle::0

``frame 0: None`` is the cold-start sentinel with no ``configuration`` key (the
script prints ``None`` for the missing key).  The same query on a model
without regions has frame keys ``index, sentinel, state, state_id, terminated,
vars`` and step keys without ``local_cases``, with ``case_label`` still set
(``__init__::initial::Root.Idle::0`` on step 0): nothing is added and nothing
is renamed.

A hot start records the position that was constructed:

.. testcode::

   import json

   initial = json.load(open("hot.json"))["witness"]["initial"]
   print(initial["configuration"])
   print(initial["state"])

.. testoutput::

   Job.Run{Prep: [init], Work: Busy}
   Job.Run

``initial.state`` is the owner path and ``initial.configuration`` carries what
the state path cannot: the position of every region.

Calls in a witness
~~~~~~~~~~~~~~~~~~

Each call record of ``region_calls.fcstm`` (``check reach <= 2: called("Root.Run.B.B1.BEnter");``,
step 0) names the configuration the handler would have seen:

.. testcode::

   import json

   step = json.load(open("calls.json"))["witness"]["steps"][0]
   print(sorted(step["abstract_calls"][0]))
   for call in step["abstract_calls"]:
       print(call["ordinal"], call["action_name"], call["stage"], call["role"], call["state"], call["active_leaf"], call["configuration"])

.. testoutput::

   ['action_name', 'active_leaf', 'configuration', 'named_ref', 'ordinal', 'role', 'snapshot', 'stage', 'state']
   0 Root.Run.RunEnter enter state_enter Root.Run Root.Run Root.Run{A: [init], B: [init]}
   1 Root.Run.A.A1.AEnter enter state_enter Root.Run.A.A1 Root.Run.A.A1 Root.Run{A: A1, B: [init]}
   2 Root.Run.A.A1.AWork during leaf_during Root.Run.A.A1 Root.Run.A.A1 Root.Run{A: A1, B: [init]}
   3 Root.Run.B.B1.BEnter enter state_enter Root.Run.B.B1 Root.Run.B.B1 Root.Run{A: A1, B: B1}
   4 Root.Run.B.B1.BWork during leaf_during Root.Run.B.B1 Root.Run.B.B1 Root.Run{A: A1, B: B1}
   5 Root.Run.GroupTail during aspect_during_after Root.Run Root.Run Root.Run{A: A1, B: B1}

The first call sees both regions waiting; ``AEnter`` sees ``A`` placed and ``B``
waiting; ``BEnter`` sees ``B1`` already in the configuration; the group's
``>> during after`` (``aspect_during_after``) reports the owner as both
``state`` and ``active_leaf`` because it wraps both regions.  The rules behind
the configuration text are in :doc:`../bmc_query/index`.

What replay compares
~~~~~~~~~~~~~~~~~~~~

Replay runs the decoded steps in ``SimulationRuntime`` and compares, per frame
and per step, these items; any difference is one entry of ``replay.mismatches``
and the process exits ``4``:

.. list-table:: Replay comparisons for a model with regions
   :header-rows: 1
   :widths: 24 36 40

   * - Item
     - Compared with
     - Remark
   * - Configuration of each frame
     - ``witness.frames[].configuration`` against the simulator's configuration
     - Recorded on both sides as text, so a difference is a textual difference.
   * - Variables
     - frame ``vars`` against the simulator's variables
     - Hidden variables of ``active()`` and history are ordinary variables.
   * - Events and inputs
     - consumed and unconsumed events, complete numeric inputs
     - As for models without regions.
   * - Abstract calls
     - action, state, ``active_leaf``, stage, role, pre-call variables and
       ``configuration``
     - The simulator hands the same state to the handler; see the counting
       rule for the group's ``>> during after`` in :doc:`../bmc_query/index`.
   * - Committed transitions
     - the transition each step committed against the transitions the simulator
       committed
     - This is what checks the labels in ``local_cases``.

A mismatch is a defect of the tool, not a finding about the model; the result
for a passing run is ``replay ok: True, mismatches: []`` with frame
configurations identical on both sides:

.. testcode::

   import json

   replay = json.load(open("job.json"))["replay"]
   print("replay ok: %s, mismatches: %s" % (replay["ok"], replay["mismatches"]))
   print([frame["configuration"] for frame in replay["runtime_trace"]["frames"]])

.. testoutput::

   replay ok: True, mismatches: []
   ['Job', 'Job.Run{Prep: Wait, Work: Idle}', 'Job.Run{Prep: Wait, Work: Busy}', 'Job.Run{Prep: Wait, Work: Busy}', 'Job.Run{Prep: Wait, Work: [done]}', 'Job.Run{Prep: Ready, Work: [done]}', 'Job.Next']


Human report
~~~~~~~~~~~~

The human report prints one line per local case of a region step, below the
line that gives the step's source and target configuration.  The scope of a
local case is written relative to the outermost owner: the owner itself by its
last name (``Run:``), anything deeper by the path below it (``Prep:``,
``Work.Inner.X:``).  A case outside every region has no scope prefix.

.. code-block:: console

   $ pyfcstm bmc -i region_job.fcstm -q job_next.fbmcq
   ...
     5: Job.Run{Prep: Ready, Work: [done]}
          -> Job.Next [transition]
          Prep: Ready -> [done] [transition]
          Run: [start] -> Job.Next [transition]
   ...
   $ echo 'check reach <= 2: active("Root.Run{Work: Inner{X: x2}}");' > nested.fbmcq
   $ pyfcstm bmc -i region_nested.fcstm -q nested.fbmcq
   ...
     1: Root.Run{Work: Inner{X: x1, Y: y1}, Aux: a1}
          -> Root.Run{Work: Inner{X: x2, Y: y1}, Aux: a1} [transition]
          Work.Inner.X: x1 -> x2 [transition]
          Work.Inner.Y: y1 -> y1 [fallback]
          Aux: a1 -> a1 [fallback]
   ...

``[start]`` on the left is the owner's initial transition or its continuation
point, ``[done]`` on the right is the region finishing.  The ``Solver:`` timing
line of the report is not deterministic, so ``...`` stands for it above.

Diagnostics and build limits
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. list-table:: Failures that belong to models with regions
   :header-rows: 1
   :widths: 24 28 48

   * - Failure
     - Trigger
     - Observed text (stderr; exit ``2``; stdout empty)
   * - ``invalid_start_position``
     - An ``init state(...)`` text that is not a position of the model
     - ``Failed to compile BMC query <file>: invalid_start_position at initial.state_path: all regions are done at 'Job.Run'; a finished owner cannot be hot-started.``
   * - ``invalid_active_pattern``
     - An ``active(...)`` text that is not a pattern of the model
     - ``Failed to compile BMC query <file>: invalid_active_pattern at property.predicate: state 'Job.Run' has no region 'Zed'.``
   * - ``expression_too_deep``
     - One expression nests deeper than 100 levels; 100 terms joined by ``&&``
       are accepted, 101 are refused
     - ``Failed to compile BMC query <file>: expression_too_deep at query: an expression nests deeper than 100 levels; split the chain of operators across several assume or check clauses.``
   * - Group re-entry limit
     - One owner re-enters its own group more than ``max_group_reentries``
       times inside one cycle on changing values (default 16)
     - ``Failed to compile BMC query <file>: state 'Root.Owner' re-enters its own group more than 16 times inside one cycle, so the relation cannot be bounded``, then ``Hint: pass --max-group-reentries N to unroll deeper``
   * - Pseudo-state loop
     - A loop through pseudo states whose actions run on every pass.  This one
       belongs to models with and without regions, and no option raises it.
     - ``Failed to compile BMC query <file>: the model has a loop through pseudo states whose actions run on every pass, so the relation cannot be bounded`` (no ``Hint:`` line, because nothing but changing the model helps)

The first three failures come from query files that the commands below write and read (the 100- and 101-term queries are generated by a short script, because they are too long to type):

.. testcode::

   from pathlib import Path

   for terms in (100, 101):
       query = "check reach <= 1: " + " && ".join(["true"] * terms) + ";\n"
       Path("deep_%d.fbmcq" % terms).write_text(query)


.. code-block:: console

   $ echo 'init state("Job.Run{Prep: [done], Work: [done]}"); check reach <= 1: true;' > bad_start.fbmcq
   $ pyfcstm bmc -i region_job.fcstm -q bad_start.fbmcq
   Error: Failed to compile BMC query bad_start.fbmcq: invalid_start_position at initial.state_path: all regions are done at 'Job.Run'; a finished owner cannot be hot-started.
   $ echo $?
   2
   $ echo 'check reach <= 1: active("Job.Run{Zed: Wait}");' > bad_pattern.fbmcq
   $ pyfcstm bmc -i region_job.fcstm -q bad_pattern.fbmcq
   Error: Failed to compile BMC query bad_pattern.fbmcq: invalid_active_pattern at property.predicate: state 'Job.Run' has no region 'Zed'.
   $ echo $?
   2
   $ pyfcstm bmc -i region_job.fcstm -q deep_100.fbmcq
   BMC reach <= 1: PROPERTY HOLDS WITHIN BOUND; WITNESS FOUND
   ...
   $ pyfcstm bmc -i region_job.fcstm -q deep_101.fbmcq
   Error: Failed to compile BMC query deep_101.fbmcq: expression_too_deep at query: an expression nests deeper than 100 levels; split the chain of operators across several assume or check clauses.
   $ echo $?
   2

The group re-entry limit is ``--max-group-reentries`` (default 16).  A model
that exceeds it is refused while the relation is built, with exit ``2`` and a
``Hint:`` line that names the option.  Raising the limit helps only a model that
stops re-entering within it; this one never does, so a larger value is refused
in the same way:

.. code-block:: console

   $ echo 'check reach <= 1: terminated();' > term.fbmcq
   $ pyfcstm bmc -i region_reentry.fcstm -q term.fbmcq
   Error: Failed to compile BMC query term.fbmcq: state 'Root.Owner' re-enters its own group more than 16 times inside one cycle, so the relation cannot be bounded
   Hint: pass --max-group-reentries N to unroll deeper
   $ echo $?
   2
   $ pyfcstm bmc -i region_reentry.fcstm -q term.fbmcq --max-group-reentries 4
   Error: Failed to compile BMC query term.fbmcq: state 'Root.Owner' re-enters its own group more than 4 times inside one cycle, so the relation cannot be bounded
   Hint: pass --max-group-reentries N to unroll deeper
   $ echo $?
   2

.. literalinclude:: region_reentry.fcstm
   :language: fcstm
   :emphasize-lines: 7

The model is ``region_reentry.fcstm``: the group of ``Owner`` finishes in the
cycle it starts and ``Owner -> Owner`` re-enters it while ``n`` grows, up to 20
times (the emphasized guard ``n < 20``).  The limit is exact: a loop that returns to the same values is rejected
as a loop instead of being counted, and a loop on changing values is unrolled
and never approximated.  Through the Python API
:class:`pyfcstm.bmc.BmcOptions` takes ``max_group_reentries`` (a positive
``int``; ``bool``, ``0``, negative numbers and strings are refused).  The script
replaces the guard ``n < 20`` with ``n < 3`` so that the group passes 3 times:

.. testcode::

   from pathlib import Path

   from pyfcstm.bmc import BmcBuildError, BmcEngine, BmcOptions, build_bmc_core_formula
   from pyfcstm.model import load_state_machine_from_text

   # The same model with the guard n < 3: the group passes 3 times.
   text = Path("region_reentry.fcstm").read_text().replace("n < 20", "n < 3")
   model = load_state_machine_from_text(text)
   for limit in (3, 4):
       print("max_group_reentries=%d with a group that passes 3 times:" % limit)
       engine = BmcEngine(model, BmcOptions(max_group_reentries=limit))
       try:
           build_bmc_core_formula(engine.prepare("check reach <= 1: terminated();"))
       except BmcBuildError as err:
           print("  BmcBuildError:", err)
       else:
           print("  built")
   for value in (0, -1, True, "16"):
       try:
           BmcOptions(max_group_reentries=value)
       except BmcBuildError as err:
           print("max_group_reentries=%r: BmcBuildError: %s" % (value, err))

.. testoutput::

   max_group_reentries=3 with a group that passes 3 times:
     BmcBuildError: state 'Root.Owner' re-enters its own group more than 3 times inside one cycle, so the relation cannot be bounded; raise BmcOptions.max_group_reentries to unroll it deeper.
   max_group_reentries=4 with a group that passes 3 times:
     built
   max_group_reentries=0: BmcBuildError: max_group_reentries must be a positive integer.
   max_group_reentries=-1: BmcBuildError: max_group_reentries must be a positive integer.
   max_group_reentries=True: BmcBuildError: max_group_reentries must be a positive integer.
   max_group_reentries='16': BmcBuildError: max_group_reentries must be a positive integer.

A group that passes ``k`` times needs a limit of at least ``k + 1``.  The default
value is not part of the canonical options; a non-default value is.  Raising
the limit unrolls the group deeper and makes the formula larger, so raise it only
as far as the model needs.

Runtime safety and known limits
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The runtime-safety check covers every operation that any region can run in a
cycle, including the probes of candidates that are not chosen: a
transition effect on a path that dead-ends, a guard of a continuation that a
higher-priority candidate shadows, and the enter action of a continuation
target.  ``region_safety.fcstm`` divides by the input only in a candidate that
dead-ends; the default run reports it:

.. code-block:: console

   $ echo 'check reach <= 2: active("Root.Run{R: A}");' > safety.fbmcq
   $ pyfcstm bmc -i region_safety.fcstm -q safety.fbmcq
   BMC reach <= 2: RUNTIME ERROR REACHABLE WITHIN BOUND; PROPERTY NOT EVALUATED
   ...
     Runtime error: modulo_by_zero at step 1
     Runtime error location: action block transition_effect in transition Root.Run.R.C::0::INIT_STATE->J
     Model role: RUNTIME ERROR PREFIX
     Model evidence: SAT error-prefix model available.
     Replay: runtime error reproduced: operation assignment to 'x' evaluation failed: ...modulo by zero
   ...
   $ echo $?
   5
   $ pyfcstm bmc -i region_safety.fcstm -q safety.fbmcq --json -o safety.json
   $ echo $?
   5

.. testcode::

   import json

   result = json.load(open("safety.json"))["result"]["runtime_safety"]
   print(result["status"])
   print(result["error"])

.. testoutput::

   violated
   {'kind': 'modulo_by_zero', 'location': 'action block transition_effect in transition Root.Run.R.C::0::INIT_STATE->J', 'step': 1}

Known limit.  The core relation of such a model is satisfiable in the cycle
where the simulator raises: an evaluation error on a path that dead-ends, or in
a continuation candidate that a higher-priority candidate blocks, is not an
error of the relation, while the simulator evaluates it and fails.  The
runtime-safety check is what reports these cases, so keep it on.  With
``--no-runtime-safety`` the same query finds a witness and the simulator refuses
the step that evaluates the failing expression.  The refusal is a replay mismatch
at ``steps[1]``, so the report is complete, its verdict is untrusted, and the
exit status is ``4``:

.. code-block:: console

   $ pyfcstm bmc -i region_safety.fcstm -q safety.fbmcq --no-runtime-safety
   BMC reach <= 2: EVIDENCE/REPLAY MISMATCH; RESULT UNTRUSTED
   ...
     Mismatch steps[1]: the simulator refused this macro-step: SimulationRuntimeExpressionError: operation assignment to 'x' evaluation failed: ...modulo by zero
   ...
   $ echo $?
   4

The wording of the simulator message at the end follows the interpreter (the message differs between interpreter versions, including patch versions: ``integer modulo by zero`` and ``integer division or modulo by zero`` are both seen).

Do not read that exit status as a verdict about the property: the replay did not confirm the witness.
The same two shapes exist in models without regions, where the runtime-safety
check also reports them.

Dual checks and the response cause boundary
-------------------------------------------

Every property performs one primary check.  Only a formula with a non-false
incomplete-horizon observation performs a second check; this is currently the
non-trivial response case.  All staged checks consume one shared total
``--timeout-ms`` budget.  A later check receives only the remaining budget and
is not started after the deadline is exhausted.

.. list-table:: Response two-check interpretation
   :header-rows: 1
   :widths: 18 20 20 16 26

   * - Primary
     - Secondary incomplete check
     - Result
     - Exit
     - Notes
   * - SAT
     - Any/not decisive
     - ``property_violated``
     - ``1`` or replay ``4``
     - A complete counterexample already decides the property.
   * - UNSAT
     - UNSAT or formula false
     - ``property_satisfied``
     - ``0``
     - No complete violation and no uncovered suffix trigger.
   * - UNSAT
     - SAT
     - ``incomplete``
     - ``3``
     - An uncovered trigger window can extend beyond the bound.
   * - UNSAT
     - unknown or timeout
     - ``incomplete``
     - ``3``
     - The suffix diagnostic is inconclusive.
   * - unknown/timeout
     - Any
     - ``unknown``/``timeout``
     - ``3``
     - Primary objective itself is inconclusive.

A response counterexample may arise because the trigger is undefined or
because a defined trigger has no response in its complete window.  Both are
part of the same counterexample objective and both currently produce SAT,
``property_violated``, and exit ``1`` when replay matches.  Neither
``result.outcome`` nor the witness trace exposes a stable machine-readable
``cause`` discriminator.  Humans may inspect the query and trace; scripts must
not infer or depend on a cause classification that the protocol does not have.

Error taxonomy
--------------

.. list-table:: Failures and observability
   :header-rows: 1
   :widths: 22 34 28 8 8

   * - Category
     - Sources
     - Observable contract
     - Exit
     - Report
   * - Click usage
     - Missing required option, unknown option, non-integer or nonpositive
       numeric value
     - Usage/error on stderr
     - ``2``
     - No
   * - Controlled model input
     - Missing primary model, filesystem/permission error, decode error,
       FCSTM grammar error, model validation error
     - Concise stderr beginning with the controlled model operation
     - ``2``
     - No
   * - Controlled query input
     - Missing/read/decode failure for the FBMCQ file
     - Concise stderr
     - ``2``
     - No
   * - Controlled BMC compile input
     - Query parse/bind error, unsupported query, user-caused domain/encoding/
       build validation, ``max_bound`` policy rejection
     - ``Failed to compile BMC query <file>: ...`` on stderr, with a ``Hint:`` line when an option raises the limit
     - ``2``
     - No
   * - Deterministic negative verdict
     - No witness for witness polarity, or SAT counterexample
     - Complete selected-format report; stderr empty
     - ``1``
     - Yes
   * - Inconclusive verdict
     - Solver unknown/timeout, response horizon incomplete
     - Complete selected-format report; stderr empty
     - ``3``
     - Yes
   * - Structured replay mismatch
     - Decode succeeded and replay returned one or more mismatches
     - Complete result+witness+replay report
     - ``4``
     - Yes
   * - Output failure
     - Destination check, temporary creation, UTF-8 write, flush/fsync, or replace failure
     - ``Error: cannot write <path>: ...`` or ``Error: Failed to write BMC output file <path>: ...`` on stderr
     - ``2``
     - No successful report
   * - Internal consistency failure
     - Internal BMC sentinel, solve invariant failure, witness decode exception,
       replay exception, or another unexpected exception
     - ``Error: internal error in pyfcstm ...`` banner and traceback; bug sentinel retained
     - ``70``
     - No

The recognized internal BMC text sentinels are ``internal BMC bug:``,
``internal error:``, and ``internal BMC witness consistency error``.  They are
not downgraded to user input errors.  Exit ``4`` must never be used for an
exception: it means a fully constructed, inspectable mismatch result.

Reproducible examples
---------------------

The examples use ``region_plain.fcstm`` next to this page, whose root state is
``Root``.  Each query is written with ``echo`` into a file that contains exactly
the shown statement.

**Example 1: positive witness.**  Put
``check reach <= 1: active("Root");`` in ``reach.fbmcq``:

.. code-block:: console

   $ echo 'check reach <= 1: active("Root");' > reach.fbmcq
   $ pyfcstm bmc -i region_plain.fcstm -q reach.fbmcq --json -o reach.json
   $ echo $?
   0

.. testcode::

   import json

   payload = json.load(open("reach.json"))
   print(payload["exit_code"])
   print(payload["result"]["outcome"], payload["result"]["status"])
   print(payload["replay"]["ok"], payload["replay"]["mismatches"])
   print(payload["witness"]["model_role"], payload["witness"]["verdict"]["outcome"])

.. testoutput::

   0
   witness_found sat
   True []
   primary_witness witness_found

The script prints the fields that matter; the complete payload validates against
the downloadable reference schema.

**Example 2: a counterexample is a negative verdict, not a CLI error.**  Put
``check forbid <= 1: active("Root");`` in ``forbid.fbmcq``:

.. code-block:: console

   $ echo 'check forbid <= 1: active("Root");' > forbid.fbmcq
   $ pyfcstm bmc -i region_plain.fcstm -q forbid.fbmcq --json > result.json
   $ echo $?
   1

.. testcode::

   import json

   payload = json.load(open("result.json"))
   print(payload["result"]["status"], payload["result"]["outcome"])
   print(type(payload["witness"]).__name__, type(payload["replay"]).__name__)

.. testoutput::

   sat property_violated
   dict dict

``result.json`` is complete: ``status`` is ``sat``, ``outcome`` is
``property_violated``, and witness/replay are objects.  stderr is empty.

**Example 3: response horizon incomplete.**  Put
``check response <= 1: trigger true -> within 2 false;`` in
``response.fbmcq``:

.. code-block:: console

   $ echo 'check response <= 1: trigger true -> within 2 false;' > response.fbmcq
   $ pyfcstm bmc -i region_plain.fcstm -q response.fbmcq --json -o response.json
   $ echo $?
   3

.. testcode::

   import json

   payload = json.load(open("response.json"))
   result = payload["result"]
   print(result["status"], result["incomplete_status"], result["outcome"], payload["exit_code"])
   print(payload["witness"]["model_role"])

.. testoutput::

   unsat sat incomplete 3
   incomplete_suffix

stdout and stderr are empty; ``response.json`` has primary ``status: unsat``,
``incomplete_status: sat``, ``outcome: incomplete``, and ``exit_code: 3``.
Because the suffix model is available, ``witness`` and ``replay`` are
role-aware objects with ``model_role: incomplete_suffix``; they describe only
the executable prefix and do not turn the detached result into a property
verdict.  Increase the bound if a definitive horizon is required.

**Example 4: policy rejection is stderr-only and preserves output.**  Put
``check reach <= 2: active("Root");`` in ``large.fbmcq`` and assume
``result.json`` already exists:

.. code-block:: console

   $ echo 'check reach <= 2: active("Root");' > large.fbmcq
   $ cp result.json before.json
   $ pyfcstm bmc -i region_plain.fcstm -q large.fbmcq --max-bound 1 \
       --json -o result.json
   Error: Failed to compile BMC query large.fbmcq: max_bound policy rejected query_bound=2 with max_bound=1.
   $ echo $?
   2
   $ cmp result.json before.json && echo "result.json is unchanged"
   result.json is unchanged

The command exits ``2``; it emits no JSON and leaves the old ``result.json``
unchanged.  A missing parent directory for ``-o`` similarly fails instead of
being created.

Schema download and consumer checks
-----------------------------------

:download:`Download the normative BMC JSON Schema
<bmc_cli.schema.json>`.

The schema is a reference artifact, not a runtime dependency.  Sphinx publishes
it through the download link above; do not infer a schema URL from this page's
rendered URL.  It deliberately is not shipped inside ``pyfcstm`` wheels, source
distributions, or standalone executables.  Consumers that need structural
validation should download or vendor this reference schema with their integration
and load that local copy:

.. code-block:: python

   import json
   from pathlib import Path

   schema = json.loads(
       Path("bmc_cli.schema.json").read_text(encoding="utf-8")
   )

With ``jsonschema``, validate the schema itself as Draft 2020-12 and then
validate representative envelopes for all report-bearing matrix branches.
The tools-only BMC documentation check validates the artifact and rejects any
copy under ``pyfcstm/entry``.  The schema's ``$id`` is an identifier; consumers
should not require network access to fetch it at validation time.

Consumer rules
--------------

* Branch first on process exit and the presence of a JSON report.  Exit ``1``
  alone cannot distinguish a negative verdict from stderr-only failure.
* When JSON exists, verify ``payload.exit_code`` equals the process exit status.
* Use ``result.outcome`` and ``result.polarity``; never interpret SAT as a
  universal success.
* Treat exit ``3`` as one process category but distinguish timeout, unknown,
  feasibility failure, scenario infeasibility, and response incomplete before
  changing timeout or bound.  A suffix model may still be present on an
  incomplete response result.
* Treat exit ``4`` as an inspectable trust failure.  Do not conflate it with an
  exception or a property counterexample.
* Do not parse human tables, depend on live elapsed time, expect raw models or
  formulas, infer a response cause, or assume replay proves behavior beyond the
  decoded bounded trace.

.. _sec-bmc-cone-measurements:

Measured slicing costs
----------------------

For default-policy result decoding, sliced solves retain the complete witness
already verified before returning. Each decode receives an independent copy;
explicit event policies decode afresh. The CLI still performs ordinary runtime
replay of the output witness. This reuse applies to both primary witnesses and
response incomplete suffixes and does not change the JSON contract.

The initial `five-arm benchmark report <https://github.com/HansBug/pyfcstm/blob/7f8c88d3/benchmarks/bmc/solving/outputs/runs/2db089114bb5/report.md>`_ binds clean commit ``2db08911``
on Linux x86_64, CPython 3.10.1 and Z3 4.15.4. All 1,275 samples pass H0;
325 SAT witnesses replay successfully, with zero failures or slicing fallback.
Of 51 queries, 32 actually slice variables and 19 do not.

.. list-table:: Slicing versus default at the same commit
   :header-rows: 1

   * - Metric
     - Default
     - Slicing
     - Decision
   * - Sliced-query formula DAG p50
     - 2,399 nodes
     - 2,253 nodes
     - 6.09% reduction misses the 20% threshold
   * - Sliced-query solve p50
     - 15.650 ms
     - 15.528 ms
     - 0.78% improvement meets the maximum 5% regression threshold
   * - Unsliced-query build + solve p50
     - 263.482 ms
     - 262.975 ms
     - 0.19% improvement meets the maximum 5% growth threshold

T3 is not met, so slicing remains disabled by default. These figures use the
runner's existing discrete p50: sort and select zero-based index
``round(0.5 * (n - 1))``, which selects the 17th observation for 32 queries.
Each query's p50 comes from five repetitions before aggregation by actual
slice partition.

Near-neutral aggregate solve time does not rule out query regressions. The
largest is ``codex_traffic_emergency_priority/invariant``: 10.178 to 23.586 ms,
a 131.73% increase. Slicing adds original-runtime verification and witness
completion; external decode/replay p50 among sliced queries with a witness
rises from 11.650 to 17.184 ms. Measure your model and the complete call path
before enabling it. Disabled result JSON omits slicing metadata; the options
object's ``BmcOptions.to_canonical()`` adds a ``cone_slicing=False`` key.

The subsequent `six-arm run <https://github.com/HansBug/pyfcstm/blob/4d9bd08f/benchmarks/bmc/solving/outputs/runs/9e68e7458e79/report.md>`_
measures verified-witness reuse at clean commit ``9e68e745``, including the
initial slicing implementation as a same-round control. All 1,530 samples pass
H0, with 390 successful SAT replays, zero failures and zero fallback. DAG sizes
are unchanged by reuse. T3 still fails: sliced DAG p50 falls only 6.09%;
sliced solve p50 grows 4.47% (within 5%), while unsliced build + solve p50 grows
6.87% (exceeding 5%). Slicing remains off by default.

.. list-table:: API time from model loading through final replay, query p50 aggregate
   :header-rows: 1

   * - Group
     - Default
     - Initial slicing
     - Reused witness
   * - All 51 queries
     - 431.160 ms
     - 433.596 ms
     - 430.809 ms
   * - 13 SAT queries
     - 585.459 ms
     - 617.659 ms
     - 617.733 ms
   * - 38 UNSAT queries
     - 388.716 ms
     - 390.939 ms
     - 411.468 ms
   * - Six actually sliced SAT queries
     - 322.510 ms
     - 287.274 ms
     - 276.408 ms

These API times exclude pre-call imports, interpreter startup and JSON report
serialization. Within actually sliced SAT queries, external decode/replay p50
falls from 16.997 to 4.415 ms against the initial implementation, but complete
API p50 improves only 3.78%; across all queries it improves 0.64%. Independent
output replay and internal completion/validation remain. The worst solve
regression against default is still traffic invariant, 10.331 to 24.089 ms
(+133.18%), even though its complete API time improves from 1,254.490 to
1,155.686 ms. Construction remains dominant on large models: VTOL reach takes
26,869 ms building and 126 ms solving.

The worst complete-API regression is an unsliced query,
``claude_vtol_mission_supervision/reach`` (+5.85% against default, +5.25%
against initial slicing). It also determines the failing unsliced timing
median. A `90-sample diagnostic rerun <https://github.com/HansBug/pyfcstm/blob/4d9bd08f/benchmarks/bmc/solving/outputs/runs/9e68e7458e79-unsliced-control/report.md>`_
did not reproduce the larger regression: build + solve grew 0.42%, complete
API time 0.89%, against default. This path does not enter witness reuse, and
construction code is unchanged by reuse. The observation supports timing
variability but does not establish its environmental cause or override the
full run's failed gate.

A separate `complete API/CLI profile <https://github.com/HansBug/pyfcstm/blob/4d9bd08f/benchmarks/bmc/solving/outputs/witness_profiles/9e68e7458e79/report.md>`_
includes report serialization and separates instrumented phase diagnostics
from uninstrumented timings. Actual sliced SAT calls go from two decodes and
three replays to one decode and two replays. Enabled SAT CLI changes range
from a 3.97% improvement to a 1.31% regression in these cases; unchanged
controls also vary. Reuse retains one complete trace per result and copies
it for callers. These measurements establish reduced repeated work, not a
universal speedup; measure the complete path on your own model.
