"""Allow `python -m arena` to dispatch the CLI."""

from arena.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
