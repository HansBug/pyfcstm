How compiled simulation works
=============================

The meter in the :doc:`tutorial </tutorials/compiled_simulation/index>`
needs two kinds of native code. One knows how to handle Python objects.
The other knows the meter's transitions and arithmetic. They change at
different times, so the runtime builds and reuses them separately.

Two libraries, two lifetimes
----------------------------

.. graphviz:: build.dot
   :alt: The factory checks the installed driver and renders the model. A cache miss builds a library. A hit reuses the file or an open handle.
   :align: center

Only a miss goes through the build tools. Both hit paths still need the
driver. See :doc:`driver`.

* **Install once per Python environment.** The platform wheel for
  ``pyfcstm-native`` supplies the CPython extension. It owns the loader,
  state handles and input buffers. It contains no user model. A matching
  wheel saves users from building a CPython extension with Python headers
  for every model. Both installation extras pin the exact main package
  version. Preparation checks the version embedded in the loaded extension.
* **Prepare once per factory.** The main package owns the DSL, public API,
  template, CMake project and cache. Importing the ordinary simulator
  leaves the rendering and compiler modules unloaded. Entering the factory
  context checks the driver, resolves tools and prepares the model. Reuse
  this factory for every run with the same model. Editing a model requires
  a new factory.
* **Allocate state per simulation.** Sessions share the function table but
  each has its own parameters, position, persistent values and input
  buffer. Closing the factory prevents new work through that factory.
  Existing sessions and packets keep the library alive. Closing a session
  invalidates its bound calls. Detached observations survive closure.

From C template to an open handle
----------------------------------

The renderer uses the installed ``c`` template to write ``machine.h``
and ``machine.c``. A small adapter, ``model.c``, includes the generated
implementation, describes fields in declaration order and exports a
function table. The model key covers the generated sources, the ABI header
and the layout digest. The digest includes state and event paths, input
and parameter types, persistent variables and output names. A change in
column order can change the meaning of a packet even when the byte count
is identical.

CMake manages compiler selection. In automatic mode, absent an explicit
choice, it tries the default host compiler and then Clang. Its probe
builds a tiny library and asks the running Python installation to load it
in a child process and check pointer width. If these probes fail, CMake
can select the installed Zig driver. Explicit configuration and errors
compiling the model are final. Ninja executes the selected build.
No tools are downloaded at simulation time.

The default cache looks like this on Linux. The work directories below
one toolchain are reused for different models. They can contain the
most recently rendered source for another model.

.. code-block:: text

   ~/.cache/pyfcstm/simulation/
     <toolchain request>/
       configuration.json
       src/
       build/
       <model key>/
         index.json
         <unique name>.so

Factories sharing a build tree take a process lock before modifying it.
A new library is published under a fresh name, checked and loaded before
its index becomes current. A later factory renders the model again,
checks the configuration dependencies and file digest, and reuses a live
handle (``memory``) or opens the file (``disk``). A ``miss`` can still reuse
a configured build tree. Some custom toolchains read inputs CMake cannot
track. Detected indirect inputs disable reuse. See the
:doc:`cache contract </reference/simulation/compiled>`.

On POSIX the driver calls ``dlopen`` on a private copy that is unlinked
after loading. Truncating a cached file cannot truncate the mapped copy.
On Windows ``LoadLibraryExW`` opens the DLL by absolute path. Windows
can retain a file lock until the final handle closes. The loader checks
the exported ``pyfcstm_model_api`` table's ABI number, size, model key
and layout. These checks detect incompatible builds. A native library
can execute code as soon as the operating system loads it. Protect the
cache and use only trusted models and tools.

Where the time goes
-------------------

.. graphviz:: execution.dot
   :alt: One session can cycle, run a bound step or continue a packet. Independent cases reset a separate workspace. Both use the same compiled model.
   :align: center

``SimulationRuntimeBase`` gives both engines the same ordinary cycle
contract. ``cycle`` resolves events, samples sources and exposes an
immutable ``CycleResult``. The Python wrapper builds the result
from a provisional snapshot before committing the tick. This bookkeeping costs time. A bound step resolves columns and
event slots once and returns one scalar directly through the extension.

Batch calls first validate all inputs and pack typed rows and event
indices. ``run_many`` continues one live state. ``run_cases`` starts a
fresh case in a reusable workspace, runs a prefix and then measures the
requested steps. The native loop releases the GIL in chunks with a
budget of 8,192 ticks or case boundaries, reacquiring it to check
signals. The loop is sequential. Accessing a batch item converts only
that result. Per-step recording and transition lists add work and memory.

For a concrete scale, a
`Linux x86-64 measurement <https://gist.github.com/HansBug/838161e92ee6a82ad614440140aff487>`_
timed one million independent cases with two prefix and 128 measured
ticks each. Execution took 11.674 s against 12.068 s in a direct C loop
in the same process. Packing existing inputs took another 17.561 s and
reading and checking results took 2.227 s. In that run, using GCC,
parsing through the first tick took about 1.02 s cold and 203 ms on a
cross-process cache hit. A new instance on the open factory took about
107 microseconds. These timings exclude interpreter startup and tool
installation. The
`cross-platform measurements <https://gist.github.com/HansBug/7477baef7c39a3af52abbbbf07b730df>`_
show variation by workload and host.

Measure preparation, input production, packing, execution and result
consumption separately. For long runs, the
:doc:`operating guide </how_to/simulation/compiled>` shows how to bound
memory and record detailed observations only for a failing case. The C
template defines arithmetic and transition behavior, including its
signed 64-bit limits. Use the Python simulator for Python handlers and
decision diagnostics.

To time your own model, follow :doc:`/how_to/simulation/performance`.
