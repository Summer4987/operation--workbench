from __future__ import annotations

import argparse
import cdp_all_balances


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--morning", action="store_true")
    args = parser.parse_args()
    return cdp_all_balances.main(["--official"] + (["--morning"] if args.morning else []))


if __name__ == "__main__":
    raise SystemExit(main())
