"""Exception hierarchy for FCSTM bounded model checking queries.

The BMC package keeps query, encoding, and construction failures separate from
parser, solver, and verification-registry concerns.  These exceptions are plain
Python errors with stable names so later parser, binder, engine, and adapter
layers can raise structured failures without importing ``pyfcstm.verify``.

Design contracts:

* Error classes are intentionally thin and stable so parser, binder, engine, and
  adapter layers can share them without coupling to each other.
* :class:`BmcQueryParseError` is reserved for syntax-facing failures before a
  well-formed query object exists. :class:`InvalidBmcQuery` remains the
  structural query-model validation error after AST objects are being built.
* Query data-model validation uses these BMC-specific exceptions for structural
  failures, while expression category mix-ups still use normal Python type
  errors where that is more precise.

The module contains:

* :class:`BmcError` - Base class for all BMC-specific errors.
* :class:`BmcQueryParseError` - Syntax, lexical, entry-point, or parse-tree
  construction error.
* :class:`InvalidBmcQuery` - Query model or semantic-query validation error.
* :class:`UnsupportedBmcQuery` - Well-formed query that this implementation
  deliberately does not support yet.
* :class:`InvalidBmcEncoding` - Invalid symbolic encoding construction error.
* :class:`InvalidBmcDomain` - Invalid BMC model-domain construction error.
* :class:`BmcBuildError` - General BMC build or preparation error.
* :class:`BmcBuildLimitError` - A build limit the user can raise was reached.

Example::

    >>> from pyfcstm.bmc.errors import BmcError, InvalidBmcQuery
    >>> try:
    ...     raise InvalidBmcQuery("bad bound")
    ... except BmcError as err:
    ...     str(err)
    'bad bound'
"""


class BmcError(Exception):
    """Base class for FCSTM BMC failures.

    :param message: Human-readable error message.
    :type message: str

    Example::

        >>> err = BmcError("query failed")
        >>> str(err)
        'query failed'
    """


class BmcQueryParseError(BmcError):
    """Raised when ``.fbmcq`` text or parse trees cannot build BMC AST nodes.

    This exception covers lexical syntax diagnostics, parser syntax
    diagnostics, unfinished parsing, unknown text entry points, and parse-tree
    roots that the listener did not map to a BMC AST object. It deliberately
    does not cover model-aware validation or query structural validation, which
    use :class:`InvalidBmcQuery`.

    :param message: Human-readable parse failure message.
    :type message: str

    Example::

        >>> err = BmcQueryParseError("syntax error")
        >>> isinstance(err, BmcError)
        True
    """


class InvalidBmcQuery(BmcError):
    """Raised when a BMC query model is structurally invalid.

    :param message: Human-readable validation message.
    :type message: str

    Example::

        >>> err = InvalidBmcQuery("mode must be cold")
        >>> isinstance(err, BmcError)
        True
    """


class UnsupportedBmcQuery(BmcError):
    """Raised when a valid BMC query requests unsupported behavior.

    :param message: Human-readable unsupported-feature message.
    :type message: str

    Example::

        >>> err = UnsupportedBmcQuery("called() is not lowered yet")
        >>> isinstance(err, BmcError)
        True
    """


class InvalidBmcEncoding(BmcError):
    """Raised when symbolic BMC encoding data is internally inconsistent.

    :param message: Human-readable encoding message.
    :type message: str

    Example::

        >>> err = InvalidBmcEncoding("missing frame")
        >>> isinstance(err, BmcError)
        True
    """


class InvalidBmcDomain(BmcError):
    """Raised when BMC domain construction receives invalid data.

    :param message: Human-readable domain message.
    :type message: str

    Example::

        >>> err = InvalidBmcDomain("unknown state")
        >>> isinstance(err, BmcError)
        True
    """


class BmcBuildError(BmcError):
    """Raised when BMC preparation cannot build a usable context.

    :param message: Human-readable build message.
    :type message: str

    Example::

        >>> err = BmcBuildError("model binding failed")
        >>> isinstance(err, BmcError)
        True
    """


class UnsupportedBmcModel(BmcBuildError):
    """Raised when a model has a shape that the bounded relation cannot express.

    Unlike :class:`BmcBuildLimitError`, no option helps: the model needs a
    construct that bounded model checking does not unroll, so the only ways on
    are to change the model or to check it with the simulator.  Callers that
    want to tell the user this, instead of reporting an internal failure, catch
    this class.

    :param message: What the model contains and why it cannot be bounded.
    :type message: str

    Example::

        >>> err = UnsupportedBmcModel("a loop through pseudo states")
        >>> isinstance(err, BmcBuildError)
        True
        >>> isinstance(err, BmcBuildLimitError)
        False
    """


class BmcBuildLimitError(BmcBuildError):
    """Raised when building the relation reaches a limit of :class:`pyfcstm.bmc.engine.BmcOptions`.

    A limit is a property of the options, not a defect of the model or of the
    checker: the same model builds once the named option is raised, or the model
    is genuinely too deep or too loop-heavy to unroll. Callers that want to tell
    the user what to change read :attr:`option` instead of parsing the message.

    :param summary: What was exceeded, without advice.
    :type summary: str
    :param option: Name of the :class:`~pyfcstm.bmc.engine.BmcOptions` field
        whose value was exceeded.
    :type option: str
    :param advice: How to proceed through the Python API, defaults to ``None``.
    :type advice: str, optional

    :ivar summary: What was exceeded, without advice.
    :vartype summary: str
    :ivar option: Name of the option whose limit was reached.
    :vartype option: str
    :ivar advice: Advice appended to the message, or ``None``.
    :vartype advice: Optional[str]

    Example::

        >>> err = BmcBuildLimitError("too deep", "max_stack_depth", advice="raise it")
        >>> str(err)
        'too deep; raise it'
        >>> err.option
        'max_stack_depth'
        >>> isinstance(err, BmcBuildError)
        True
    """

    def __init__(self, summary, option, advice=None):
        self.summary = summary
        self.option = option
        self.advice = advice
        super().__init__("%s; %s" % (summary, advice) if advice else summary)


__all__ = [
    "BmcError",
    "BmcQueryParseError",
    "InvalidBmcQuery",
    "UnsupportedBmcQuery",
    "InvalidBmcEncoding",
    "InvalidBmcDomain",
    "BmcBuildError",
    "UnsupportedBmcModel",
    "BmcBuildLimitError",
]
