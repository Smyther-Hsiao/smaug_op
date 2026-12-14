# Minimal makefile for Sphinx documentation

# You can set these variables from the command line, and also
# from the environment for the first two.
#
# By default the build uses the project's virtual environment
# (../.venv, created by `uv venv` at the repository root). Override
# SPHINXBUILD to use a different interpreter, e.g.:
#   make html SPHINXBUILD="sphinx-build"
SPHINXOPTS    ?=
VENV_PYTHON   ?= ../.venv/bin/python
SPHINXBUILD   ?= $(VENV_PYTHON) -m sphinx
SOURCEDIR     = .
BUILDDIR      = _build

# Put it first so that "make" without argument is like "make help".
help:
	@$(SPHINXBUILD) -M help "$(SOURCEDIR)" "$(BUILDDIR)" $(SPHINXOPTS) $(O)

.PHONY: help Makefile clean

clean:
	rm -rf "$(BUILDDIR)"

# Catch-all target: route all unknown targets to Sphinx using the new
# "make mode" option.  $(O) is meant as a shortcut for $(SPHINXOPTS).
%: Makefile
	@$(SPHINXBUILD) -M $@ "$(SOURCEDIR)" "$(BUILDDIR)" $(SPHINXOPTS) $(O)
