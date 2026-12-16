:orphan:

pyfcstm.simulate.compiled.\_toolchain
========================================================

.. currentmodule:: pyfcstm.simulate.compiled._toolchain

.. automodule:: pyfcstm.simulate.compiled._toolchain


CompilerSpec
-----------------------------------------------------

.. autoclass:: CompilerSpec
    :members: __init__,compiler,toolchain_file,launcher,compile_options,link_options,env


BuildRequest
-----------------------------------------------------

.. autoclass:: BuildRequest
    :members: cmake,ninja,zig,args,env


BuiltLibrary
-----------------------------------------------------

.. autoclass:: BuiltLibrary
    :members: path,origin,compiler,compiler_args,compiler_id,version,target,configure_seconds,build_seconds


resolve
-----------------------------------------------------

.. autofunction:: resolve


build\_model
-----------------------------------------------------

.. autofunction:: build_model
