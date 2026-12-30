"""Map structured indices and search information to the former fragment attributes."""

from types import SimpleNamespace

from jinja2 import pass_environment

from pyfcstm_templates.native import (
    NativePlan as Current,
    utf8_rows as utf8_rows,
)
from . import _components


@pass_environment
def NativePlan(env, model, compact, poll, embed_source, cls, macro, reset):
    """Bind the seven-argument native template entry to the installed macros."""
    view = _components(env, "c")
    sections = SimpleNamespace(
        positions=view("native/positions.c"),
        checked=view("native/checked.c"),
        probes=view("native/probes.c"),
    )
    if next(iter(model.walk_regions()), None) is not None:
        sections.region = view("native/region.c")
    else:
        sections.dispatch = view("native/dispatch.c")
    plan = Current(model, compact, poll, embed_source, cls, macro, reset, sections)
    checks = view("native/checks.c")
    plan.init_check = checks.finite(cls, macro, plan, "init")
    plan.hot_check = checks.finite(cls, macro, plan, "hot" if plan.hot else "temporary")
    plan.modulo = checks.modulo(cls, plan.divisors)
    group = plan.selection.requirements.group
    if plan.selection.requirements.commit:
        plan.engine += sections.region.commit(
            plan.layout.values, plan.selection.requirements
        )
    elif plan.walk:
        plan.engine += view("native/search.c").render(plan.walk, cls, macro)
    elif group:
        plan.engine += view("native/groups.c").render(group, cls, macro)
    plan.events = (
        view("input/packet.c").render(plan.events, cls, macro) if plan.events else ""
    )
    return plan
