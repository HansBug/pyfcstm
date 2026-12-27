"""
Import assembly helpers for model-layer state-machine construction.

This module implements the model-layer import assembler used by
``parse_dsl_node_to_state_machine()``. The assembler keeps the DSL layer pure:
the DSL parser only produces AST nodes, while file loading, recursive import
resolution, path handling, cycle detection, variable mapping, and state-tree
inlining are all performed here in the model layer.

The assembler provides:

* Relative import paths resolve against the declaring file's directory.
* Imported files are parsed recursively and inlined as child states.
* Circular imports and alias conflicts are reported explicitly.
* Imported root states are renamed to the declared alias; an explicit host
  display name takes precedence over the imported display name.
* Imported declarations bind to explicit host roles with identical numeric types.
  Inputs may bind to any host role, parameters only to parameters, and writable
  declarations only to control/output. Host defaults take precedence.
* Source inputs/parameters remain read-only before mapping. Final host roles
  determine storage and interfaces; bindings add no input snapshot or delay.
* Variable ``var`` mappings (also spelled ``def``) support exact / set / pattern / fallback rules,
  placeholder expansion, default alias-based isolation, and deep variable
  reference rewriting across definitions, guards, and operation blocks.
* Module-local absolute paths are rewritten into the final host instance scope
  so assembled state trees behave like ordinary inlined DSL.

Event mappings support module-absolute event promotion into host-relative or
host-absolute event paths, including display-name propagation and conflict
checks. Declaration provenance retains authored names and recursive bindings.

The module contains:

* :func:`assemble_state_machine_imports` - Assemble the import statements of a
  DSL program into one inline AST

Example::

    >>> import os, tempfile
    >>> from pyfcstm.model import load_state_machine_from_file
    >>> with tempfile.TemporaryDirectory() as directory:
    ...     child_path = os.path.join(directory, 'child.fcstm')
    ...     main_path = os.path.join(directory, 'main.fcstm')
    ...     with open(child_path, 'w') as handle:
    ...         _ = handle.write('state Worker { state Idle; [*] -> Idle; }')
    ...     with open(main_path, 'w') as handle:
    ...         _ = handle.write(
    ...             'state Root { import "child.fcstm" as Child; [*] -> Child; }'
    ...         )
    ...     machine = load_state_machine_from_file(main_path)
    >>> ['.'.join(state.path) for state in machine.walk_states()]
    ['Root', 'Root.Child', 'Root.Child.Idle']
"""

import os
import re
import weakref
from dataclasses import asdict, dataclass, fields, is_dataclass
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple, Union

from antlr4 import InputStream

from ..diagnostics.sink import DiagnosticSink, _emit as _emit_or_raise
from ..dsl import node as dsl_nodes

from ..dsl.error import GrammarParseError
from ..dsl.grammar import GrammarLexer
from ..dsl.parse import parse_state_machine_dsl
from ..dsl.role import VariableRole
from ..utils import auto_decode
from ..utils.doc import aggregate_documentation
from ..utils.validate import ModelDiagnostic, ModelValidationError, Span
from .region import ast_namespace_children, validate_region_structure

__all__ = [
    "assemble_state_machine_imports",
]


_IMPORT_ROLE_TARGETS = {
    VariableRole.PARAM: {VariableRole.PARAM},
    VariableRole.INPUT: set(VariableRole),
    VariableRole.CONTROL: {VariableRole.CONTROL, VariableRole.OUTPUT},
    VariableRole.OUTPUT: {VariableRole.CONTROL, VariableRole.OUTPUT},
}


_TRUSTED_GENERATED_COMBO_PSEUDO_NODE_IDS: Set[int] = set()
_TRUSTED_GENERATED_COMBO_PSEUDO_NODE_REFS: Dict[int, Any] = {}
_TRUSTED_GENERATED_COMBO_OWNER_NODE_REFS: Dict[int, Any] = {}
_TRUSTED_GENERATED_COMBO_TRANSITION_NODE_REFS: Dict[int, Any] = {}
_ComboOwner = Union[dsl_nodes.StateDefinition, dsl_nodes.RegionDefinition]


def _ast_node_fingerprint(value: Any) -> Tuple[Any, ...]:
    """Return a deep immutable fingerprint for exported AST trust checks."""
    if value is dsl_nodes.INIT_STATE:
        return "singleton", "INIT_STATE"
    elif value is dsl_nodes.EXIT_STATE:
        return "singleton", "EXIT_STATE"
    elif value is dsl_nodes.ALL:
        return "singleton", "ALL"
    elif value is None or isinstance(value, (bool, int, float, str)):
        return "scalar", value
    elif isinstance(value, list):
        return "list", tuple(_ast_node_fingerprint(item) for item in value)
    elif isinstance(value, tuple):
        return "tuple", tuple(_ast_node_fingerprint(item) for item in value)
    elif isinstance(value, dict):
        items = [
            (_ast_node_fingerprint(key), _ast_node_fingerprint(item))
            for key, item in value.items()
        ]
        return "dict", tuple(sorted(items, key=repr))
    elif is_dataclass(value):
        return (
            "dataclass",
            value.__class__.__module__,
            value.__class__.__qualname__,
            tuple(
                (field.name, _ast_node_fingerprint(getattr(value, field.name)))
                for field in fields(value)
            ),
        )
    else:
        return (
            "object",
            value.__class__.__module__,
            value.__class__.__qualname__,
            repr(value),
        )


def _forget_generated_combo_owner_node(node_id: int) -> None:
    """Forget an exported combo owner AST node after it is garbage collected."""
    _TRUSTED_GENERATED_COMBO_OWNER_NODE_REFS.pop(node_id, None)


def _mark_generated_combo_owner_node(node: _ComboOwner) -> None:
    """Mark an exported combo owner AST node as trusted in this process."""
    node_id = id(node)
    _TRUSTED_GENERATED_COMBO_OWNER_NODE_REFS[node_id] = (
        weakref.ref(
            node,
            lambda _ref, node_id=node_id: _forget_generated_combo_owner_node(node_id),
        ),
        _ast_node_fingerprint(node),
    )


def _is_trusted_generated_combo_owner_node(node: _ComboOwner) -> bool:
    """Return whether ``node`` is an unchanged process-local combo owner."""
    node_id = id(node)
    item = _TRUSTED_GENERATED_COMBO_OWNER_NODE_REFS.get(node_id)
    if item is None:
        return False
    ref, fingerprint = item
    return ref() is node and _ast_node_fingerprint(node) == fingerprint


def _forget_generated_combo_pseudo_node(node_id: int) -> None:
    """Forget an exported combo pseudo AST node after it is garbage collected."""
    _TRUSTED_GENERATED_COMBO_PSEUDO_NODE_IDS.discard(node_id)
    _TRUSTED_GENERATED_COMBO_PSEUDO_NODE_REFS.pop(node_id, None)


def _mark_generated_combo_pseudo_nodes(
    owner_node: _ComboOwner,
    nodes: Iterable[dsl_nodes.StateDefinition],
) -> None:
    """Register the generated relays of one fully constructed AST owner.

    The owner fingerprint walks all siblings. Compute it once per export,
    only if a relay exists. Each relay still has its own identity, lifetime
    and fingerprint, and reads verify the owner's current contents afresh.
    """
    for index, node in enumerate(nodes):
        if index == 0:
            _mark_generated_combo_owner_node(owner_node)
        node_id = id(node)
        _TRUSTED_GENERATED_COMBO_PSEUDO_NODE_IDS.add(node_id)
        _TRUSTED_GENERATED_COMBO_PSEUDO_NODE_REFS[node_id] = (
            weakref.ref(
                node,
                lambda _ref, node_id=node_id: _forget_generated_combo_pseudo_node(node_id),
            ),
            _ast_node_fingerprint(node),
            id(owner_node),
        )


def _is_trusted_generated_combo_pseudo_node(
    node: dsl_nodes.StateDefinition,
    owner_node: _ComboOwner,
) -> bool:
    """Return whether ``node`` is a process-local trusted combo pseudo export."""
    node_id = id(node)
    item = _TRUSTED_GENERATED_COMBO_PSEUDO_NODE_REFS.get(node_id)
    if item is None:
        return False
    ref, fingerprint, owner_id = item
    return (
        node_id in _TRUSTED_GENERATED_COMBO_PSEUDO_NODE_IDS
        and ref() is node
        and owner_id == id(owner_node)
        and _ast_node_fingerprint(node) == fingerprint
        and _is_trusted_generated_combo_owner_node(owner_node)
    )


def _forget_generated_combo_transition_node(node_id: int) -> None:
    """Forget an exported combo transition AST node after it is collected."""
    _TRUSTED_GENERATED_COMBO_TRANSITION_NODE_REFS.pop(node_id, None)


def _mark_generated_combo_transition_node(
    node: dsl_nodes.TransitionDefinition,
    metadata: Any,
) -> None:
    """Mark an exported combo transition AST node with trusted metadata."""
    node_id = id(node)
    _TRUSTED_GENERATED_COMBO_TRANSITION_NODE_REFS[node_id] = (
        weakref.ref(
            node,
            lambda _ref, node_id=node_id: _forget_generated_combo_transition_node(
                node_id
            ),
        ),
        _ast_node_fingerprint(node),
        metadata,
    )


def _get_trusted_generated_combo_transition_metadata(
    node: dsl_nodes.TransitionDefinition,
) -> Any:
    """Return trusted combo metadata for an unchanged exported transition."""
    node_id = id(node)
    item = _TRUSTED_GENERATED_COMBO_TRANSITION_NODE_REFS.get(node_id)
    if item is None:
        return None
    ref, fingerprint, metadata = item
    if ref() is node and _ast_node_fingerprint(node) == fingerprint:
        return metadata
    return None


def _emit_import_diag(
    sink: Optional[DiagnosticSink],
    code: str,
    message: str,
    span: Optional[Span] = None,
    **refs: Any,
) -> None:
    """Emit a structured ``E_IMPORT_*`` diagnostic onto ``sink``.

    Mirrors the pattern used in ``model.py`` post PR-3: when the caller
    passes a strict ``DiagnosticSink(collect=False)`` (the default for
    ``assemble_state_machine_imports`` standalone usage and for
    ``parse_dsl_node_to_state_machine(..., collect=False)``) the first
    emit raises :class:`ModelValidationError` carrying the
    ``ModelDiagnostic`` list. When the caller passes a
    ``DiagnosticSink(collect=True)`` (i.e. ``parse_dsl_node_to_state_machine(..., collect=True)``)
    the diagnostic is accumulated and execution continues — the import
    pipeline is expected to ``continue`` / ``return`` past the offending
    step so subsequent diagnostics can also surface in the same pass.

    Backward compatibility is preserved through
    :class:`ModelValidationError(SyntaxError)` multi-inheritance: any
    existing ``except SyntaxError:`` catch site still matches.
    """
    cleaned = {key: value for key, value in refs.items() if value is not None}
    _emit_or_raise(
        sink,
        ModelDiagnostic(
            code=code,
            severity="error",
            message=message,
            span=span,
            refs=cleaned,
        ),
        exc_cls=ModelValidationError,
    )


@dataclass
class _ResolvedImportEventMapping:
    source_path: Tuple[str, ...]
    target_state_path: Tuple[str, ...]
    target_event_name: str
    target_event_id_path: Tuple[str, ...]
    extra_name: Optional[str]
    source_doc: Optional[str]


@dataclass
class _PendingEventRegistration:
    target_state_path: Tuple[str, ...]
    target_event_name: str
    mapping_extra_name: Optional[str]
    source_extra_name: Optional[str]
    source_doc: Optional[str]
    import_alias: str
    source_path: Tuple[str, ...]


def assemble_state_machine_imports(
    dnode: dsl_nodes.StateMachineDSLProgram,
    path: Optional[str] = None,
    *,
    collect_into: Optional[DiagnosticSink] = None,
) -> dsl_nodes.StateMachineDSLProgram:
    """
    Assemble import statements in a DSL program into a single inline AST.

    :param dnode: Source DSL program AST.
    :type dnode: dsl_nodes.StateMachineDSLProgram
    :param path: Optional path contract used to resolve import locations.
        Existing directories are treated as import base directories directly,
        while other values are treated as file paths whose parent directory is
        used as the import base.
    :type path: Optional[str]
    :param collect_into: Optional :class:`pyfcstm.diagnostics.DiagnosticSink`
        used to accumulate ``E_IMPORT_*`` diagnostics from this assembly pass.
        When provided in ``collect=True`` mode, all detectable import
        diagnostics are reported on the sink and the assembler continues
        past errors so subsequent issues can also surface. When ``None``
        (the default) a fresh strict sink is created — the first error
        raises :class:`pyfcstm.utils.validate.ModelValidationError`
        carrying the structured diagnostic, preserving backward
        compatibility with ``except SyntaxError:`` handlers.
    :type collect_into: pyfcstm.diagnostics.DiagnosticSink, optional
    :return: A cloned and import-expanded DSL program AST.
    :rtype: dsl_nodes.StateMachineDSLProgram
    :raises pyfcstm.utils.validate.ModelValidationError: If import assembly
        fails in strict mode (default) due to missing files, circular
        imports, alias conflicts, or mapping / imported-definition errors.
        Subclasses :class:`SyntaxError` for back-compat.
    """

    sink = collect_into if collect_into is not None else DiagnosticSink(collect=False)

    effective_path, import_base_dir, entry_file_path = _resolve_path_context(path)
    program = _clone_ast_node(dnode)
    _mark_ast_source_metadata(program, entry_file_path)
    _assemble_program(
        program=program,
        import_base_dir=import_base_dir,
        import_stack=[entry_file_path] if entry_file_path is not None else [],
        sink=sink,
    )
    return program


def _resolve_path_context(path: Optional[str]) -> Tuple[str, str, Optional[str]]:
    effective_path = path
    if effective_path is None:
        effective_path = os.getcwd()

    normalized_path = os.path.abspath(os.fspath(effective_path))
    if os.path.isdir(normalized_path):
        return normalized_path, normalized_path, None
    else:
        return normalized_path, os.path.dirname(normalized_path), normalized_path


def _clone_ast_node(node):
    """Deep-copy an AST value while preserving importer-private metadata.

    Lists, tuples and dicts are rebuilt (dict keys are cloned as well) and
    dataclass nodes are reconstructed field by field through their own class.
    The ``INIT_STATE``, ``EXIT_STATE`` and ``ALL`` sentinels are returned as the
    same object so identity checks against them keep working, and any other
    value (strings, numbers, ``None``) is returned as is.

    Beyond the dataclass fields, three kinds of private state are carried over to
    the clone so it behaves like the original for every later reader:

    * ``_source_path``, ``_source_text`` and ``_source_declarations`` when the
      original has them;
    * the trusted generated combo-transition marker on a
      :class:`pyfcstm.dsl.node.TransitionDefinition` that carries valid metadata;
    * the generated combo pseudo-node marker on those children of a
      :class:`pyfcstm.dsl.node.StateDefinition` or
      :class:`pyfcstm.dsl.node.RegionDefinition` that are trusted pseudo nodes of
      the original owner, re-bound to the cloned owner.

    :param node: AST node, container of AST nodes, sentinel or plain value.
    :type node: object
    :return: A structurally equal copy that shares no mutable AST node with
        ``node``.
    :rtype: object

    Example::

        >>> from pyfcstm.dsl import parse_with_grammar_entry
        >>> from pyfcstm.model.imports import _clone_ast_node
        >>> program = parse_with_grammar_entry('state Root;', entry_name='state_machine_dsl')
        >>> copied = _clone_ast_node(program.root_state)
        >>> copied is program.root_state, copied.name
        (False, 'Root')
    """
    if node is dsl_nodes.INIT_STATE:
        return dsl_nodes.INIT_STATE
    elif node is dsl_nodes.EXIT_STATE:
        return dsl_nodes.EXIT_STATE
    elif node is dsl_nodes.ALL:
        return dsl_nodes.ALL
    elif isinstance(node, list):
        return [_clone_ast_node(item) for item in node]
    elif isinstance(node, tuple):
        return tuple(_clone_ast_node(item) for item in node)
    elif isinstance(node, dict):
        return {
            _clone_ast_node(key): _clone_ast_node(value) for key, value in node.items()
        }
    elif is_dataclass(node):
        values = {
            field.name: _clone_ast_node(getattr(node, field.name))
            for field in fields(node)
        }
        cloned = node.__class__(**values)
        # The scalar pair travels with the clone: it is what inspect and the
        # diagram viewer read, and what the document map is later collected from,
        # so a clone without it would be a node with no source for every reader.
        for attribute in ("_source_path", "_source_text", "_source_declarations"):
            if hasattr(node, attribute):
                setattr(cloned, attribute, _clone_ast_node(getattr(node, attribute)))
        if isinstance(node, dsl_nodes.TransitionDefinition):
            metadata = _get_trusted_generated_combo_transition_metadata(node)
            if metadata is not None:
                _mark_generated_combo_transition_node(cloned, metadata)
        if isinstance(node, (dsl_nodes.StateDefinition, dsl_nodes.RegionDefinition)):
            _mark_generated_combo_pseudo_nodes(
                cloned,
                (
                    child
                    for original, child in zip(node.substates, cloned.substates)
                    if _is_trusted_generated_combo_pseudo_node(original, node)
                ),
            )
        return cloned
    else:
        return node


def _mark_ast_source_metadata(
    node: object, source_path: Optional[str], source_text: Optional[str] = None
) -> None:
    """Attach private source metadata to an AST subtree.

    AST nodes intentionally keep source metadata out of their dataclass fields
    and canonical DSL representation. The importer nevertheless needs to carry
    the originating file through cloning and recursive import assembly.

    Two scalars are set: ``_source_path`` and ``_source_text``, naming the one
    file a node came from.  Inspect and the diagram viewer read them directly, and
    they are also the only input to the path-keyed document map BMC provenance
    slices spans out of -- ``_attach_model_source_metadata`` walks the assembled
    AST and collects one map entry per distinct scalar pair it finds, which is how
    an imported model ends up with an entry for every file it drew a constraint
    from.  Annotating a node here is therefore what puts its file into that map;
    nothing needs to carry a map on the AST as well.

    Two functions used to walk this tree, one per mechanism. They are one function
    now: walking twice cost a second traversal and left room for a change to one
    walker that the other never got.

    :param node: AST object or nested AST container.
    :type node: object
    :param source_path: Absolute originating file path, or ``None``.
    :type source_path: Optional[str]
    :param source_text: Complete source snapshot for this file, or ``None`` when
        only a path is known.
    :type source_text: Optional[str], optional
    :return: ``None``.
    :rtype: None
    """
    if isinstance(node, list):
        for item in node:
            _mark_ast_source_metadata(item, source_path, source_text)
        return
    if isinstance(node, tuple):
        for item in node:
            _mark_ast_source_metadata(item, source_path, source_text)
        return
    if isinstance(node, dict):
        for key, value in node.items():
            _mark_ast_source_metadata(key, source_path, source_text)
            _mark_ast_source_metadata(value, source_path, source_text)
        return
    if not isinstance(node, dsl_nodes.ASTNode):
        return
    if source_path is not None:
        setattr(node, "_source_path", source_path)
    if source_text is not None:
        setattr(node, "_source_text", source_text)
    for item in fields(node):
        _mark_ast_source_metadata(getattr(node, item.name), source_path, source_text)


def _assemble_program(
    program: dsl_nodes.StateMachineDSLProgram,
    import_base_dir: str,
    import_stack: List[str],
    sink: DiagnosticSink,
) -> None:
    """Expand every ``import`` statement of one parsed program in place.

    The program's own region structure is validated first; when that reports an
    error that prevents safe namespace construction, assembly stops there and
    the program is left untouched.  Otherwise each variable definition that has
    no ``_source_declarations`` yet gets one recording a clone of the declaration
    as written, and :func:`_assemble_state` is run on the root state, which
    merges imported programs into the tree and mutates ``program`` (its root
    state, and its definitions through merging) in place.

    After expansion the region structure is validated once more, because an
    import can place a parallel descendant under a history owner.  That second
    pass is skipped if an ``E_REGION_STRUCTURE`` or ``E_DUPLICATE_REGION``
    diagnostic is already on the sink, so earlier errors are not repeated.

    :param program: Parsed program to expand; mutated in place.
    :type program: pyfcstm.dsl.node.StateMachineDSLProgram
    :param import_base_dir: Directory against which relative import paths of this
        program are resolved.
    :type import_base_dir: str
    :param import_stack: Absolute paths of the files currently being assembled,
        outermost first; used for circular-import detection.
    :type import_stack: List[str]
    :param sink: Diagnostic sink that receives every problem found.
    :type sink: pyfcstm.diagnostics.sink.DiagnosticSink
    :return: ``None``.
    :rtype: None
    :raises pyfcstm.utils.validate.ModelValidationError: If the sink is in strict
        mode and any diagnostic is emitted.
    """
    if program.root_state is not None and validate_region_structure(program.root_state, sink):
        return
    if program.root_state is None:  # pragma: no cover
        # Defensive: grammar always emits at least one ``state X { ... }``
        # block, so a parsed program always has a non-None root_state.
        # Reaching here means a caller constructed a degenerate AST
        # directly via ``dsl_nodes.StateMachineDSLProgram(...)``; emit
        # the explicit diagnostic and skip rather than crashing.
        entry_source = import_stack[0] if import_stack else "<entry>"
        _emit_import_diag(
            sink,
            "E_IMPORT_NOT_FOUND",
            "State machine DSL program does not contain a root state.",
            source_path=entry_source,
            alias="",
            host_state_path="",
            reason="no_root_state",
        )
        # In collect mode we cannot proceed without a root state — the
        # rest of the assembly assumes ``program.root_state`` is set.
        return

    host_explicit_def_names = {item.name for item in program.definitions}
    for definition in program.definitions:
        if not hasattr(definition, "_source_declarations"):
            definition._source_declarations = (
                {
                    "declaration": _clone_ast_node(definition),
                    "bindings": (),
                },
            )

    _assemble_state(
        node=program.root_state,
        current_state_path=(program.root_state.name,),
        import_base_dir=import_base_dir,
        import_stack=import_stack,
        host_program=program,
        host_explicit_def_names=host_explicit_def_names,
        sink=sink,
    )
    # Import expansion can introduce a parallel descendant below a history
    # owner. Validate that complete subtree without repeating earlier errors.
    if not any(item.code in {"E_REGION_STRUCTURE", "E_DUPLICATE_REGION"}
               for item in sink.diagnostics):
        validate_region_structure(program.root_state, sink)


def _assemble_state(
    node: dsl_nodes.StateDefinition,
    current_state_path: Tuple[str, ...],
    import_base_dir: str,
    import_stack: List[str],
    host_program: dsl_nodes.StateMachineDSLProgram,
    host_explicit_def_names,
    sink: DiagnosticSink,
) -> None:
    """Expand the imports declared on one state, then recurse into its children.

    For each ``import`` of ``node`` (in declaration order) the alias is checked
    against the names already occupied by child states and regions and earlier
    aliases (``E_IMPORT_ALIAS_CONFLICT``), the file is resolved, checked for a
    cycle against ``import_stack``, loaded and recursively assembled, its
    read-only variables are checked for writes, and its variable and event
    mappings are applied and its definitions merged into ``host_program``.
    The imported root state is then renamed to the alias, absolute event and
    reference paths inside it are rebased under the instance path, and it is
    collected for insertion.  An import that fails any step is skipped and the
    next one is tried; in collect mode its diagnostics stay on the sink.

    After the loop ``node.imports`` is cleared (for a
    :class:`pyfcstm.dsl.node.StateDefinition`), every child state and region is
    assembled recursively, and finally the imported roots are prepended to
    ``node.substates``, ahead of the existing ones.  ``node`` and
    ``host_program`` are mutated in place.

    :param node: State or region being processed.
    :type node: Union[pyfcstm.dsl.node.StateDefinition, pyfcstm.dsl.node.RegionDefinition]
    :param current_state_path: Names from the host root state down to ``node``;
        used for diagnostics and for rebasing imported paths.
    :type current_state_path: Tuple[str, ...]
    :param import_base_dir: Directory against which relative import paths of
        this file are resolved.
    :type import_base_dir: str
    :param import_stack: Absolute paths of the files currently being assembled,
        outermost first.
    :type import_stack: List[str]
    :param host_program: Program that receives merged definitions and events.
    :type host_program: pyfcstm.dsl.node.StateMachineDSLProgram
    :param host_explicit_def_names: Names of the variables that the host
        program declared itself, before any import was merged.
    :type host_explicit_def_names: Set[str]
    :param sink: Diagnostic sink that receives every problem found.
    :type sink: pyfcstm.diagnostics.sink.DiagnosticSink
    :return: ``None``.
    :rtype: None
    :raises pyfcstm.utils.validate.ModelValidationError: If the sink is in strict
        mode and any diagnostic is emitted.
    """
    occupied_names = []
    for subnode in ast_namespace_children(node):
        if subnode.name not in occupied_names:
            occupied_names.append(subnode.name)

    imported_substates = []
    for import_item in getattr(node, "imports", ()):
        if import_item.alias in occupied_names:
            _emit_import_diag(
                sink,
                "E_IMPORT_ALIAS_CONFLICT",
                f"Import alias conflict in state {'.'.join(current_state_path)!r}: "
                f"alias {import_item.alias!r} conflicts with an existing child state.",
                alias=import_item.alias,
                host_state_path=".".join(current_state_path),
                conflicting_kind="existing_substate",
            )
            # Skip this import in collect mode — keep ``occupied_names``
            # untouched so subsequent alias collisions still surface.
            continue
        occupied_names.append(import_item.alias)

        resolved_file = _resolve_import_file(
            source_path=import_item.source_path,
            import_base_dir=import_base_dir,
            owner_state_path=current_state_path,
            alias=import_item.alias,
            sink=sink,
        )
        if resolved_file is None:
            # File-not-found in collect mode — skip this import.
            continue

        cycle_index = _find_cycle_index(import_stack, resolved_file)
        if cycle_index is not None:
            chain = [*import_stack[cycle_index:], resolved_file]
            _emit_import_diag(
                sink,
                "E_IMPORT_CIRCULAR",
                "Circular import detected: %s" % " -> ".join(map(repr, chain)),
                source_path=import_item.source_path,
                alias=import_item.alias,
                host_state_path=".".join(current_state_path),
                cycle_chain=list(chain),
            )
            # Skip the cyclic import in collect mode.
            continue

        imported_program = _load_imported_program(
            file_path=resolved_file,
            import_item=import_item,
            owner_state_path=current_state_path,
            sink=sink,
        )
        if imported_program is None:
            # Read/parse/no-root-state in collect mode — skip merge.
            continue

        diagnostic_count = len(sink.diagnostics)
        _assemble_program(
            program=imported_program,
            import_base_dir=os.path.dirname(resolved_file),
            import_stack=[*import_stack, resolved_file],
            sink=sink,
        )
        readonly = {
            definition.name: definition.role
            for definition in imported_program.definitions
            if definition.role in (VariableRole.INPUT, VariableRole.PARAM)
        }
        _validate_imported_readonly_writes(imported_program.root_state, readonly, sink)
        if len(sink.diagnostics) != diagnostic_count:
            continue
        # The mapping helpers (def / event) are sink-aware: in strict
        # mode (``DiagnosticSink(collect=False)``) the first emit raises
        # :class:`ModelValidationError`; in collect mode the diagnostics
        # accumulate on the sink and each helper continues past
        # individual errors via explicit ``return``/``continue`` paths
        # (see ``_resolve_import_event_target_path`` and
        # ``_ensure_state_path_exists`` for the sentinel-return form).
        # Only the ``ModelValidationError`` branch remains below as a
        # belt-and-braces guard; the previous AttributeError /
        # TypeError / KeyError / IndexError safety net was removed by
        # I1 (PR #116 re-review) once every helper became sink-aware.
        try:
            _apply_import_def_mappings(
                program=imported_program,
                import_item=import_item,
                owner_state_path=current_state_path,
                sink=sink,
            )
            if len(sink.diagnostics) != diagnostic_count:
                continue
            if not _merge_imported_definitions(
                host_program=host_program,
                imported_program=imported_program,
                host_explicit_def_names=host_explicit_def_names,
                import_item=import_item,
                owner_state_path=current_state_path,
                sink=sink,
            ):
                continue

            imported_root = imported_program.root_state
            _rebase_active_queries(
                imported_program, imported_root.name,
                (*current_state_path, import_item.alias),
            )
            event_mappings = _resolve_import_event_mappings(
                program=imported_program,
                import_item=import_item,
                owner_state_path=current_state_path,
                sink=sink,
            )
            imported_root.name = import_item.alias
            imported_root.extra_name = (
                import_item.extra_name or imported_root.extra_name
            )
            preserved_event_paths = _apply_import_event_mappings(
                program=imported_program,
                host_program=host_program,
                import_item=import_item,
                owner_state_path=current_state_path,
                resolved_event_mappings=event_mappings,
                sink=sink,
            )
            _rewrite_absolute_paths_for_imported_root(
                node=imported_root,
                instance_prefix=(*current_state_path[1:], import_item.alias),
                preserved_absolute_event_paths=preserved_event_paths,
            )
            imported_substates.append(imported_root)
        except ModelValidationError as err:
            # Strict mode: should not reach here normally because the
            # helpers raise straight through; keep the re-raise as a
            # belt-and-braces guard against future helper changes.
            if not sink.collect:
                raise
            # Collect mode: forward any straggler diagnostics that
            # somehow escaped the helper's own sink emit (shouldn't
            # happen post C-E, but harmless if it does) and skip this
            # import to avoid further corruption.
            for diag in err.diagnostics:  # pragma: no cover
                # Defensive: every mapping helper is sink-aware post
                # C-E, so this loop is dead under normal flow. Kept as
                # a belt-and-braces forward path.
                sink.emit(diag)
            continue  # pragma: no cover
        # I1 (PR #116 re-review): the structural safety net previously
        # caught AttributeError/KeyError/TypeError/IndexError to absorb
        # follow-up exceptions from helpers that had emitted a
        # diagnostic but kept operating on inconsistent state. Each
        # such helper now returns an explicit safe fallback after
        # emit (see ``_resolve_import_event_target_path`` /
        # ``_ensure_state_path_exists``) so the safety net is removed
        # — letting any remaining structural exception escape, where
        # it will surface as a real bug instead of being silently
        # swallowed.

    if isinstance(node, dsl_nodes.StateDefinition):
        node.imports = []

    for subnode in ast_namespace_children(node):
        _assemble_state(
            node=subnode,
            current_state_path=(*current_state_path, subnode.name),
            import_base_dir=import_base_dir,
            import_stack=import_stack,
            host_program=host_program,
            host_explicit_def_names=host_explicit_def_names,
            sink=sink,
        )

    node.substates = [*imported_substates, *node.substates]


def _resolve_import_file(
    source_path: str,
    import_base_dir: str,
    owner_state_path: Tuple[str, ...],
    alias: str,
    sink: DiagnosticSink,
) -> Optional[str]:
    if os.path.isabs(source_path):
        resolved_file = os.path.abspath(os.fspath(source_path))
    else:
        resolved_file = os.path.abspath(
            os.path.join(import_base_dir, os.fspath(source_path))
        )

    if not os.path.isfile(resolved_file):
        _emit_import_diag(
            sink,
            "E_IMPORT_NOT_FOUND",
            f"Import source file not found for import {source_path!r} as {alias!r} "
            f"in state {'.'.join(owner_state_path)!r}: {resolved_file!r}.",
            source_path=source_path,
            alias=alias,
            host_state_path=".".join(owner_state_path),
            reason="file_not_found",
        )
        return None

    return resolved_file


def _find_cycle_index(import_stack: List[str], file_path: str) -> Optional[int]:
    file_key = os.path.normcase(os.path.abspath(file_path))
    for index, item in enumerate(import_stack):
        if os.path.normcase(os.path.abspath(item)) == file_key:
            return index
    return None


def _load_imported_program(
    file_path: str,
    import_item: dsl_nodes.ImportStatement,
    owner_state_path: Tuple[str, ...],
    sink: DiagnosticSink,
) -> Optional[dsl_nodes.StateMachineDSLProgram]:
    try:
        with open(file_path, "rb") as f:
            content = auto_decode(f.read())
    except OSError as err:
        _emit_import_diag(
            sink,
            "E_IMPORT_NOT_FOUND",
            f"Failed to read imported file {file_path!r} for import "
            f"{import_item.source_path!r} as {import_item.alias!r} in state "
            f"{'.'.join(owner_state_path)!r}: {err}",
            source_path=import_item.source_path,
            alias=import_item.alias,
            host_state_path=".".join(owner_state_path),
            reason="read_error",
        )
        return None
    except UnicodeDecodeError as err:
        # auto_decode raises UnicodeDecodeError when an imported file exists
        # but cannot be decoded by any supported FCSTM source encoding.
        _emit_import_diag(
            sink,
            "E_IMPORT_NOT_FOUND",
            f"Failed to decode imported file {file_path!r} for import "
            f"{import_item.source_path!r} as {import_item.alias!r} in state "
            f"{'.'.join(owner_state_path)!r}: {err}",
            source_path=import_item.source_path,
            alias=import_item.alias,
            host_state_path=".".join(owner_state_path),
            reason="read_error",
        )
        return None

    try:
        program = parse_state_machine_dsl(content)
    except GrammarParseError as err:
        _emit_import_diag(
            sink,
            "E_IMPORT_NOT_FOUND",
            f"Failed to parse imported file {file_path!r} for import "
            f"{import_item.source_path!r} as {import_item.alias!r} in state "
            f"{'.'.join(owner_state_path)!r}: {err}",
            source_path=import_item.source_path,
            alias=import_item.alias,
            host_state_path=".".join(owner_state_path),
            reason="parse_error",
        )
        return None

    _mark_ast_source_metadata(program, os.path.abspath(file_path), content)

    # Reuse declaration validation before a host default can replace an invalid
    # imported initializer. Import lazily because model construction uses this
    # assembler after the model module has finished loading.
    from .expr import parse_expr_node_to_expr
    from .model import VarDefine

    declaration_sink = DiagnosticSink(collect=True)
    seen_definitions = {}
    for definition in program.definitions:
        if definition.name in seen_definitions:
            declaration_sink.emit(
                ModelDiagnostic(
                    code="E_DUPLICATE_VAR",
                    severity="error",
                    message=f"Duplicated variable definition - {definition.name!r}.",
                    span=definition._span,
                    refs={
                        "var_name": definition.name,
                        "previous_span": seen_definitions[definition.name]._span,
                    },
                )
            )
            continue
        seen_definitions[definition.name] = definition
        VarDefine(
            name=definition.name,
            type=definition.type,
            init=parse_expr_node_to_expr(definition.expr)
            if definition.expr is not None
            else None,
            role=definition.role,
            _span=definition._span,
            _validation_sink=declaration_sink,
        )
    for diagnostic in declaration_sink.diagnostics:
        diagnostic.refs["source_path"] = os.path.abspath(file_path)
        sink.emit(diagnostic)
    if declaration_sink.has_errors():
        return None

    if program.root_state is None:  # pragma: no cover
        # Defensive: the grammar entry ``state_machine_dsl`` requires
        # at least one ``state X { ... }`` block, so any file that
        # parses successfully has a non-None root_state. A future
        # parser change that relaxes this would surface here cleanly
        # instead of crashing the merger.
        _emit_import_diag(
            sink,
            "E_IMPORT_NOT_FOUND",
            f"Imported file {file_path!r} for import {import_item.source_path!r} "
            f"as {import_item.alias!r} does not contain a root state.",
            source_path=import_item.source_path,
            alias=import_item.alias,
            host_state_path=".".join(owner_state_path),
            reason="no_root_state",
        )
        return None

    return program


def _validate_imported_readonly_writes(node, readonly, sink: DiagnosticSink) -> None:
    """Reject source writes before a binding can replace the declaration role."""
    if isinstance(node, dsl_nodes.OperationAssignment):
        if node.name in readonly:
            sink.emit(
                ModelDiagnostic(
                    code="E_INPUT_WRITE"
                    if readonly[node.name] is VariableRole.INPUT
                    else "E_PARAM_WRITE",
                    severity="error",
                    message=f"Model operations cannot write input {node.name!r}.",
                    span=node._span,
                    refs={"var_name": node.name, "source_path": node._source_path},
                )
            )
    elif isinstance(node, dsl_nodes.ASTNode):
        for item in fields(node):
            _validate_imported_readonly_writes(getattr(node, item.name), readonly, sink)
    elif isinstance(node, list):
        for item in node:
            _validate_imported_readonly_writes(item, readonly, sink)


def _rebase_active_queries(node, root_name, instance_path, seen=None):
    """Rewrite ``ActiveStateQuery`` paths of an imported program to instance paths.

    Walks ``node`` (AST nodes via their dataclass fields, and lists) and edits
    each :class:`pyfcstm.dsl.node.ActiveStateQuery` in place.  A path that starts
    with ``/`` has the slash dropped and is prefixed by ``instance_path``; a
    path whose first segment equals ``root_name`` has that segment replaced by
    ``instance_path``.  Any other path is left unchanged.  Nested imports are
    already part of the tree when this runs, so they are covered as well.  Each
    query object is
    rewritten at most once, tracked by ``id`` in ``seen``, so a query reachable
    along several routes is not prefixed twice.  Tuples and dicts are not
    descended into.

    :param node: AST node, list, or other value to scan.
    :type node: object
    :param root_name: Name of the imported root state before it is renamed to the
        import alias.
    :type root_name: str
    :param instance_path: Host-side path of the imported instance, starting at
        the host root state and ending with the import alias.
    :type instance_path: Tuple[str, ...]
    :param seen: Ids of queries already rewritten; a fresh set is created when
        ``None``, defaults to ``None``.
    :type seen: Optional[Set[int]], optional
    :return: ``None``.
    :rtype: None
    """
    if seen is None:
        seen = set()
    if isinstance(node, dsl_nodes.ActiveStateQuery):
        if id(node) in seen:
            return
        seen.add(id(node))
        parts = tuple(node.path.split('.'))
        if node.path.startswith('/'):
            node.path = '.'.join((*instance_path, *node.path[1:].split('.')))
        elif parts[0] == root_name:
            node.path = '.'.join((*instance_path, *parts[1:]))
    elif isinstance(node, dsl_nodes.ASTNode):
        for item in fields(node):
            _rebase_active_queries(getattr(node, item.name), root_name, instance_path, seen)
    elif isinstance(node, list):
        for item in node:
            _rebase_active_queries(item, root_name, instance_path, seen)


def _rewrite_absolute_paths_for_imported_root(
    node: dsl_nodes.StateDefinition,
    instance_prefix: Tuple[str, ...],
    preserved_absolute_event_paths: Optional[set] = None,
) -> None:
    """Prefix absolute event and reference paths in an imported subtree.

    An absolute path inside an imported module is rooted at the module's own
    root state.  Once the module is mounted under the alias, such a path must be
    prefixed with ``instance_prefix`` to keep pointing into the same instance.
    This walks ``node`` and every state and region below it and edits, in place:

    * absolute event ids of transitions and forced transitions, and of the event
      terms of combo triggers, unless the id's path is in
      ``preserved_absolute_event_paths``;
    * absolute ``ref`` targets of ``enter``, ``during``, ``exit`` and
      ``during`` aspect actions.  These are always prefixed; the preserved set
      does not apply to them.

    Relative paths are not touched.  Event paths that an event mapping already
    redirected to a host event are expected in the preserved set, so the host
    path is not prefixed a second time.

    :param node: Root of the imported subtree.
    :type node: pyfcstm.dsl.node.StateDefinition
    :param instance_prefix: Host-side path segments to prepend, excluding the
        host root state name.
    :type instance_prefix: Tuple[str, ...]
    :param preserved_absolute_event_paths: Absolute event paths, without the
        leading slash, that must stay as they are, defaults to ``None``
        (nothing preserved).
    :type preserved_absolute_event_paths: Optional[Set[Tuple[str, ...]]], optional
    :return: ``None``.
    :rtype: None
    """
    preserved_absolute_event_paths = set(preserved_absolute_event_paths or set())
    for transition in node.transitions:
        if (
            transition.event_id is not None
            and transition.event_id.is_absolute
            and tuple(transition.event_id.path) not in preserved_absolute_event_paths
        ):
            transition.event_id.path = [*instance_prefix, *transition.event_id.path]
        combo_trigger = getattr(transition, "combo_trigger", None)
        if combo_trigger is not None:
            for term in combo_trigger.terms:
                if (
                    isinstance(term, dsl_nodes.ComboEventTerm)
                    and term.event_id.is_absolute
                    and tuple(term.event_id.path) not in preserved_absolute_event_paths
                ):
                    term.event_id.path = [*instance_prefix, *term.event_id.path]

    for transition in node.force_transitions:
        if (
            transition.event_id is not None
            and transition.event_id.is_absolute
            and tuple(transition.event_id.path) not in preserved_absolute_event_paths
        ):
            transition.event_id.path = [*instance_prefix, *transition.event_id.path]

    for enter_item in getattr(node, "enters", ()):
        if (
            isinstance(enter_item, dsl_nodes.EnterRefFunction)
            and enter_item.ref.is_absolute
        ):
            enter_item.ref.path = [*instance_prefix, *enter_item.ref.path]

    for during_item in getattr(node, "durings", ()):
        if (
            isinstance(during_item, dsl_nodes.DuringRefFunction)
            and during_item.ref.is_absolute
        ):
            during_item.ref.path = [*instance_prefix, *during_item.ref.path]

    for exit_item in getattr(node, "exits", ()):
        if (
            isinstance(exit_item, dsl_nodes.ExitRefFunction)
            and exit_item.ref.is_absolute
        ):
            exit_item.ref.path = [*instance_prefix, *exit_item.ref.path]

    for during_aspect_item in node.during_aspects:
        if (
            isinstance(during_aspect_item, dsl_nodes.DuringAspectRefFunction)
            and during_aspect_item.ref.is_absolute
        ):
            during_aspect_item.ref.path = [
                *instance_prefix,
                *during_aspect_item.ref.path,
            ]

    for subnode in ast_namespace_children(node):
        _rewrite_absolute_paths_for_imported_root(
            node=subnode,
            instance_prefix=instance_prefix,
            preserved_absolute_event_paths=preserved_absolute_event_paths,
        )


def _resolve_import_event_mappings(
    program: dsl_nodes.StateMachineDSLProgram,
    import_item: dsl_nodes.ImportStatement,
    owner_state_path: Tuple[str, ...],
    sink: DiagnosticSink,
) -> Dict[Tuple[str, ...], _ResolvedImportEventMapping]:
    event_mappings = [
        item
        for item in import_item.mappings
        if isinstance(item, dsl_nodes.ImportEventMapping)
    ]
    resolved = {}
    target_to_source = {}
    source_event_docs = _collect_event_docs(
        program.root_state, current_path=(), output={}
    )

    for mapping in event_mappings:
        if not mapping.source_event.is_absolute:
            _emit_import_diag(
                sink,
                "E_IMPORT_MAPPING_INVALID",
                f"Invalid event mapping in import {import_item.alias!r} under state "
                f"{'.'.join(owner_state_path)!r}: source event {mapping.source_event} "
                "must be a module-absolute path.",
                alias=import_item.alias,
                mapping_kind="event",
                host_state_path=".".join(owner_state_path),
                reason="source_not_found",
                detail=str(mapping.source_event),
            )

        source_path = tuple(mapping.source_event.path)
        (
            target_state_path,
            target_event_name,
            target_event_id_path,
        ) = _resolve_import_event_target_path(
            target_event=mapping.target_event,
            owner_state_path=owner_state_path,
            alias=import_item.alias,
            sink=sink,
        )
        if source_path in resolved:
            _emit_import_diag(
                sink,
                "E_IMPORT_DUPLICATE_MAPPING",
                f"Event mapping conflict: source event "
                f"{_format_event_path(source_path, is_absolute=True)!r} appears "
                f"multiple times in import {import_item.alias!r}.",
                alias=import_item.alias,
                mapping_kind="event",
                duplicated_name=_format_event_path(source_path, is_absolute=True),
                direction="source_duplicated",
                host_state_path=".".join(owner_state_path),
            )
        target_key = (*target_state_path, target_event_name)
        if (
            target_key in target_to_source
            and target_to_source[target_key] != source_path
        ):
            _emit_import_diag(
                sink,
                "E_IMPORT_DUPLICATE_MAPPING",
                f"Event mapping conflict: import {import_item.alias!r} maps multiple "
                f"module events to the same host event "
                f"{_format_event_path(target_key, is_absolute=True)!r}.",
                alias=import_item.alias,
                mapping_kind="event",
                duplicated_name=_format_event_path(target_key, is_absolute=True),
                direction="target_duplicated",
                host_state_path=".".join(owner_state_path),
            )

        resolved[source_path] = _ResolvedImportEventMapping(
            source_path=source_path,
            target_state_path=target_state_path,
            target_event_name=target_event_name,
            target_event_id_path=target_event_id_path,
            extra_name=mapping.extra_name,
            source_doc=_lookup_source_event_doc(source_path, source_event_docs),
        )
        target_to_source[target_key] = source_path

    return resolved


def _resolve_import_event_target_path(
    target_event: dsl_nodes.ChainID,
    owner_state_path: Tuple[str, ...],
    alias: str,
    sink: DiagnosticSink,
) -> Tuple[Tuple[str, ...], str, Tuple[str, ...]]:
    # I1 explicit fallback (PR #116 re-review): if the target path is
    # empty we emit the schema diagnostic and return a safe sentinel
    # tuple instead of fall-throughing to ``path[-1]`` (which would
    # ``IndexError`` and rely on the outer safety net to swallow it).
    # The sentinel ``('', '', ())`` is intentionally unparseable as a
    # real event, so downstream consumers can detect-and-skip without
    # confusing it with valid state machine data.
    if target_event.is_absolute:
        if len(target_event.path) < 1:  # pragma: no cover
            # Defensive: the ``event_path`` grammar production
            # requires at least one identifier, so ``ChainID.path``
            # is never empty on a parsed AST. Emit the schema
            # diagnostic and return a sentinel for future stub-driven
            # callers.
            _emit_import_diag(
                sink,
                "E_IMPORT_MAPPING_INVALID",
                "Invalid empty absolute target event path.",
                alias=alias,
                mapping_kind="event",
                host_state_path=".".join(owner_state_path),
                reason="empty_path",
                detail="absolute",
            )
            return ((), "", ())
        target_state_path = tuple((owner_state_path[0], *target_event.path[:-1]))
        return (
            target_state_path,
            target_event.path[-1],
            tuple(target_event.path),
        )
    else:
        if len(target_event.path) < 1:  # pragma: no cover
            # Same reason as the absolute branch above — grammar never
            # produces an empty ``event_path``.
            _emit_import_diag(
                sink,
                "E_IMPORT_MAPPING_INVALID",
                "Invalid empty relative target event path.",
                alias=alias,
                mapping_kind="event",
                host_state_path=".".join(owner_state_path),
                reason="empty_path",
                detail="relative",
            )
            return ((), "", ())
        target_state_path = tuple((*owner_state_path, *target_event.path[:-1]))
        target_event_name = target_event.path[-1]
        target_event_id_path = tuple((*owner_state_path[1:], *target_event.path))
        return target_state_path, target_event_name, target_event_id_path


def _apply_import_event_mappings(
    program: dsl_nodes.StateMachineDSLProgram,
    host_program: dsl_nodes.StateMachineDSLProgram,
    import_item: dsl_nodes.ImportStatement,
    owner_state_path: Tuple[str, ...],
    resolved_event_mappings: Dict[Tuple[str, ...], _ResolvedImportEventMapping],
    sink: DiagnosticSink,
) -> set:
    source_event_names = {}
    _collect_event_extra_names(
        program.root_state, current_path=(), output=source_event_names
    )
    pending_registrations = []
    _rewrite_imported_state_event_paths(
        node=program.root_state,
        current_path=(),
        source_event_names=source_event_names,
        resolved_event_mappings=resolved_event_mappings,
        pending_registrations=pending_registrations,
    )
    _prune_mapped_source_event_definitions(
        node=program.root_state,
        current_path=(),
        resolved_event_mappings=resolved_event_mappings,
    )
    _validate_pending_event_registrations(
        registrations=pending_registrations,
        import_item=import_item,
        owner_state_path=owner_state_path,
        sink=sink,
    )
    _synthesize_host_events_for_import(
        host_root=host_program.root_state,
        registrations=pending_registrations,
        owner_state_path=owner_state_path,
        sink=sink,
    )
    _aggregate_declared_import_event_docs(
        host_root=host_program.root_state,
        mappings=resolved_event_mappings,
        pending_targets={
            (*item.target_state_path, item.target_event_name)
            for item in pending_registrations
        },
        import_item=import_item,
        owner_state_path=owner_state_path,
        sink=sink,
    )
    return {
        tuple(item.target_state_path[1:]) + (item.target_event_name,)
        for item in pending_registrations
    }


def _aggregate_declared_import_event_docs(
    host_root: dsl_nodes.StateDefinition,
    mappings: Dict[Tuple[str, ...], _ResolvedImportEventMapping],
    pending_targets: Set[Tuple[str, ...]],
    import_item: dsl_nodes.ImportStatement,
    owner_state_path: Tuple[str, ...],
    sink: DiagnosticSink,
) -> None:
    """Merge source-event docs into host events that a mapping only declares.

    A mapping whose target event is already in ``pending_targets`` is handled by
    the registration path, which creates or updates the host event itself, so it
    is skipped here.  For every other mapping (one whose source event is never
    used by a transition of the imported module) the host state owning the
    target is located with :func:`_ensure_state_path_exists`, and if that state
    already declares an event with the target name, the event's ``doc`` becomes
    the :func:`pyfcstm.utils.doc.aggregate_documentation` of its current doc and
    the mapping's source doc.  No event is created: when the host state has no
    such event, nothing changes.  Host events are mutated in place.

    :param host_root: Root state of the host program.
    :type host_root: pyfcstm.dsl.node.StateDefinition
    :param mappings: Resolved event mappings of the import, keyed by source path.
    :type mappings: Dict[Tuple[str, ...], _ResolvedImportEventMapping]
    :param pending_targets: Target keys, as host state path plus event name, that
        pending registrations already cover.
    :type pending_targets: Set[Tuple[str, ...]]
    :param import_item: Import statement being processed; its alias is used in
        diagnostics.
    :type import_item: pyfcstm.dsl.node.ImportStatement
    :param owner_state_path: Path of the state that declares the import.
    :type owner_state_path: Tuple[str, ...]
    :param sink: Diagnostic sink for an invalid target state path.
    :type sink: pyfcstm.diagnostics.sink.DiagnosticSink
    :return: ``None``.
    :rtype: None
    :raises pyfcstm.utils.validate.ModelValidationError: If the sink is in strict
        mode and the target state path does not exist in the host.
    """
    for mapping in mappings.values():
        if (*mapping.target_state_path, mapping.target_event_name) in pending_targets:
            continue
        owner_state = _ensure_state_path_exists(
            root=host_root,
            state_path=mapping.target_state_path,
            alias=import_item.alias,
            owner_state_path=owner_state_path,
            sink=sink,
        )
        if owner_state is None:
            continue
        for event in owner_state.events:
            if event.name == mapping.target_event_name:
                event.doc = aggregate_documentation((event.doc, mapping.source_doc))
                break


def _collect_event_extra_names(
    node: dsl_nodes.StateDefinition,
    current_path: Tuple[str, ...],
    output: Dict[Tuple[str, ...], Optional[str]],
) -> None:
    """Index the display names (``extra_name``) of source events by lookup key.

    Walks ``node`` and every state and region below it, adding three keys for
    each declared event into ``output``:

    * ``(owner_state_name, event_name)``, kept if the key already exists, so the
      first declaration visited wins;
    * the path of the owner below the module root plus the event name, which is
      the key a relative path resolves to; it overwrites any earlier value;
    * the bare ``(event_name,)``, again first writer wins.

    For events declared directly in the module root the second and third key
    coincide, and the overwrite rule of the second then applies.

    Values may be ``None`` for events declared without a display name.
    ``output`` is mutated in place.

    :param node: State or region to scan.
    :type node: Union[pyfcstm.dsl.node.StateDefinition, pyfcstm.dsl.node.RegionDefinition]
    :param current_path: Names of the ancestors of ``node``, starting at the
        module root; empty for the module root itself.
    :type current_path: Tuple[str, ...]
    :param output: Mapping filled in place.
    :type output: Dict[Tuple[str, ...], Optional[str]]
    :return: ``None``.
    :rtype: None
    """
    current_state_path = tuple((*current_path, node.name))
    for event in node.events:
        output[(node.name, event.name)] = output.get(
            (node.name, event.name), event.extra_name
        )
        output[(*current_state_path[1:], event.name)] = event.extra_name
        output[(event.name,)] = output.get((event.name,), event.extra_name)

    for subnode in ast_namespace_children(node):
        _collect_event_extra_names(subnode, current_state_path, output)


def _collect_event_docs(
    node: dsl_nodes.StateDefinition,
    current_path: Tuple[str, ...],
    output: Dict[Tuple[str, ...], Optional[str]],
) -> Dict[Tuple[str, ...], Optional[str]]:
    """Index source-event documentation under the keys used for display names.

    Walks ``node`` and every state and region below it and, for each declared
    event, stores its ``doc`` under the same three keys as
    :func:`_collect_event_extra_names` (owner name plus event name, owner path
    below the module root plus event name, and the bare event name).  Unlike the
    display-name index, every key accumulates: the stored value is the
    :func:`pyfcstm.utils.doc.aggregate_documentation` of the previous value and
    the new doc, so events sharing a key contribute all their docs, in visiting
    order and without duplicates.

    :param node: State or region to scan.
    :type node: Union[pyfcstm.dsl.node.StateDefinition, pyfcstm.dsl.node.RegionDefinition]
    :param current_path: Names of the ancestors of ``node``, starting at the
        module root; empty for the module root itself.
    :type current_path: Tuple[str, ...]
    :param output: Mapping updated in place.
    :type output: Dict[Tuple[str, ...], Optional[str]]
    :return: ``output`` itself.
    :rtype: Dict[Tuple[str, ...], Optional[str]]
    """
    current_state_path = tuple((*current_path, node.name))
    for event in node.events:
        keys = (
            (node.name, event.name),
            (*current_state_path[1:], event.name),
            (event.name,),
        )
        for key in keys:
            output[key] = aggregate_documentation((output.get(key), event.doc))

    for subnode in ast_namespace_children(node):
        _collect_event_docs(subnode, current_state_path, output)
    return output


def _lookup_source_event_doc(
    source_path: Tuple[str, ...],
    source_event_docs: Dict[Tuple[str, ...], Optional[str]],
) -> Optional[str]:
    return source_event_docs.get(source_path)


def _rewrite_imported_state_event_paths(
    node: dsl_nodes.StateDefinition,
    current_path: Tuple[str, ...],
    source_event_names: Dict[Tuple[str, ...], Optional[str]],
    resolved_event_mappings: Dict[Tuple[str, ...], _ResolvedImportEventMapping],
    pending_registrations: List[_PendingEventRegistration],
) -> None:
    """Redirect mapped event references of an imported subtree to host events.

    Walks ``node`` and every state and region below it.  For the event id of each
    transition and forced transition, and for each event term of each combo
    trigger, the source path is computed (an absolute id as is, a relative id
    prefixed by the scope of the declaring state, and a local-scope combo event
    term additionally gets its source state name inserted).  If that source
    path has an
    entry in ``resolved_event_mappings``, the id is rewritten in place to the
    absolute host event path of the mapping, and a
    :class:`_PendingEventRegistration` is appended to ``pending_registrations``
    so the host event can be created or updated later.  Unmapped ids are not
    touched; absolute ones stay rooted at the imported module until
    :func:`_rewrite_absolute_paths_for_imported_root` rebases them.

    :param node: State or region to rewrite.
    :type node: Union[pyfcstm.dsl.node.StateDefinition, pyfcstm.dsl.node.RegionDefinition]
    :param current_path: Names of the ancestors of ``node``, starting at the
        module root; empty for the module root itself.
    :type current_path: Tuple[str, ...]
    :param source_event_names: Display-name index built by
        :func:`_collect_event_extra_names`.
    :type source_event_names: Dict[Tuple[str, ...], Optional[str]]
    :param resolved_event_mappings: Resolved event mappings keyed by source path.
    :type resolved_event_mappings: Dict[Tuple[str, ...], _ResolvedImportEventMapping]
    :param pending_registrations: Registrations list extended in place, one entry
        per rewritten event reference.
    :type pending_registrations: List[_PendingEventRegistration]
    :return: ``None``.
    :rtype: None
    """
    current_state_path = tuple((*current_path, node.name))
    current_scope_path = current_state_path[1:]

    for transition in node.transitions:
        _rewrite_transition_event_id(
            transition=transition,
            current_scope_path=current_scope_path,
            source_event_names=source_event_names,
            resolved_event_mappings=resolved_event_mappings,
            pending_registrations=pending_registrations,
        )
        _rewrite_combo_transition_event_ids(
            transition=transition,
            current_scope_path=current_scope_path,
            source_event_names=source_event_names,
            resolved_event_mappings=resolved_event_mappings,
            pending_registrations=pending_registrations,
        )

    for transition in node.force_transitions:
        if transition.event_id is not None:
            _rewrite_transition_event_id(
                transition=transition,
                current_scope_path=current_scope_path,
                source_event_names=source_event_names,
                resolved_event_mappings=resolved_event_mappings,
                pending_registrations=pending_registrations,
            )

    for subnode in ast_namespace_children(node):
        _rewrite_imported_state_event_paths(
            node=subnode,
            current_path=current_state_path,
            source_event_names=source_event_names,
            resolved_event_mappings=resolved_event_mappings,
            pending_registrations=pending_registrations,
        )


def _rewrite_transition_event_id(
    transition,
    current_scope_path: Tuple[str, ...],
    source_event_names: Dict[Tuple[str, ...], Optional[str]],
    resolved_event_mappings: Dict[Tuple[str, ...], _ResolvedImportEventMapping],
    pending_registrations: List[_PendingEventRegistration],
) -> None:
    if transition.event_id is None:
        return

    if transition.event_id.is_absolute:
        source_path = tuple(transition.event_id.path)
    else:
        source_path = tuple((*current_scope_path, *transition.event_id.path))

    source_extra_name = _lookup_source_event_extra_name(
        source_path=source_path,
        source_event_names=source_event_names,
    )
    mapping = resolved_event_mappings.get(source_path)
    if mapping is not None:
        transition.event_id.is_absolute = True
        transition.event_id.path = list(mapping.target_event_id_path)
        pending_registrations.append(
            _PendingEventRegistration(
                target_state_path=mapping.target_state_path,
                target_event_name=mapping.target_event_name,
                mapping_extra_name=mapping.extra_name,
                source_extra_name=source_extra_name,
                source_doc=mapping.source_doc,
                import_alias="",
                source_path=source_path,
            )
        )
    # Unmapped absolute paths are relative to the imported module root. The
    # instance prefix is applied once by _rewrite_absolute_paths_for_imported_root.


def _rewrite_combo_transition_event_ids(
    transition,
    current_scope_path: Tuple[str, ...],
    source_event_names: Dict[Tuple[str, ...], Optional[str]],
    resolved_event_mappings: Dict[Tuple[str, ...], _ResolvedImportEventMapping],
    pending_registrations: List[_PendingEventRegistration],
) -> None:
    """Apply import event mappings to event terms in a combo trigger."""
    combo_trigger = getattr(transition, "combo_trigger", None)
    if combo_trigger is None:
        return

    for term in combo_trigger.terms:
        if not isinstance(term, dsl_nodes.ComboEventTerm):
            continue

        event_id = term.event_id
        if event_id.is_absolute:
            source_path = tuple(event_id.path)
        else:
            source_path = tuple((*current_scope_path, *event_id.path))
            if (
                term.event_scope == "local"
                and isinstance(transition.from_state, str)
                and (not event_id.path or event_id.path[0] != transition.from_state)
            ):
                source_path = tuple(
                    (*current_scope_path, transition.from_state, *event_id.path)
                )

        source_extra_name = _lookup_source_event_extra_name(
            source_path=source_path,
            source_event_names=source_event_names,
        )
        mapping = resolved_event_mappings.get(source_path)
        if mapping is not None:
            event_id.is_absolute = True
            event_id.path = list(mapping.target_event_id_path)
            pending_registrations.append(
                _PendingEventRegistration(
                    target_state_path=mapping.target_state_path,
                    target_event_name=mapping.target_event_name,
                    mapping_extra_name=mapping.extra_name,
                    source_extra_name=source_extra_name,
                    source_doc=mapping.source_doc,
                    import_alias="",
                    source_path=source_path,
                )
            )
        # Keep unmapped absolute paths rooted at the module until rebasing.


def _prune_mapped_source_event_definitions(
    node: dsl_nodes.StateDefinition,
    current_path: Tuple[str, ...],
    resolved_event_mappings: Dict[Tuple[str, ...], _ResolvedImportEventMapping],
) -> None:
    """Drop event declarations that an import event mapping replaces.

    Walks ``node`` and every state and region below it and rebuilds each
    ``events`` list without the events whose source path (owner path below the
    module root plus event name) is a key of ``resolved_event_mappings``.  Their
    host counterparts are created or updated separately, so the imported module
    does not also keep its own copy.  The remaining events keep their relative
    order; ``node.events`` is reassigned to a new list on every visited node.

    :param node: State or region to prune.
    :type node: Union[pyfcstm.dsl.node.StateDefinition, pyfcstm.dsl.node.RegionDefinition]
    :param current_path: Names of the ancestors of ``node``, starting at the
        module root; empty for the module root itself.
    :type current_path: Tuple[str, ...]
    :param resolved_event_mappings: Resolved event mappings keyed by source path.
    :type resolved_event_mappings: Dict[Tuple[str, ...], _ResolvedImportEventMapping]
    :return: ``None``.
    :rtype: None
    """
    current_state_path = tuple((*current_path, node.name))
    current_scope_path = current_state_path[1:]
    node.events = [
        item
        for item in node.events
        if tuple((*current_scope_path, item.name)) not in resolved_event_mappings
    ]

    for subnode in ast_namespace_children(node):
        _prune_mapped_source_event_definitions(
            node=subnode,
            current_path=current_state_path,
            resolved_event_mappings=resolved_event_mappings,
        )


def _lookup_source_event_extra_name(
    source_path: Tuple[str, ...],
    source_event_names: Dict[Tuple[str, ...], Optional[str]],
) -> Optional[str]:
    return source_event_names.get(source_path)


def _validate_pending_event_registrations(
    registrations: List[_PendingEventRegistration],
    import_item: dsl_nodes.ImportStatement,
    owner_state_path: Tuple[str, ...],
    sink: DiagnosticSink,
) -> None:
    by_target = {}
    for item in registrations:
        target_key = (*item.target_state_path, item.target_event_name)
        if target_key not in by_target:
            by_target[target_key] = item
            continue

        existing = by_target[target_key]
        if (
            item.mapping_extra_name is not None
            and existing.mapping_extra_name is not None
        ):
            if item.mapping_extra_name != existing.mapping_extra_name:
                _emit_import_diag(
                    sink,
                    "E_IMPORT_DUPLICATE_MAPPING",
                    f"Event mapping conflict: host event "
                    f"{_format_event_path(target_key, is_absolute=True)!r} "
                    f"receives conflicting display names "
                    f"{existing.mapping_extra_name!r} and {item.mapping_extra_name!r} "
                    f"in import {import_item.alias!r} under state "
                    f"{'.'.join(owner_state_path)!r}.",
                    alias=import_item.alias,
                    mapping_kind="event",
                    duplicated_name=_format_event_path(target_key, is_absolute=True),
                    direction="target_duplicated",
                    host_state_path=".".join(owner_state_path),
                )


def _synthesize_host_events_for_import(
    host_root: dsl_nodes.StateDefinition,
    registrations: List[_PendingEventRegistration],
    owner_state_path: Tuple[str, ...],
    sink: DiagnosticSink,
) -> None:
    if not registrations:
        return

    for item in registrations:
        owner_state = _ensure_state_path_exists(
            root=host_root,
            state_path=item.target_state_path,
            alias=item.import_alias,
            owner_state_path=owner_state_path,
            sink=sink,
        )
        event_name = item.target_event_name
        existing_event = None
        for event in owner_state.events:
            if event.name == event_name:
                existing_event = event
                break

        final_extra_name = (
            item.mapping_extra_name
            or (existing_event.extra_name if existing_event is not None else None)
            or item.source_extra_name
        )
        if existing_event is None:
            owner_state.events.append(
                dsl_nodes.EventDefinition(
                    name=event_name,
                    extra_name=final_extra_name,
                    doc=item.source_doc,
                )
            )
        else:
            if (
                item.mapping_extra_name is not None
                and existing_event.extra_name is not None
                and existing_event.extra_name != item.mapping_extra_name
            ):
                _emit_import_diag(
                    sink,
                    "E_IMPORT_DUPLICATE_MAPPING",
                    f"Event mapping conflict: host event "
                    f"{_format_event_path((*item.target_state_path, event_name), is_absolute=True)!r} "
                    f"receives conflicting display names "
                    f"{existing_event.extra_name!r} and {item.mapping_extra_name!r}.",
                    alias=item.import_alias,
                    mapping_kind="event",
                    duplicated_name=_format_event_path(
                        (*item.target_state_path, event_name), is_absolute=True
                    ),
                    direction="target_duplicated",
                    host_state_path=".".join(owner_state_path),
                )
            if existing_event.extra_name is None and final_extra_name is not None:
                existing_event.extra_name = final_extra_name
            existing_event.doc = aggregate_documentation(
                (existing_event.doc, item.source_doc)
            )


def _ensure_state_path_exists(
    root: dsl_nodes.StateDefinition,
    state_path: Tuple[str, ...],
    alias: str,
    owner_state_path: Tuple[str, ...],
    sink: DiagnosticSink,
) -> dsl_nodes.StateDefinition:
    """Find the host state or region addressed by an absolute state path.

    ``state_path[0]`` must equal ``root.name``; every later segment is looked up
    among the direct namespace children (child states, then regions) of the state
    reached so far.  Nothing is created, despite the name: a missing state is a
    reported error.

    * A first segment that differs from the root name emits
      ``E_IMPORT_MAPPING_INVALID`` with reason ``host_root_mismatch``, and the
      walk then continues from ``root`` regardless.
    * A segment with no matching child emits ``E_IMPORT_MAPPING_INVALID`` with
      reason ``target_invalid``; in collect mode the function then returns
      ``None`` instead of a state when the last segment is the one that failed.
    * An empty ``state_path`` emits reason ``empty_path`` and returns ``root``.

    :param root: Root state of the host program.
    :type root: pyfcstm.dsl.node.StateDefinition
    :param state_path: Absolute state path, starting with the root name.
    :type state_path: Tuple[str, ...]
    :param alias: Import alias, reported in diagnostics.
    :type alias: str
    :param owner_state_path: Path of the state that declares the import,
        reported in diagnostics.
    :type owner_state_path: Tuple[str, ...]
    :param sink: Diagnostic sink that receives ``E_IMPORT_MAPPING_INVALID``.
    :type sink: pyfcstm.diagnostics.sink.DiagnosticSink
    :return: The addressed state, or ``None`` after a ``target_invalid`` error
        on the last segment in collect mode.
    :rtype: Optional[pyfcstm.dsl.node.StateDefinition]
    :raises pyfcstm.utils.validate.ModelValidationError: If the sink is in strict
        mode and any of the above diagnostics is emitted.
    """
    # I1 explicit fallback (PR #116 re-review): emit-then-return early
    # on empty path instead of fall-throughing into ``state_path[0]``
    # IndexError that the outer safety net would have to swallow.
    if not state_path:  # pragma: no cover
        # Defensive: ``state_path`` flows from
        # ``_resolve_import_event_target_path`` which itself rejects
        # empty event paths (the sentinel returned above is the empty
        # tuple — but callers also short-circuit on that sentinel,
        # so this branch is unreachable in the post-C-E pipeline).
        _emit_import_diag(
            sink,
            "E_IMPORT_MAPPING_INVALID",
            "Invalid empty host state path for event mapping.",
            alias=alias,
            mapping_kind="event",
            host_state_path=".".join(owner_state_path),
            reason="empty_path",
            detail="<empty>",
        )
        return root
    if root.name != state_path[0]:
        _emit_import_diag(
            sink,
            "E_IMPORT_MAPPING_INVALID",
            f"Invalid host root path for event mapping: expected root {root.name!r}, "
            f"got {state_path[0]!r}.",
            alias=alias,
            mapping_kind="event",
            host_state_path=".".join(owner_state_path),
            reason="host_root_mismatch",
            detail=f"expected={root.name!r} got={state_path[0]!r}",
        )

    state = root
    for segment in state_path[1:]:
        next_state = None
        for subnode in ast_namespace_children(state):
            if subnode.name == segment:
                next_state = subnode
                break
        if next_state is None:
            _emit_import_diag(
                sink,
                "E_IMPORT_MAPPING_INVALID",
                f"Event mapping target state "
                f"{_format_event_path(state_path, is_absolute=True)!r} does not exist "
                f"in host model.",
                alias=alias,
                mapping_kind="event",
                host_state_path=".".join(owner_state_path),
                reason="target_invalid",
                detail=_format_event_path(state_path, is_absolute=True),
            )
        state = next_state
    return state


def _format_event_path(path: Tuple[str, ...], is_absolute: bool) -> str:
    prefix = "/" if is_absolute else ""
    return prefix + ".".join(path)


def _apply_import_def_mappings(
    program: dsl_nodes.StateMachineDSLProgram,
    import_item: dsl_nodes.ImportStatement,
    owner_state_path: Tuple[str, ...],
    sink: DiagnosticSink,
) -> None:
    def_mappings = [
        item
        for item in import_item.mappings
        if isinstance(item, dsl_nodes.ImportVariableMapping)
    ]
    if not def_mappings:
        def_mappings = [
            dsl_nodes.ImportVariableMapping(
                selector=dsl_nodes.ImportDefFallbackSelector(),
                target_template=dsl_nodes.ImportDefTargetTemplate(
                    template=f"{import_item.alias}_*"
                ),
            )
        ]

    if not program.definitions:
        return

    diagnostic_count = len(sink.diagnostics)
    source_to_target = {}
    target_to_source = {}
    for def_item in program.definitions:
        source_diagnostic_count = len(sink.diagnostics)
        target_name = _resolve_import_variable_target(
            source_name=def_item.name,
            mappings=def_mappings,
            import_item=import_item,
            owner_state_path=owner_state_path,
            sink=sink,
        )
        if len(sink.diagnostics) != source_diagnostic_count:
            continue
        if (
            re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", target_name) is None
            or GrammarLexer(InputStream(target_name)).nextToken().type
            != GrammarLexer.ID
        ):
            _emit_import_diag(
                sink,
                "E_IMPORT_MAPPING_INVALID",
                f"Rendered variable mapping target {target_name!r} is not a DSL identifier.",
                span=import_item._span,
                source_path=getattr(import_item, "_source_path", None),
                alias=import_item.alias,
                mapping_kind="variable",
                reason="target_invalid",
                detail=target_name,
                host_state_path=".".join(owner_state_path),
            )
            continue
        if (
            target_name in target_to_source
            and target_to_source[target_name] != def_item.name
        ):
            _emit_import_diag(
                sink,
                "E_IMPORT_DUPLICATE_MAPPING",
                f"Variable mapping conflict: import {import_item.alias!r} maps "
                f"multiple source variables to the same target variable "
                f"{target_name!r}.",
                alias=import_item.alias,
                mapping_kind="variable",
                duplicated_name=target_name,
                direction="target_duplicated",
                host_state_path=".".join(owner_state_path),
            )

        source_to_target[def_item.name] = target_name
        target_to_source[target_name] = def_item.name

    if len(sink.diagnostics) != diagnostic_count:
        return

    for def_item in program.definitions:
        binding = {
            "source_name": def_item.name,
            "target_name": source_to_target[def_item.name],
            "alias": import_item.alias,
            "source_path": getattr(import_item, "_source_path", None),
            "span": getattr(import_item, "_span", None),
        }
        def_item._source_declarations = tuple(
            {
                "declaration": item["declaration"],
                "bindings": (*item["bindings"], binding),
            }
            for item in def_item._source_declarations
        )
        def_item.expr = _rewrite_expr_variables(def_item.expr, source_to_target)
        def_item.name = source_to_target[def_item.name]

    _rewrite_state_variable_references(program.root_state, source_to_target)


def _binding_source_refs(definition: dsl_nodes.DefAssignment) -> List[Dict[str, Any]]:
    """Describe authored declarations without replacing their original names."""
    sources = getattr(
        definition, "_source_declarations", ({"declaration": definition},)
    )
    result = []
    for source in sources:
        declaration = source["declaration"]
        span = getattr(declaration, "_span", None)
        result.append(
            {
                "name": declaration.name,
                "role": declaration.role.value,
                "type": declaration.type,
                "source_path": getattr(declaration, "_source_path", None),
                "span": asdict(span) if span is not None else None,
            }
        )
    return result


def _merge_imported_definitions(
    host_program: dsl_nodes.StateMachineDSLProgram,
    imported_program: dsl_nodes.StateMachineDSLProgram,
    host_explicit_def_names,
    import_item: dsl_nodes.ImportStatement,
    owner_state_path: Tuple[str, ...],
    sink: DiagnosticSink,
) -> bool:
    """Validate all bindings before committing declarations from one import."""
    existing_definitions = {item.name: item for item in host_program.definitions}
    valid = True
    for def_item in imported_program.definitions:
        existing_item = existing_definitions.get(def_item.name)
        if existing_item is None:
            continue

        explicit = def_item.name in host_explicit_def_names
        conflict = None
        if existing_item.role not in _IMPORT_ROLE_TARGETS[def_item.role] or (
            existing_item.role != def_item.role and not explicit
        ):
            reason = "role_mismatch"
            conflict = (
                f"has role {existing_item.role.value!r}, cannot bind imported "
                f"role {def_item.role.value!r}"
            )
        elif existing_item.type != def_item.type:
            reason = "type_mismatch"
            if explicit:
                conflict = (
                    f"already exists in host model as type {existing_item.type!r}, "
                    f"cannot bind imported type {def_item.type!r}"
                )
            else:
                conflict = (
                    f"receives incompatible imported types {existing_item.type!r} "
                    f"and {def_item.type!r}"
                )
        elif not explicit:
            if def_item.role == VariableRole.INPUT:
                reason = "implicit_input_sharing"
                conflict = "requires an explicit host input declaration for sharing"
            elif existing_item.expr != def_item.expr:
                reason = "initializer_mismatch"
                conflict = "has conflicting initial values"

        if conflict is not None:
            valid = False
            _emit_import_diag(
                sink,
                "E_IMPORT_DUPLICATE_MAPPING",
                f"Variable mapping conflict: target variable {def_item.name!r} "
                f"{conflict}.",
                span=getattr(import_item, "_span", None),
                binding_reason=reason,
                source_path=getattr(import_item, "_source_path", None),
                binding={
                    "source": _binding_source_refs(def_item),
                    "target": _binding_source_refs(existing_item),
                },
                alias=import_item.alias,
                mapping_kind="variable",
                duplicated_name=def_item.name,
                direction="target_duplicated",
                host_state_path=".".join(owner_state_path),
            )

    if not valid:
        return False

    for def_item in imported_program.definitions:
        existing_item = existing_definitions.get(def_item.name)
        if existing_item is None:
            host_program.definitions.append(def_item)
            existing_definitions[def_item.name] = def_item
        else:
            existing_item._source_declarations = (
                *getattr(existing_item, "_source_declarations", ()),
                *getattr(def_item, "_source_declarations", ()),
            )
            if existing_item.expr == def_item.expr:
                existing_item.doc = aggregate_documentation(
                    (existing_item.doc, def_item.doc)
                )

    imported_program.definitions = []
    return True


def _resolve_import_variable_target(
    source_name: str,
    mappings: List[dsl_nodes.ImportVariableMapping],
    import_item: dsl_nodes.ImportStatement,
    owner_state_path: Tuple[str, ...],
    sink: DiagnosticSink,
) -> str:
    exact_rules = []
    set_rules = []
    pattern_rules = []
    fallback_rules = []
    seen_exact_names = {}
    seen_set_names = {}

    for mapping in mappings:
        selector = mapping.selector
        if isinstance(selector, dsl_nodes.ImportDefExactSelector):
            if selector.name in seen_exact_names:
                _emit_import_diag(
                    sink,
                    "E_IMPORT_DUPLICATE_MAPPING",
                    f"Variable mapping conflict: duplicated exact selector "
                    f"{selector.name!r} in import {import_item.alias!r}.",
                    alias=import_item.alias,
                    mapping_kind="variable",
                    duplicated_name=selector.name,
                    direction="source_duplicated",
                    host_state_path=".".join(owner_state_path),
                )
            seen_exact_names[selector.name] = mapping
            exact_rules.append(mapping)
        elif isinstance(selector, dsl_nodes.ImportDefSetSelector):
            local_names = set()
            for item in selector.names:
                if item in local_names:
                    _emit_import_diag(
                        sink,
                        "E_IMPORT_DUPLICATE_MAPPING",
                        f"Variable mapping conflict: duplicated selector name "
                        f"{item!r} inside set rule in import {import_item.alias!r}.",
                        alias=import_item.alias,
                        mapping_kind="variable",
                        duplicated_name=item,
                        direction="source_duplicated",
                        host_state_path=".".join(owner_state_path),
                    )
                if item in seen_set_names:
                    _emit_import_diag(
                        sink,
                        "E_IMPORT_DUPLICATE_MAPPING",
                        f"Variable mapping conflict: selector name {item!r} appears "
                        f"in multiple set rules in import {import_item.alias!r}.",
                        alias=import_item.alias,
                        mapping_kind="variable",
                        duplicated_name=item,
                        direction="source_duplicated",
                        host_state_path=".".join(owner_state_path),
                    )
                local_names.add(item)
                seen_set_names[item] = mapping
            set_rules.append(mapping)
        elif isinstance(selector, dsl_nodes.ImportDefPatternSelector):
            pattern_rules.append(mapping)
        elif isinstance(selector, dsl_nodes.ImportDefFallbackSelector):
            fallback_rules.append(mapping)
        else:
            raise TypeError(f"Unknown import def selector - {selector!r}.")

    if len(fallback_rules) > 1:
        _emit_import_diag(
            sink,
            "E_IMPORT_DUPLICATE_MAPPING",
            f"Variable mapping conflict: multiple fallback rules found in import "
            f"{import_item.alias!r}.",
            alias=import_item.alias,
            mapping_kind="variable",
            duplicated_name="<fallback>",
            direction="source_duplicated",
            host_state_path=".".join(owner_state_path),
        )

    exact_matches = [item for item in exact_rules if item.selector.name == source_name]
    if exact_matches:
        return _render_target_template(
            template=exact_matches[0].target_template.template,
            source_name=source_name,
            captures=[],
            import_item=import_item,
            owner_state_path=owner_state_path,
            sink=sink,
        )

    set_matches = [item for item in set_rules if source_name in item.selector.names]
    if len(set_matches) > 1:
        _emit_import_diag(
            sink,
            "E_IMPORT_DUPLICATE_MAPPING",
            f"Variable mapping conflict: selector name {source_name!r} matches "
            f"multiple set rules in import {import_item.alias!r}.",
            alias=import_item.alias,
            mapping_kind="variable",
            duplicated_name=source_name,
            direction="source_duplicated",
            host_state_path=".".join(owner_state_path),
        )
    if set_matches:
        return _render_target_template(
            template=set_matches[0].target_template.template,
            source_name=source_name,
            captures=[],
            import_item=import_item,
            owner_state_path=owner_state_path,
            sink=sink,
        )

    pattern_matches = []
    for item in pattern_rules:
        captures = _match_pattern_selector(item.selector.pattern, source_name)
        if captures is not None:
            pattern_matches.append((item, captures))
    if len(pattern_matches) > 1:
        _emit_import_diag(
            sink,
            "E_IMPORT_DUPLICATE_MAPPING",
            f"Variable mapping conflict: source variable {source_name!r} matches "
            f"multiple pattern rules in import {import_item.alias!r}.",
            alias=import_item.alias,
            mapping_kind="variable",
            duplicated_name=source_name,
            direction="source_duplicated",
            host_state_path=".".join(owner_state_path),
        )
    if pattern_matches:
        item, captures = pattern_matches[0]
        return _render_target_template(
            template=item.target_template.template,
            source_name=source_name,
            captures=captures,
            import_item=import_item,
            owner_state_path=owner_state_path,
            sink=sink,
        )

    if fallback_rules:
        return _render_target_template(
            template=fallback_rules[0].target_template.template,
            source_name=source_name,
            captures=[],
            import_item=import_item,
            owner_state_path=owner_state_path,
            sink=sink,
        )

    _emit_import_diag(
        sink,
        "E_IMPORT_MAPPING_INVALID",
        f"Variable mapping conflict: source variable {source_name!r} in import "
        f"{import_item.alias!r} under state {'.'.join(owner_state_path)!r} is not "
        f"matched by any def mapping rule.",
        alias=import_item.alias,
        mapping_kind="variable",
        reason="source_not_found",
        detail=source_name,
        host_state_path=".".join(owner_state_path),
    )


def _match_pattern_selector(pattern: str, source_name: str):
    parts = pattern.split("*")
    regex = "^%s$" % "(.*?)".join(re.escape(part) for part in parts)
    match = re.match(regex, source_name)
    if match is None:
        return None
    return list(match.groups())


def _render_target_template(
    template: str,
    source_name: str,
    captures: List[str],
    import_item: dsl_nodes.ImportStatement,
    owner_state_path: Tuple[str, ...],
    sink: DiagnosticSink,
) -> str:
    rendered = []
    i = 0
    while i < len(template):
        if template[i] == "$":
            if i + 1 < len(template) and template[i + 1] == "{":
                end_index = template.find("}", i + 2)
                if end_index < 0:
                    _emit_import_diag(
                        sink,
                        "E_IMPORT_MAPPING_INVALID",
                        f"Invalid variable mapping template {template!r} in import "
                        f"{import_item.alias!r}: missing closing '}}'.",
                        alias=import_item.alias,
                        mapping_kind="variable",
                        host_state_path=".".join(owner_state_path),
                        reason="template_invalid",
                        detail=template,
                    )
                    # A collecting sink records instead of raising, so the
                    # statements below would run on a template that has already
                    # been rejected. There is no closing brace to slice against,
                    # so stop rendering this template here.
                    return template
                raw_index = template[i + 2 : end_index]
                if not raw_index.isdigit():
                    _emit_import_diag(
                        sink,
                        "E_IMPORT_MAPPING_INVALID",
                        f"Invalid variable mapping template {template!r} in import "
                        f"{import_item.alias!r}: placeholder index {raw_index!r} "
                        f"is not numeric.",
                        alias=import_item.alias,
                        mapping_kind="variable",
                        host_state_path=".".join(owner_state_path),
                        reason="template_invalid",
                        detail=template,
                    )
                    # Same reason as above: under a collecting sink the int()
                    # conversion below would raise ValueError on the very index
                    # this diagnostic just rejected as non-numeric.
                    #
                    # The unrendered template is returned rather than skipping
                    # the mapping. It becomes the target variable name, which is
                    # not a legal identifier but does match the ``detail`` field
                    # of the diagnostic just emitted, so a reader can connect the
                    # two. Skipping instead would remove the variable and make
                    # every later reference to it report a second, misleading
                    # error about an undefined name.
                    return template
                rendered.append(
                    _mapping_placeholder_value(
                        source_name=source_name,
                        captures=captures,
                        index=int(raw_index),
                        template=template,
                        import_item=import_item,
                        owner_state_path=owner_state_path,
                        sink=sink,
                    )
                )
                i = end_index + 1
                continue
            elif i + 1 < len(template) and template[i + 1].isdigit():
                rendered.append(
                    _mapping_placeholder_value(
                        source_name=source_name,
                        captures=captures,
                        index=int(template[i + 1]),
                        template=template,
                        import_item=import_item,
                        owner_state_path=owner_state_path,
                        sink=sink,
                    )
                )
                i += 2
                continue

        if template[i] == "*":
            if len(captures) > 1:
                _emit_import_diag(
                    sink,
                    "E_IMPORT_MAPPING_INVALID",
                    f"Invalid variable mapping template {template!r} in import "
                    f"{import_item.alias!r}: bare '*' is ambiguous when the source "
                    f"selector has multiple capture groups.",
                    alias=import_item.alias,
                    mapping_kind="variable",
                    host_state_path=".".join(owner_state_path),
                    reason="template_invalid",
                    detail=template,
                )
            rendered.append(source_name if not captures else captures[0])
            i += 1
            continue

        rendered.append(template[i])
        i += 1

    return "".join(rendered)


def _mapping_placeholder_value(
    source_name: str,
    captures: List[str],
    index: int,
    template: str,
    import_item: dsl_nodes.ImportStatement,
    owner_state_path: Tuple[str, ...],
    sink: DiagnosticSink,
) -> str:
    if index == 0:
        return source_name
    elif 1 <= index <= len(captures):
        return captures[index - 1]
    else:
        _emit_import_diag(
            sink,
            "E_IMPORT_MAPPING_INVALID",
            f"Invalid variable mapping template {template!r} in import "
            f"{import_item.alias!r} under state {'.'.join(owner_state_path)!r}: "
            f"placeholder ${index} is out of range for source variable "
            f"{source_name!r}.",
            alias=import_item.alias,
            mapping_kind="variable",
            reason="template_invalid",
            detail=template,
            host_state_path=".".join(owner_state_path),
        )


def _rewrite_expr_variables(expr, source_to_target: Dict[str, str]):
    if isinstance(expr, dsl_nodes.Name):
        if expr.name in source_to_target:
            expr.name = source_to_target[expr.name]
    elif isinstance(expr, dsl_nodes.Paren):
        expr.expr = _rewrite_expr_variables(expr.expr, source_to_target)
    elif isinstance(expr, dsl_nodes.UnaryOp):
        expr.expr = _rewrite_expr_variables(expr.expr, source_to_target)
    elif isinstance(expr, dsl_nodes.BinaryOp):
        expr.expr1 = _rewrite_expr_variables(expr.expr1, source_to_target)
        expr.expr2 = _rewrite_expr_variables(expr.expr2, source_to_target)
    elif isinstance(expr, dsl_nodes.ConditionalOp):
        expr.cond = _rewrite_expr_variables(expr.cond, source_to_target)
        expr.value_true = _rewrite_expr_variables(expr.value_true, source_to_target)
        expr.value_false = _rewrite_expr_variables(expr.value_false, source_to_target)
    elif isinstance(expr, dsl_nodes.UFunc):
        expr.expr = _rewrite_expr_variables(expr.expr, source_to_target)

    return expr


def _rewrite_operation_statement_variables(statement, source_to_target: Dict[str, str]):
    if isinstance(statement, dsl_nodes.OperationAssignment):
        if statement.name in source_to_target:
            statement.name = source_to_target[statement.name]
        statement.expr = _rewrite_expr_variables(statement.expr, source_to_target)
    elif isinstance(statement, dsl_nodes.OperationIf):
        for branch in statement.branches:
            if branch.condition is not None:
                branch.condition = _rewrite_expr_variables(
                    branch.condition, source_to_target
                )
            for item in branch.statements:
                _rewrite_operation_statement_variables(item, source_to_target)
    else:
        raise TypeError(f"Unknown operation statement node - {statement!r}.")


def _rewrite_operation_block_variables(items, source_to_target: Dict[str, str]):
    for item in items:
        _rewrite_operation_statement_variables(item, source_to_target)


def _rewrite_transition_variables(
    transition: dsl_nodes.TransitionDefinition,
    source_to_target: Dict[str, str],
    *,
    rewrite_effects: bool,
) -> None:
    if transition.condition_expr is not None:
        transition.condition_expr = _rewrite_expr_variables(
            transition.condition_expr,
            source_to_target,
        )
    combo_trigger = getattr(transition, "combo_trigger", None)
    if combo_trigger is not None:
        for term in combo_trigger.terms:
            if isinstance(term, dsl_nodes.ComboGuardTerm):
                term.condition_expr = _rewrite_expr_variables(
                    term.condition_expr,
                    source_to_target,
                )
    if rewrite_effects:
        _rewrite_operation_block_variables(transition.post_operations, source_to_target)


def _rewrite_state_variable_references(
    node: dsl_nodes.StateDefinition,
    source_to_target: Dict[str, str],
) -> None:
    """Rename variables in every expression and operation of a state subtree.

    Applies ``source_to_target`` in place to the guards and combo guard terms of
    transitions and forced transitions, to the effect operations of ordinary
    transitions (forced transitions have no effects rewritten), to the
    operation blocks of concrete ``enter``, ``during``, ``exit`` and ``during``
    aspect actions, and then recurses into every child state and region.  ``ref``
    and abstract actions carry no operations and are skipped.

    :param node: State or region whose subtree is rewritten.
    :type node: Union[pyfcstm.dsl.node.StateDefinition, pyfcstm.dsl.node.RegionDefinition]
    :param source_to_target: Mapping from original variable names to the names
        they take in the host program.
    :type source_to_target: Dict[str, str]
    :return: ``None``.
    :rtype: None
    """
    for transition in node.transitions:
        _rewrite_transition_variables(
            transition,
            source_to_target,
            rewrite_effects=True,
        )

    for transition in node.force_transitions:
        _rewrite_transition_variables(
            transition,
            source_to_target,
            rewrite_effects=False,
        )

    for enter_item in getattr(node, "enters", ()):
        if isinstance(enter_item, dsl_nodes.EnterOperations):
            _rewrite_operation_block_variables(enter_item.operations, source_to_target)

    for during_item in getattr(node, "durings", ()):
        if isinstance(during_item, dsl_nodes.DuringOperations):
            _rewrite_operation_block_variables(during_item.operations, source_to_target)

    for exit_item in getattr(node, "exits", ()):
        if isinstance(exit_item, dsl_nodes.ExitOperations):
            _rewrite_operation_block_variables(exit_item.operations, source_to_target)

    for during_aspect_item in node.during_aspects:
        if isinstance(during_aspect_item, dsl_nodes.DuringAspectOperations):
            _rewrite_operation_block_variables(
                during_aspect_item.operations,
                source_to_target,
            )

    for subnode in ast_namespace_children(node):
        _rewrite_state_variable_references(subnode, source_to_target)
