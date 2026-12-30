# SPDX-License-Identifier: Apache-2.0
"""Console script entry point for the ``estcheck`` CLI.

Delegates directly to the canonical ``ledger.main`` entry point so both
``estcheck <command>`` (when installed as a package) and
``python3 ledger.py <command>`` (from a source checkout) behave identically.
"""
from __future__ import annotations

import sys


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] in ("analyze", "edx", "benchmark", "ancestry"):
        from estcheck.aletheia.axioma.workflows import cli_dispatch

        raise SystemExit(cli_dispatch(sys.argv[1:]))

    if len(sys.argv) >= 2 and sys.argv[1] in ("reconstruct", "check-doi", "temporal-diff"):
        from estcheck.aletheia.aletheia_ii.workflows import cli_dispatch as a2_dispatch

        raise SystemExit(a2_dispatch(sys.argv[1:]))

    if len(sys.argv) >= 2 and sys.argv[1] == "epistasis":
        from estcheck.aletheia.epistasis.workflows import cli_dispatch as ep_dispatch

        raise SystemExit(ep_dispatch(sys.argv[1:]))

    if len(sys.argv) >= 2 and sys.argv[1] in ("demo", "ananke"):
        from estcheck.aletheia.ananke.workflows import cli_dispatch as ak_dispatch

        raise SystemExit(ak_dispatch(sys.argv[1:]))

    if len(sys.argv) >= 2 and sys.argv[1] == "review":
        try:
            from estcheck.aletheia.table_review import cli_dispatch as review_dispatch
        except ModuleNotFoundError as exc:
            raise SystemExit(f"`estcheck review` needs {exc.name}. Run: pip install \".[aletheia]\" in your checkout") from None

        raise SystemExit(review_dispatch(sys.argv[1:]))

    import ledger

    ledger.main()


if __name__ == "__main__":
    main()
