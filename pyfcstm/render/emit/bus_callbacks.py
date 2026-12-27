"""Lifecycle exits of a flat, indexed dispatch."""

from pyfcstm.render.c_kernel import _fill, iter_action_items

_ENTER = (
    "if (@P@run_action(m,&m->ctx,@P@states[m->ctx.main.frames[m->ctx.main.size-1].state].enter) != 0) return 0;\n"
    "            "
)
_DURING = "return (@P@run_action(m, &m->ctx, @P@states[m->ctx.main.frames[m->ctx.main.size-1].state].during) == 0);"
_LIVE_CYCLE = """
static int @P@run_cycle(@T@Priv *m)
{
    int result;
    m->hooks_live=1;
    result=@P@dispatch_live(m);
    m->hooks_live=0;
    return result;
}
"""


def dispatch_body(machine_layout, body):
    """Bind the three explicit completion points of an indexed cycle.

    A self-transition re-enters the state. An unmatched stable row runs only
    ``during``. An unresolved hot start in a pseudo-state reports Delta and
    runs neither. When callbacks are observable the wrapper clears the live
    flag even if an action fails.
    """
    stages = {group for _, group, _ in iter_action_items(machine_layout.model)}
    observed = bool(machine_layout.plan.hooks)
    arrive = _ENTER if "enter" in stages else ""
    stay = _DURING if "during" in stages else "return 1;"
    return _fill(
        body,
        {
            "DISPATCH": "dispatch_live" if observed else "run_cycle",
            "ARRIVE": arrive + stay,
            "STAY": stay,
            "WAIT": "m->delta = 1; return 1;",
            "WRAPPER": _LIVE_CYCLE if observed else "",
        },
    )
