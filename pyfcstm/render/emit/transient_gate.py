"""Pure, one-hop continuations from an exiting parallel owner."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.utils import to_c_identifier

from .action_fields import FIELD
from .indexed import guard_body, require


def gates(machine_layout):
    from pyfcstm.model.model import Operation

    result = {}
    for s in machine_layout.root.substates.values():
        if s.is_stoppable or s.regions:
            continue
        require(
            s.is_pseudo and len(s.transitions_from) == 1,
            "complex transient destination",
        )
        t = s.transitions_from[0]
        require(
            t.event is None
            and not t.effects
            and t.to_state is not EXIT_STATE
            and machine_layout.root.substates[t.to_state].is_stoppable,
            "gate must resolve to a terminal leaf",
        )
        require(
            not any(a is s for a, _, _ in iter_action_items(machine_layout.model)),
            "gate action",
        )
        require(
            machine_layout.root.init_transitions[0].to_state != s.name,
            "transient on cold start",
        )
        test = guard_body(machine_layout, t.guard)
        reads = set(FIELD.findall(test))
        for src in machine_layout.root.substates.values():
            for outgoing in src.transitions_from:
                if outgoing.to_state != s.name:
                    continue
                require(src.regions, "transient from an ordinary state")
                require(
                    all(isinstance(op, Operation) for op in outgoing.effects),
                    "conditional gate action",
                )
                writes = {to_c_identifier(op.var_name) for op in outgoing.effects}
                for a, g, fn in iter_action_items(machine_layout.model):
                    if a is src and g == "exit":
                        require(
                            all(
                                isinstance(op, Operation)
                                for op in _resolve(fn).operations
                            ),
                            "conditional owner exit",
                        )
                        writes.update(
                            to_c_identifier(op.var_name)
                            for op in _resolve(fn).operations
                        )
                require(not (reads & writes), "gate depends on earlier actions")
        result[s.name] = (
            test,
            machine_layout.ids[machine_layout.root.substates[t.to_state].path],
        )
    return result


def choose_gate(code):
    # Earlier actions are proven independent of the second guard. Inspect
    # it on trial state before committing the final exit and continuing.
    code = code.replace(
        "if (matched == @MM@_K_B_TRUE) return tid;",
        """if (matched == @MM@_K_B_TRUE) {
            int dest = @P@transitions[tid].to;
            if (dest < 0 || !@P@is_pseudo[dest]) return tid;
            matched = @P@check_candidate(m, c, -1, @P@states[dest].outgoing[0], @MM@_K_V_NONE);
            if (matched == @MM@_K_B_TRUE) return tid;
        }""",
    )
    code = code.replace(
        "if (tid == -1) return @P@run_leaf_during(m,c,state) == 0;",
        """if (tid == -1 && @P@is_pseudo[state]) { m->delta = 1; return 1; }
        if (tid == -1) return @P@run_leaf_during(m,c,state) == 0;""",
    )
    return code.replace(
        "if (@P@execute_transition(m,c,-1,next) < 0) return 0;",
        """if (@P@execute_transition(m,c,-1,next) < 0) return 0;
                        if ((unsigned)@P@transitions[next].to >= (unsigned)@NS@) return 0;
                        if (@P@is_pseudo[@P@transitions[next].to]) {
                            int gate = @P@transitions[next].to;
                            if (@P@execute_transition(m,c,-1,@P@states[gate].outgoing[0]) < 0) return 0;
                        }""",
    )
