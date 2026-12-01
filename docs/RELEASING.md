# Releasing to PyPI

Releases are published by [.github/workflows/release.yml](../.github/workflows/release.yml) using PyPI **Trusted Publishing**. GitHub Actions proves its identity to PyPI, so no API token or password is stored anywhere.

## One-time setup

1. **Create a PyPI account** at <https://pypi.org/account/register/> and enable two-factor authentication (PyPI requires it to publish).
2. **Add a pending publisher.** Go to <https://pypi.org/manage/account/publishing/> → *Add a new pending publisher* and enter:

   | Field | Value |
   |-------|-------|
   | PyPI Project Name | `costlint` |
   | Owner | `Appemout` |
   | Repository name | `costLint` |
   | Workflow name | `release.yml` |
   | Environment name | `pypi` |

   A pending publisher does not reserve the name. The name is claimed on the first successful upload, so do the first release soon after.
3. **Create the `pypi` environment on GitHub.** Go to repo *Settings → Environments → New environment* and name it `pypi`. Optionally add yourself under *Required reviewers*, so every publish waits for your approval.

## Each release

1. Bump `version` in `pyproject.toml` and `__version__` in `src/costlint/__init__.py` (a test checks they match), and add a `CHANGELOG.md` entry. Merge to `main`.
2. Create a GitHub Release with tag `vX.Y.Z` (for example `v0.3.0`), via *Releases → Draft a new release* or:

   ```bash
   gh release create v0.3.0 --target main --title "v0.3.0" --notes-file CHANGELOG.md
   ```
3. The workflow then:
   - checks that the tag matches the version;
   - runs the tests;
   - builds the sdist and wheel and runs `twine check`;
   - smoke-tests the wheel;
   - publishes to PyPI.
4. Check <https://pypi.org/project/costlint/>, then `pip install costlint==X.Y.Z` in a fresh virtualenv.

The release tag also versions the GitHub Action: users pin it with `uses: Appemout/costLint@vX.Y.Z`, so update the version in the README's action example too.

A version number can be uploaded only once. If something is wrong after publishing, release a new patch version.
