"""End-to-end BMC on a region whose one cycle passes several prioritized choices.

The model has the shape of a translated Stateflow chart: a leaf leaves its
composite through one of several guarded exits that each write a code, the
composite is then left through one of several routes that read the code and
write two selectors, and the target enters through two nested ladders of
guarded initial transitions that read the selectors and write the output.  One
macro step therefore holds every combination of exit, route and two initial
transitions.

Routes are declared in priority order and later routes repeat the codes of
earlier ones, so a code is always taken by the first route that reads it.  The
outputs reachable in the model are computed from that rule below, and every
output is checked in both directions: a reachable one must come with a witness
that replays, and an unreachable one must be refuted.
"""

from __future__ import annotations

import cProfile
import json
import pstats
import warnings

import pytest
from click.testing import CliRunner

from pyfcstm.bmc import compile_bmc_query
from pyfcstm.entry.cli import pyfcstmcli
from pyfcstm.model import load_state_machine_from_text

EXITS = 3
ROUTES = 5
OUTER = 2
INNER = 3


def ladder_model() -> str:
    lines = [
        "input int u;",
        "def int code = 0;",
        "def int sel = 0;",
        "def int sel2 = 0;",
        "output int y = 0;",
        "state Root {",
        "    region R {",
        "        [*] -> P;",
        "        state P {",
        "            state A;",
        "            [*] -> A;",
    ]
    for code in range(1, EXITS + 1):
        lines.append(
            "            A -> [*] : if [u == %d] effect { code = %d; }" % (code, code)
        )
    lines += ["        }", "        state Q {"]
    for outer in range(1, OUTER + 1):
        lines.append("            state B%d {" % outer)
        for inner in range(1, INNER + 1):
            lines.append(
                "                state C%d { enter { y = %d; } }"
                % (inner, outer * 10 + inner)
            )
        for inner in range(1, INNER + 1):
            lines.append(
                "                [*] -> C%d : if [sel2 == %d] effect { sel2 = 0; }"
                % (inner, inner)
            )
        lines.append("            }")
    for outer in range(1, OUTER + 1):
        lines.append(
            "            [*] -> B%d : if [sel == %d] effect { sel = 0; }"
            % (outer, outer)
        )
    lines.append("        }")
    for route in route_table():
        lines.append(
            "        P -> Q : if [code == %d] effect { sel = %d; sel2 = %d; }" % route
        )
    lines += ["        Q -> P : if [u == 0];", "    }", "}"]
    return "\n".join(lines) + "\n"


def route_table():
    """Return ``(code, sel, sel2)`` of every route, in declaration order."""
    return [
        ((index % EXITS) + 1, (index % OUTER) + 1, (index % INNER) + 1)
        for index in range(ROUTES)
    ]


def reachable_outputs():
    """Return the outputs written when each code takes its first route."""
    first = {}
    for code, sel, sel2 in route_table():
        first.setdefault(code, sel * 10 + sel2)
    return set(first.values())


ALL_OUTPUTS = sorted(
    outer * 10 + inner for outer in range(1, OUTER + 1) for inner in range(1, INNER + 1)
)


def bmc_payload(tmp_path, query_text):
    model_path = tmp_path / "ladder.fcstm"
    model_path.write_text(ladder_model(), encoding="utf-8")
    query_path = tmp_path / "property.fbmcq"
    query_path.write_text(query_text, encoding="utf-8")
    result = CliRunner().invoke(
        pyfcstmcli,
        ["bmc", "-i", str(model_path), "-q", str(query_path), "--json"],
    )
    assert "Traceback" not in result.output, result.output
    payload = json.loads(result.stdout)
    assert payload["exit_code"] == result.exit_code
    return payload


@pytest.mark.unittest
def test_the_oracle_separates_priority_from_its_absence():
    # A machine whose routes had no priority could take every route, and would
    # reach the outputs that only a later route writes.  The rule leaves some of
    # those out, so the expected answers below depend on it.
    unmasked = {sel * 10 + sel2 for _code, sel, sel2 in route_table()}
    assert reachable_outputs() < unmasked
    assert set(ALL_OUTPUTS) - unmasked


@pytest.mark.unittest
@pytest.mark.parametrize("output", ALL_OUTPUTS)
def test_an_output_is_reachable_exactly_when_its_route_has_priority(tmp_path, output):
    payload = bmc_payload(
        tmp_path,
        "assume always: u >= 0 && u <= %d;\ncheck reach <= 4: y == %d;\n"
        % (EXITS, output),
    )
    if output in reachable_outputs():
        assert payload["result"]["status"] == "sat"
        assert payload["replay"]["ok"] is True
    else:
        assert payload["result"]["status"] == "unsat"


def _guard_translation_count(query: str) -> int:
    """Count the calls that translate a model expression while compiling a query."""
    model = load_state_machine_from_text(ladder_model())
    profile = cProfile.Profile()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        profile.runcall(compile_bmc_query, model, query)
    return sum(
        stats[1]
        for (_file, _line, name), stats in pstats.Stats(profile).stats.items()
        if name == "translate_expr_domain"
    )


@pytest.mark.unittest
def test_guards_over_the_same_values_are_translated_once_per_step():
    # The paths of one cycle read the same guards over the same values, so one
    # translation serves them all.  Every path translating its own copy made
    # the count here 908 instead of 353; the bound sits between the two and a
    # loss of the sharing shows as a count several times higher.
    assert _guard_translation_count("check reach <= 2: y == 11;") < 600
