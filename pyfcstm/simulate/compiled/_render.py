"""Render the private model library with the installed C template."""

import hashlib
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Tuple

from ...model import StateMachine
from ...render import StateMachineCodeRenderer
from ...render.c_kernel import event_paths
from ...template import extract_template


ASSETS = Path(__file__).parent / "assets"
_Names = Tuple[str, ...]


@dataclass(frozen=True)
class ModelLayout:
    """Keep the exact column and event order used when generating a library."""

    variable_names: _Names
    variable_types: _Names
    parameter_names: _Names
    parameter_types: _Names
    input_names: _Names
    input_types: _Names
    output_names: _Names
    events: _Names
    digest: str
    key: str


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def render_model(model: StateMachine, target_dir: Path) -> ModelLayout:
    """Render a single translation unit in a caller-owned private directory."""
    target_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=str(target_dir)) as parent:
        template = Path(extract_template("c", parent))
        renderer = StateMachineCodeRenderer(str(template))
        # Keep feature checks and the template context, but do not render
        # the two documentation files on every simulation cache lookup.
        for source in (template / "machine.h.j2", template / "machine.c.j2", ASSETS / "model.c.j2"):
            renderer.render_one_file(model, str(target_dir / source.stem), str(source))
    shutil.copyfile(ASSETS / "model_api.h", target_dir / "model_api.h")
    groups = model.persistent_variables, model.parameters, model.inputs
    fields = tuple(
        data for group in groups
        for data in (tuple(group), tuple(value.type for value in group.values()))
    )
    events = tuple(event_paths(model))
    outputs = tuple(model.output_variables)
    states = tuple(state.path for state in model.walk_states())
    digest = _digest((fields, outputs, events, states))
    files = ("machine.c", "machine.h", "model.c", "model_api.h")
    key = _digest((digest, [
        hashlib.sha256((target_dir / name).read_bytes()).hexdigest() for name in files
    ]))
    (target_dir / "stamp.h").write_text(
        f'#define FC_MODEL_KEY "{key}"\n#define FC_LAYOUT "{digest}"\n', encoding="ascii"
    )
    return ModelLayout(*fields, outputs, events, digest, key)
