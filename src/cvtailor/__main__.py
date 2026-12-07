from __future__ import annotations

import sys

from . import startup


def main() -> None:
    sys.exit(startup.run())


if __name__ == "__main__":
    main()
