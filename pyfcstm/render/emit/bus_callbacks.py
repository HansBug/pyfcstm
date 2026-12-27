"""Emit entry and during actions only after a stable successor is selected."""

import re

from pyfcstm.render.c_kernel import iter_action_items

from .indexed import require


def attach(code, machine_layout):
    actions = list(iter_action_items(machine_layout.model))
    entry = any(group == "enter" for s, group, a in actions)
    during = any(group == "during" for s, group, a in actions)
    start = code.index("    switch (top->state) {")
    body = code[start:]
    if entry:
        # A hot-start pseudo may fail its guard. On that path no assignment
        # changes the stable state and the entry action is not invoked.
        pattern = r"(top->state\s*=\s*[^;]+;\s*|m->ctx.main.size = 2;\s*)return 1;"
        count = len(re.findall(r"top->state\s*=\s*[^=]", body)) + 1
        body, n = re.subn(
            pattern,
            r"\1if (@P@run_action(m,&m->ctx,@P@states[m->ctx.main.frames[m->ctx.main.size-1].state].enter) != 0) return 0;\n            return 1;",
            body,
        )
        require(n == count and n >= 2, "entry assignment coverage")
    if during:
        active = "(@P@run_action(m, &m->ctx, @P@states[m->ctx.main.frames[m->ctx.main.size-1].state].during) == 0)"
        body = body.replace("return 1;", "return " + active + ";").replace(
            "m->delta = 1; return " + active + ";", "m->delta = 1; return 1;"
        )
    code = code[:start] + body
    if machine_layout.plan.hooks:
        code = (
            code.replace(
                "static int @P@run_cycle(@T@Priv *m)",
                "static int @P@dispatch_live(@T@Priv *m)",
            )
            + """
static int @P@run_cycle(@T@Priv *m)
{
    int result;
    m->hooks_live=1;
    result=@P@dispatch_live(m);
    m->hooks_live=0;
    return result;
}
"""
        )
    return code
