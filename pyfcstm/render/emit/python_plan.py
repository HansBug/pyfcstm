"""Compatibility for the former per-operation and index attributes."""

from jinja2 import pass_environment

from pyfcstm_templates.python import ModulePlan as Current
from . import _components


@pass_environment
class ModulePlan(Current):
    """Expose the legacy writeback and row attributes to earlier Python projects."""

    def __init__(self, env, model, embed_source):
        super().__init__(env, model, embed_source)
        view = _components(env, "python")
        self._writeback = view("operations.py").writeback
        if self.rows:
            idx = view("indices.py")
            self.rows.tables = idx.declarations(self.rows.indices)
            self.rows.prefilter = idx.select(self.rows.indices)
            scope = self.for_index_size(
                len(self.rows.tables) + len(self.rows.prefilter)
            )
            self.rows, self.leaves, self.flat_owner = (
                scope.rows,
                scope.leaves,
                scope.flat_owner,
            )

    def writeback(self, operations):
        return self._writeback(self.write_set(operations))
