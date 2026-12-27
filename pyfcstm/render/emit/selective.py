"""Plan reads, writes and callback replay for a bounded transactional search."""

from dataclasses import dataclass
from typing import Tuple

from pyfcstm.model.model import IfBlock, Operation
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.utils import to_c_identifier

from .layout import Unsupported


def access_sets(machine_layout):
    """Collect persistent accesses, including conditional writes and referenced actions.

    A trial can commit after skipping an assignment. Its initial copy must
    include even write-only fields so the untaken branch retains their values.
    Inputs, parameters and block-local temporaries have separate lifetimes.
    """
    reads = set()
    writes = set()
    variables = machine_layout.model.persistent_variables

    def read(expr):
        if expr is not None:
            reads.update(var.name for var in expr.list_variables())

    def block(statements):
        for op in statements:
            if isinstance(op, Operation):
                writes.add(op.var_name)
                read(op.expr)
            elif isinstance(op, IfBlock):
                for branch in op.branches:
                    read(branch.condition)
                    block(branch.statements)
            else:
                raise Unsupported("unknown assignment in checkpoint")

    for _, _, item in iter_action_items(machine_layout.model):
        action = _resolve(item)
        if not action.is_abstract:
            block(action.operations)
    for _, _, transition in machine_layout.ordered:
        read(transition.guard)
        block(transition.effects)

    def fields(names):
        return tuple(
            sorted(to_c_identifier(name) for name in names if name in variables)
        )

    return fields(reads | writes), fields(writes)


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


@dataclass(frozen=True)
class TrialPlan:
    """A single-path search can copy fewer fields and replay only accepted hooks.

    Empty field lists select whole-context copies. A positive history size
    records a bounded list of transitions with callbacks suppressed. In that
    case the live execution of the list performs the commit itself.
    """

    saved: Tuple[str, ...] = ()
    written: Tuple[str, ...] = ()
    history: int = 0

    def checkpoint(self):
        if not self.saved:
            return "m->arena[0].ctx = m->ctx;"
        return "\n    ".join(
            f"m->arena[0].ctx.{key} = m->ctx.{key};" for key in self.saved
        )

    def commit(self, indent):
        if self.history:
            return "return @P@replay_route(m,steps,count,first_initial);"
        if self.written:
            assignment = "\n            ".join(
                f"m->ctx.{key} = candidate->{key};" for key in self.written
            )
        else:
            assignment = "m->ctx = *candidate;"
        return assignment + "\n" + " " * indent + "return @MM@_K_B_TRUE;"


def plan_trial(machine_layout, slots, polling, features):
    """Only a single silent continuation permits selective checkpointing."""
    if slots != 1 or polling:
        if machine_layout.plan.hooks:
            raise Unsupported("nonlinear callback replay")
        return TrialPlan()
    history = 0
    if machine_layout.plan.hooks:
        history = machine_layout.max_work + 2
        if history > 32:
            raise Unsupported("large hook history")
        features.append("replay_accepted_hooks")
    count = len(machine_layout.plan.var_names)
    if count >= 16 and not machine_layout.aspects:
        copied, stored = access_sets(machine_layout)
        if len(copied) <= 32 and len(copied) * 3 <= count:
            features.append("selective_checkpoint")
            common = ("main", "ended")
            return TrialPlan(
                common + tuple("vars." + key for key in copied),
                common + tuple("vars." + key for key in stored),
                history,
            )
    return TrialPlan(history=history)
