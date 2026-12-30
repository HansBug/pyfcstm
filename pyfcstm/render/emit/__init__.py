"""Read the installed components when binding an older, external project."""

from pathlib import Path
from zipfile import ZipFile

from jinja2 import FileSystemLoader, FunctionLoader

from pyfcstm import template


def _components(env, target):
    """Load macros from the installed project without changing the caller's loader."""
    package = Path(template.__file__).parent
    archive = package / (target + ".zip")

    def read(name):
        with ZipFile(archive) as source:
            return source.read(target + "/" + name).decode("utf-8")

    loader = (
        FunctionLoader(read)
        if archive.is_file()
        else FileSystemLoader(template._repo_template_source_dir(target))
    )
    installed = env.overlay(loader=loader)
    return lambda name: installed.get_template("components/" + name + ".j2").module
