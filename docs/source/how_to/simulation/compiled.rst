Run repeated simulations with a compiled model
================================================

Use one factory for a trusted model and create an instance for each live
simulation. Choose the call according to when you know the next input.

.. list-table::
   :header-rows: 1
   :widths: 49 51

   * - Task
     - Call
   * - Inspect events and inputs after a single cycle
     - ``runtime.cycle(...)``
   * - Decide the next row in Python from one output
     - ``step = runtime.bind_step("reading")``, then ``step(row)``
   * - Continue the current instance with a known sequence
     - ``runtime.run_many(rows, ...)``
   * - Start each example independently
     - ``factory.run_cases(cases, ...)``

Prepare the environment
-----------------------

For a release with matching CPython wheels, install one extra in the
interpreter that will run your simulation. If you have a working C compiler
and host SDK, use ``python -m pip install "pyfcstm[native]"``. To include a
compiler for machines such as a slim Debian container, use the following.

.. code-block:: bash

   python -m pip install "pyfcstm[compiled]"

Both extras install the driver, CMake and Ninja. The second also installs
Zig. Automatic selection checks the host compiler first. On Windows, launch
Python from a Visual Studio developer shell to use MSVC. No extra is needed
for ``SimulationRuntime`` or ``pyfcstm simulate``.

Download :download:`replay_cases.py` and run ``python replay_cases.py``.
The output identifies a deliberate failure in the second test step of the first case. The other case succeeds.

.. code-block:: console

   $ python replay_cases.py
   division_by_zero steps 1

Migrate construction before changing the loop
-----------------------------------------------

Keep the original ``cycle`` call. Annotate the function with the shared
abstract class ``SimulationRuntimeBase``. This standalone script uses the
old ``SimulationRuntime`` constructor and the new ``factory.create`` side
by side. Give them identical starts and inputs. Compare the count,
configuration, consumed events and output after every tick.

.. testcode::

   from pyfcstm.model import load_state_machine_from_text
   from pyfcstm.simulate import (
       CompiledSimulationFactory, SimulationRuntime, SimulationRuntimeBase,
   )

   model = load_state_machine_from_text("""
       input int add;
       output int total = 0;
       state Count {
           [*] -> On;
           state On { during { total = total + add; } }
       }
   """)

   def sample(runtime: SimulationRuntimeBase, value):
       tick = runtime.cycle(inputs={"add": value})
       return (runtime.cycle_count, str(runtime.configuration),
               tick.consumed_events, runtime.outputs["total"])

   options = dict(input_source={"add": 0}, history_size=0)
   baseline = SimulationRuntime(model, **options)
   with CompiledSimulationFactory(model) as factory:
       with factory.create(**options) as live:
           for value in (2, 3, 0):
               expected = sample(baseline, value)
               actual = sample(live, value)
               assert actual == expected
               print(*actual)
           print("bind_step" in live.capabilities)

.. testoutput::

   1 Count.On () 2
   2 Count.On () 5
   3 Count.On () 5
   True

The third tick leaves the output unchanged but increments the count. A
final-value comparison would miss a dropped tick. Give each runtime its own
stateful input source or use saved rows. A per-tick override still advances
the underlying source. Compare floats with a domain-specific tolerance and
start within the C template's numeric range.

* Keep ``SimulationRuntime`` for Python abstract handlers, trace or decision
  diagnostics. A build failure propagates without switching engines.
* Constant sources and zero history enable ``bind_step`` here. Try changing
  ``history_size`` to 8. The last line becomes ``False`` and the three ticks
  still work. Check ``capabilities`` again after changing history.
* The next section returns to the divisor model in ``replay_cases.py``. See :doc:`random_cases`
  for independent tests, :doc:`performance` for processes and timing, and
  :doc:`container` for offline deployment.

Compare one cycle and bind a feedback loop
-------------------------------------------

The model divides a parameter by a sampled integer. A function accepting
``SimulationRuntimeBase`` can use the same ordinary call on both runtimes.

.. literalinclude:: replay_cases.py
   :language: python
   :end-before: def feedback(factory)

The next function runs one ordinary cycle, then feeds each scalar back into
Python's next decision. The bound function takes a **tuple** containing every
input. With a single input the trailing comma matters. The final two rows
continue from cycle 1,001 on that same instance.

.. literalinclude:: replay_cases.py
   :language: python
   :start-at: def feedback(factory)
   :end-before: def replay(factory)

For these fast calls use ``history_size=0`` and numeric constants for the
input sources. Use ``cycle`` to advance a sequence, random or user-defined
source, to retain a history or to resolve short event names. When you know
all the rows in advance, pass the rows directly to ``run_many``. Pack them
once if you plan to replay them.

Locate a failure and replay only that case
------------------------------------------

Give each case concrete inputs. A prefix can move the model to a desired
configuration before measurements begin. The first case commits one prefix
and one test step, then fails. Its last reading is still 6. The next case
starts with its own parameter and returns 4.

.. literalinclude:: replay_cases.py
   :language: python
   :start-at: def replay(factory)
   :end-before: if __name__ ==

Save the concrete case together with the exact model source. A replay of
a single case has index 0, even when it was originally later in the batch.
Compare its phase, step and error kind. Enable columns and transitions on
the replay to inspect the steps leading up to the failure.

.. literalinclude:: replay_cases.py
   :language: python
   :start-at: if __name__ ==

Keep memory bounded on a long run
---------------------------------

* Generate manageable groups in the caller, for example 256 or 4,096 cases
  per call. Packing consumes the iterable before the first step. An unbounded
  input generator would never finish packing.
* Keep the factory open. Reuse an immutable ``SimulationStep`` for identical
  rows and a packed buffer for a repeated sequence. Use ``batch.first_error``
  to find the first model failure without converting every result to Python.
* The default ``record="last"`` stores the selected final values. Add
  ``record="steps"`` for per-step data or ``transitions=True`` for the
  committed path. Both increase memory use. Check ``status`` and ``committed``
  before counting work because the model may terminate early.
* A malformed row raises ``BatchInputError`` before the batch runs. Fix its
  input columns, types or event paths first. A model error during execution
  is part of the result. Use ``on_error="stop"`` to leave later cases unstarted.

See the :doc:`compiled simulation reference <../../reference/simulation/compiled>`
for toolchain selection, supported operations, cache ownership and result fields.

Install from a checkout or a wheel directory
--------------------------------------------

For an unreleased checkout, prepare the repository's normal asset build
dependencies and a host C compiler with the Python development headers.
Run these commands at the repository root in a fresh environment.
The local driver is built here, before the first model compilation.

.. code-block:: bash

   make build_assets
   python -m pip install ./native ".[native]"
   python -m pip check
   python docs/source/tutorials/compiled_simulation/measure.py

For an offline host, use a connected machine with the same OS, libc,
CPU and Python ABI. Resolve all dependencies for an exact published
version, copy the directory to the target and install from it. Replace
``X.Y.Z`` in both commands. Run the first command online so source-only dependencies can build
wheels. Run the second on the offline host to forbid builds there.

.. code-block:: bash

   python -m pip wheel -w wheels "pyfcstm[compiled]==X.Y.Z"
   python -m pip install --no-index --find-links=wheels --only-binary=:all: "pyfcstm[compiled]==X.Y.Z"

Use the same approach in a slim image. Give the runtime user a writable
home, temporary directory and private executable cache. Run the tutorial
inside the final image as that user. Alpine requires musllinux wheels or
compatible local builds. Check Z3 separately on Alpine and Windows ARM64.
Use the host toolchain extra if no Zig wheel matches the deployment target.
A driver wheel covers the extension alone. See the
:doc:`wheel matrix </reference/simulation/compiled>`.

Identify the compiler and the loaded model
------------------------------------------

Use the parsed ``model`` from the example above. Replace the GCC path
with an executable for the current interpreter's architecture. For MSVC,
run in a developer shell targeting the interpreter's CPU. For Apple Clang,
install the command line tools and provide a working SDK.

.. code-block:: python

   from pathlib import Path
   from pyfcstm.simulate import CompilerSpec, CompiledSimulationFactory

   spec = CompilerSpec(Path("/opt/gcc/bin/gcc"), env={"CC": None})
   cache = Path.home() / ".cache" / "meter"
   with CompiledSimulationFactory(model, compiler=spec, cache_dir=cache) as factory:
       info = factory.build_info
       print(info.cache, info.library.origin, info.library.compiler)
       print(info.library.path)
       print(info.render_seconds, info.library.configure_seconds,
             info.library.build_seconds, info.load_seconds)

Use ``compiler="system"`` to require a working host compiler or
``compiler="zig"`` to force the installed Zig toolchain. To use a CMake
toolchain file, pass ``CompilerSpec(toolchain_file="host.cmake", env={"CC": None})``.
Keep using the open factory for repeated calls. To retire an old cache,
close its sessions and release packets and factories in all processes.
Use a new private directory while Windows still holds a DLL open.

Diagnose preparation failures
------------------------------

Inspect ``CompiledSimulationBuildError.stage``, ``compiler`` and the
bounded ``log``. Reproduce with the same interpreter and model.

.. list-table::
   :header-rows: 1
   :widths: 26 74

   * - Symptom
     - What to check
   * - ``load`` before compilation
     - Run ``python -m pip show pyfcstm pyfcstm-native``. Install the exact
       extra printed in the diagnostic and restart Python, including
       any notebook kernel. An old loaded extension survives a pip upgrade.
   * - ``discovery`` or ``configure``
     - Check the compiler path, ``CC``, SDK and architecture. Remove unintended
       overrides. Explicit requests disable automatic fallback.
   * - ``build``
     - Check the last compiler errors, flags and available disk space.
       Keep the model source and tool versions with a bug report.
   * - ``cache`` or a library load failure
     - Try a new private directory on a local filesystem. Check permissions,
       mount options, runtime DLL dependencies and CPU compatibility.
   * - ``UnsupportedSimulationFeature``
     - Inspect ``capabilities``. For bound calls and continuous replay
       create a session with constant numeric sources and ``history_size=0``.
       Use ``SimulationRuntime`` for trace, diagnostics or handler callbacks.

Start with the :doc:`worked tutorial </tutorials/compiled_simulation/index>`
or follow the :doc:`build and execution path </explanations/compiled_simulation/index>`.
