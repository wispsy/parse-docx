# Verification

From a clean checkout with CPython 3.14, run `python scripts/verify.py`.
Evok builds and installs the verification environment from checked-in wheel
locks; Peaches checks syntax, lint and tests. Fresh installs verify each
distribution, and the reports record the source commit and artifact hashes.

Hosted CI runs only on explicit GitHub dispatch or a manually started GitLab
branch pipeline and job. PyPI upload is a distinct, opt-in release action.
