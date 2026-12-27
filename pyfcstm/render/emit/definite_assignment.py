"""Conservative liveness proofs for projected scalars and per-edge undo records."""

from pyfcstm.dsl import EXIT_STATE


def initializing_store(text, name, assign, field):
    """A straight-line store overwrites a scalar before any possible source read."""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        target = assign.match(line)
        if not target or not line.endswith(";") or line.count(";") != 1:
            return False
        if name in field.findall(line[target.end() :]):
            return False
        if target[1] == name:
            return True
    return False


def commits(state, initial, remaining=14):
    """Some unconditional child always reaches a committed leaf or termination.

    Applies only inside the finite, non-throwing trial-tree path. The guard on
    the caller's edge has already succeeded. Earlier siblings retain priority.
    """
    if remaining <= 0:
        return False
    choices = state.init_transitions if initial else state.transitions_from
    for transition in choices:
        if transition.guard is not None or transition.event is not None:
            continue
        entering = transition.to_state is not EXIT_STATE
        if entering:
            target = (state if initial else state.parent).substates[transition.to_state]
        else:
            if initial:
                return False
            if state.parent is None or state.parent.parent is None:
                return True
            target = state.parent
        if target.is_stoppable or commits(
            target, entering and not target.is_pseudo, remaining - 1
        ):
            return True
    return False
