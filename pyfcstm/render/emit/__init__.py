"""Read the installed components when binding an older, external project."""

from pathlib import Path
from zipfile import ZipFile

from jinja2 import ChoiceLoader, FileSystemLoader, FunctionLoader

from pyfcstm import template


def _components(env, target):
    """Load macros from the installed project without changing the caller's loader."""
    checkout = Path(template._repo_template_source_dir(target))
    archive = Path(template._module_dir()) / (target + ".zip")

    def read(name):
        with ZipFile(archive) as source:
            return source.read(target + "/" + name).decode("utf-8")

    # A branch switch can leave stale archives. Prefer the current checkout,
    # but keep the archive available if the old projects are mounted there.
    loader = FunctionLoader(read)
    if (checkout.parent / "pyfcstm-links.json").is_file():
        loader = ChoiceLoader([FileSystemLoader(str(checkout)), loader])
    installed = env.overlay(loader=loader)
    return lambda name: installed.get_template("components/" + name + ".j2").module
