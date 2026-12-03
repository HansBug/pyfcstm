"""
Boundaries that turn failures a user can cause into controlled CLI errors.

Every ``pyfcstm`` command reads an FCSTM model, and several read a template
directory or write a result. Each of those steps fails in ways that are the
user's to fix, not bugs, and each used to be handled (or forgotten) command by
command. This module is the single place that knows which exception classes
those steps raise and how to word them, so every command reports the same
failure the same way:

* :func:`load_model_or_fail` - read, decode, parse and assemble an FCSTM file
* :func:`model_input` - the same guard around a caller-owned loading body
* :func:`write_or_fail` - run a write and report a filesystem failure
* :func:`diagnostic_detail` - render diagnostics as the detail block of an error

Anything outside the documented exception classes is not caught here, so a real
bug still reaches :func:`pyfcstm.entry.base.command_wrap` and is reported as an
internal error.

Example::

    >>> from pyfcstm.entry.errors import load_model_or_fail
    >>> with open('machine.fcstm', 'w') as handle:
    ...     _ = handle.write('state Root;')
    >>> load_model_or_fail('machine.fcstm').root_state.name
    'Root'
"""

import os
import pathlib
from contextlib import contextmanager
from typing import Iterable, Iterator, List, Optional

from .base import ClickErrorException
from ..diagnostics.inspect_render import HumanRenderOptions, render_diagnostic_block
from ..dsl.error import (
    DuplicateModelDocumentation,
    GrammarItemError,
    GrammarParseError,
    MalformedModelDocumentation,
    SyntaxFailError,
)
from ..model import load_state_machine_from_file
from ..utils import auto_decode
from ..utils.validate import ModelDiagnostic, ModelValidationError, Span

_PLAIN = HumanRenderOptions(color_enabled=False)


def _grammar_item_diagnostic(item: GrammarItemError) -> ModelDiagnostic:
    """
    Describe one parser failure as a diagnostic that can be drawn with an excerpt.

    :param item: One entry of :attr:`pyfcstm.dsl.error.GrammarParseError.errors`.
    :type item: pyfcstm.dsl.error.GrammarItemError
    :return: A diagnostic whose span is one-based, or without a span when the
        parser did not report a position.
    :rtype: pyfcstm.utils.validate.ModelDiagnostic
    """
    if isinstance(item, SyntaxFailError):
        # ANTLR counts columns from 0; diagnostics count from 1.
        return ModelDiagnostic(
            code='syntax error',
            severity='error',
            message=item.msg,
            span=Span(line=item.line, column=item.column + 1),
        )
    if isinstance(item, MalformedModelDocumentation):
        # The exception already converted its column to one-based.
        return ModelDiagnostic(
            code='malformed documentation',
            severity='error',
            message=str(item),
            span=Span(line=item.line, column=item.column),
        )
    if isinstance(item, DuplicateModelDocumentation):
        return ModelDiagnostic(
            code='duplicate documentation',
            severity='error',
            message=str(item),
            span=Span(
                line=item.leading_token.line,
                column=item.leading_token.column + 1,
            ),
        )
    # Ambiguity, full-context, context-sensitivity and unfinished-parse reports
    # carry no usable position.
    return ModelDiagnostic(code='parse error', severity='error', message=str(item))


def _input_failure(path: str, err: Exception) -> ClickErrorException:
    """
    Word a failure to read or decode the model file.

    :param path: Path as the user wrote it.
    :type path: str
    :param err: The :class:`OSError` or :class:`UnicodeDecodeError` raised.
    :type err: Exception
    :return: The error to raise.
    :rtype: pyfcstm.entry.base.ClickErrorException
    """
    if isinstance(err, FileNotFoundError):
        return ClickErrorException('Input DSL file not found: %s' % path)
    if isinstance(err, UnicodeDecodeError):
        return ClickErrorException('Failed to decode input DSL file %s: %s' % (path, err))
    return ClickErrorException('Failed to read input DSL file %s: %s' % (path, err))


def diagnostic_detail(
    diagnostics: Iterable[ModelDiagnostic],
    *,
    source_text: Optional[str],
    input_path: Optional[str],
) -> str:
    """
    Render diagnostics as the detail block of a controlled error.

    :param diagnostics: Diagnostics to draw, in the order they should appear.
    :type diagnostics: Iterable[pyfcstm.utils.validate.ModelDiagnostic]
    :param source_text: Text of the file the diagnostics point into, or ``None``.
    :type source_text: Optional[str]
    :param input_path: Path written in each ``-->`` location line, or ``None``.
    :type input_path: Optional[str]
    :return: Blocks separated by one blank line.
    :rtype: str

    Example::

        >>> from pyfcstm.entry.errors import diagnostic_detail
        >>> from pyfcstm.utils.validate import ModelDiagnostic, Span
        >>> item = ModelDiagnostic('E_X', 'error', 'bad thing', span=Span(1, 3))
        >>> print(diagnostic_detail([item], source_text='ab cd', input_path='m.fcstm'))
        [ERROR] E_X
          bad thing
          --> m.fcstm:1:3
           |
         1 | ab cd
           |   ^
           |
    """
    blocks = []  # type: List[str]
    for item in diagnostics:
        own_path = (item.refs or {}).get('source_path')
        if own_path and input_path and os.path.abspath(own_path) != os.path.abspath(input_path):
            # The diagnostic lives in an imported file; its text is not at hand,
            # so name the file instead of drawing the wrong excerpt.
            lines = render_diagnostic_block(
                item, source_text=None, input_path=own_path, options=_PLAIN
            )
        else:
            lines = render_diagnostic_block(
                item, source_text=source_text, input_path=input_path, options=_PLAIN
            )
        blocks.append('\n'.join(lines))
    return '\n\n'.join(blocks)


@contextmanager
def model_input(input_code_file) -> Iterator[str]:
    """
    Guard the loading of an FCSTM file and report every failure the user can cause.

    The file is read and decoded before the body runs, so its text is available
    for drawing source excerpts; failures of the body that come from the text
    itself (syntax, model validation) are reported with that excerpt.

    :param input_code_file: Path to the ``.fcstm`` file, as the user wrote it.
    :type input_code_file: str or os.PathLike
    :return: A context manager yielding the decoded source text.
    :raises pyfcstm.entry.base.ClickErrorException: If the file is missing,
        unreadable, not decodable, has a syntax error, or describes an invalid
        model.

    Example::

        >>> from pyfcstm.entry.errors import model_input
        >>> from pyfcstm.model import load_state_machine_from_file
        >>> with open('machine.fcstm', 'w') as handle:
        ...     _ = handle.write('state Root;')
        >>> with model_input('machine.fcstm') as text:
        ...     machine = load_state_machine_from_file('machine.fcstm')
        >>> text
        'state Root;'
    """
    path = os.fspath(input_code_file)
    try:
        text = auto_decode(pathlib.Path(path).read_bytes())
    except (OSError, UnicodeDecodeError) as err:
        # OSError: the path is missing, is a directory, or is not readable.
        # UnicodeDecodeError: auto_decode found no encoding that fits the bytes.
        raise _input_failure(path, err)

    try:
        yield text
    except GrammarParseError as err:
        # Syntax and lexical failures in the user's FCSTM text.
        raise ClickErrorException(
            'Failed to parse input DSL file %s' % path,
            detail=diagnostic_detail(
                [_grammar_item_diagnostic(item) for item in err.errors],
                source_text=text,
                input_path=path,
            ),
        )
    except (OSError, UnicodeDecodeError) as err:
        # The file changed after the read above, or an imported file cannot be
        # read or decoded; the loader reads from disk again.
        raise _input_failure(path, err)
    except ModelValidationError as err:
        # Contract violations after a valid parse, including a failed import.
        if err.diagnostics:
            detail = diagnostic_detail(
                err.diagnostics, source_text=text, input_path=path
            )
        else:
            detail = err.msg
        raise ClickErrorException(
            'Invalid state machine model in %s' % path, detail=detail
        )


def load_model_or_fail(input_code_file):
    """
    Load an FCSTM file, reporting every failure the user can cause.

    :param input_code_file: Path to the ``.fcstm`` file, as the user wrote it.
    :type input_code_file: str or os.PathLike
    :return: The assembled state machine.
    :rtype: pyfcstm.model.model.StateMachine
    :raises pyfcstm.entry.base.ClickErrorException: See :func:`model_input`.

    Example::

        >>> from pyfcstm.entry.base import ClickErrorException
        >>> from pyfcstm.entry.errors import load_model_or_fail
        >>> try:
        ...     load_model_or_fail('missing.fcstm')
        ... except ClickErrorException as error:
        ...     print(error.message)
        Input DSL file not found: missing.fcstm
    """
    with model_input(input_code_file):
        return load_state_machine_from_file(input_code_file)


@contextmanager
def write_or_fail(description: str, target) -> Iterator[None]:
    """
    Report a failed write of ``target`` as a controlled error.

    :param description: What was being written, for example
        ``'PlantUML output file'``; may be empty when the path alone says it.
    :type description: str
    :param target: Destination the user asked for.
    :type target: str or os.PathLike
    :return: A context manager guarding the write.
    :raises pyfcstm.entry.base.ClickErrorException: If the body raises
        :class:`OSError`.

    Example::

        >>> from pyfcstm.entry.base import ClickErrorException
        >>> from pyfcstm.entry.errors import write_or_fail
        >>> try:
        ...     with write_or_fail('output file', 'no-such-dir/out.txt'):
        ...         open('no-such-dir/out.txt', 'w')
        ... except ClickErrorException as error:
        ...     print(error.message.split(':')[0])
        Failed to write output file no-such-dir/out.txt
    """
    try:
        yield
    except OSError as err:
        # FileNotFoundError, NotADirectoryError, IsADirectoryError and
        # PermissionError from creating or writing the destination.
        raise ClickErrorException(
            'Failed to write %s: %s'
            % (' '.join(part for part in (description, str(target)) if part), err)
        )
