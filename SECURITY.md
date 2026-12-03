# Security Policy

## Supported versions

Security fixes go into the latest release on [PyPI](https://pypi.org/project/costlint/) and the latest `vX.Y.Z` tag of the GitHub Action. Please upgrade before reporting an issue in an older version.

## Reporting a vulnerability

Please **don't open a public issue** for security problems.

Report it privately through GitHub: [Report a vulnerability](https://github.com/Appemout/costLint/security/advisories/new) (the **Security** tab → **Report a vulnerability**). Include:
- the CostLint version (`costlint --version`) or the action tag;
- what an attacker can do, and the steps or code to reproduce it.

We aim to reply within 7 days. If the report is confirmed, we fix it in a new release, publish a GitHub security advisory, and credit you unless you prefer otherwise.

## What CostLint does with your code

This helps you judge what counts as a vulnerability:

- **`costlint scan`** reads Python files and parses them with Python's `ast` module. It never runs, imports or sends the scanned code anywhere, and writes files only to `--out`.
- **`costlint scan --fix`** sends each affected file to GitHub Copilot through the Copilot SDK to generate a patch. It's off by default. The model's tool and permission requests are refused, and patches are written to `--out` (or `./costlint_out`), never over your source files.
- **The GitHub Action** scans the PR's changed files and posts a PR comment with the token it's given (`pull-requests: write`). Fork PRs get a read-only token. The optional `costlint-comment.yml` workflow posts their comment from the base repository; it never checks out or runs the fork's code, and it only comments on the PR whose head commit was scanned.
- **The web UI** (`costlint ui`, and the public demo) scans pasted code in memory. On public deployments, folder scanning and AI patching are turned off.

Examples of issues we want to hear about: code execution while scanning, a way to make `--fix` or the action write outside the intended folder, a token or secret exposed by the action, or the comment workflow acting on untrusted fork code.
