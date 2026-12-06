import unittest

from scripts.check_release_tag import verify_release_tag


class ReleaseTagTests(unittest.TestCase):
    def test_release_tag_matches_package_version(self) -> None:
        verify_release_tag("v0.1.0", "0.1.0")

    def test_release_tag_mismatch_fails(self) -> None:
        with self.assertRaisesRegex(
            SystemExit, "does not match package version v0.1.0"
        ):
            verify_release_tag("v0.2.0", "0.1.0")


if __name__ == "__main__":
    unittest.main()
