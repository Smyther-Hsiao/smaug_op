"""smaug_bridge: run SMAUG tool functions inside a secondary Python venv.

SMAUG often needs to call simulation setup/submit/post-processing code whose
dependencies cannot (or should not) be installed in the SMAUG venv. This package
is installed into that *secondary* venv instead. SMAUG launches
``<secondary python> -m smaug_bridge`` once per tool call, writes one JSON request
to its stdin, and reads one JSON response back.

The package is deliberately stdlib-only and imports nothing from SMAUG, so it can
be installed into any Python >= 3.11 venv without dependency conflicts.
"""

__version__ = "0.1.0"

# Bumped only on incompatible changes to the request/response format. SMAUG's
# client (``smaug.tools.bridge``) carries the same constant and the worker rejects
# requests whose version does not match.
PROTOCOL_VERSION = 1

# Every machine-readable response written in request (stdin) mode is a single
# line starting with this marker. The client looks for the last such line, which
# makes it robust to anything a login shell or ``module load`` prints to stdout
# before the worker starts.
RESPONSE_MARKER = "@@SMAUG_BRIDGE_RESPONSE@@ "
