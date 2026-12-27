"""Find the variables changed before a local exit can be declined."""

from pyfcstm.model.model import IfBlock, Operation
from pyfcstm.utils import to_c_identifier

from .indexed import require


def touched(ops):
    for op in ops:
        if isinstance(op, IfBlock):
            for branch in op.branches:
                yield from touched(branch.statements)
        else:
            require(isinstance(op, Operation), "unrecognized exit action")
            yield op.var_name


def undo(rows, s, t):
    machine_layout = rows.l
    ops = [*rows.groups[s.path, "exit"], t.effects]
    fields = sorted({name for block in ops for name in touched(block)})
    require(len(fields) <= 16, "local exit record")
    load = []
    restore = []
    rows.peak_undo = max(rows.peak_undo, len(fields))
    for i, field in enumerate(fields):
        kind = (
            "@M@Int"
            if machine_layout.model.persistent_variables[field].type == "int"
            else "double"
        )
        dest = "fcx->ctx.vars." + to_c_identifier(field)
        load.append(f"{kind} old_value_{i} = {dest};")
        restore.append(f"{dest} = old_value_{i};")
    return load, restore
