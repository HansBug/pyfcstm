"""Render one real test model before distributing the driver to target hosts."""

import argparse
from pathlib import Path


def render(directory):
    """Keep the DSL and base dependencies out of the wheel test environments."""
    from pyfcstm.model import load_state_machine_from_file
    from pyfcstm.simulate.compiled._render import render_model

    model = load_state_machine_from_file("native/test/driver.fcstm")
    render_model(model, directory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--render", type=Path, required=True)
    render(parser.parse_args().render)
