"""
Click command utilities and exception helpers for the :mod:`pyfcstm.entry` package.

This module provides standardized exception classes and a command wrapper that
integrates with :mod:`click` to ensure consistent error reporting in CLI
commands. It also includes a utility to print detailed exception information
with tracebacks for unexpected errors.

The main public components are:

* :class:`ClickWarningException` - Warning-style Click exception with yellow output
* :class:`ClickErrorException` - Error-style Click exception with red output
* :class:`KeyboardInterrupted` - Specialized warning for keyboard interrupts
* :func:`print_exception` - Pretty-print exception details with traceback
* :func:`command_wrap` - Decorator to wrap Click commands with standardized handling

Example::

    >>> import click
    >>> from pyfcstm.entry.base import command_wrap
    >>>
    >>> @click.command()
    ... @command_wrap()
    ... def main():
    ...     raise ValueError("Boom")
    ...
    >>> # Running the command prints a formatted error and exits.

"""

import builtins
import itertools
import os
import sys
import traceback
from functools import wraps, partial
from typing import Optional, IO, Callable, TypeVar

try:
    from typing import ParamSpec
except ImportError:
    from typing_extensions import ParamSpec

import click
from click.exceptions import ClickException

#: Shared Click context settings used by pyfcstm CLI command groups.
CONTEXT_SETTINGS = dict(
    help_option_names=['-h', '--help']
)

P = ParamSpec("P")
R = TypeVar("R")


#: Issue tracker named by the internal-error banner.
ISSUE_TRACKER_URL = 'https://github.com/HansBug/pyfcstm/issues'

#: Exit status of a command that stopped before it could produce its result.
EXIT_NO_RESULT = 2
#: Exit status of an internal error, following ``EX_SOFTWARE`` of ``sysexits.h``.
EXIT_INTERNAL_ERROR = 70
#: Exit status of an interrupted command, following the ``128 + SIGINT`` shell convention.
EXIT_INTERRUPTED = 130


def _color_override() -> Optional[bool]:
    """
    Decide whether diagnostic text must be written without color.

    The ``NO_COLOR`` convention (https://no-color.org) disables color whenever
    the variable is set to a non-empty value, even on a terminal. Otherwise the
    decision is left to :mod:`click`, which strips color from a stream that is
    not a terminal.

    :return: ``False`` when ``NO_COLOR`` forbids color, otherwise ``None``.
    :rtype: Optional[bool]
    """
    return False if os.environ.get('NO_COLOR') else None


class _ReportedException(ClickException):
    """
    Shared shape of a failure that is reported as text instead of a traceback.

    The shape is ``<Label>: <headline>``, then an optional detail block written
    verbatim, then an optional ``Hint: <text>`` line. ``message`` stays the bare
    headline so callers and tests can still match on it.

    :param message: One-line headline.
    :type message: str
    :param detail: Extra lines written under the headline, defaults to ``None``.
    :type detail: Optional[str], optional
    :param hint: One-line suggestion for what to do next, defaults to ``None``.
    :type hint: Optional[str], optional
    """

    #: Text placed before the headline.
    label = 'Error'
    #: Foreground color of the whole report.
    color = 'red'

    def __init__(self, message: str, detail: Optional[str] = None, hint: Optional[str] = None) -> None:
        ClickException.__init__(self, message)
        self.detail = detail
        self.hint = hint

    def show(self, file: Optional[IO] = None) -> None:
        """
        Write the report to ``sys.stderr``.

        :param file: Ignored; the report always goes to ``sys.stderr``.
        :type file: Optional[IO]
        """
        lines = ['%s: %s' % (self.label, self.format_message())]
        if self.detail:
            lines.append(self.detail)
        if self.hint:
            lines.append('Hint: %s' % self.hint)
        click.secho('\n'.join(lines), fg=self.color, file=sys.stderr, color=_color_override())


class ClickWarningException(_ReportedException):
    """
    Warning report written in yellow as ``Warning: <headline>``.

    :param message: One-line headline.
    :type message: str
    :param detail: Extra lines written under the headline, defaults to ``None``.
    :type detail: Optional[str], optional
    :param hint: One-line suggestion, defaults to ``None``.
    :type hint: Optional[str], optional
    """

    label = 'Warning'
    color = 'yellow'


class ClickErrorException(_ReportedException):
    """
    Error report written in red as ``Error: <headline>``.

    The exit status is ``2``: the command stopped before it could produce its
    result, the same status :mod:`click` uses for a usage error.

    :param message: One-line headline.
    :type message: str
    :param detail: Extra lines written under the headline, defaults to ``None``.
    :type detail: Optional[str], optional
    :param hint: One-line suggestion, defaults to ``None``.
    :type hint: Optional[str], optional

    Example::

        >>> from pyfcstm.entry.base import ClickErrorException
        >>> error = ClickErrorException('Input DSL file not found: a.fcstm', hint='check the path')
        >>> error.exit_code
        2
        >>> error.hint
        'check the path'
    """

    exit_code = EXIT_NO_RESULT


def print_exception(err: BaseException, print_func: Optional[Callable[..., None]] = None) -> None:
    """
    Print exception information, including a formatted traceback.

    The output includes the traceback header and frames (if available), followed
    by the exception class name and message. A custom ``print`` callable can be
    provided to control where output goes (e.g., a Click ``secho`` function).

    :param err: The exception object to display.
    :type err: BaseException
    :param print_func: Custom print function. If not provided, uses built-in ``print``.
    :type print_func: Optional[Callable[..., None]]
    :return: ``None``. The function prints directly to the output stream.
    :rtype: None

    Example::

        >>> try:
        ...     1 / 0
        ... except Exception as exc:
        ...     print_exception(exc)
        Traceback (most recent call last):
        ...
        ZeroDivisionError: division by zero
    """
    print_func = print_func or builtins.print

    lines = list(itertools.chain(*map(
        lambda x: x.splitlines(keepends=False),
        traceback.format_tb(err.__traceback__)
    )))

    if lines:
        print_func('Traceback (most recent call last):')
        print_func(os.linesep.join(lines))

    if len(err.args) == 0:
        print_func(f'{type(err).__name__}')
    elif len(err.args) == 1:
        print_func(f'{type(err).__name__}: {err.args[0]}')
    else:
        print_func(f'{type(err).__name__}: {err.args}')


class KeyboardInterrupted(ClickWarningException):
    """
    Exception class for handling keyboard interruptions.

    This exception is raised when the wrapped Click command receives a
    :class:`KeyboardInterrupt`. It is a warning-level exception with a specific
    exit code.

    :param msg: Custom message to display. Defaults to ``"Interrupted."``.
    :type msg: Optional[str]
    """
    exit_code = EXIT_INTERRUPTED

    def __init__(self, msg: Optional[str] = None) -> None:
        """
        Initialize the exception.

        :param msg: Custom message to display. Defaults to ``"Interrupted."``.
        :type msg: Optional[str]
        """
        ClickWarningException.__init__(self, msg or 'Interrupted.')


def command_wrap() -> Callable[[Callable[P, R]], Callable[P, R]]:
    """
    Decorator factory for wrapping Click commands with consistent error handling.

    The wrapper provides the following behavior:

    * Re-raises :class:`click.ClickException` without modification.
    * Converts :class:`KeyboardInterrupt` into :class:`KeyboardInterrupted`.
    * For any other exception, prints an ``Error: internal error`` banner naming the version and the
      issue tracker, outputs a traceback using :func:`print_exception`, and
      exits the current Click context with exit code ``70``.

    :return: A decorator that wraps Click command functions.
    :rtype: Callable[[Callable[..., R]], Callable[..., R]]

    Example::

        >>> import click
        >>> from pyfcstm.entry.base import command_wrap
        >>>
        >>> @click.command()
        ... @command_wrap()
        ... def main():
        ...     raise RuntimeError("Unexpected")
        ...
        >>> # Running the command emits a formatted error and exits with code 70.
    """

    def _decorator(func: Callable[P, R]) -> Callable[P, R]:
        @wraps(func)
        def _new_func(*args: P.args, **kwargs: P.kwargs) -> R:
            try:
                return func(*args, **kwargs)
            except ClickException:
                # Click's own user-facing errors already format themselves.
                raise
            except KeyboardInterrupt:
                # Translate Ctrl-C into our own typed sentinel so caller code
                # can pattern-match on it.
                raise KeyboardInterrupted
            except BaseException as err:
                # Top-of-stack CLI barrier: format *any* remaining failure
                # (``Exception`` subclasses AND ``SystemExit``-style escapes
                # that aren't ``KeyboardInterrupt``) into a friendly red
                # message and exit non-zero. This is the only place in the
                # codebase where ``BaseException`` is acceptable — it is the
                # last-resort process boundary for the ``pyfcstm`` console
                # script. The full traceback is still printed via
                # ``print_exception`` so the underlying bug stays diagnosable.
                from ..config.meta import __VERSION__

                click.secho(
                    'Error: internal error in pyfcstm %s; this is a bug, please report it at %s'
                    % (__VERSION__, ISSUE_TRACKER_URL),
                    fg='red', file=sys.stderr, color=_color_override(),
                )
                print_exception(err, partial(click.secho, fg='red', file=sys.stderr, color=_color_override()))
                click.get_current_context().exit(EXIT_INTERNAL_ERROR)

        return _new_func

    return _decorator
