"""Sphinx configuration for scitex-hpc."""

import sys
from pathlib import Path

import click
from docutils import nodes
from docutils.parsers.rst import Directive

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

project = "scitex-hpc"
copyright = "2026, SciTeX"
author = "SciTeX"
with (ROOT / "pyproject.toml").open("rb") as metadata:
    release = tomllib.load(metadata)["project"]["version"]

extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.autosummary",
    "sphinx.ext.napoleon",
    "sphinx.ext.viewcode",
    "sphinx.ext.intersphinx",
    "sphinx_rtd_theme",
    "myst_parser",
    "sphinx_copybutton",
    "sphinx_autodoc_typehints",
]

autodoc_default_options = {
    "members": True,
    "undoc-members": True,
    "show-inheritance": True,
}
autosummary_generate = True
viewcode_follow_imported_members = False

intersphinx_mapping = {
    "python": ("https://docs.python.org/3", None),
}

templates_path = ["_templates"]
exclude_patterns = ["_build", "Thumbs.db", ".DS_Store"]

html_theme = "sphinx_rtd_theme"
html_static_path = []
html_copy_source = False
html_show_sourcelink = False


class CliHelp(Directive):
    """Render the installed Click command tree using its public help API."""

    def run(self):
        from scitex_hpc._cli import cli

        return self.command_help(cli, click.Context(cli, info_name=project))

    def command_help(self, command, context):
        path = context.command_path
        section = nodes.section(ids=[nodes.make_id(path)])
        section += nodes.title(text=path)
        section += nodes.literal_block(text=command.get_help(context))
        if isinstance(command, click.Group):
            for name in command.list_commands(context):
                child = command.get_command(context, name)
                if child is not None and not child.hidden:
                    child_context = click.Context(child, info_name=name, parent=context)
                    section.extend(self.command_help(child, child_context))
        return [section]


def setup(app):
    app.add_directive("scitex-cli-help", CliHelp)
    return {"parallel_read_safe": True, "parallel_write_safe": True}
