"""
Logging utilities for pyfcstm.

This module provides centralized logging configuration for the pyfcstm package.
"""
import logging
import sys
import traceback
from typing import Any


def get_logger(name: str = 'pyfcstm') -> logging.Logger:
    """
    Get a logger instance for pyfcstm.

    This helper only retrieves the logger. Handler configuration, formatter
    selection, and effective log levels are intentionally left to the caller.

    :param name: Logger name, defaults to ``'pyfcstm'``
    :type name: str, optional
    :return: Logger instance.
    :rtype: logging.Logger

    Example::

        >>> from pyfcstm.utils.logging import get_logger
        >>> logger = get_logger('pyfcstm.mymodule')
        >>> logger.name
        'pyfcstm.mymodule'
    """
    return logging.getLogger(name)


def report_degradation(logger: logging.Logger, message: str, *args: Any) -> None:
    """
    Record a degradation from a cleanup path, tolerating a broken backend.

    ``Handler.emit`` is a user extension point, and a handler or filter that
    raises propagates to whoever logged.  Every call here is inside a
    ``finally`` where an exception may already be travelling, so an ordinary
    backend failure must not replace it with a complaint about a log line.

    The narrower guarantee is deliberate: ``SystemExit`` and
    ``KeyboardInterrupt`` pass through, because swallowing an interrupt is
    worse than the report it would hide.  Where a report *cannot* be allowed to
    interrupt anything -- between a document being written and ``os.replace``
    making it the target -- it is not routed here at all; it is collected and
    emitted afterwards.

    :param logger: Logger the degradation is recorded on.
    :type logger: logging.Logger
    :param message: ``%``-style format string.
    :type message: str
    :param args: Values for the format string.
    :type args: object
    :return: ``None``.
    :rtype: None
    """
    # Nothing exercises the tolerance below: reaching it needs a `logging`
    # handler that raises, which no caller can arrange. Changes here are changes
    # to code no test will catch.
    try:
        logger.warning(message, *args)
    except Exception:
        # Every class a logging backend can raise short of BaseException. There
        # is no narrower set to name: the exception comes from third-party
        # handler code rather than from any call this module makes, and it must
        # not replace whatever is already travelling through the `finally` this
        # is called from.
        #
        # Not dropped, though. `logging.Handler.handleError` sets the precedent:
        # when the logging machinery itself fails, the traceback goes to stderr
        # under `raiseExceptions`. Swallowing without a trace is what CLAUDE.md
        # forbids, and it would be a poor answer to a round spent adding
        # observability elsewhere.
        if logging.raiseExceptions:
            # Written in two independent attempts. Interpolating the
            # degradation and the traceback into one string means one bad
            # argument -- a `__str__` that raises, a stray `%` -- takes both
            # down, and this is the last place either can be said. The
            # degradation goes first because it is what the reader must act
            # on; the traceback only names the handler that broke.
            failure = traceback.format_exc()
            try:
                sys.stderr.write("pyfcstm: %s\n" % (message % args))
            except Exception:
                # An argument whose `__str__` raises, or a format string whose
                # placeholders do not match. The unformatted message is still
                # worth more than silence.
                try:
                    sys.stderr.write("pyfcstm: %s %r\n" % (message, args))
                except Exception:
                    # stderr itself is unusable; the attempt below will say so
                    # if it can.
                    pass
            try:
                sys.stderr.write(
                    "pyfcstm: logging failed while reporting it: %s\n" % failure
                )
            except Exception:
                # ValueError from a closed stream, OSError from one whose
                # descriptor has gone, AttributeError from a replacement that
                # is not file-like, and whatever `format_exc` raises on an
                # exotic exception. There is no third place to put this, and
                # raising would cost the caller their work.
                #
                # `Exception`, not `BaseException`: an interrupt arriving while
                # this line runs is the user's, and swallowing it here is the
                # same mistake as swallowing it one frame up.
                pass

