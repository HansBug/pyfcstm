"""
Load trusted FCSTM models through the private CPython extension.

:mod:`pyfcstm_native._driver` owns the dynamic library handles, mutable
sessions, and replay buffers. The extension and :mod:`pyfcstm` must have
the same release version. Application code should use
:class:`pyfcstm.simulate.CompiledSimulationFactory` to validate a model
and select its compiler before creating sessions.

The driver runs the generated C code in the current process. A library
can outlive the factory that loaded it while sessions or input packets
still reference it. Only load artifacts from a trusted build directory.

A quick installation check::

    >>> from pyfcstm_native import _driver
    >>> callable(_driver.open_model)
    True
"""
