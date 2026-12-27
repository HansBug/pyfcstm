"""Direct structural steps for an ordered, flat, event-driven region bank."""

import re

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import iter_action_items


def eligible(machine_layout, note):
    if (
        not note.get("region_scan")
        or not note.get("compact")
        or machine_layout.plan.hooks
        or machine_layout.aspects
    ):
        return False
    if any(True for _ in iter_action_items(machine_layout.model)):
        return False
    root = machine_layout.root
    if root.regions or len(root.substates) != 1 or len(root.init_transitions) != 1:
        return False
    outer = next(iter(root.substates.values()))
    if (
        not outer.regions
        or outer.transitions_from
        or root.init_transitions[0].to_state != outer.name
    ):
        return False
    if (
        len(outer.regions) != len(machine_layout.plan.regions)
        or machine_layout.ids[outer.path] != 1
    ):
        return False
    for reg in machine_layout.plan.regions:
        if not all(s.is_stoppable or s.is_pseudo for s in reg.substates.values()):
            return False
    # The synthetic root exit can run only after the region owner ends.
    # Each region stays in this owner forever. Require that every pseudo
    # has a successor, and the owner has no transition of its own.
    if any(s.is_pseudo and not s.transitions_from for s in machine_layout.states):
        return False
    return all(
        (src is root and not initial) == (t.to_state is EXIT_STATE)
        for src, initial, t in machine_layout.ordered
    )


def structural(machine_layout, engine, note):
    """A region row writes exactly one frame, including an intermediate pseudo.

    Effects still operate on the selected destination. Only the root has a
    composite target. No path can pop a frame or execute a state-stage action.
    """
    if not eligible(machine_layout, note):
        return engine
    p = machine_layout.values["P"]
    functions = {}
    for key in ("initial", "transition"):
        name = p + "execute_" + key
        match = re.search(
            r"(?ms)^static (?:PYFCSTM_GENERATED_UNUSED )?int "
            + name
            + r"\([^\n]+?\)\n\{\n.*?^\}\n",
            engine,
        )
        if not match:
            return engine
        effect = next(
            (
                line
                for line in match[0].splitlines()
                if p + "run_action(m, c," in line and p + "effects" in line
            ),
            "",
        )
        if not effect or "tid" not in match[0] or "t->" in match[0]:
            return engine
        functions[key] = (match[0], effect)
    for key, (body, effect) in functions.items():
        begin = body[: body.index("{") + 1]
        setup = """
    @T@RegionStack *slot;
@EFFECT@
        return -1;
    }
""".replace("@EFFECT@", effect)
        if key == "initial":
            setup += """    if (stack < 0) {
        int k;
        c->main.size = 2;
        c->main.frames[0].plain_before_pending = 0;
        c->main.frames[0].mode = @MM@_K_ACTIVE;
        c->main.frames[1].state = 1;
        c->main.frames[1].mode = @MM@_K_INIT_WAIT;
        c->main.frames[1].plain_before_pending = 1;
        for (k = 0; k < @NR@; ++k) {
            c->regions[k].size = 0;
            c->regions[k].region_mode = @MM@_K_RM_NONE;
            c->regions[k].plain_before_pending = 0;
        }
        return 0;
    }
"""
        setup += """    slot = &c->regions[stack];
    slot->size = 1;
    slot->region_mode = @MM@_K_ACTIVE;
    slot->plain_before_pending = 0;
    slot->frames[0].state = (short)@P@targets[tid];
    slot->frames[0].plain_before_pending = 0;
    slot->frames[0].mode = @MM@_K_AFTER_ENTRY;
    return 0;
}
"""
        engine = engine.replace(body, begin + machine_layout.fill(setup))
    # No during stage or aspect can execute. Preserve the no-action helpers
    # as translation-unit-private definitions for non-specialized callers.
    engine = re.sub(
        r"(?m)^ +if \("
        + p
        + r"run_leaf_during\(fcx,(?:destination|&fcx->ctx),[^;]+?\) < 0\) return 0;\n",
        "",
        engine,
    )
    engine = re.sub(
        r"return " + p + r"flush_after\(fcx,(?:destination|&fcx->ctx),-1\) == 0;",
        "return 1;",
        engine,
    )
    note["flat_event_steps"] = True
    return engine
