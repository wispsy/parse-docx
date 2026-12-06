"""Verify that a release tag matches the package version."""

from __future__ import annotations

import argparse
import tomllib
from pathlib import Path


def verify_release_tag(tag: str, version: str) -> None:
    expected = f"v{version}"
    if tag != expected:
        raise SystemExit(f"release tag {tag!r} does not match package version {expected}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    args = parser.parse_args()

    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    version = project["project"]["version"]
    verify_release_tag(args.tag, version)


if __name__ == "__main__":
    main()
