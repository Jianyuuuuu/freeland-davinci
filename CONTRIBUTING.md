# Contributing

## Before opening a pull request

1. Keep changes focused and document any Resolve API assumption.
2. Add or update tests for every behaviour change.
3. Run the local checks:

   ```bash
   uv sync --locked
   python3 -m unittest discover -s tests -v
   bash scripts/audit.sh
   ```

4. Test mutations against a disposable Resolve project. Do not use a client project as a test fixture.

## Repository rules

- Source code, comments, issue templates, and documentation are written in English.
- Do not add credentials, private URLs, personal paths, client media, Resolve project files, render output, or third-party manuals.
- Keep command output structured and send diagnostics to standard error.
- Add `--dry-run` support where the Resolve API allows a meaningful preview.

## Pull request details

Describe the Resolve version, operating system, and the exact read-only or disposable-project validation you performed. Flag undocumented API behaviour explicitly rather than presenting it as guaranteed support.
