# SPDX-License-Identifier: Apache-2.0
"""Console script entry point for the ``estcheck`` CLI.

Delegates directly to the canonical ``ledger.main`` entry point so both
``estcheck <command>`` (when installed as a package) and
``python3 ledger.py <command>`` (from a source checkout) behave identically.
"""
from __future__ import annotations


def main() -> None:
    import ledger

    ledger.main()


if __name__ == "__main__":
    main()
