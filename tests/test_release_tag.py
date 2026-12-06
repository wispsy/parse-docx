import pytest

from scripts.check_release_tag import verify_release_tag


def test_release_tag_matches_package_version() -> None:
    verify_release_tag("v0.1.0", "0.1.0")


def test_release_tag_mismatch_fails() -> None:
    with pytest.raises(SystemExit, match="does not match package version v0.1.0"):
        verify_release_tag("v0.2.0", "0.1.0")
