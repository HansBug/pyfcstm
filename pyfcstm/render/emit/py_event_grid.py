"""Prove flat event-and-input paths and preserve declaration priority across events."""

from collections import defaultdict

from pyfcstm.render.c_kernel import iter_action_items

from .indexed import code_test, require, skeleton
from .layout import Unsupported


def prove(machine_layout):
    if (
        not machine_layout.plan.events
        or len(machine_layout.ordered) < 32
        or any(iter_action_items(machine_layout.model))
    ):
        return {}
    try:
        _, stable, _ = skeleton(machine_layout)
        result = {}
        for sid, paths in stable.items():
            if len(paths) < 12:
                continue
            grouped = defaultdict(dict)
            key = None
            for j, (p, t) in enumerate(
                zip(paths, machine_layout.states[sid].transitions_from)
            ):
                require(
                    p.trigger >= 0 and p.guard is not None,
                    "exact event and key required",
                )
                name, value, tail = code_test(machine_layout, p)
                require(
                    tail is None and (key is None or key == name),
                    "heterogeneous selector",
                )
                key = name
                grouped[value].setdefault(t.event.path_name, j)
            result[sid] = (key, dict(grouped))
        return result
    except Unsupported:
        # Mixed event predicates need the general candidate generator.
        return {}


def selector(sid, plan):
    key, cells = plan
    label = "_EVENT_MATRIX_" + str(sid)
    # First transition ids from one source have the same order as its row positions.
    # Pairing the event id and input avoids scanning unrelated predicates.
    txt = [f"table = self.{label}.get(self.get_input_{key}())"]
    txt += [
        "best = min((table[e] for e in events if e in table), default=None) if table and events else None"
    ]
    txt.append("options = (options[best],) if best is not None else ()")
    return "    " + label + " = " + repr(cells), txt
