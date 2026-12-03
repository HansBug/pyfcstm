"""Command-line bounded model checking for FCSTM models.

This module composes the public BMC pipeline into the ``pyfcstm bmc`` command.
It keeps query compilation, solving, witness decoding, and runtime replay
explicit while providing stable human and JSON process contracts.

The normative BMC JSON Schema is published as a download from the
`BMC result protocol reference
<https://pyfcstm.readthedocs.io/en/latest/reference/bmc_results/index.html>`_
rather than shipped as a runtime package resource.

The module contains:

* :func:`build_bmc_output` - Run one model/query pair and return the report
  text plus its exit status
* :func:`write_bmc_output` - Atomically replace an output file with a completed
  report
* ``_add_bmc_subcommand`` - Register the ``bmc`` subcommand on a Click
  group

Module map:

.. list-table::
   :header-rows: 1

   * - Entry
     - Purpose
   * - :func:`build_bmc_output`
     - Run one model/query pair and return report text plus its exit status.
   * - :func:`write_bmc_output`
     - Atomically replace an output file with a completed report.
   * - ``_add_bmc_subcommand``
     - Register the ``bmc`` command on a Click group.

Examples::

    >>> import os
    >>> from tempfile import TemporaryDirectory
    >>> with TemporaryDirectory() as td:
    ...     model_path = os.path.join(td, "machine.fcstm")
    ...     query_path = os.path.join(td, "property.fbmcq")
    ...     with open(model_path, "w", encoding="utf-8") as f:
    ...         _ = f.write("state Root;")
    ...     with open(query_path, "w", encoding="utf-8") as f:
    ...         _ = f.write('check reach <= 1: active("Root");')
    ...     report, exit_code = build_bmc_output(model_path, query_path)
    >>> exit_code
    0
    >>> report.startswith("BMC reach <= 1: PROPERTY HOLDS WITHIN BOUND; WITNESS FOUND")
    True
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
from dataclasses import dataclass
from typing import TYPE_CHECKING, List, Optional, Sequence, Tuple

import click

from .base import CONTEXT_SETTINGS, ClickErrorException, command_wrap
from .errors import load_model_or_fail

if TYPE_CHECKING:  # pragma: no cover - static imports are never executed.
    from ..bmc import (
        BmcPropertyFormula,
        BmcReplayResult,
        BmcSolveResult,
        BmcWitnessTrace,
    )
from ..model import StateMachine
from ..utils import auto_decode


class _BmcCliInternalError(RuntimeError):
    """Mark an internal BMC failure that must retain its traceback."""


def _parse_bmc_query(*args, **kwargs):
    """Load and call the BMC query parser only when BMC is requested."""
    from ..bmc import parse_bmc_query as implementation

    return implementation(*args, **kwargs)


def _compile_bmc_query(*args, **kwargs):
    """Load and call the BMC compiler only when BMC is requested."""
    from ..bmc import compile_bmc_query as implementation

    return implementation(*args, **kwargs)


def _solve_bmc_property(*args, **kwargs):
    """Load and call the BMC solver only when BMC is requested."""
    from ..bmc import solve_bmc_property as implementation

    return implementation(*args, **kwargs)


def _decode_bmc_witness(*args, **kwargs):
    """Load and call the BMC decoder only when a SAT witness exists."""
    from ..bmc import decode_bmc_witness as implementation

    return implementation(*args, **kwargs)


def _decode_bmc_result_trace(*args, **kwargs):
    """Load and call the role-aware result decoder for a selected model."""
    from ..bmc import decode_bmc_result_trace as implementation

    return implementation(*args, **kwargs)


def _replay_bmc_witness(*args, **kwargs):
    """Load and call BMC runtime replay only when a SAT witness exists."""
    from ..bmc import replay_bmc_witness as implementation

    return implementation(*args, **kwargs)


def _solve_presentation(*args, **kwargs):
    """Reuse the BMC result presentation owned by the solver layer."""
    from ..bmc.witness import _solve_presentation as implementation

    return implementation(*args, **kwargs)


@dataclass(frozen=True)
class _BmcExecution:
    formula: BmcPropertyFormula
    result: BmcSolveResult
    witness: Optional[BmcWitnessTrace]
    replay: Optional[BmcReplayResult]
    exit_code: int


@dataclass(frozen=True)
class _BmcPresentation:
    """Human-report semantics derived from one structured BMC execution."""

    headline: str
    scenario: str
    property_verdict: str
    semantic_interpretation: str
    primary_search: str
    response_horizon: Optional[str]
    conclusion: str
    severity: str
    evidence: Tuple[str, ...] = ()


_SUFFIX_TIMEOUT_BEFORE_CHECK = "suffix_timeout:deadline_exhausted_before_suffix_check"
_FEASIBILITY_SEVERITIES = {"green", "red", "yellow"}


def _read_query_file(query_file: str) -> str:
    try:
        return auto_decode(pathlib.Path(query_file).read_bytes())
    except FileNotFoundError:
        # Path.read_bytes raises FileNotFoundError when the requested query does
        # not exist; present it as a controlled CLI input failure.
        raise ClickErrorException("Query file not found: %s" % query_file)
    except UnicodeDecodeError as err:
        # auto_decode raises UnicodeDecodeError when no supported decoding can
        # decode the query bytes.
        raise ClickErrorException(
            "Failed to decode BMC query file %s: %s" % (query_file, err)
        )
    except OSError as err:
        # Path.read_bytes raises other OSError subclasses for permission and
        # filesystem failures.
        raise ClickErrorException(
            "Failed to read BMC query file %s: %s" % (query_file, err)
        )


def _compile_query(
    model: StateMachine,
    query_text: str,
    max_bound: Optional[int],
    query_source_path: Optional[str] = None,
    cone_slicing: bool = False,
    max_group_reentries: Optional[int] = None,
) -> BmcPropertyFormula:
    from ..bmc import (
        BmcBuildLimitError,
        BmcError,
        BmcOptions,
        BmcQueryParseError,
        InvalidBmcQuery,
        UnsupportedBmcQuery,
    )

    option_values = {}
    if max_bound is not None:
        option_values["max_bound"] = max_bound
    if cone_slicing:
        option_values["cone_slicing"] = cone_slicing
    if max_group_reentries is not None:
        option_values["max_group_reentries"] = max_group_reentries
    options = BmcOptions(**option_values) if option_values else None
    where = query_source_path if query_source_path is not None else "<query>"
    try:
        query = _parse_bmc_query(query_text, source_path=query_source_path)
    except (BmcQueryParseError, InvalidBmcQuery) as err:
        # BmcQueryParseError: parse_bmc_query rejects malformed FBMCQ text;
        # InvalidBmcQuery: parsed query objects reject invalid source structure.
        raise ClickErrorException("Failed to compile BMC query %s: %s" % (where, err))
    if max_bound is not None and query.property.bound > max_bound:
        raise ClickErrorException(
            "Failed to compile BMC query %s: max_bound policy rejected "
            "query_bound=%d with max_bound=%d."
            % (where, query.property.bound, max_bound)
        )
    try:
        # Compile from the original text so BmcPreparedContext retains the
        # immutable query snapshot for exact provenance excerpts.  Passing the
        # preflight AST would preserve spans but intentionally loses that text.
        return _compile_bmc_query(
            model,
            query_text,
            options=options,
            query_source_path=query_source_path,
        )
    except (BmcQueryParseError, InvalidBmcQuery, UnsupportedBmcQuery) as err:
        # BmcQueryParseError: a delegated parser rejects source text;
        # InvalidBmcQuery: model-aware binding rejects user query references;
        # UnsupportedBmcQuery: lowering rejects a valid unsupported construct.
        raise ClickErrorException("Failed to compile BMC query %s: %s" % (where, err))
    except BmcBuildLimitError as err:
        # BmcBuildLimitError: the model needs more unrolling than a limit of
        # BmcOptions allows; the limits are properties of the options, not of
        # the checker, so this is the user's to act on.
        hint = None
        if err.option == "max_group_reentries":
            hint = "pass --max-group-reentries N to unroll deeper"
        raise ClickErrorException(
            "Failed to compile BMC query %s: %s" % (where, err.summary), hint=hint
        ) from err
    except BmcError as err:
        # Remaining BmcError classes originate in domain, encoding, relation,
        # property, or other construction invariants after user validation.
        raise _BmcCliInternalError(str(err)) from err


def _execute_bmc(
    input_code_file: str,
    query_file: str,
    timeout_ms: Optional[int],
    max_bound: Optional[int],
    infeasibility_explanation: str = "none",
    solver_profile: str = "default",
    cone_slicing: bool = False,
    runtime_safety: bool = True,
    solver_context: str = "fresh",
    max_group_reentries: Optional[int] = None,
) -> _BmcExecution:
    from ..bmc import BmcBuildError

    model = load_model_or_fail(input_code_file)
    query_text = _read_query_file(query_file)
    formula = _compile_query(
        model,
        query_text,
        max_bound,
        query_source_path=query_file,
        **({"cone_slicing": cone_slicing} if cone_slicing is not False else {}),
        **({"max_group_reentries": max_group_reentries} if max_group_reentries is not None else {}),
    )
    try:
        options = {}
        if infeasibility_explanation != "none":
            options["infeasibility_explanation"] = infeasibility_explanation
        if solver_profile != "default":
            options["solver_profile"] = solver_profile
        if runtime_safety is not True:
            options["runtime_safety"] = runtime_safety
        if solver_context != "fresh":
            options["solver_context"] = solver_context
        result = _solve_bmc_property(formula, timeout_ms=timeout_ms, **options)
    except BmcBuildError as err:
        # solve_bmc_property receives validated CLI arguments and a compiled
        # formula, so a build failure here is an internal implementation error.
        raise _BmcCliInternalError(str(err)) from err

    witness = None
    replay = None
    if result.outcome == "runtime_error":
        try:
            witness = _decode_bmc_result_trace(result, source="runtime_error")
            replay = _replay_bmc_witness(model, witness, abstract_handlers=None)
        except BmcBuildError as err:
            # An error-prefix model produced by the runtime-safety formula must
            # decode and replay like any other SAT model.
            raise _BmcCliInternalError(str(err)) from err
    elif result.status == "sat":
        try:
            witness = _decode_bmc_result_trace(result, source="primary")
            replay = _replay_bmc_witness(model, witness, abstract_handlers=None)
        except BmcBuildError as err:
            # A SAT model produced by this formula should always decode and
            # replay with the fixed public arguments used here. Failures retain
            # their traceback instead of becoming controlled input errors.
            raise _BmcCliInternalError(str(err)) from err
    elif result.incomplete_status == "sat":
        try:
            witness = _decode_bmc_result_trace(result, source="incomplete_suffix")
            replay = _replay_bmc_witness(model, witness, abstract_handlers=None)
        except BmcBuildError as err:
            # A SAT suffix model must satisfy the same decoder and replay
            # invariants as a primary model, while retaining its detached role.
            raise _BmcCliInternalError(str(err)) from err

    if replay is not None and not replay.ok:
        exit_code = 4
    elif result.outcome == "runtime_error":
        exit_code = 5
    elif result.incomplete or result.property_satisfied is None:
        exit_code = 3
    elif result.property_satisfied:
        exit_code = 0
    else:
        exit_code = 1
    return _BmcExecution(formula, result, witness, replay, exit_code)


def _property_payload(formula: BmcPropertyFormula) -> dict:
    return {
        "kind": formula.kind,
        "polarity": formula.polarity,
        "bound": formula.bound,
        "case_label": formula.case_label,
        "response_window": formula.response_window,
    }


def _human_presentation(execution: _BmcExecution) -> _BmcPresentation:
    base = _solve_presentation(execution.result)
    evidence = list(base.evidence)
    if execution.replay is not None and not execution.replay.ok:
        headline = "EVIDENCE/REPLAY MISMATCH; RESULT UNTRUSTED"
        property_verdict = "INCONCLUSIVE (EVIDENCE/REPLAY MISMATCH)"
        semantic_interpretation = (
            "The solver evidence could not be reproduced by the runtime; no "
            "property conclusion is trusted."
        )
        severity = "red"
    else:
        headline = base.headline
        property_verdict = base.property_verdict
        semantic_interpretation = base.semantic_interpretation
        severity = base.severity
    replay = execution.replay
    if replay is not None:
        if replay.ok:
            frames = len(replay.runtime_trace.frames)
            steps = len(replay.runtime_trace.steps)
            step_word = "step" if steps == 1 else "steps"
            prefix = (
                "finite prefix"
                if execution.witness is not None
                and execution.witness.model_role == "incomplete_suffix"
                else ""
            )
            if replay.runtime_error is not None:
                evidence.append(
                    "Replay: runtime error reproduced: %s" % replay.runtime_error["message"]
                )
            elif prefix:
                evidence.append(
                    "Replay: verified %s (%d frames, %d %s)."
                    % (prefix, frames, steps, step_word)
                )
            else:
                evidence.append(
                    "Replay: verified (%d frames, %d %s)." % (frames, steps, step_word)
                )
        else:
            mismatches = len(replay.mismatches)
            mismatch_word = "mismatch" if mismatches == 1 else "mismatches"
            evidence.append("Replay: FAILED (%d %s)." % (mismatches, mismatch_word))
            evidence.extend(
                "Mismatch %s: %s" % (item.path, item.message)
                for item in replay.mismatches
            )
    return _BmcPresentation(
        headline=headline,
        scenario=base.scenario,
        property_verdict=property_verdict,
        semantic_interpretation=semantic_interpretation,
        primary_search=base.primary_search,
        response_horizon=base.response_horizon,
        conclusion=(
            "The solver evidence could not be reproduced by the runtime; treat "
            "this as an implementation defect."
            if execution.replay is not None and not execution.replay.ok
            else base.conclusion
        ),
        severity=severity,
        evidence=tuple(evidence),
    )


def _human_frame_label(witness: BmcWitnessTrace, frame_index: int) -> str:
    frame = witness.frames[frame_index]
    if frame.configuration is not None:
        return frame.configuration
    if frame.state is not None:
        return frame.state
    if frame.sentinel is not None:
        return frame.sentinel
    return "unknown"


def _human_compact_values(values: Tuple[str, ...]) -> str:
    visible = values[:3]
    text = ",".join(visible)
    if len(values) > len(visible):
        text += ",+%d more" % (len(values) - len(visible))
    return text


def _human_base(scope: Optional[str], states: Sequence[str]) -> Optional[str]:
    """Return the first of ``states`` that is ``scope`` or contains it, else ``None``.

    :param scope: Path of the owner or region a local case ran in, or ``None``.
    :type scope: str, optional
    :param states: Candidate states, in order of preference.
    :type states: Sequence[str]
    :return: The state the scope is written relative to.
    :rtype: str, optional

    Example::

        >>> _human_base('Root.Run.A', ['Root.Idle', 'Root.Run'])
        'Root.Run'
        >>> _human_base('Root.Run.A', ['Root.Idle']) is None
        True
    """
    return next(
        (
            state
            for state in states
            if scope is not None and (scope == state or scope.startswith(state + "."))
        ),
        None,
    )


def _human_local_case(case, main: Optional[str] = None) -> str:
    """Render one local case of a cycle of a model with regions as one line.

    Paths are shown relative to the scope the case ran in, and a region that
    finished reads ``[done]``: ``Motion: Off -> On [transition]``.  The scope
    itself is shown relative to ``main``, the state the machine rests in outside
    every region, so that regions with the same name below different owners
    read differently: ``Inner.X: A -> B [transition]``; the owner itself reads as
    its own name.

    :param case: Local case of a witness step.
    :type case: pyfcstm.bmc.witness.BmcWitnessLocalCase
    :param main: Path of the state the machine rests in outside every region,
        defaults to ``None`` for the full scope path.
    :type main: str, optional
    :return: One line of the human trace.
    :rtype: str

    Example::

        >>> from pyfcstm.bmc.witness import BmcWitnessLocalCase
        >>> case = BmcWitnessLocalCase('Root.Run.Motion', 'transition', 'Root.Run.Motion.Off::transition::Root.Run.Motion.On::0')
        >>> _human_local_case(case, 'Root.Run')
        'Motion: Off -> On [transition]'
        >>> _human_local_case(case)
        'Root.Run.Motion: Off -> On [transition]'
    """
    scope = case.scope

    def relative(path: str) -> str:
        if path == "__region_done__":
            return "[done]"
        if path == "__init__":
            return "[start]"
        if scope is not None and path == scope:
            return "[start]"
        if scope is not None and path.startswith(scope + "."):
            return path[len(scope) + 1 :]
        return path

    line = "%s -> %s [%s]" % (relative(case.source), relative(case.target), case.kind)
    if scope is None:
        return line
    inside = main is not None and scope.startswith(main + ".")
    label = (
        scope[len(main) + 1 :]
        if inside
        else (scope.rsplit(".", 1)[-1] if scope == main else scope)
    )
    return "%s: %s" % (label, line)


def _human_trace(execution: _BmcExecution) -> Tuple[str, ...]:
    witness = execution.witness
    if witness is None:
        return ()
    lines = ["Trace"]
    error = (
        witness.verdict["runtime_error"]
        if witness.model_role == "runtime_error_prefix"
        else None
    )
    for step in witness.steps:
        details = [step.case_kind]
        event_paths = tuple(item.path for item in step.input_events)
        call_names = tuple(item.action_name for item in step.abstract_calls)
        if event_paths:
            details.append("events=%s" % _human_compact_values(event_paths))
        if call_names:
            details.append("calls=%s" % _human_compact_values(call_names))
        if step.local_cases is None:
            lines.append(
                "  %d: %s -> %s [%s]"
                % (
                    step.index,
                    _human_frame_label(witness, step.source_frame),
                    _human_frame_label(witness, step.target_frame),
                    "; ".join(details),
                )
            )
            continue
        # A cycle of a model with regions is the local cases of its regions, one
        # line each, below the frames it goes from and to.
        lines.append("  %d: %s" % (step.index, _human_frame_label(witness, step.source_frame)))
        lines.append(
            "       -> %s [%s]"
            % (_human_frame_label(witness, step.target_frame), "; ".join(details))
        )
        # A cycle that leaves the group, or the machine, ends outside the state its
        # local cases ran in, so a scope is written relative to whichever of the
        # state it started from and the state it ends in contains it.
        ends = tuple(
            state
            for state in (
                witness.frames[step.target_frame].state,
                witness.frames[step.source_frame].state,
            )
            if state is not None
        )
        lines.extend(
            "       %s" % _human_local_case(case, _human_base(case.scope, ends))
            for case in step.local_cases
        )
    if error is not None:
        if error["step"] is None:
            lines.append("  init: RUNTIME ERROR %s (%s)" % (error["kind"], error["location"]))
        else:
            details = ["events=%s" % _human_compact_values(tuple(error["events"]))] if error["events"] else []
            lines.append(
                "  %d: %s -> RUNTIME ERROR %s%s"
                % (
                    error["step"],
                    _human_frame_label(witness, error["step"]),
                    error["kind"],
                    " [%s]" % "; ".join(details) if details else "",
                )
            )
    return tuple(lines)


def _human_diagnostics(execution: _BmcExecution) -> Tuple[str, ...]:
    result = execution.result
    safety = result.runtime_safety
    if result.outcome in ("runtime_error", "runtime_safety_unknown", "runtime_safety_timeout"):
        # The property was never handed to the solver; only the
        # runtime-safety check ran.
        lines = [
            "Runtime safety check: %s in %.3f ms over %d operation(s)"
            % (safety.status.upper(), safety.elapsed_ms, safety.sites),
            "Solver: NOT RUN",
        ]
    else:
        lines = ["Solver: %s in %.3f ms" % (result.status.upper(), result.elapsed_ms)]
    if result.timeout_ms is not None:
        lines.append(
            "Timeout: %d ms shared by all solver checks in this invocation"
            % result.timeout_ms
        )
    if result.incomplete_status is not None:
        lines.append("Horizon check: %s" % result.incomplete_status.upper())
    if result.reason is not None:
        lines.append("Solver reason: %s" % result.reason)
    if result.incomplete_reason is not None:
        lines.append("Horizon reason: %s" % result.incomplete_reason)
    feasibility = result.feasibility
    if feasibility is not None:
        lines.append(
            "Feasibility: kernel=%s, initialization=%s, assumptions=%s"
            % (
                feasibility.kernel.status or "not_checked",
                feasibility.initialization.status or "not_checked",
                feasibility.assumptions.status or "not_checked",
            )
        )
    for item in result.diagnostics:
        if item.startswith("incomplete_elapsed_ms="):
            lines.append("Horizon solve time: %s ms" % item.partition("=")[2])
        else:
            lines.append("Diagnostic: %s" % item)

    return tuple(lines)


#: How a published explanation's delivery state reads in human output.
#:
#: The three lines come from the authored terminal transcripts: a sound core is a
#: partial formal explanation until minimality and narrative close, a
#: classification with no core is explicitly *not achieved*, and a request that
#: produced neither says so rather than staying silent.
def _human_explanation(execution: "_BmcExecution") -> List[str]:
    """Render the optional infeasibility explanation for a human reader.

    Delegates to the shared renderer in :mod:`pyfcstm.bmc.explanation`.  The CLI
    and ``BmcSolveResult.__str__()`` / ``to_text()`` must present an explanation
    the same way, and that rendering lives in the explanation module, so this
    function only unwraps the execution.

    :param execution: Completed BMC execution carrying the solve result.
    :type execution: _BmcExecution
    :return: Report lines, empty when no explanation was published.
    :rtype: List[str]

    Example::

        >>> _human_explanation.__name__
        '_human_explanation'
    """
    # Imported here, like the other BMC entry points in this module, so the CLI
    # does not pay for the solver-backed package at import time.  The explanation
    # module itself is solver-free.
    from ..bmc.explanation import explanation_text_lines

    feasibility = getattr(execution.result, "feasibility", None)
    return explanation_text_lines(getattr(feasibility, "explanation", None))


def _human_report(
    execution: _BmcExecution, presentation: Optional[_BmcPresentation] = None
) -> str:
    formula = execution.formula
    presentation = presentation or _human_presentation(execution)
    header = [
        "BMC %s <= %d: %s" % (formula.kind, formula.bound, presentation.headline),
        "Scenario: %s" % presentation.scenario,
        "Property verdict: %s" % presentation.property_verdict,
        "Semantic interpretation: %s" % presentation.semantic_interpretation,
        "Primary search: %s" % presentation.primary_search,
    ]
    if presentation.response_horizon is not None:
        header.append("Response horizon: %s" % presentation.response_horizon)
    header.append("Conclusion: %s" % presentation.conclusion)
    if presentation.evidence:
        header.append("Evidence:")
        header.extend("  %s" % item for item in presentation.evidence)
    sections = ["\n".join(header)]
    explanation_lines = _human_explanation(execution)
    if explanation_lines:
        sections.append("\n".join(explanation_lines))
    sections.append("\n".join(_human_diagnostics(execution)))
    trace = _human_trace(execution)
    if trace:
        sections.append("\n".join(trace))
    sections.append(
        "This is a bounded result over at most %d %s; it does not "
        "establish behavior beyond that bound.\n"
        "Use --json for the complete witness, replay trace, and stable "
        "machine-readable diagnostics."
        % (
            formula.bound,
            "macro-step" if formula.bound == 1 else "macro-steps",
        )
    )
    return "\n\n".join(sections) + "\n"


def _colorize_human_report(text: str, severity: str) -> str:
    lines = text.splitlines()
    if severity not in _FEASIBILITY_SEVERITIES:
        raise _BmcCliInternalError("Unsupported human report severity: %s" % severity)
    lines[0] = click.style(lines[0], fg=severity, bold=True)
    for index, line in enumerate(lines):
        if line == "Trace":
            lines[index] = click.style(line, fg="cyan", bold=True)
            continue
        indentation = line[: len(line) - len(line.lstrip())]
        content = line.lstrip()
        if content.startswith(
            (
                "Scenario:",
                "Property verdict:",
                "Semantic interpretation:",
                "Primary search:",
                "Response horizon:",
                "Conclusion:",
                "Evidence:",
                "Model role:",
                "Failure boundary:",
                "Localization:",
                "Failure detail:",
                "Solver:",
                "Replay:",
            )
        ):
            label, separator, value = content.partition(":")
            lines[index] = (
                indentation
                + click.style(label + separator, fg="cyan", bold=True)
                + value
            )
        elif line.startswith("This is a bounded result"):
            lines[index] = click.style(line, fg="yellow")
    return "\n".join(lines) + "\n"


def _resolve_bmc_color_enabled(
    color_mode: str,
    *,
    json_output: bool,
    output_file: Optional[str],
) -> bool:
    if json_output or output_file is not None or color_mode == "never":
        return False
    if color_mode == "always":
        return True
    if os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
        return False
    return bool(sys.stdout.isatty())


def _json_report(
    execution: _BmcExecution,
    input_code_file: str,
    query_file: str,
) -> str:
    payload = {
        "input": {
            "model_path": input_code_file,
            "query_path": query_file,
        },
        "property": _property_payload(execution.formula),
        "result": execution.result.to_canonical(),
        "witness": (
            execution.witness.to_canonical() if execution.witness is not None else None
        ),
        "replay": execution.replay.to_canonical()
        if execution.replay is not None
        else None,
        "exit_code": execution.exit_code,
    }
    return (
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


def build_bmc_output(
    input_code_file: str,
    query_file: str,
    *,
    json_output: bool = False,
    timeout_ms: Optional[int] = None,
    max_bound: Optional[int] = None,
    infeasibility_explanation: str = "none",
    solver_profile: str = "default",
    cone_slicing: bool = False,
    runtime_safety: bool = True,
    solver_context: str = "fresh",
    max_group_reentries: Optional[int] = None,
) -> Tuple[str, int]:
    """Run one bounded query and build its complete CLI report.

    :param input_code_file: FCSTM model file path.
    :type input_code_file: str
    :param query_file: FBMCQ query file path.
    :type query_file: str
    :param json_output: Whether to emit structured BMC JSON, defaults to
        ``False``. Its normative JSON Schema is linked from the `BMC result
        protocol reference
        <https://pyfcstm.readthedocs.io/en/latest/reference/bmc_results/index.html>`_.
    :type json_output: bool, optional
    :param timeout_ms: Optional total Z3 budget in milliseconds shared by all
        staged checks, defaults to ``None``.
    :type timeout_ms: int, optional
    :param max_bound: Maximum accepted query bound, defaults to ``None``.
    :type max_bound: int, optional
    :param infeasibility_explanation: Explanation depth to attempt once a
        stage has been localized: ``none``, ``formal`` or ``proof``, defaults
        to ``'none'``.  The default runs no additional solver check.
    :type infeasibility_explanation: str, optional
    :param solver_profile: Main solver choice: ``default``, ``logic`` or
        ``tactic``. Explanation and proof checks retain the default solver.
    :type solver_profile: str, optional
    :param cone_slicing: Enable conservative cone slicing, defaults to ``False``.
    :type cone_slicing: bool, optional
    :param runtime_safety: Check whether a runtime error is reachable before
        evaluating the property, defaults to ``True``.  A reachable error
        leaves the property unevaluated and exits with status ``5``.
    :type runtime_safety: bool, optional
    :param solver_context: ``fresh`` solves linear-arithmetic formulas in a
        new Z3 context so that witnesses depend only on the model, the query,
        the options and the Z3 version; ``shared`` solves in the context the
        formula was built in, defaults to ``'fresh'``.
    :type solver_context: str, optional
    :param max_group_reentries: For a model with regions: how many times one
        state may re-enter its own group inside one cycle before the relation
        is refused as unbounded; ``None`` keeps the engine default (16).
    :type max_group_reentries: int, optional
    :return: Completed report text and matching process exit status.
    :rtype: Tuple[str, int]
    :raises pyfcstm.entry.base.ClickErrorException: If model/query input is
        invalid or unsupported, or if ``timeout_ms`` / ``max_bound`` is neither
        ``None`` nor a positive integer.
    :raises RuntimeError: If solving, witness decoding, or replay encounters an
        internal consistency failure.

    Example::

        >>> # See the module example for a complete temporary-file invocation.
        >>> callable(build_bmc_output)
        True
    """
    text, exit_code, _severity = _build_bmc_report(
        input_code_file,
        query_file,
        json_output=json_output,
        timeout_ms=timeout_ms,
        max_bound=max_bound,
        infeasibility_explanation=infeasibility_explanation,
        solver_profile=solver_profile,
        **({"cone_slicing": cone_slicing} if cone_slicing is not False else {}),
        **({"runtime_safety": runtime_safety} if runtime_safety is not True else {}),
        **({"solver_context": solver_context} if solver_context != "fresh" else {}),
        **({"max_group_reentries": max_group_reentries} if max_group_reentries is not None else {}),
    )
    return text, exit_code


def _build_bmc_report(
    input_code_file: str,
    query_file: str,
    *,
    json_output: bool,
    timeout_ms: Optional[int],
    max_bound: Optional[int],
    infeasibility_explanation: str = "none",
    solver_profile: str = "default",
    cone_slicing: bool = False,
    runtime_safety: bool = True,
    solver_context: str = "fresh",
    max_group_reentries: Optional[int] = None,
) -> Tuple[str, int, str]:
    """Build one report and retain presentation severity for terminal color."""
    for option_name, option_value in (
        ("timeout_ms", timeout_ms),
        ("max_bound", max_bound),
        ("max_group_reentries", max_group_reentries),
    ):
        if option_value is not None and (
            isinstance(option_value, bool)
            or not isinstance(option_value, int)
            or option_value <= 0
        ):
            raise ClickErrorException(
                "%s must be None or a positive integer." % option_name
            )
    if isinstance(infeasibility_explanation, bool) or infeasibility_explanation not in (
        "none",
        "formal",
        "proof",
    ):
        # A bad depth is a caller mistake like any other option value, so it
        # reports as an argument error rather than as an internal failure.
        raise ClickErrorException(
            "infeasibility_explanation must be one of none, formal, proof."
        )
    if not isinstance(solver_profile, str) or solver_profile not in (
        "default",
        "logic",
        "tactic",
    ):
        raise ClickErrorException(
            "solver_profile must be one of default, logic, tactic."
        )
    if not isinstance(cone_slicing, bool):
        raise ClickErrorException("cone_slicing must be bool.")
    if not isinstance(runtime_safety, bool):
        raise ClickErrorException("runtime_safety must be bool.")
    if not isinstance(solver_context, str) or solver_context not in (
        "fresh",
        "shared",
    ):
        raise ClickErrorException("solver_context must be one of fresh, shared.")
    execution = _execute_bmc(
        input_code_file,
        query_file,
        timeout_ms,
        max_bound,
        infeasibility_explanation,
        solver_profile,
        **({"cone_slicing": cone_slicing} if cone_slicing is not False else {}),
        **({"runtime_safety": runtime_safety} if runtime_safety is not True else {}),
        **({"solver_context": solver_context} if solver_context != "fresh" else {}),
        **({"max_group_reentries": max_group_reentries} if max_group_reentries is not None else {}),
    )
    if json_output:
        return (
            _json_report(execution, input_code_file, query_file),
            execution.exit_code,
            "yellow",
        )
    presentation = _human_presentation(execution)
    return (
        _human_report(execution, presentation),
        execution.exit_code,
        presentation.severity,
    )


def _close_output_stream(stream) -> None:
    """
    Close one temporary output stream without displacing the reportable cause.

    :param stream: The stream to close, or ``None`` when the descriptor was
        never handed over to one.
    :type stream: io.IOBase or None
    :return: ``None``.
    :rtype: None
    """
    if stream is None:
        return
    try:
        stream.close()
    except OSError:
        # A buffered flush can fail on a full filesystem during close. The
        # descriptor is released regardless, and the write failure that led
        # here is the more useful thing to report.
        pass


def _close_descriptor(descriptor: int) -> None:
    """
    Close one descriptor that never reached an owning stream.

    A function rather than an inline ``try`` because the caller invokes this
    from a ``finally``: opening a handler there would be a nested ``try``
    entered while the temporary file is still held.

    :param descriptor: An open file descriptor.
    :type descriptor: int
    :return: ``None``.
    :rtype: None
    """
    try:
        os.close(descriptor)
    except OSError:
        # Only reachable when os.fdopen already failed, so an exception is
        # unwinding that describes the real problem better than this one.
        pass


def _remove_temporary(path: Optional[str]) -> Optional[str]:
    """
    Remove one abandoned temporary file and describe any failure to do so.

    :param path: Temporary file to remove, or ``None`` when none was created.
    :type path: str or None
    :return: A diagnostic when removal failed, otherwise ``None``.
    :rtype: str or None
    """
    if path is None:
        return None
    try:
        os.unlink(path)
    except FileNotFoundError:
        # os.replace already consumed the temporary path.
        return None
    except OSError as err:
        # A read-only, full, or already-removed parent directory keeps the
        # temporary file alive; the caller decides how to surface that.
        return str(err)
    return None


def _report_cleanup_failure(path: Optional[str], error: str) -> None:
    """
    Write cleanup evidence to stderr without raising over an unwinding error.

    :param path: The temporary file that could not be removed.
    :type path: str or None
    :param error: Description of the removal failure.
    :type error: str
    :return: ``None``.
    :rtype: None
    """
    message = "pyfcstm: failed to remove temporary file {}: {}\n".format(path, error)
    try:
        os.write(2, message.encode("ascii", "backslashreplace"))
    except OSError:
        # Nothing further is available if raw stderr is closed or redirected
        # to a broken pipe; the primary exception still reaches the caller.
        pass


def write_bmc_output(output_file: str, text: str) -> None:
    """Atomically replace one output file with a completed BMC report.

    The temporary file is created beside the target so :func:`os.replace`
    remains an atomic same-filesystem operation. Parent directories are not
    created.

    :param output_file: Destination file path.
    :type output_file: str
    :param text: Complete UTF-8 report text.
    :type text: str
    :return: ``None``.
    :rtype: None
    :raises OSError: If temporary-file creation, writing, synchronization, or
        replacement fails.
    :raises UnicodeError: If ``text`` cannot be encoded as UTF-8.

    Examples::

        >>> import os
        >>> from tempfile import TemporaryDirectory
        >>> with TemporaryDirectory() as td:
        ...     path = os.path.join(td, "result.txt")
        ...     write_bmc_output(path, "ok\\n")
        ...     open(path, encoding="utf-8").read()
        'ok\\n'
    """
    target = pathlib.Path(output_file)
    fd = None
    stream = None
    temporary_name = None
    temporary_handled = False
    try:
        fd, temporary_name = tempfile.mkstemp(
            prefix=".%s." % target.name,
            suffix=".tmp",
            dir=str(target.parent),
        )
        stream = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        fd = None  # os.fdopen owns the descriptor from here on.
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())
        stream.close()
        os.replace(temporary_name, str(target))
        temporary_handled = True
    except (OSError, UnicodeError) as err:
        # os.fdopen/write/fsync/replace can fail for filesystem or encoding
        # reasons. Preserve the original target and report cleanup failures.
        temporary_handled = True
        _close_output_stream(stream)  # Windows cannot unlink an open file.
        cleanup_error = _remove_temporary(temporary_name)
        if cleanup_error is not None:
            # A failed cleanup is observable and must not be silently lost.
            raise OSError(
                "%s; additionally failed to remove temporary file %s: %s"
                % (err, temporary_name, cleanup_error)
            ) from err
        raise
    finally:
        # Reached by every exit, including a control-flow exception raised
        # between mkstemp and the write. Neither the descriptor nor the
        # temporary file has an owner other than this handler.
        if stream is not None:
            _close_output_stream(stream)
        elif fd is not None:
            # os.fdopen raised, so the descriptor never found a new owner.
            _close_descriptor(fd)
        if not temporary_handled:
            cleanup_error = _remove_temporary(temporary_name)
            if cleanup_error is not None:
                # Something is already unwinding and carries the primary cause;
                # raising here would replace it with the lesser failure.
                _report_cleanup_failure(temporary_name, cleanup_error)


@command_wrap()
def _run_bmc_command(
    input_code_file: str,
    query_file: str,
    output_file: Optional[str],
    json_output: bool,
    timeout_ms: Optional[int],
    max_bound: Optional[int],
    color_mode: str,
    infeasibility_explanation: str = "none",
    solver_profile: str = "default",
    cone_slicing: bool = False,
    runtime_safety: bool = True,
    solver_context: str = "fresh",
    max_group_reentries: Optional[int] = None,
) -> int:
    """Build and publish one report behind the CLI exception boundary."""
    text, exit_code, severity = _build_bmc_report(
        input_code_file,
        query_file,
        json_output=json_output,
        timeout_ms=timeout_ms,
        max_bound=max_bound,
        infeasibility_explanation=infeasibility_explanation,
        solver_profile=solver_profile,
        **({"cone_slicing": cone_slicing} if cone_slicing is not False else {}),
        **({"runtime_safety": runtime_safety} if runtime_safety is not True else {}),
        **({"solver_context": solver_context} if solver_context != "fresh" else {}),
        **({"max_group_reentries": max_group_reentries} if max_group_reentries is not None else {}),
    )
    if output_file is None:
        color_enabled = _resolve_bmc_color_enabled(
            color_mode,
            json_output=json_output,
            output_file=output_file,
        )
        if color_enabled:
            text = _colorize_human_report(text, severity)
        click.echo(text, nl=False, color=color_enabled)
    else:
        try:
            write_bmc_output(output_file, text)
        except (OSError, UnicodeError) as err:
            # Atomic report creation raises OSError/UnicodeError for
            # filesystem and UTF-8 encoding failures.
            raise ClickErrorException(
                "Failed to write BMC output file %s: %s" % (output_file, err)
            )
    return exit_code


def _add_bmc_subcommand(cli: click.Group) -> click.Group:
    """Register the ``bmc`` subcommand on a Click group.

    :param cli: Click group that receives the command.
    :type cli: click.Group
    :return: The same group with ``bmc`` registered.
    :rtype: click.Group

    Examples::

        >>> app = click.Group()
        >>> _add_bmc_subcommand(app) is app
        True
        >>> "bmc" in app.commands
        True
    """

    @cli.command(
        "bmc",
        help="Run a bounded model checking query and replay SAT witnesses.",
        context_settings=CONTEXT_SETTINGS,
    )
    @click.option(
        "-i",
        "--input-code",
        "input_code_file",
        type=str,
        required=True,
        help="Input FCSTM model file.",
    )
    @click.option(
        "-q",
        "--query-file",
        type=str,
        required=True,
        help="Input FBMCQ query file.",
    )
    @click.option(
        "-o",
        "--output",
        "output_file",
        type=str,
        default=None,
        help="Output file; defaults to stdout.",
    )
    @click.option(
        "--json",
        "json_output",
        is_flag=True,
        help="Emit the structured JSON result.",
    )
    @click.option(
        "--timeout-ms",
        type=click.IntRange(min=1),
        default=None,
        help="Total Z3 timeout budget shared by all staged checks in milliseconds.",
    )
    @click.option(
        "--max-bound",
        type=click.IntRange(min=1),
        default=None,
        help="Reject queries whose bound exceeds this value.",
    )
    @click.option(
        "--max-group-reentries",
        type=click.IntRange(min=1),
        default=None,
        help=(
            "For models with regions: how many times one state may re-enter "
            "its own group inside one cycle before the query is refused as "
            "unbounded; default 16."
        ),
    )
    @click.option(
        "--cone-slicing",
        is_flag=True,
        help="Conservatively slice unobserved writes; default is off.",
    )
    @click.option(
        "--runtime-safety/--no-runtime-safety",
        default=True,
        show_default=True,
        help=(
            "Check whether a runtime error is reachable before evaluating the "
            "property; a reachable error exits with status 5."
        ),
    )
    @click.option(
        "--solver-profile",
        type=click.Choice(("default", "logic", "tactic"), case_sensitive=True),
        default="default",
        show_default=True,
        help="Select the main solver; explanation and proof checks use default.",
    )
    @click.option(
        "--solver-context",
        type=click.Choice(("fresh", "shared"), case_sensitive=True),
        default="fresh",
        show_default=True,
        help=(
            "Where linear-arithmetic formulas are solved: a new Z3 context "
            "(witnesses depend only on model, query and options) or the one "
            "the formula was built in."
        ),
    )
    @click.option(
        "--explain-infeasibility",
        "infeasibility_explanation",
        type=click.Choice(("none", "formal", "proof"), case_sensitive=True),
        default="none",
        show_default=True,
        help=(
            "Depth of the optional scenario-infeasibility explanation. The "
            "default costs no extra solver work."
        ),
    )
    @click.option(
        "--color",
        "color_mode",
        type=click.Choice(("auto", "always", "never"), case_sensitive=True),
        default="auto",
        show_default=True,
        help="Control ANSI color for human terminal output.",
    )
    @click.pass_context
    def bmc_command(
        ctx: click.Context,
        input_code_file: str,
        query_file: str,
        output_file: Optional[str],
        json_output: bool,
        timeout_ms: Optional[int],
        max_bound: Optional[int],
        color_mode: str,
        infeasibility_explanation: str,
        solver_profile: str,
        cone_slicing: bool,
        runtime_safety: bool,
        solver_context: str,
        max_group_reentries: Optional[int],
    ) -> None:
        """Run a bounded model checking query.

        :param ctx: Active Click command context.
        :type ctx: click.Context
        :param input_code_file: FCSTM model file path.
        :type input_code_file: str
        :param query_file: FBMCQ query file path.
        :type query_file: str
        :param output_file: Optional output path.
        :type output_file: str, optional
        :param json_output: Whether to emit JSON.
        :type json_output: bool
        :param timeout_ms: Optional total solver budget shared by all checks.
        :type timeout_ms: int, optional
        :param max_bound: Maximum accepted query bound.
        :type max_bound: int, optional
        :param color_mode: ANSI color mode for human terminal output.
        :type color_mode: str
        :param infeasibility_explanation: Depth of the optional
            scenario-infeasibility explanation, one of ``none``, ``formal`` or
            ``proof``.  ``none`` adds no solver work.
        :type infeasibility_explanation: str
        :param solver_profile: Main solver choice, one of ``default``, ``logic``
            or ``tactic``.
        :type solver_profile: str
        :param cone_slicing: Enable conservative query-specific cone slicing.
        :type cone_slicing: bool
        :param runtime_safety: Check runtime-error reachability before the
            property.
        :type runtime_safety: bool
        :param solver_context: ``fresh`` or ``shared``; where linear-arithmetic
            formulas are solved.
        :type solver_context: str
        :param max_group_reentries: Re-entry limit of one state's group inside
            one cycle; ``None`` keeps the default.
        :type max_group_reentries: int, optional
        :return: ``None``.
        :rtype: None

        Examples::

            $ pyfcstm bmc -i machine.fcstm -q property.fbmcq
            $ pyfcstm bmc -i machine.fcstm -q property.fbmcq --json -o result.json
            $ pyfcstm bmc -i machine.fcstm -q property.fbmcq \
                --explain-infeasibility formal --json
        """
        exit_code = _run_bmc_command(
            input_code_file,
            query_file,
            output_file,
            json_output,
            timeout_ms,
            max_bound,
            color_mode,
            infeasibility_explanation=infeasibility_explanation,
            solver_profile=solver_profile,
            **({"cone_slicing": cone_slicing} if cone_slicing is not False else {}),
            **({"runtime_safety": runtime_safety} if runtime_safety is not True else {}),
            **({"solver_context": solver_context} if solver_context != "fresh" else {}),
            **({"max_group_reentries": max_group_reentries} if max_group_reentries is not None else {}),
        )
        ctx.exit(exit_code)

    return cli


__all__ = ["build_bmc_output", "write_bmc_output"]
