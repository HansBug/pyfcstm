"""Plan compact transition operands from the exact calls in a region loop.

Each call has one transition id for the root or one id per region. Packing
is optional. Before using arithmetic at a call site, check the target and the
row of the shared action for every region, including inactive ones.
"""

from dataclasses import dataclass
from typing import Tuple

from pyfcstm.render.c_kernel import _fill

from .dense import data_column


@dataclass(frozen=True)
class EncodedEdges:
    """Bit fields and arguments shared by both kinds of structural step."""

    target_bits: int
    kind_bits: int
    arguments: Tuple[str, ...]


def _argument(values):
    first = values[0]
    step = values[1] - first if len(values) > 1 else 0
    if any(value != first + i * step for i, value in enumerate(values)):
        return None
    if not step:
        return f"{first}ul"
    # Every endpoint is in [0, 2^32). The product also fits unsigned long.
    sign = "+" if step > 0 else "-"
    return f"({first}ul {sign} (unsigned long)unit * {abs(step)}ul)"


@dataclass(frozen=True)
class StepColumns:
    """A root entry and all call sites of one homogeneous region loop."""

    rows: Tuple[Tuple[int, ...], ...]
    arguments: Tuple[str, ...]

    def bind(self, body, encoding=None):
        arguments = self.arguments if encoding is None else encoding.arguments
        return _fill(body, {f"EDGE_{i}": value for i, value in enumerate(arguments)})

    def encode(self, targets, kinds, ranks):
        if len(targets) < 320 or any(len(row) > 512 for row in self.rows):
            return None
        if len(targets) != len(kinds) or len(targets) != len(ranks):
            raise ValueError("inconsistent target and action counts")
        shift = (max(targets) + 2).bit_length()
        bits = max(kinds).bit_length()
        if bits + shift + max(ranks).bit_length() > 32 or shift > 15:
            return None
        packed = [
            (target + 2) | ((kind | (rank << bits)) << shift)
            for target, kind, rank in zip(targets, kinds, ranks)
        ]
        arguments = []
        for row in self.rows:
            argument = _argument([packed[index] for index in row])
            if argument is None:
                return None
            arguments.append(argument)
        return EncodedEdges(shift, bits, tuple(arguments))


class StepCalls:
    """Record call arguments at emission, before literal columns are folded."""

    def __init__(self, size):
        self.root = []
        self.regions = [[] for _ in range(size)]

    def record(self, stack, tid):
        if stack < 0:
            self.root.append(tid)
            return "@EDGE_0@"
        row = self.regions[stack]
        row.append(tid)
        return f"@EDGE_{len(row)}@"

    def columns(self):
        if len(self.root) != 1 or len({len(row) for row in self.regions}) != 1:
            return None
        rows = (tuple(self.root), *zip(*self.regions))
        arguments = []
        for row in rows:
            declaration, value = data_column(row, "step", "unit")
            if declaration:
                return None
            arguments.append(value)
        return StepColumns(rows, tuple(arguments))
