"""Open Web Controller - backwards-compatible launcher.

    python app.py [--host 0.0.0.0] [--port 5000] [--no-https]
                  [--backend auto|vigem|uinput|demo] [--open | --no-open]

The implementation lives in the `owc` package (also installed as the `owc` command).
"""

import sys

from owc import __version__  # noqa: F401  (re-exported for tooling)
from owc.cli import main

if __name__ == "__main__":
    sys.exit(main())
