"""
Utility helpers package for :mod:`pyfcstm`.

This package provides a consolidated import location for frequently used utility
functions, interfaces, and exceptions within :mod:`pyfcstm`. The exported
symbols cover atomic file replacement, binary detection, decoding utilities,
documentation formatting,
Jinja2 environment configuration, JSON/YAML serialization interfaces, safe
string handling, text normalization, value parsing, and validation helpers.

The package exposes the following main components:

* :func:`atomic_write_text` - Replace a file with text, all or nothing
* :func:`atomic_write_bytes` - Replace a file with bytes, all or nothing
* :func:`remove_quietly` - Remove a temporary file, reporting rather than raising
* :func:`get_logger` - Get the package logger for a module
* :func:`report_degradation` - Record a cleanup-path problem without raising
* :func:`is_binary_file` - Detect whether a file is binary by inspecting its bytes
* :func:`auto_decode` - Decode bytes by trying multiple encodings
* :func:`format_multiline_comment` - Normalize multiline comments from parsers
* :func:`add_builtins_to_env` - Register Python built-ins in a Jinja2 environment
* :func:`add_settings_for_env` - Apply common filters and globals to Jinja2
* :func:`to_c_path_identifier` - Build collision-resistant C path identifiers
* :func:`to_c_public_identifier` - Build public C/C++ identifiers that avoid reserved forms
* :func:`to_c_public_macro_identifier` - Build public C/C++ macro identifiers
* :func:`is_c_public_identifier_reserved` - Detect reserved public C/C++ identifier shapes
* :class:`IJsonOp` - Interface for JSON/YAML serialization
* :func:`sequence_safe` - Build a safe underscore-separated identifier
* :func:`normalize` - Normalize text to identifier-friendly form
* :func:`to_identifier` - Convert text to a valid identifier format
* :func:`to_c_identifier` - Convert text to a C/C++-safe identifier
* :func:`to_cpp_identifier` - Convert text to a C/C++-safe identifier via ``cpp`` alias
* :func:`to_python_identifier` - Convert text to a Python-safe identifier
* :func:`to_java_identifier` - Convert text to a Java-safe identifier
* :func:`to_ruby_identifier` - Convert text to a Ruby-safe identifier
* :func:`to_ts_identifier` - Convert text to a TypeScript-safe identifier
* :func:`to_js_identifier` - Convert text to a JavaScript-safe identifier
* :func:`to_rust_identifier` - Convert text to a Rust-safe identifier
* :func:`to_go_identifier` - Convert text to a Go-safe identifier
* :func:`parse_value` - Parse string values to appropriate Python types
* :func:`parse_key_value_pairs` - Parse multiple key=value pairs into a dictionary
* :class:`ValidationError` - Base validation error exception
* :class:`ModelValidationError` - Aggregated validation error exception
* :class:`IValidatable` - Interface for objects with validation rules
* :class:`BoundedTable` - Table with an entry limit that is emptied when it is full
* :class:`ScopedMemo` - Per-thread table that exists only while a block runs

.. note::
   This package re-exports utilities from internal modules to provide a unified
   import path. The implementations reside in submodules such as
   :mod:`pyfcstm.utils.text` and :mod:`pyfcstm.utils.validate`.

Example::

    >>> from pyfcstm.utils import normalize, IJsonOp, parse_value
    >>> normalize("Hello World!")
    'Hello_World'
    >>> parse_value('42')
    42
"""

from .atomic import atomic_write_bytes, atomic_write_text, remove_quietly
from .binary import is_binary_file
from .cache import BoundedTable, ScopedMemo
from .decode import auto_decode
from .doc import (
    aggregate_documentation,
    format_multiline_comment,
    validate_documentation_for_export,
)
from .fixed import Int8, Int16, Int32, Int64, UInt8, UInt16, UInt32, UInt64
from .jinja2 import (
    add_builtins_to_env,
    add_settings_for_env,
    escape_python_docstring,
    markdown_fence,
    to_c_path_identifier,
    to_c_public_identifier,
    to_c_public_macro_identifier,
    is_c_public_identifier_reserved,
)
from .json import IJsonOp
from .logging import get_logger, report_degradation
from .parse import parse_value, parse_key_value_pairs
from .safe import sequence_safe
from .text import (
    normalize,
    to_identifier,
    to_c_identifier,
    to_cpp_identifier,
    to_python_identifier,
    to_java_identifier,
    to_ruby_identifier,
    to_ts_identifier,
    to_js_identifier,
    to_rust_identifier,
    to_go_identifier,
)
from .validate import (
    IValidatable,
    ModelDiagnostic,
    ModelLookupError,
    ModelValidationError,
    ModelValueError,
    Span,
    ValidationError,
)
