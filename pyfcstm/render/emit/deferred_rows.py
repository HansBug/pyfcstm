"""Identify definite writes and defer candidate stores until acceptance."""

from pyfcstm.dsl import EXIT_STATE

from .arrays import STORE
from .classify import ASSIGN, FIELD
from .indexed import guard_body
from .layout import require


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


def attempt(row, d, target, blocks):
    # Each candidate below is an immediate stable successor. A declined trial
    # does not have to compute any other result. No nested calls are observable.
    tests = []
    live = set()
    lines = []
    for t in target.init_transitions:
        require(
            t.to_state is not EXIT_STATE
            and target.substates[t.to_state].is_stoppable
            and t.event is None,
            "nested guarded entry",
        )
        guard = guard_body(row.l, t.guard)
        live.update(FIELD.findall(guard))
        tests.append(guard)
    require(0 < len(tests) <= 8, "initial choice count")
    for block in blocks:
        if block:
            lines.extend(block.splitlines())
    required = []
    for line in reversed(lines):
        match = STORE.match(line)
        require(match, "indirect store during entry")
        if match[1] in live:
            required.append(line)
            live.remove(match[1])
            live.update(FIELD.findall(match[2]))
    required.reverse()
    fields = list(dict.fromkeys(ASSIGN.findall("\n".join(required))))
    require(
        len(fields) + row.live <= 12 and len(required) <= 48,
        "entry guard depends on a large record",
    )
    undo = []
    row.undo_count += 1
    row.undo_max = max(row.undo_max, row.live + len(fields))
    for j, name in enumerate(fields):
        row.emit(d, f"{row.types[name]} keep_{d}_{j} = fcx->ctx.vars.{name};")
        undo.append(f"fcx->ctx.vars.{name} = keep_{d}_{j};")
    for line in required:
        row.emit(d, row.actual(line))
    row.emit(d, "int selected = -1;")
    for j, test in enumerate(tests):
        row.emit(
            d,
            ("else " if j else "") + "if (" + row.actual(test) + ") selected = %d;" % j,
        )
    for line in undo:
        row.emit(d, line)
    row.emit(d, "if (selected >= 0) {")
    for block in blocks:
        if block:
            apply(row, d + 1, block)
    row.emit(d + 1, "switch (selected) {")
    for j, t in enumerate(target.init_transitions):
        row.emit(d + 1, f"case {j}:")
        dest = target.substates[t.to_state]
        row.run(d + 2, [row.action(t.effects), *row.ops[dest.path, "enter"]])
        row.commit(d + 2, dest)
    row.emit(d + 1, "default: return 0;")
    row.emit(d + 1, "}")
    row.emit(d, "}")
    row.deferred += len(lines) - len(required)


def apply(row, d, text):
    k = row.batches.setdefault(text, len(row.batches))
    row.emit(d, f"@P@apply_fields_{k}(machine, &fcx->ctx.vars);")


def functions(row):
    return "\n".join(
        """static void @P@apply_fields_%d(@M@ *machine, @M@Vars *scope)
{
    (void)machine; (void)scope;
%s
}
"""
        % (k, text)
        for text, k in row.batches.items()
    )
