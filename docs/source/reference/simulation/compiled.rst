Compiled simulation reference
=============================

Import these types from ``pyfcstm.simulate``. The
:doc:`worked example <../../how_to/simulation/compiled>` covers ordinary
cycles, feedback, continuous replay and independent cases. See the
:doc:`tutorial </tutorials/compiled_simulation/index>` for a complete program
and :doc:`architecture </explanations/compiled_simulation/index>` for the
lifetime of each library.

Runtime contract
----------------

``SimulationRuntimeBase`` is the common abstract class. Its abstract method
is ``cycle(events=None, *, trace=False, inputs=None, diagnostics=False)``,
returning a ``CycleResult``. The class declares the shared state attributes.
Consumers can read ``state_machine``, ``configuration``, ``current_state``,
``vars``, ``control_variables``, ``outputs``, ``parameters``, ``last_inputs``,
``cycle_count``, ``is_ended``, ``is_error_state``, ``error_info``,
``input_source_error`` and ``capabilities``.

.. list-table:: Choosing a runtime
   :header-rows: 1
   :widths: 34 33 33

   * - Operation
     - ``SimulationRuntime``
     - ``CompiledSimulationRuntime``
   * - Ordinary cycle, ordered events, short names, input sources and history
     - Yes
     - Yes
   * - Python abstract handlers, trace, decision diagnostics
     - Yes
     - Raises ``UnsupportedSimulationFeature`` before sampling
   * - Live scalar binding and continuous replay
     - Unavailable
     - Check ``"bind_step"`` and ``"run_many"`` in ``runtime.capabilities``
   * - Independent cases
     - Create a fresh runtime for each
     - Call ``factory.run_cases``

The CLI continues to use ``SimulationRuntime``. A compiled factory raises
an error on build failure. It never switches engines. The compiled runtime
uses the built-in C template for transition selection, ordered regions,
Delta, termination, arithmetic and failure handling. Only prepare trusted
models, compiler arguments, launchers and toolchain files. Code from the
generated library executes inside the Python process.

The C template compares signed 64-bit integers with ``double`` values without
first rounding the integer to ``double``. For example, an ``int`` input of
``9007199254740993`` is greater than ``9007199254740992.0``. This applies to
guards and actions in every compiled execution mode. Assigning the input to
a ``float`` variable before the comparison can already discard the low bit.
Keep integer intermediates, including products and powers, within the
signed 64-bit range. See the :doc:`native target limits
<../builtin_templates/index>` and `integer limits
<https://github.com/HansBug/pyfcstm/issues/254>`_.

Factory, toolchain and cache
----------------------------

``CompiledSimulationFactory(model, *, compiler="auto", cache_dir=None)``
stores a parsed model and its build request. Keep the model unchanged.
``prepare()`` returns the factory. Entering its context or calling
``create``, ``pack_steps``, ``pack_cases`` or ``run_cases`` also prepares it.
While open, one factory loads the model once.

.. list-table:: Compiler selection
   :header-rows: 1
   :widths: 30 70

   * - Request
     - Meaning
   * - ``"auto"``
     - CMake honors an explicit toolchain or ``CC``. Otherwise, it probes a
       default host compiler, then Clang if available. If neither produces a
       usable library it selects the installed ``ziglang`` compiler.
   * - ``"system"``
     - Use the host probes without the packaged Zig fallback.
   * - ``"zig"``
     - Request the installed pip Zig compiler directly.
   * - Executable name, path or command sequence
     - Use that driver and its required arguments. Explicit selections and
       model build errors are final. Use a compiler for the running Python ABI.
   * - ``CompilerSpec(...)``
     - Add arguments, a launcher, environment overrides or a CMake toolchain.

The following are separate examples. Adapt paths and options to the system.

.. code-block:: python

   from pathlib import Path
   from pyfcstm.simulate import CompilerSpec

   gcc = CompilerSpec(Path("/opt/gcc/bin/gcc"), compile_options=("-O2",))
   clang = CompilerSpec("clang", launcher=("ccache",), env={"CC": None})
   driver = CompilerSpec(("/opt/zig/zig", "cc"))
   sdk = CompilerSpec(toolchain_file="host.cmake", env={"CC": None})

Pass a spec as ``compiler=...``. ``launcher``, ``compile_options`` and
``link_options`` take sequences of separate arguments. Compile and link
options retain their order, including repeated switches. Use a wrapper for
fixed driver arguments containing whitespace or literal semicolons.
``env`` overrides the build environment. A value of ``None`` removes a
variable. A toolchain file requires automatic mode and no competing ``CC``.
The compiler must produce code loadable by the current interpreter.
The factory does not install or download compilers.

``pyfcstm[native]`` provides a version-matched ``pyfcstm-native`` CPython
extension, CMake and Ninja. ``pyfcstm[compiled]`` adds ``ziglang``.
Both require ``pyfcstm-native==V`` for main package version ``V``. The driver
has no Python package dependencies. During preparation a missing or different
binary version raises ``CompiledSimulationBuildError`` at stage ``load``.
Restart the interpreter after replacing an extension.
Select a version with wheels for your Python version and architecture.

The driver targets standard CPython with the GIL enabled. The release
workflow builds each wheel from a common source archive using
`cibuildwheel <https://cibuildwheel.pypa.io/>`_. Its wheel tests compile
a real generated model and exercise the installed extension.

.. list-table:: Driver wheel targets
   :header-rows: 1
   :widths: 20 52 28

   * - System
     - CPU
     - CPython
   * - Linux
     - x86-64, i686, AArch64
     - 3.7–3.14
   * - Linux
     - ARMv7
     - 3.9–3.14
   * - Windows
     - x64, x86
     - 3.7–3.14
   * - Windows
     - ARM64
     - 3.9–3.14
   * - macOS
     - Intel
     - 3.7–3.14
   * - macOS
     - Apple Silicon
     - 3.8–3.14

Linux targets include both ``manylinux`` and ``musllinux_1_2``. The glibc
baseline is 2.17 on x86 and AArch64 and 2.31 on ARMv7.
The release workflow also tests the public API with full offline installs
on glibc x86-64, glibc AArch64 (3.8+), Windows x64 and both macOS CPUs.
The Linux ARMv7 job runs the driver tests under QEMU.

Check all dependencies before deploying. For example, native Windows ARM64
and Alpine Linux may need a separate source build of the required Z3 solver.
The driver wheel alone cannot supply these dependencies. Free-threaded
CPython, PyPy and Windows 7 are outside this native matrix.

The default local cache is ``~/.cache/pyfcstm/simulation``. Use a private,
writable directory that permits loading native libraries. On POSIX, the
cache must belong to the user and deny group and other writes. Use a
private Windows ACL. The generated sources, model layout, private ABI,
build request, discovered tools and tracked CMake inputs determine reuse.
A toolchain file can select a compiler or linker launcher. The cache
tracks its resolved program and file arguments. Forced includes and
response files can introduce further dependencies. When detected,
they cause a fresh build for each new factory.
An existing factory avoids rendering. A new factory renders again and
validates the cached image before loading it. Use a fresh ``cache_dir``
when changing undeclared inputs to a custom wrapper or SDK. If removing
a cache, close its users first, especially on Windows where DLLs may
remain locked.

Windows build tools can hit their path limit while probing the compiler.
When the toolchain directory under ``cache_dir`` exceeds 128 UTF-16 code
units, the factory builds in a private temporary directory. The DLL and its
index stay in the requested cache. Reopening the same model still avoids
compilation. A new model needs a fresh CMake configuration in this mode.
For frequent model changes, choose a short cache path. Keep the Windows
temporary directory path short as well.

``factory.build_info`` is ``None`` before preparation and after closing.
While prepared it gives the cache outcome (``miss``, ``disk`` or ``memory``),
``render_seconds`` and ``load_seconds``. Its ``library`` field exposes the
actual compiler, arguments, version, selection origin, target, path,
``configure_seconds`` and ``build_seconds``. A disk or memory hit has zero
configure and build time. ``CompiledSimulationBuildError`` exposes ``stage``,
``compiler`` and a bounded ``log``. Check the stage and remove sensitive
paths or options before sharing a diagnostic.

Live execution
--------------

``factory.create(abstract_error_mode="raise", history_size=None, initial_state=None, initial_vars=None, parameters=None, input_source=None)``
creates an independent instance. Cold starts allow partial overrides.
Hot starts require all persistent variables and all declared parameters.
Provide a state, state path or configuration owned by the same model.
Bind every declared input at construction as described in :doc:`inputs`.
``history_size=None`` retains all ordinary cycles, a positive integer
limits the history and zero disables it and releases previous entries.
The compiled value mappings
are read-only snapshots.

* ``cycle`` accepts ordinary input overrides. The underlying source is
  still read and advanced. A source advancement failure leaves the
  previous committed state visible and sets ``input_source_error``.
  Create a new instance to continue. Model expression errors propagate
  as simulation exceptions.
* ``bind_step`` and ``run_many`` require zero history and either no
  inputs or plain numeric constants bound as sources. An object that
  implements a constant input pattern still has a source lifecycle.
  Integrated providers require ordinary cycles even with no input slots.
  Changing the history setting can disable a previously returned binding.
* ``runtime.bind_step(observe, *, inputs=None, event_choices=())`` returns
  a callable accepting one tuple. Select one persistent variable or output.
  The default input order is declaration order. A supplied order must list
  every input exactly once. Integer columns require a built-in ``int``,
  float columns a finite built-in ``float`` or ``int``. Booleans are rejected.
  With a nonempty event table, append a zero-based event slot or ``-1`` for
  no event. Each choice must be unique. A call after termination returns
  the last scalar without committing another step.
* ``runtime.run_many(steps, *, observe=(), record="last", transitions=False)``
  continues the instance and returns one ``RunResult``. It stops at the
  first model error or termination. ``factory.pack_steps(steps)`` produces
  a reusable ``PackedSteps``. After an interrupt, inspect ``cycle_count``
  to determine the committed prefix. An input generator can read the last
  committed snapshot during packing. The whole segment is packed before
  it runs, so use a bound step when the next input depends on each result.
* Use one instance per concurrent live execution. A factory and its
  instances support context management and idempotent ``close()``.
  Closing a factory prevents new work through that factory. Existing
  instances retain the library. Closing an instance invalidates its bindings.

Pass an event to a bound call
------------------------------

A nonempty event table adds one required integer to every row. Here ``0``
selects the first entry, ``Count.Start``, and ``-1`` means no event.
Keep the last column even on a tick without an event.

.. testcode::

   from pyfcstm.model import load_state_machine_from_text
   from pyfcstm.simulate import CompiledSimulationFactory

   model = load_state_machine_from_text("""
       input int add;
       output int total = 0;
       state Count {
           event Start;
           [*] -> Idle;
           state Idle;
           state On { during { total = total + add; } }
           Idle -> On : /Start;
       }
   """)
   with CompiledSimulationFactory(model) as factory:
       with factory.create(input_source={"add": 0}, history_size=0) as live:
           step = live.bind_step("total", event_choices=("Count.Start",))
           print(step((2, -1)), step((5, 0)), step((3, -1)))

.. testoutput::

   0 5 8

The first tick enters ``Idle`` and ignores the two. The second receives
the start event, enters ``On`` and adds five immediately. The third adds
three without an event. For several ordered events on one tick, use
``cycle`` or ``SimulationStep``.

The event table takes full paths or event objects from this model. With the
single entry above, ``step((3,))`` omits the slot and ``step((3, 1))``
selects a nonexistent second event. Both raise ``ValueError``.
``step((3, True))`` raises ``TypeError`` because a Boolean is not a valid
slot. These errors leave the count at three. Retry with ``step((3, -1))``
inside the same context to reach eleven on tick four. Without a persistent
variable to observe, ``bind_step`` is absent from ``capabilities``.

Cases and observations
----------------------

``factory.run_cases(cases, *, observe=(), record="last", transitions=False, on_error="continue")``
runs independent cases in input order. The caller supplies concrete data.
There is no built-in case generator or property checker.

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Type
     - Contract
   * - ``SimulationStep(inputs, events=())``
     - Complete mapping and ordered events, including duplicates. Use a
       canonical path or a model-owned event. A mapping alone denotes an
       event-free row. Use ``{}`` for a model without inputs.
   * - ``SimulationCase(steps, *, prefix=(), initial_state=None, initial_vars=None, parameters=None)``
     - A fresh start followed by a prefix and the test segment. An iterable
       of rows alone uses cold defaults and no prefix.
   * - ``PackedCases``
     - ``factory.pack_cases(cases)`` validates the entire input and creates
       model-specific buffers. ``packed.case(i)`` returns the concrete case.
       Use ``case.to_dict()`` and ``SimulationCase.from_dict(data)`` for replay.
   * - ``BatchResult``
     - Read-only sequence with length, indexing, slicing, iteration and
       ``first_error``. Indexing materializes that case. An empty batch has
       length zero. Results can outlive the factory.

``observe`` is a sequence of distinct persistent names, for example
``("reading",)``. A ``RunResult`` has the following fields.

* ``status`` is ``completed``, ``ended``, ``error`` or ``not_run``. The last
  means an earlier error stopped the batch under ``on_error="stop"``.
  The default continues with a fresh start for the next case.
* ``prefix_committed`` and ``committed`` count successful prefix and test
  steps separately, including Delta and termination. A prefix that
  terminates the model leaves the test count at zero.
* ``last`` holds selected values after the last commit, or the starting
  values for an empty run. It is ``None`` for failed initialization and
  unstarted cases. ``record="steps"`` adds read-only test-segment
  ``columns`` and ``delta_flags``.
* ``transitions=True`` adds per-cycle ``prefix_transitions`` and
  ``transitions``. Each ``CommittedTransition`` carries a model-specific
  ``transition_id`` and optional ``event_id`` and ``event`` path.
* ``error`` is ``None`` or a ``RunError`` with ``case_index``, ``phase``,
  ``step_index``, ``kind`` and ``message``. Indices start at zero. Phases
  are ``init``, ``prefix`` and ``steps``. Initialization has no step index.
  A continuous run has no case index.

An invalid concrete row raises ``BatchInputError`` during validation, before
any step runs. Check its case, phase and step indices. Invalid observation
settings can also raise ``ValueError``. Memory exhaustion, interrupts and
build failures propagate separately.

Locate and repair a validation error
-------------------------------------

This negative example deliberately omits ``add`` in the second row.
A continuous run has no case index. The first row is valid but validation
rejects the whole segment before advancing the instance. Retry the repaired
rows on the same instance.

.. testcode::

   from pyfcstm.model import load_state_machine_from_text
   from pyfcstm.simulate import BatchInputError, CompiledSimulationFactory

   model = load_state_machine_from_text("""
       input int add;
       output int total = 0;
       state Count {
           [*] -> On;
           state On { during { total = total + add; } }
       }
   """)
   with CompiledSimulationFactory(model) as factory:
       with factory.create(input_source={"add": 0}, history_size=0) as live:
           try:
               live.run_many([{"add": 2}, {}])
           except BatchInputError as error:
               # The second row of run_many omits the required input.
               print(error.case_index, error.phase, error.step_index, live.cycle_count)
           fixed = live.run_many([{"add": 2}, {"add": 3}], observe=("total",))
           print(fixed.status, fixed.committed, fixed.last["total"])

.. testoutput::

   None steps 1 0
   completed 2 5

In the :doc:`meter </tutorials/compiled_simulation/index>`, division by zero
occurs during execution. Earlier successful ticks stay committed. The
:doc:`tank </how_to/simulation/random_cases>` shows how a completed case can
still fail an application check.
