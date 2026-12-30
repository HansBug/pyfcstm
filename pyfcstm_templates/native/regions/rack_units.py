"""Visit statically owned region subtrees in declaration order, including hot starts."""

from ...analysis.controllers import Subtrees
from ...analysis.layout import require
from ..columns.arrays import LITERAL
from .live_stages import Stages
from .local_graph import BranchWriter


class OrderedSubtrees(BranchWriter):
    def __init__(self, machine_layout, poll):
        super().__init__(Subtrees(machine_layout, poll))
        self.writer = Stages(machine_layout, self.owner, self.emit)

    def branch(self, i, r, s):
        if not self.graph.flat_stages:
            return super().branch(i, r, s)
        for path, done in self.graph.rows(r, s, allow_exit=False):
            require(len(path) <= 1 and not done, "stage outside local row")
            self.count += 1
            require(self.count < 6400, "local text budget")
            self.emit(2, "if (" + (self.predicate(path[0]) if path else "1") + ") {")
            self.writer.commit(3, i, None if s is r else s, path[0] if path else None)
            self.emit(3, f"goto finished_{i};")
            self.emit(2, "}")
        self.emit(2, "return -1;")
        return 3

    def emit_regions(self):
        from ..columns.uniform import normal, portable

        def unit(r):
            i = self.graph.indices[r.path]
            mark = len(self.out)
            if i not in self.graph.links:
                self.emit_unit(i, r)
                text = normal(self.l, i, "\n".join(self.out[mark:]))
                require(text is not None, "unpackable leaf")
                del self.out[mark:]
                return "    do {\n" + text + "\n    } while (0);"
            self.emit(1, f"slot = &fcx->ctx.regions[{i}];")
            self.emit(1, "if (slot->region_mode != @MM@_K_POST_CHILD_EXIT) {")
            self.emit(1, "if (!slot->size) {")
            self.execute(2, i, r.init_transitions[0])
            self.emit(1, "}")
            self.emit(1, "slot->frames[0].mode = @MM@_K_ACTIVE;")
            self.emit(1, "slot->frames[0].plain_before_pending = 0;")
            self.max_steps += 4
            for sub in self.graph.links[i].regions.values():
                self.emit(1, unit(sub))
            self.emit(1, "}")
            text = "\n".join(self.out[mark:])
            del self.out[mark:]
            return text

        rows = [unit(r) for r in self.owner.regions.values()]
        packed = portable(rows, self.l) if len(rows) >= 3 else None
        if not packed and self.l.native_proof:
            from ..columns.uniform import MEMBER, REAL, interleave

            groups = []
            for i, row in enumerate(rows):
                key = LITERAL.sub(
                    "@NUM@", MEMBER.sub("@FIELD@", REAL.sub("@REAL@", row))
                )
                groups.append((i, row, row, key))
            packed = interleave(groups, self.l)
        self.emit(0, packed or "\n".join(rows))


def lower(machine_layout, poll):
    return OrderedSubtrees(machine_layout, poll).compile()
