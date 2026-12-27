"""A finite main controller with multiple alternative groups of parallel regions."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import iter_action_items

from .bounded import helpers
from .classify import can_raise
from .forest import unconditional
from .indexed import require
from .ordered import CANDIDATES, COMPLETING_SELECT, FLAT_CYCLE, PLAIN_SELECT


class Modes:
    def __init__(self, machine_layout, poll, *, parent_probes=False):
        self.l = machine_layout
        require(
            not machine_layout.root.regions
            and not machine_layout.aspects
            and not machine_layout.plan.hooks
            and not can_raise(machine_layout),
            "lifecycle or failure",
        )
        from .parent_events import accept

        accept(machine_layout, poll, parent_probes)
        require(
            0 < len(machine_layout.plan.regions) <= 320
            and len(machine_layout.ordered) < 4096
            and len(machine_layout.states) < 4096,
            "group expansion budget",
        )
        require(
            all(len(s.transitions_from) <= 96 for s in machine_layout.states),
            "wide root",
        )
        unconditional(machine_layout.root)
        self.owners = [s for s in machine_layout.states if s.regions]
        require(
            all(s.parent is machine_layout.root for s in self.owners), "indirect owner"
        )
        from .transient_gate import gates

        self.gates = gates(machine_layout)
        self.indices = {r.path: i for i, r in enumerate(machine_layout.plan.regions)}
        self.done = False
        for s, g, a in iter_action_items(machine_layout.model):
            require(
                s is not machine_layout.root
                and s.path in machine_layout.ids
                and (g in ("enter", "exit") or (s.is_stoppable and g == "during")),
                "shared owner action",
            )
        for s in machine_layout.root.substates.values():
            for t in s.transitions_from:
                require(
                    t.to_state is not EXIT_STATE
                    and (
                        not s.regions
                        or machine_layout.root.substates[t.to_state].is_stoppable
                        or t.to_state in self.gates
                    ),
                    "main continuation",
                )
        for r in machine_layout.plan.regions:
            unconditional(r)
            require(
                all(s.is_stoppable for s in r.substates.values()), "compound branch"
            )
            if any(
                t.to_state is EXIT_STATE
                for s in r.substates.values()
                for t in s.transitions_from
            ):
                self.done = True
        for s in self.owners:
            require(
                2 * len(s.regions) + 8 < min(machine_layout.plan.arena_capacity, 1000),
                "owner work limit",
            )


def transaction(modes):
    machine_layout = modes.l
    code = helpers(machine_layout, True, True) + CANDIDATES + FLAT_CYCLE
    code = code.replace(
        "@COUNT@",
        "int owner, index, remaining = 0;" if modes.done else "int owner, index;",
    )
    code = code.replace(
        "@P@transitions[tid].to != @OWNER@",
        "@P@states[@P@transitions[tid].to].kind != 2",
    )
    code = code.replace("state != @OWNER@", "@P@states[state].kind != 2")
    code = code.replace(
        "    @PREPARE@", "    owner = c->main.frames[1].state;\n    @PREPARE@"
    )
    loop = "for (index=0; index<@P@states[owner].region_count; ++index)"
    code = code.replace(
        "for (region = 0; region < @NR@; ++region) {",
        loop + " {\n        region = @P@states[owner].regions[index];",
    )
    code = code.replace(
        "@PREPARE@",
        loop
        + " remaining += c->regions[@P@states[owner].regions[index]].region_mode != @MM@_K_POST_CHILD_EXIT;"
        if modes.done
        else "",
    )
    code = code.replace(
        "@SELECT@", COMPLETING_SELECT if modes.done else PLAIN_SELECT
    ).replace("@OWNER@", "owner")
    if modes.gates:
        from .transient_gate import choose_gate

        code = choose_gate(code)
    return machine_layout.fill(code), dict(
        features=["active_group", "owner_probe"], slots=int(modes.done), snapshot=False
    )


def lower_modes(machine_layout, poll):
    return transaction(Modes(machine_layout, poll))
