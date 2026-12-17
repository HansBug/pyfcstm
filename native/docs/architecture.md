# The driver and the model

A wheel contains one CPython extension. Its Python ABI and platform tag
identify the compatible interpreter and CPU. The extension exports a
private loader and data types. Each user model produces a separate shared
library with a C interface. No Python headers are required to compile that
library. A factory can load another model without rebuilding the extension.

```text
pyfcstm.simulate.CompiledSimulationFactory
  |-- verify driver release, render the installed C template
  |-- resolve CompilerSpec, validate cache or run CMake and Ninja
  |-- _driver.open_model(path, key, layout)
  |     +-- Library -> loaded model -> FCModel function table
  |           |-- Session -> FCState and input scratch space
  |           |     +-- Binding -> Session
  |           +-- Packet -> typed rows, starts, event IDs
  +-- run_cases -> independent Outcomes and observation buffers
```

## Where to change behavior

| Responsibility | Source |
| --- | --- |
| Shared cycle contract, event resolution, input sources | `pyfcstm/simulate/base.py`, `_events.py`, `inputs.py` |
| Factory and lazy preparation | `pyfcstm/simulate/compiled/factory.py`, `compiler.py`, `_render.py`, `_cache.py`, `_toolchain.py` |
| Typed rows, startup, observations, errors | `compiled/_packing.py`, `_start.py`, `_observations.py`, `errors.py` |
| Public request and result types | `compiled/batch.py` |
| C transition selection and arithmetic | `templates/c/` and `pyfcstm/render/c_*.py` |
| Adapter and ABI | `compiled/assets/model.c.j2` and `model_api.h` |
| Loading, sessions, commit and snapshot | `src/pyfcstm_native/driver.c` |
| Conversion and Python exceptions | `values.c` |
| Pre-bound scalar feedback | `binding.c` |
| Packets, chunk execution and detached observations | `packet.c`, `batch.c`, `results.c` |

The factory and C driver do not redefine state-machine semantics. Reproduce
a suspected semantic difference on the exported C template first. If the
template agrees with the driver, investigate the template separately.
For a driver-only failure, compare the same row across `cycle`, a binding,
continuous replay and independent cases. Check the committed counters and
the last state before comparing throughput.

See the [illustrated runtime explanation](https://pyfcstm.readthedocs.io/en/latest/explanations/compiled_simulation/index.html),
[ABI notes](abi.md) and [test guide](development.md).
