# Releasing

Releases are explicitly published to PyPI from protected tags matching the package version (for
example, `v0.1.0`). The release workflow checks that the tag matches
`pyproject.toml` and that its commit is already on `main`. It builds exactly one
source distribution and one wheel, verifies their metadata, and smoke-tests the
installed wheel before publishing the artifacts with PyPI Trusted Publishing.
No long-lived PyPI token is used.

## Trusted Publisher setup

1. In the GitHub repository settings, create an environment named `pypi`. No
   environment secrets are required.
2. In the PyPI project's publishing settings, configure the Trusted Publisher
   with owner `wispsy`, repository `parse-docx`, workflow filename
   `release.yaml`, and environment `pypi`. This project and publisher are
   already set up. For a future project that does not yet exist on PyPI, add
   the same values as a pending publisher at
   <https://pypi.org/manage/account/publishing/> before its first release.

PyPI authorizes the release job through GitHub's OIDC token; no PyPI API token
or GitHub environment secret is needed.

## Publishing

After the release commit is merged to `main`, create and push the matching
version tag:

```sh
git tag v0.1.0
git push origin v0.1.0
```

A push does not trigger hosted jobs. Select the protected tag in a manual
GitHub Release workflow dispatch. The `publish` input defaults to false.
The workflow verifies the tag, its ancestry on main, qualification and
matching artifact digests before an explicitly selected PyPI upload.
