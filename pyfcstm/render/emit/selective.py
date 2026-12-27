"""Bounded one-child transactional fast path, selective copies and hook replay."""

from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.c_runtime import render_c_action_body, render_c_condition_body

from .action_fields import ASSIGN
from .dense import FIELD
from .layout import Unsupported, replace_one


def access_sets(machine_layout):
    reads = set()
    writes = set()

    def record(body):
        reads.update(FIELD.findall(body))
        writes.update(ASSIGN.findall(body))

    def action(ops):
        if ops:
            record(
                render_c_action_body(
                    ops,
                    machine_layout.model.defines,
                    machine_layout.cls,
                    machine_layout.macro,
                )
            )

    for _, _, item in iter_action_items(machine_layout.model):
        action(_resolve(item).operations)
    for _, _, t in machine_layout.ordered:
        if t.guard is not None:
            record(
                render_c_condition_body(
                    t.guard,
                    machine_layout.model.defines,
                    machine_layout.cls,
                    machine_layout.macro,
                    "transition guard",
                )
            )
        action(t.effects)
    return sorted(reads | writes), sorted(writes)


def selective_copy(machine_layout, code, features):
    if machine_layout.aspects or len(machine_layout.plan.var_names) < 16:
        return code
    copied, stored = access_sets(machine_layout)
    if len(copied) > 32 or len(copied) * 3 > len(machine_layout.plan.var_names):
        return code
    fields = ["main", "ended"] + ["vars." + key for key in copied]
    restore = ["main", "ended"] + ["vars." + key for key in stored]
    code = replace_one(
        code,
        "m->arena[0].ctx = m->ctx;",
        "\n    ".join("m->arena[0].ctx." + f + " = m->ctx." + f + ";" for f in fields),
    )
    code = code.replace(
        "m->ctx = *candidate;",
        "\n            ".join(
            "m->ctx." + f + " = candidate->" + f + ";" for f in restore
        ),
    )
    features.append("selective_checkpoint")
    return code


REPLAY = """static int @P@replay_route(@T@Priv *m, const int *steps, int count, int first_initial)
{
    int i;
    for (i = 0; i < count; ++i) {
        int initial = (i == 0) ? first_initial : m->ctx.main.frames[m->ctx.main.size-1].mode == @MM@_K_INIT_WAIT;
        int ok = initial ? @P@execute_initial(m, &m->ctx, -1, steps[i])
                         : @P@execute_transition(m, &m->ctx, -1, steps[i]);
        if (ok < 0) return @MM@_K_B_ERR;
        if (!m->ctx.ended && m->ctx.main.frames[m->ctx.main.size-1].mode == @MM@_K_AFTER_ENTRY)
            m->ctx.main.frames[m->ctx.main.size-1].mode = @MM@_K_ACTIVE;
    }
    return @MM@_K_B_TRUE;
}
"""


def replay(machine_layout, trial, features):
    # A single live path has no side effects until a stable target is found. Its
    # branch ids (not contexts) suffice to replay callbacks in their original order.
    if machine_layout.max_work + 2 > 32:
        raise Unsupported("large hook history")
    capacity = machine_layout.max_work + 2
    trial = trial.replace(
        "int k = 0, status;",
        f"int k = 0, status, steps[{capacity}], count = 1;\n    steps[0] = tid;",
    )
    trial = trial.replace(
        "m->ctx = *candidate;\n            return @MM@_K_B_TRUE;",
        "return @P@replay_route(m,steps,count,first_initial);",
    )
    trial = trial.replace(
        "m->ctx = *candidate;\n                return @MM@_K_B_TRUE;",
        "return @P@replay_route(m,steps,count,first_initial);",
    )
    if "m->ctx = *candidate;" in trial:
        raise AssertionError("incomplete replay patch")
    trial = replace_one(
        trial,
        "status = first_initial ?",
        "++m->speculation;\n    status = first_initial ?",
    )
    trial = replace_one(
        trial, "if (status < 0)", "--m->speculation;\n    if (status < 0)"
    )
    trial = replace_one(
        trial,
        "result = initial ?",
        f"""if (count >= {capacity}) return @MM@_K_B_ERR;
            steps[count++] = ids[i];
            ++m->speculation;
            result = initial ?""",
    )
    trial = replace_one(
        trial, "if (result < 0)", "--m->speculation;\n            if (result < 0)"
    )
    features.append("replay_accepted_hooks")
    return REPLAY + trial
