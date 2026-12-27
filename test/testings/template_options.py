"""Select public generation options in a private copy of a packaged template."""

from pathlib import Path

import yaml

from pyfcstm.template import extract_template


def configured_template(name, destination, **options):
    """Preserve every built-in setting except the explicitly requested globals."""
    template = extract_template(name, str(destination))
    if options:
        config = Path(template) / "config.yaml"
        settings = yaml.safe_load(config.read_text(encoding="utf-8"))
        for key, value in options.items():
            assert type(settings["globals"][key]) is bool, (name, key)
            settings["globals"][key] = value
        config.write_text(
            yaml.safe_dump(settings, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
    return template
