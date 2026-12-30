"""Plan the checked engine's optional shortcuts while retaining cycle rollback."""

from dataclasses import replace

from pyfcstm.render.c_kernel_engine import _EnginePlan


def specialize(layout, *, stable_dispatch):
    plan = _EnginePlan()
    parts, v = layout.sections.probes, layout.values
    if not layout.aspects:
        plan = replace(plan, aspects=parts.no_aspects(v) + "\n\n", clear_ledger="")
    if max(layout.plan.main_depth, layout.plan.region_depth + 1) <= 64:
        plan = replace(plan, direct=parts.direct(v))
    if layout.plan.hooks:
        plan = replace(plan, unmounted=parts.unmounted(v))
    if not stable_dispatch:
        return plan
    simple = all(s.is_stoppable or s is layout.root for s in layout.states)
    # With abstract handlers, no trial context can be committed silently if callbacks
    # might run during a continuation. Flat direct edges need no such commit.
    if layout.within_limits and (not layout.plan.hooks or simple):
        direct = simple and all(
            isinstance(t.to_state, str) for _, _, t in layout.ordered
        )
        if not direct:
            if layout.plan.hooks:
                return plan
            plan = replace(plan, helpers=parts.trial(v))
        plan = replace(plan, before_initial=parts.leaf(v, direct))
    return plan
