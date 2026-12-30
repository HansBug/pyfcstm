"""
State machine code renderer for Jinja2 template-based code generation.

This module provides the :class:`StateMachineCodeRenderer` class, which renders
state machine models into code files using a template directory. The renderer
supports configuration-driven expression styles, Jinja2 globals, filters, and
tests. Template files with the ``.j2`` extension are rendered, while all other
files are copied directly to the output directory.

The template directory is expected to contain:

* ``config.yaml`` - Configuration file for the renderer (see below)
* ``*.j2`` files - Jinja2 templates to render
* Other files - Copied verbatim to the output directory

Configuration file (``config.yaml``) structure:

* ``expr_styles`` - Mapping of expression rendering styles. Each style is a
  mapping with a ``base_lang`` key and optional template overrides.
  The ``default`` style is always created if absent.
* ``stmt_styles`` - Mapping of statement rendering styles. Each style is a
  mapping with a ``base_lang`` key and optional overrides such as
  ``declare_temp`` and ``temp_type_aliases`` for static-language backends.
* ``globals`` - Mapping of Jinja2 globals (see :func:`pyfcstm.render.func.process_item_to_object`)
* ``filters`` - Mapping of Jinja2 filters (same structure as ``globals``)
* ``tests`` - Mapping of Jinja2 tests (same structure as ``globals``)
* ``ignores`` - Git-style ignore patterns to skip files in the template directory

Expression rendering:

* Use ``{{ expression | expr_render }}`` to render with the ``default`` style
* Use ``{{ expression | expr_render(style='c') }}`` to render with a named style

The module depends on :mod:`jinja2`, :mod:`pyyaml`, and :mod:`pathspec` for
templating, YAML configuration, and ignore pattern handling.

The module contains:

* :class:`StateMachineCodeRenderer` - Render a state machine model into code
  files using a template directory

Example::

    >>> from pyfcstm.render.render import StateMachineCodeRenderer
    >>> import os, tempfile
    >>> from pyfcstm.dsl import parse_with_grammar_entry
    >>> from pyfcstm.model import parse_dsl_node_to_state_machine
    >>> from pyfcstm.template import extract_template
    >>>
    >>> template_dir = extract_template('python', tempfile.mkdtemp())
    >>> dsl = 'state Demo {\\n    [*] -> Idle;\\n    state Idle;\\n}\\n'
    >>> machine = parse_dsl_node_to_state_machine(
    ...     parse_with_grammar_entry(dsl, 'state_machine_dsl')
    ... )
    >>> output_dir = tempfile.mkdtemp()
    >>> StateMachineCodeRenderer(template_dir).render(machine, output_dir)
    >>> os.path.isfile(os.path.join(output_dir, 'machine.py'))
    True

"""

import copy
import os.path
import pathlib
import shutil
import warnings
from contextlib import contextmanager
from functools import partial
from typing import Dict, Callable, FrozenSet, Union, Any, Iterator

import jinja2
import pathspec
import yaml

from .env import _bind_legacy_filters, create_env
from .expr import (
    create_expr_render_template,
    fn_expr_render,
    _KNOWN_STYLES,
    _normalize_lang_style,
)
from .statement import (
    create_stmt_render_template,
    fn_stmt_render,
    fn_stmts_render,
    _KNOWN_STMT_STYLES,
    _normalize_stmt_style,
)
from .func import process_item_to_object
from ..dsl import node as dsl_nodes
from ..model import StateMachine
from ..template import _checkout_links
from ..utils import auto_decode


_CONFIG_ALLOWED_TOP_LEVEL_KEYS = frozenset(
    {
        "expr_styles",
        "stmt_styles",
        "globals",
        "filters",
        "tests",
        "ignores",
        "features",
    }
)
#: Features a template may declare in the ``features`` list of its ``config.yaml``.
#: ``region`` means the template renders models that declare regions.
_TEMPLATE_FEATURES = ("region",)
_MISSING = object()


def _ensure_output_parent_dir(output_file: str) -> None:
    """
    Create the parent directory for an output file when one is present.

    Bare file names such as ``'machine.py'`` have no parent directory, so
    this helper intentionally leaves them unchanged.

    :param output_file: Path of the file that will be rendered or copied.
    :type output_file: str
    :return: ``None``.
    :rtype: None

    Example::

        >>> import os
        >>> import tempfile
        >>> with tempfile.TemporaryDirectory() as td:
        ...     output_file = os.path.join(td, 'generated', 'machine.py')
        ...     _ensure_output_parent_dir(output_file)
        ...     os.path.isdir(os.path.dirname(output_file))
        True
        >>> _ensure_output_parent_dir('machine.py')
    """
    parent_dir = os.path.dirname(output_file)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)


class StateMachineCodeRenderer:
    """
    Renderer for generating code from state machine models using templates.

    This class handles rendering of state machine models into code by combining
    a template directory with a configuration file. It creates a Jinja2
    environment, registers expression rendering styles, and maps template files
    to rendering operations or file copying operations.

    A template declares the model features it can render in the ``features``
    list of its ``config.yaml``. Today the only feature is ``region``: a
    template that does not declare it is written for a single active path, so
    :meth:`render` and :meth:`render_one_file` refuse a model that declares
    regions instead of generating code that silently ignores them. See
    :attr:`features`.

    :param template_dir: Directory containing the templates and configuration
    :type template_dir: str
    :param config_file: Name of the configuration file within the template directory,
        defaults to ``'config.yaml'``
    :type config_file: str, optional

    :ivar template_dir: Absolute path to the template directory
    :vartype template_dir: str
    :ivar config_file: Absolute path to the configuration file
    :vartype config_file: str
    :ivar env: Jinja2 environment used for rendering
    :vartype env: jinja2.Environment
    :ivar _ignore_patterns: List of git-style ignore patterns
    :vartype _ignore_patterns: List[str]
    :ivar _features: Features the template declares, see :attr:`features`
    :vartype _features: FrozenSet[str]
    :ivar _file_mappings: Mapping of relative template paths to render/copy callables
    :vartype _file_mappings: Dict[str, Callable]

    Example::

        >>> import os, tempfile
        >>> from pyfcstm.dsl import parse_with_grammar_entry
        >>> from pyfcstm.model import parse_dsl_node_to_state_machine
        >>> from pyfcstm.template import extract_template
        >>>
        >>> template_dir = extract_template('python', tempfile.mkdtemp())
        >>> dsl = 'state Demo {\\n    [*] -> Idle;\\n    state Idle;\\n}\\n'
        >>> machine = parse_dsl_node_to_state_machine(
        ...     parse_with_grammar_entry(dsl, 'state_machine_dsl')
        ... )
        >>> output_dir = tempfile.mkdtemp()
        >>> renderer = StateMachineCodeRenderer(template_dir)
        >>> renderer.render(machine, output_dir, clear_previous_directory=True)
        >>> os.path.isfile(os.path.join(output_dir, 'machine.py'))
        True
    """

    def __init__(self, template_dir: str, config_file: str = "config.yaml") -> None:
        """
        Initialize the StateMachineCodeRenderer.

        :param template_dir: Directory containing the templates and configuration
        :type template_dir: str
        :param config_file: Name of the configuration file within the template directory,
            defaults to ``'config.yaml'``
        :type config_file: str, optional
        :raises FileNotFoundError: If the configuration file does not exist
        :raises yaml.YAMLError: If the configuration file contains invalid YAML
        :raises ValueError: If the configuration root is not a mapping, has
            unknown top-level keys, or declares a malformed, unknown or
            duplicated ``features`` entry.
        """
        self.template_dir = os.path.abspath(template_dir)
        self.config_file = os.path.join(self.template_dir, config_file)

        self.env = create_env()
        # Ignore rules select outputs. Includes and imports use the whole project.
        self.env.loader = jinja2.FileSystemLoader(self.template_dir)
        self._links = _checkout_links(self.template_dir)
        if self._links:
            links = self._links

            def linked_source(name):
                path = links.get(name)
                if path is None or not path.is_file():
                    return None
                # Let Jinja recheck a shared file's timestamp on subsequent renders.
                modified = path.stat().st_mtime_ns
                source = auto_decode(path.read_bytes())

                def up_to_date():
                    return path.is_file() and path.stat().st_mtime_ns == modified

                return source, str(path), up_to_date

            self.env.loader = jinja2.ChoiceLoader(
                [jinja2.FunctionLoader(linked_source), self.env.loader]
            )
        self._ignore_patterns = [".git"]
        self._prepare_for_configs()

        self._path_spec = pathspec.PathSpec.from_lines(
            pathspec.patterns.GitWildMatchPattern, self._ignore_patterns
        )

        self._file_mappings: Dict[str, Callable] = {}
        self._prepare_for_file_mapping()

    @property
    def features(self) -> FrozenSet[str]:
        """
        Features the template declares in the ``features`` list of ``config.yaml``.

        ``'region'`` means the template can render models that declare
        regions. A template without a ``features`` list declares nothing, so
        every template written before the feature existed keeps working for the
        models it was written for and is refused for the others.

        :return: Declared feature names, empty when ``config.yaml`` has no
            ``features`` list.
        :rtype: FrozenSet[str]

        Example::

            >>> import os, tempfile
            >>> from pyfcstm.render.render import StateMachineCodeRenderer
            >>> with tempfile.TemporaryDirectory() as td:
            ...     with open(os.path.join(td, 'config.yaml'), 'w') as stream:
            ...         _ = stream.write('features: [region]')
            ...     sorted(StateMachineCodeRenderer(td).features)
            ['region']
            >>> with tempfile.TemporaryDirectory() as td:
            ...     with open(os.path.join(td, 'config.yaml'), 'w') as stream:
            ...         _ = stream.write('{}')
            ...     sorted(StateMachineCodeRenderer(td).features)
            []
        """
        return self._features

    def _require_declared_features(self, model: StateMachine) -> None:
        """
        Refuse a model that needs a feature this template does not declare.

        The refusal is the structured ``E_UNSUPPORTED_FEATURE`` diagnostic of
        :func:`pyfcstm.model.support.require_supported_model`, and its message
        names this template directory so that a user can tell a template
        without the feature from a model that was written wrongly. A model
        without regions never needs a feature.

        :param model: Model about to be rendered.
        :type model: StateMachine
        :return: ``None``.
        :rtype: None
        :raises pyfcstm.utils.validate.ModelValidationError: If the model
            declares regions and the template does not declare ``region``.
        """
        if "region" in self._features:
            return
        from pyfcstm.model.support import require_supported_model

        require_supported_model(
            model, "generate with template directory '%s'" % self.template_dir
        )

    def _prepare_for_configs(self) -> None:
        """
        Load and process the configuration file.

        This method reads the configuration file, sets up expression and
        statement rendering styles, and registers globals, filters, and tests
        in the Jinja2 environment. It also records the features the template
        declares, see :attr:`features`.

        :return: ``None``.
        :rtype: None
        :raises FileNotFoundError: If the configuration file does not exist
        :raises yaml.YAMLError: If the configuration file contains invalid YAML
        :raises ValueError: If the configuration root is not a mapping,
            contains unknown top-level keys, or declares a malformed, unknown or
            duplicated ``features`` entry.
        """
        with open(self.config_file, "r") as f:
            config_info = yaml.safe_load(f)
        config_info = self._validate_config_info(config_info)
        _bind_legacy_filters(self.env, config_info)

        expr_styles = config_info.pop("expr_styles", None) or {}
        expr_styles["default"] = expr_styles.get("default") or {"base_lang": "dsl"}
        d_templates = copy.deepcopy(_KNOWN_STYLES)
        for style_name, expr_style in expr_styles.items():
            if not isinstance(expr_style, dict):
                raise ValueError(
                    "Renderer config %s expr_styles.%s must be a mapping, got %s."
                    % (
                        self.config_file,
                        style_name,
                        type(expr_style).__name__,
                    )
                )
            if "base_lang" not in expr_style:
                raise ValueError(
                    "Renderer config %s expr_styles.%s must define 'base_lang'."
                    % (
                        self.config_file,
                        style_name,
                    )
                )
            lang_style = expr_style.pop("base_lang")
            d_templates[style_name] = create_expr_render_template(
                lang_style=lang_style,
                ext_configs=expr_style,
            )

        expr_style_stack = []

        def _fn_expr_render(
            node: Union[float, int, dict, dsl_nodes.Expr, Any], style: str = None
        ) -> str:
            """
            Render an expression node using the specified style.

            :param node: The expression node to render
            :type node: Union[float, int, dict, dsl_nodes.Expr, Any]
            :param style: The expression rendering style to use. When omitted
                in a nested render call, the current expression style is
                inherited; otherwise ``'default'`` is used.
            :type style: Optional[str]
            :return: The rendered expression as a string
            :rtype: str
            """
            if style is None:
                style = expr_style_stack[-1] if expr_style_stack else "default"
            style = _normalize_lang_style(style)
            expr_style_stack.append(style)
            try:
                return fn_expr_render(
                    node=node,
                    templates=d_templates[style],
                    env=self.env,
                )
            finally:
                expr_style_stack.pop()

        self.env.globals["expr_render"] = _fn_expr_render
        self.env.filters["expr_render"] = _fn_expr_render

        stmt_styles = config_info.pop("stmt_styles", None) or {}
        stmt_styles["default"] = stmt_styles.get("default") or {"base_lang": "dsl"}
        d_stmt_templates = {
            style_name: create_stmt_render_template(style_name)
            for style_name in _KNOWN_STMT_STYLES.keys()
        }
        for style_name, stmt_style in stmt_styles.items():
            stmt_style = copy.deepcopy(stmt_style)
            if not isinstance(stmt_style, dict):
                raise ValueError(
                    "Renderer config %s stmt_styles.%s must be a mapping, got %s."
                    % (
                        self.config_file,
                        style_name,
                        type(stmt_style).__name__,
                    )
                )
            if "base_lang" not in stmt_style:
                raise ValueError(
                    "Renderer config %s stmt_styles.%s must define 'base_lang'."
                    % (
                        self.config_file,
                        style_name,
                    )
                )
            lang_style = stmt_style.pop("base_lang")
            d_stmt_templates[style_name] = create_stmt_render_template(
                lang_style=lang_style,
                ext_configs=stmt_style,
            )

        def _fn_stmt_render(
            node,
            style: str = "default",
            state_vars=None,
            var_types=None,
            visible_names=None,
            visible_var_types=None,
            indent: str = "    ",
            level: int = 0,
        ) -> str:
            style = _normalize_stmt_style(style)
            return fn_stmt_render(
                node=node,
                templates=d_stmt_templates[style],
                env=self.env,
                state_vars=self.env.globals.get("_stmt_default_state_vars")
                if state_vars is None
                else state_vars,
                var_types=self.env.globals.get("_stmt_default_var_types")
                if var_types is None
                else var_types,
                visible_names=visible_names,
                visible_var_types=visible_var_types,
                indent=indent,
                level=level,
            )

        def _fn_stmts_render(
            nodes,
            style: str = "default",
            state_vars=None,
            var_types=None,
            visible_names=None,
            visible_var_types=None,
            indent: str = "    ",
            level: int = 0,
            sep: str = "\n",
        ) -> str:
            style = _normalize_stmt_style(style)
            return fn_stmts_render(
                nodes=nodes,
                templates=d_stmt_templates[style],
                env=self.env,
                state_vars=self.env.globals.get("_stmt_default_state_vars")
                if state_vars is None
                else state_vars,
                var_types=self.env.globals.get("_stmt_default_var_types")
                if var_types is None
                else var_types,
                visible_names=visible_names,
                visible_var_types=visible_var_types,
                indent=indent,
                level=level,
                sep=sep,
            )

        # Environment-aware helpers can check and reuse the configured formats.
        self.env.extend(_pyfcstm_stmt_styles=d_stmt_templates, _pyfcstm_expr_styles=d_templates)
        self.env.globals["stmt_render"] = _fn_stmt_render
        self.env.filters["stmt_render"] = _fn_stmt_render
        self.env.globals["stmts_render"] = _fn_stmts_render
        self.env.filters["stmts_render"] = _fn_stmts_render

        globals_ = config_info.pop("globals", None) or {}
        for name, value in globals_.items():
            self.env.globals[name] = process_item_to_object(value, env=self.env)

        filters_ = config_info.pop("filters", None) or {}
        for name, value in filters_.items():
            self.env.filters[name] = process_item_to_object(value, env=self.env)

        tests = config_info.pop("tests", None) or {}
        for name, value in tests.items():
            self.env.tests[name] = process_item_to_object(value, env=self.env)

        ignores = list(config_info.pop("ignores", None) or [])
        self._ignore_patterns.extend(ignores)

        self._features = frozenset(config_info.pop("features", None) or [])

    def _validate_config_info(self, config_info: Any) -> dict:
        """
        Validate and isolate the renderer configuration mapping.

        Empty configuration files are accepted as empty mappings for backward
        compatibility. Non-mapping roots and unknown top-level keys fail early
        with diagnostics that include the source path, the offending key, and
        the allowed key set. A deep copy is returned so later setup may consume
        nested style and config-item dictionaries without mutating the loaded
        YAML object held by callers or tests.

        :param config_info: Object loaded from ``config.yaml``.
        :type config_info: Any
        :return: Mutable configuration mapping for subsequent setup.
        :rtype: dict
        :raises ValueError: If the loaded root is not a mapping, has unknown
            top-level keys, or gives a top-level section an invalid type.

        Example::

            >>> renderer = StateMachineCodeRenderer.__new__(StateMachineCodeRenderer)
            >>> renderer.config_file = 'config.yaml'
            >>> renderer._validate_config_info(None)
            {}
        """
        if config_info is None:
            config_info = {}

        if not isinstance(config_info, dict):
            raise ValueError(
                "Renderer config %s must be a mapping, got %s."
                % (
                    self.config_file,
                    type(config_info).__name__,
                )
            )

        unknown_keys = sorted(
            set(config_info.keys()) - _CONFIG_ALLOWED_TOP_LEVEL_KEYS,
            key=str,
        )
        if unknown_keys:
            allowed_keys = ", ".join(sorted(_CONFIG_ALLOWED_TOP_LEVEL_KEYS))
            unknown_key_text = ", ".join(repr(key) for key in unknown_keys)
            raise ValueError(
                "Renderer config %s contains unknown top-level key(s): %s. "
                "Allowed keys: %s."
                % (
                    self.config_file,
                    unknown_key_text,
                    allowed_keys,
                )
            )

        for section_name in (
            "expr_styles",
            "stmt_styles",
            "globals",
            "filters",
            "tests",
        ):
            section_value = config_info.get(section_name)
            if section_value is not None and not isinstance(section_value, dict):
                raise ValueError(
                    "Renderer config %s top-level key %r must be a mapping, got %s."
                    % (
                        self.config_file,
                        section_name,
                        type(section_value).__name__,
                    )
                )

        features = config_info.get("features")
        if features is not None:
            if isinstance(features, (str, bytes)) or not isinstance(features, list):
                raise ValueError(
                    "Renderer config %s top-level key 'features' must be a list "
                    "of feature names, got %s."
                    % (
                        self.config_file,
                        type(features).__name__,
                    )
                )
            seen_features = set()
            for index, feature in enumerate(features):
                if not isinstance(feature, str):
                    raise ValueError(
                        "Renderer config %s features[%d] must be a string, got %s."
                        % (
                            self.config_file,
                            index,
                            type(feature).__name__,
                        )
                    )
                if feature not in _TEMPLATE_FEATURES:
                    raise ValueError(
                        "Renderer config %s declares unknown feature %r. "
                        "Supported features: %s."
                        % (
                            self.config_file,
                            feature,
                            ", ".join(_TEMPLATE_FEATURES),
                        )
                    )
                if feature in seen_features:
                    raise ValueError(
                        "Renderer config %s declares duplicate feature %r."
                        % (
                            self.config_file,
                            feature,
                        )
                    )
                seen_features.add(feature)

        ignore_patterns = config_info.get("ignores")
        if ignore_patterns is not None:
            if isinstance(ignore_patterns, (str, bytes)) or not isinstance(
                ignore_patterns, list
            ):
                raise ValueError(
                    "Renderer config %s top-level key 'ignores' must be a list "
                    "of string patterns, got %s."
                    % (
                        self.config_file,
                        type(ignore_patterns).__name__,
                    )
                )
            for index, pattern in enumerate(ignore_patterns):
                if not isinstance(pattern, str):
                    raise ValueError(
                        "Renderer config %s ignores[%d] must be a string pattern, got %s."
                        % (
                            self.config_file,
                            index,
                            type(pattern).__name__,
                        )
                    )

        return copy.deepcopy(config_info)

    @contextmanager
    def _statement_default_context(self, model: StateMachine) -> Iterator[None]:
        """
        Temporarily expose model variables as statement-render defaults.

        Statement rendering filters accept explicit ``state_vars`` and
        ``var_types`` arguments. Generated templates usually omit them, so the
        renderer provides the current model's persistent variables through
        environment globals for the duration of one rendered file and restores
        any previous values afterwards.

        :param model: State machine model being rendered.
        :type model: StateMachine
        :return: Context manager that restores previous globals on exit.
        :rtype: typing.ContextManager[None]

        Example::

            >>> from pyfcstm.model import StateMachine, State
            >>> root = State(name='Root', path=('Root',), substates={})
            >>> renderer = StateMachineCodeRenderer.__new__(StateMachineCodeRenderer)
            >>> renderer.env = create_env()
            >>> model = StateMachine(defines={}, root_state=root)
            >>> with renderer._statement_default_context(model):
            ...     renderer.env.globals['_stmt_default_state_vars']
            ()
        """
        previous_state_vars = self.env.globals.get(
            "_stmt_default_state_vars",
            _MISSING,
        )
        previous_var_types = self.env.globals.get(
            "_stmt_default_var_types",
            _MISSING,
        )
        previous_var_roles = self.env.globals.get("_stmt_default_var_roles", _MISSING)
        self.env.globals["_stmt_default_state_vars"] = tuple(model.defines.keys())
        self.env.globals["_stmt_default_var_types"] = {
            name: define.type for name, define in model.defines.items()
        }
        self.env.globals["_stmt_default_var_roles"] = {
            name: define.role.value for name, define in model.defines.items()
        }
        try:
            yield
        finally:
            if previous_state_vars is _MISSING:
                self.env.globals.pop("_stmt_default_state_vars", None)
            else:
                self.env.globals["_stmt_default_state_vars"] = previous_state_vars
            if previous_var_types is _MISSING:
                self.env.globals.pop("_stmt_default_var_types", None)
            else:
                self.env.globals["_stmt_default_var_types"] = previous_var_types
            if previous_var_roles is _MISSING:
                self.env.globals.pop("_stmt_default_var_roles", None)
            else:
                self.env.globals["_stmt_default_var_roles"] = previous_var_roles

    def _prepare_for_file_mapping(self) -> None:
        """
        Prepare file mappings for rendering or copying.

        This method walks through the template directory and creates mappings for:

        * ``.j2`` files: Rendered using Jinja2 and written without the ``.j2`` extension
        * Other files: Copied directly to the output directory

        Files matching the configured ignore patterns are excluded.
        """
        for root, _, files in os.walk(self.template_dir):
            for file in files:
                _, ext = os.path.splitext(file)
                current_file = os.path.abspath(os.path.join(root, file))
                rel_file = os.path.relpath(current_file, self.template_dir)
                if self._path_spec.match_file(rel_file):
                    continue
                if ext == ".j2":
                    current_file = self._links.get(rel_file.replace(os.sep, "/"), current_file)
                    rel_file = os.path.splitext(rel_file)[0]
                    self._file_mappings[rel_file] = partial(
                        self.render_one_file,
                        template_file=current_file,
                    )
                elif not os.path.samefile(current_file, self.config_file):
                    self._file_mappings[rel_file] = partial(
                        self.copy_one_file,
                        src_file=current_file,
                    )

    def render_one_file(
        self, model: StateMachine, output_file: str, template_file: str
    ) -> None:
        """
        Render a single template file.

        The template is read with automatic encoding detection and rendered
        with ``model`` as the only variable passed to the render call. Missing
        parent directories
        of ``output_file`` are created, and the result is written as UTF-8 with
        ``\\n`` line endings, replacing any existing file. :meth:`render` calls
        this method once for every ``.j2`` file that the ``ignores`` patterns
        do not exclude.

        :param model: The state machine model to render
        :type model: pyfcstm.model.model.StateMachine
        :param output_file: Path to the output file
        :type output_file: str
        :param template_file: Path to the template file
        :type template_file: str
        :return: ``None``.
        :rtype: None
        :raises jinja2.exceptions.TemplateError: If there is an error in the template;
            its ``name`` is the template file relative to the template directory
        :raises pyfcstm.utils.validate.ModelValidationError: If the model
            declares regions and the template does not declare the ``region``
            feature; nothing is written in that case.
        :raises IOError: If there is an error reading or writing files

        Example::

            >>> import os, tempfile
            >>> from pyfcstm.model import load_state_machine_from_text
            >>> from pyfcstm.render.render import StateMachineCodeRenderer
            >>> from pyfcstm.template import extract_template
            >>> machine = load_state_machine_from_text(
            ...     'state Demo { [*] -> Idle; state Idle; }'
            ... )
            >>> with tempfile.TemporaryDirectory() as work:
            ...     template_dir = extract_template('python', os.path.join(work, 'tpl'))
            ...     template_file = os.path.join(work, 'name.txt.j2')
            ...     with open(template_file, 'w') as stream:
            ...         _ = stream.write('{{ model.root_state.name }}')
            ...     output_file = os.path.join(work, 'sub', 'name.txt')
            ...     StateMachineCodeRenderer(template_dir).render_one_file(
            ...         machine, output_file, template_file
            ...     )
            ...     with open(output_file) as stream:
            ...         print(stream.read())
            Demo
        """
        self._require_declared_features(model)
        source = auto_decode(pathlib.Path(template_file).read_bytes())
        try:
            tp = self.env.from_string(source)
        except jinja2.TemplateSyntaxError as err:
            # from_string compiles an anonymous template, so the error cannot
            # say which file it came from; the caller knows.
            err.name = err.name or os.path.relpath(template_file, self.template_dir)
            raise
        _ensure_output_parent_dir(output_file)
        with self._statement_default_context(model):
            try:
                rendered = tp.render(model=model)
            except jinja2.TemplateError as err:
                # Same reason as above, for failures while the template runs.
                err.name = getattr(err, "name", None) or os.path.relpath(
                    template_file, self.template_dir
                )
                raise
            with open(output_file, "w", encoding="utf-8", newline="\n") as f:
                f.write(rendered)

    def copy_one_file(
        self, model: StateMachine, output_file: str, src_file: str
    ) -> None:
        """
        Copy a single file to the output directory.

        :param model: The state machine model (unused in this method)
        :type model: StateMachine
        :param output_file: Path to the output file
        :type output_file: str
        :param src_file: Path to the source file
        :type src_file: str
        :raises IOError: If there is an error copying the file
        """
        _ = model
        _ensure_output_parent_dir(output_file)
        shutil.copyfile(src_file, output_file)

    def render(
        self,
        model: StateMachine,
        output_dir: str,
        clear_previous_directory: bool = False,
    ) -> None:
        """
        Render the state machine model to the output directory.

        This method processes all template files and copies all other files
        from the template directory to the output directory according to the
        configured mappings.

        :param model: The state machine model to render
        :type model: StateMachine
        :param output_dir: Directory where the rendered files will be placed
        :type output_dir: str
        :param clear_previous_directory: Whether to clear the output directory before rendering,
            defaults to ``False``
        :type clear_previous_directory: bool, optional
        :return: ``None``.
        :rtype: None
        :raises IOError: If there is an error accessing or writing to the output directory
        :raises pyfcstm.utils.validate.ModelValidationError: If the model
            declares regions and the template does not declare the ``region``
            feature; the output directory is left untouched in that case, even
            with ``clear_previous_directory``.

        Example::

            >>> import os, tempfile
            >>> from pyfcstm.dsl import parse_with_grammar_entry
            >>> from pyfcstm.model import parse_dsl_node_to_state_machine
            >>> from pyfcstm.template import extract_template
            >>>
            >>> template_dir = extract_template('python', tempfile.mkdtemp())
            >>> dsl = 'state Demo {\\n    [*] -> Idle;\\n    state Idle;\\n}\\n'
            >>> machine = parse_dsl_node_to_state_machine(
            ...     parse_with_grammar_entry(dsl, 'state_machine_dsl')
            ... )
            >>> output_dir = tempfile.mkdtemp()
            >>> renderer = StateMachineCodeRenderer(template_dir)
            >>> renderer.render(machine, output_dir, clear_previous_directory=True)
            >>> os.path.isfile(os.path.join(output_dir, 'machine.py'))
            True
        """
        self._require_declared_features(model)
        output_dir = os.path.abspath(output_dir)
        os.makedirs(output_dir, exist_ok=True)
        if clear_previous_directory:
            for file in os.listdir(output_dir):
                dst_file = os.path.join(output_dir, file)
                if os.path.islink(dst_file):
                    os.unlink(dst_file)
                elif os.path.isfile(dst_file):
                    os.remove(dst_file)
                elif os.path.isdir(dst_file):
                    shutil.rmtree(dst_file)
                else:
                    warnings.warn(
                        f"Unable to clean file {dst_file!r}."
                    )  # pragma: no cover

        for rel_file, fn_op in self._file_mappings.items():
            dst_file = os.path.join(output_dir, rel_file)
            fn_op(model=model, output_file=dst_file)
