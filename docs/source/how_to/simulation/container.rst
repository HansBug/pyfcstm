Run a compiled model in an offline Docker image
================================================

This recipe uses a Linux x86-64 ``python:3.11-slim`` image. The container
has no host compiler. It installs the packaged Zig compiler and builds the
model as an ordinary user at runtime. Start with a trusted model and a
fresh build directory. Download :download:`Dockerfile </_examples/compiled/Dockerfile>`
and :download:`check_tank.py </_examples/compiled/check_tank.py>` into it.
The commands below require Docker and a compatible wheel builder. They run
outside the documentation example runner.

Prepare the connected machine
------------------------------

Match the image's OS, C library, CPU and Python ABI. Use a clean ``wheels``
directory per target and version. On the connected builder, replace
``X.Y.Z`` with a release offering both packages. ``pip wheel`` also builds
source-only dependencies, which may require build tools on this machine.
Transfer the archive, ``wheels/``, Dockerfile and script to the offline host.

.. code-block:: bash

   docker pull python:3.11-slim
   docker save -o ../python-slim.tar python:3.11-slim
   python -m pip wheel -w wheels "pyfcstm[compiled]==X.Y.Z"

For an unreleased build replace the last command with the one below. Put
only the matching main and driver wheels for the target in ``dist/`` and
replace the version. The extra belongs on the **main** wheel.

.. code-block:: bash

   python -m pip wheel -w wheels 'dist/pyfcstm-X.Y.Z-py3-none-any.whl[compiled]' \
       dist/pyfcstm_native-*.whl

Build and test as the deployment user
--------------------------------------

.. literalinclude:: /_examples/compiled/Dockerfile
   :language: docker

Both stages use the same base image and virtual environment path. The final
image copies the installed environment and script. Keep the archive and
``dist`` outside the build context. The context needs just ``wheels/``,
``Dockerfile`` and ``check_tank.py``. Load the saved image before the build.
Use a local Docker builder with access to that image. ``--network=none``
disables networking for build instructions and for the test container.

.. code-block:: bash

   docker load -i ../python-slim.tar
   docker build --network=none -t tank:offline .
   docker run --rm --network=none tank:offline --workers 2

Expect ``pip check`` to pass and the final command to print
``checked 1000 cases 4000 ticks``. To confirm compiler selection in the
same image, run this separate probe.

.. code-block:: bash

   docker run --rm -i --network=none --entrypoint /opt/sim/bin/python tank:offline -I - <<'PY'
   import os, shutil
   from pyfcstm.model import load_state_machine_from_text
   from pyfcstm.simulate import CompiledSimulationFactory

   model = load_state_machine_from_text("state A { [*] -> B; state B; }")
   with CompiledSimulationFactory(model) as factory:
       print(os.getuid(), shutil.which("cc"), factory.build_info.library.origin)
   PY

The `offline test <https://gist.github.com/HansBug/4be4aa7434490dcf90690e9782e38a29>`_
used paired development wheels and CPython 3.11.17. The expected probe line
on this base is ``10001 None pip-zig-fallback``. A host compiler in another
image may win automatic selection.

Keep results and repair failures
----------------------------------

The container's writable layer disappears on exit. Try the
:doc:`deliberately failing rule <random_cases>` in an interactive shell.
Create a fresh volume and change its owner once. Run the search and replay
as ``sim``. The search **should exit with status 1** after saving the file.
Run the last command even after that failure.

.. code-block:: bash

   results=$(docker volume create)
   docker run --rm --network=none -v "${results}:/results" \
       --user 0 --entrypoint chown tank:offline sim:sim /results
   docker run --rm --network=none -v "${results}:/results" \
       tank:offline --reserve --save /results/failure.json
   docker run --rm --network=none -v "${results}:/results:ro" \
       tank:offline --replay /results/failure.json

The second simulation reads the volume in read-only mode and prints
``levels [5, 8, 8, 8]``. Keep the volume name from ``echo "$results"``
for later replay. Once you no longer need the file, remove only this
example's volume with ``docker volume rm "$results"``.

* For a permission error, check that UID 10001 can write to ``/results``
  during the search. Keep the model cache separate. Never load code from
  a cache writable by other users.
* If pip cannot resolve a dependency offline, rebuild the wheel directory
  on a matching host and check both package versions. Alpine needs compatible
  musl builds of all dependencies, including Z3. See the
  :doc:`platform matrix </reference/simulation/compiled>`.
* If Python cannot read the script, check ownership and file mode. For a
  read-only root filesystem, make the home and temporary directories
  writable and allow native libraries to load from the private cache. A
  successful install alone does not exercise model compilation.
