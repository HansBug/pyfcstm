"""Exercise each installed driver wheel with a real rendered simulation."""

import argparse
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path


def render(directory):
    """Stage the model once, without requiring the DSL toolchain on each CPU."""
    from pyfcstm.model import load_state_machine_from_file
    from pyfcstm.simulate.compiled._render import render_model

    model = load_state_machine_from_file("test/fixtures/simulate_semantics/cases/input_calculation.fcstm")
    render_model(model, directory)


def build_model(source):
    """Compile in cibuildwheel's test directory with the target C compiler."""
    if os.name == "nt":
        command = ["cl", "/nologo", "/LD", "/O2", "/std:c11", "/utf-8", str(source), "/Fe:model.dll"]
        result = "model.dll"
    else:
        shared = "-dynamiclib" if sys.platform == "darwin" else "-shared"
        command = ["cc", "-O3", "-std=c99", "-fPIC", shared, str(source), "-lm", "-o", "model.so"]
        result = "model.so"
    subprocess.run(command, check=True)
    return Path(result).resolve()


def exercise(wheel, directory):
    """Compare the installed binary byte for byte, then cross the actual model ABI."""
    from pyfcstm_native import _driver

    binary = Path(_driver.__file__).resolve()
    with zipfile.ZipFile(wheel) as archive:
        if (Path(sys.prefix).resolve() not in binary.parents or
                archive.read("pyfcstm_native/" + binary.name) != binary.read_bytes()):
            raise RuntimeError("Expected the driver installed from " + wheel.name)
    key, layout = re.findall(r'"([0-9a-f]{64})"', (directory / "stamp.h").read_text(encoding="ascii"))
    model = build_model(directory / "model.c")
    library = _driver.open_model(str(model), key, layout)
    start = (None, (None, None), (None,))
    session = library.create(start)
    session.begin((0.5,), ())
    if session.snapshot()[4] != (1, 1.0):
        raise RuntimeError("The first tick produced the wrong state")
    session.finish(True)
    session.enable_fast(True)
    step = session.bind(1, (0,), ())
    last = 3.0
    for _ in range(4096):
        last = step((last / 2.0,))
    if last != 3.0 or session.count != 4097 or session.snapshot()[4] != (4097, 3.0):
        raise RuntimeError("Bound feedback diverged")
    session.close()
    packet = library.pack(((start, 0, (((0.25,), ()),)),) * 256, True)
    batch = library.run_cases(packet, (1,), False, False, False)
    for index in range(256):
        if batch.item(index)[2:4] != (1, (0.5,)):
            raise RuntimeError(f"Independent case {index} diverged")
    print("PYFCSTM_WHEEL_TESTED", wheel.name, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--render", type=Path)
    mode.add_argument("--wheel", type=Path)
    args = parser.parse_args()
    if args.render:
        render(args.render)
    else:
        exercise(args.wheel, Path(__file__).resolve().with_name("model"))


if __name__ == "__main__":
    main()
