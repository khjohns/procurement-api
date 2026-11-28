"""CLI for blank evalueringsmal.

Usage:
    python -m evalueringsark                          # evalueringsark.xlsx, 5 leverandører
    python -m evalueringsark -o mal.xlsx --leverandorer 8 --kriterier 10 --underkriterier 6
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from evalueringsark.builder import Layout, build_workbook


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="evalueringsark",
        description="Lag blank Excel-mal for evaluering (poengmodell).",
    )
    parser.add_argument(
        "-o", "--output", type=Path, default=Path("evalueringsark.xlsx")
    )
    parser.add_argument(
        "--leverandorer",
        type=int,
        default=Layout.leverandorer,
        help=f"antall leverandører (1–{Layout.MAX_LEVERANDORER})",
    )
    parser.add_argument(
        "--kriterier",
        type=int,
        default=Layout.kriterier,
        help=f"antall kriterierader (1–{Layout.MAX_KRITERIER})",
    )
    parser.add_argument(
        "--underkriterier",
        type=int,
        default=Layout.underkriterier,
        help=f"maks antall underkriterier per kriterium (1–{Layout.MAX_UNDERKRITERIER})",
    )
    parser.add_argument(
        "--uten-pris",
        action="store_true",
        help="ikke legg inn Pris som første kriterium (f.eks. minikonkurranse)",
    )
    args = parser.parse_args(argv)

    try:
        layout = Layout(
            leverandorer=args.leverandorer,
            kriterier=args.kriterier,
            underkriterier=args.underkriterier,
        )
    except ValueError as e:
        parser.error(str(e))

    build_workbook(layout, pris=not args.uten_pris).save(args.output)
    print(f"Lagret {args.output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
