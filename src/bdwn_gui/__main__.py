"""Entry point of the bdwn desktop client: python3 -m bdwn_gui."""

from sys import argv as sys_argv

from bdwn_gui.app import BdwnApplication


def main(argv: list[str] | None = None) -> int:
    """Run the GTK application until its window is closed."""
    return BdwnApplication().run(sys_argv if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())
