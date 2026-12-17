How Python calls the generated C model
========================================

When Python evaluates ``step((5,))``, which file runs? The installed
extension reads the tuple. A different library adds five to the current
state. Try the following complete example in the :doc:`compiled environment
</how_to/simulation/compiled>`. It uses the public API throughout.

.. testcode::

   from pathlib import Path
   from pyfcstm.model import load_state_machine_from_text
   from pyfcstm.simulate import CompiledSimulationFactory

   model = load_state_machine_from_text("""
       input int add;
       output int total = 0;
       state Count {
           [*] -> On;
           state On { during { total = total + add; } }
       }
   """)
   options = dict(input_source={"add": 0}, history_size=0)
   with CompiledSimulationFactory(model) as factory:
       print(Path(factory.build_info.library.path).is_file())
       packet = factory.pack_steps([{"add": 3}])
       with factory.create(**options) as a, factory.create(**options) as b:
           step = a.bind_step("total")
           print(step((2,)), step((5,)))
           first = a.run_many(packet, observe=("total",))
           second = b.run_many(packet, observe=("total",))
   print(first.last["total"], second.last["total"])

.. testoutput::

   True
   2 7
   10 3

The first line tests the path of the cached **model** library. Print the
path itself to locate it. The two calls on ``a`` leave its total at seven.
The same packet then adds three to each instance. The two totals, 10 and 3,
remain readable after both sessions and the factory have closed.
Change the second bound input to 1 and predict the last line, ``6 3``.

Two entry points
-----------------

.. graphviz:: calls.dot
   :align: center
   :alt: Python imports a versioned extension. The extension opens the model library, resolves a function table and calls advance on one session.

The arrows above separate the one-time symbol lookup from the repeated
function call. A shared library is a file of machine code. The operating
system maps it into this process and returns a handle that identifies the
mapping. A symbol is a name the loader can look up in that library.

1. Preparing the factory imports the installed ``pyfcstm_native._driver``
   extension. CPython uses its ``PyInit__driver`` entry point to obtain the
   module. The main package checks the embedded version. Installing the
   driver alone supplies no transitions for ``Count``.
2. The :doc:`build and cache path <index>` supplies a model library. Its
   extension is typically ``.so`` on Linux, ``.dylib`` on macOS and ``.dll``
   on Windows. It exports ``pyfcstm_model_api``. It has no Python module
   initializer. On a live handle hit, the next factory can reuse the mapping.
3. To open a new handle the driver uses ``dlopen`` and ``dlsym`` on POSIX,
   or ``LoadLibraryExW`` and ``GetProcAddress`` on Windows. The resolved
   function returns a pointer to an ``FCModel`` table. The driver checks the
   binary interface number, table size, model key and column layout before
   creating a session. Two same-sized integer columns can exchange meanings
   without changing their size. The layout check catches this. These checks
   cannot make an untrusted library safe to load.
4. A function pointer is the address of executable code. The table groups
   those addresses with field descriptors. The call below is the central
   line from ``native/src/pyfcstm_native/binding.c``. It is a C excerpt,
   with validation and error handling omitted, for reading the implementation.

.. code-block:: c

   status = api->advance(state, event, event != NULL, session->inputs, 0);

Here ``state`` belongs to ``a``. There is no event, the event count is zero,
the input buffer contains 5 and the final flag requests no detailed trace.
The return code describes success or failure. The driver separately reads
``total`` at its preselected field and constructs the Python integer 7.
There is no symbol lookup or compiler invocation on this tick.

Which objects keep code and data alive?
-----------------------------------------

These are implementation names for maintainers. Applications should use
the public operations on the left. The internal ABI can change with the
paired packages.

.. list-table:: What survives a return to Python
   :header-rows: 1
   :widths: 24 23 53

   * - Public operation
     - Native object
     - Holds or owns
   * - Prepare a factory
     - ``Library``
     - The loader handle and the checked table. Releasing the final owner releases the handle.
   * - ``create``
     - ``Session``
     - A library reference, independent state and a typed input buffer.
   * - ``bind_step``
     - ``Binding``
     - The callable retains a session, column order, event choices and output field.
   * - ``pack_steps`` or ``pack_cases``
     - ``Packet``
     - A library reference and validated buffers for a specific model. A different model key is rejected.
   * - ``run_many`` or ``run_cases``
     - ``Results``
     - Committed counts, errors and requested data. Python can read saved observations without a live session.

Closing a factory stops new work through that factory. An existing session
can still call the model. Closing the session disables its bound calls even
if Python still holds the callable. A retained packet can keep a Windows
DLL open. Drop packets and bindings as well as closing instances before
retiring a cache. See :doc:`/reference/simulation/compiled` for supported
operations.

How one tick becomes visible
------------------------------

The ordinary ``cycle`` call must coordinate a C state change with Python
input sources. Consider a previous total of two and a sample of five.

.. list-table:: Commit order for an ordinary tick
   :header-rows: 1
   :widths: 23 45 32

   * - Stage
     - Work
     - Visible result
   * - Read
     - Resolve event paths to IDs, sample inputs and put values in declaration order.
     - Previous total 2.
   * - Begin
     - ``Session.begin`` calls ``advance`` with observations enabled. Build a snapshot, history and a ``CycleResult``.
     - Total 7 is provisional.
   * - Advance sources
     - Python advances the input providers. On success it publishes the snapshot and history.
     - The new public total is 7 on success.
   * - Finish
     - The cleanup path calls ``finish(committed)``. A pending tick without a commit is restored.
     - A source advancement failure leaves 2 and sets ``input_source_error``.

The model can restore its own state. An external provider might already
have moved a file cursor. Recreate the session with a source at a known
position after an advancement failure. A model arithmetic error in ``begin``
already restores the previous state. A batch reports that error in the
case result and preserves earlier commits.

Why the other calls cost less
------------------------------

* ``bind_step`` resolves names once. Its built-in callable takes a single
  tuple and returns one Python scalar while holding the interpreter lock.
  This leaves a place for a Python decision between ticks.
* A packet provides typed rows and event offsets in advance. With final
  values only, the driver calls ``api->replay`` over a span. Per-step columns
  or transition records require individual ``advance`` calls inside the
  native loop. ``run_many`` uses the session's state. ``run_cases`` creates
  one workspace per call and starts it afresh for each case.
* The batch loop releases the interpreter lock for bounded chunks. It
  reacquires the lock to check signals. One call still runs cases in order.
  The :doc:`timing guide </how_to/simulation/performance>` shows how to
  measure the full cost of running independent cases in several processes.
