"""Build the optional interpreter-specific driver without importing pyfcstm."""

import os
import shutil
import sys
from pathlib import Path

from setuptools import Extension, setup
from setuptools.command.sdist import sdist

here = Path(__file__).resolve().parent
source = here.parent / "pyfcstm"
if (here / "VERSION").is_file():
    version = (here / "VERSION").read_text(encoding="utf-8").strip()
    headers = here
else:
    meta = {}
    exec((source / "config" / "meta.py").read_text(encoding="utf-8"), meta)
    version = meta["__VERSION__"]
    headers = source / "simulate" / "compiled" / "assets"


class DriverDistribution(sdist):
    """Include the canonical ABI declaration in standalone source distributions."""

    def make_release_tree(self, base_dir, files):
        super().make_release_tree(base_dir, files)
        target = Path(base_dir)
        (target / "VERSION").write_text(version, encoding="utf-8")
        shutil.copyfile(headers / "model_api.h", target / "model_api.h")


setup(
    name="pyfcstm-native",
    version=version,
    description="CPython driver for pyfcstm compiled simulation",
    long_description=(here / "README.md").read_text(encoding="utf-8"),
    long_description_content_type="text/markdown",
    url="https://github.com/HansBug/pyfcstm",
    project_urls={
        "Documentation": "https://pyfcstm.readthedocs.io/en/latest/tutorials/compiled_simulation/index.html",
        "Source": "https://github.com/HansBug/pyfcstm/tree/main/native",
        "Issues": "https://github.com/HansBug/pyfcstm/issues",
    },
    license="GNU Lesser General Public License v3 (LGPLv3)",
    python_requires=">=3.7",
    packages=["pyfcstm_native"],
    package_dir={"": "src"},
    package_data={"pyfcstm_native": ["*.h"]},
    cmdclass={"sdist": DriverDistribution},
    ext_modules=[
        Extension(
            "pyfcstm_native._driver",
            ["src/pyfcstm_native/" + name for name in (
                "driver.c", "values.c", "binding.c", "packet.c", "batch.c", "results.c"
            )],
            include_dirs=[str(headers)],
            define_macros=[("PYFCSTM_NATIVE_VERSION", '"' + version + '"')],
            extra_compile_args=["/O2", "/std:c11"] if os.name == "nt" else ["-O3", "-std=c99"],
            libraries=["dl"] if sys.platform.startswith("linux") else [],
        )
    ],
)
