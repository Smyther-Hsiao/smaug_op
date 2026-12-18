# Configuration file for the Sphinx documentation builder.
#
# For the full list of built-in configuration values, see the documentation:
# https://www.sphinx-doc.org/en/master/usage/configuration.html
"""Sphinx configuration for the SMAUG documentation."""

import logging
import os
import sys
from datetime import datetime

# -- Path setup --------------------------------------------------------------
# Make the ``smaug`` package importable for autodoc (docs/ is one level below
# the repository root, and the package lives in ``../src``).
sys.path.insert(0, os.path.abspath("../src"))

# -- Project information -----------------------------------------------------
project = "SMAUG"
author = "Kyle Hickmann"
copyright = f"{datetime.now():%Y}, {author}"

# The full version, including alpha/beta/rc tags.
try:
    from importlib.metadata import version as _pkg_version

    release = _pkg_version("smaug")
except Exception:  # pragma: no cover - fallback when metadata is missing
    release = "0.1.0"
version = ".".join(release.split(".")[:2])

# -- General configuration ---------------------------------------------------
extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.napoleon",
    "sphinx.ext.viewcode",
    "sphinx.ext.intersphinx",
    "sphinx.ext.autosummary",
    "myst_parser",
]

autosummary_generate = True
autodoc_typehints = "description"
autodoc_default_options = {
    "members": True,
    "undoc-members": True,
    "show-inheritance": True,
}

# Napoleon (Google-style docstrings, matching the project's ruff convention).
napoleon_google_docstring = True
napoleon_numpy_docstring = False
napoleon_include_init_with_doc = True
# Render ``Attributes:`` sections as an :ivar: field list. The default emits
# attribute directives, which duplicate autodoc's own dataclass-field entries.
napoleon_use_ivar = True

# MyST (Markdown) configuration.
myst_enable_extensions = [
    "colon_fence",
    "deflist",
    "fieldlist",
    "dollarmath",
    "amsmath",
]
myst_heading_anchors = 3

source_suffix = {
    ".rst": "restructuredtext",
    ".md": "markdown",
}

templates_path = ["_templates"]
exclude_patterns = ["_build", "Thumbs.db", ".DS_Store"]

# All heavy dependencies (torch, botorch, gpytorch, langchain-core) are
# installed in the docs environment, so no autodoc mocking is required.
# Every ``smaug`` module imports cleanly for autodoc.

# -- Intersphinx -------------------------------------------------------------
intersphinx_mapping = {
    "python": ("https://docs.python.org/3", None),
}

# -- Options for HTML output -------------------------------------------------
html_theme = "sphinx_rtd_theme"
html_static_path = ["_static"]
html_title = f"{project} {release}"


# -- Site-specific docs hook -------------------------------------------------
# index.md globs ``internal/*`` so deployments can drop extra pages into
# docs/internal/. The public repo ships none, and Sphinx then warns that the glob
# matched nothing. That warning has no ``type``, so ``suppress_warnings`` cannot
# silence it; filter exactly that one message instead so ``-W`` builds pass.
class _EmptyInternalGlobFilter(logging.Filter):
    """Drop Sphinx's empty-glob warning for the ``internal/*`` toctree only."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Return False for the empty ``internal/*`` glob warning.

        Args:
            record: The log record emitted by Sphinx.

        Returns:
            Whether the record should be emitted.
        """
        is_empty_glob = getattr(record, "subtype", None) == "empty_glob"
        return not (is_empty_glob and "internal/*" in record.getMessage())


# Sphinx's loggers are namespaced under "sphinx."; the toctree directive logs
# from ``sphinx.directives.other``.
logging.getLogger("sphinx.sphinx.directives.other").addFilter(_EmptyInternalGlobFilter())
