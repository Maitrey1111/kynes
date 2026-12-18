# Contributing to `kynes`

Thank you for contributing to `kynes`!

## Architecture Layout

```text
src/kynes/
  constants.py       # Single-place CLI_NAME ("kynes") and path constants
  errors.py          # Typed exceptions mapped to deterministic ExitCode values
  core/              # Pure pipeline schema, gatekeeper evaluation, hashing, path guards
  storage/           # .kynes/ workflow discovery, blobs, checkpoints, logs, config
  engine/            # KynesEngine lifecycle orchestration and deterministic hooks
  cli/               # Thin Click commands and Rich / --json presentation layer
tests/               # Unittest suite
```

## Coding Rules
1. Keep code minimal, modular, and readable; keep `core/` decoupled from Click/Rich.
2. Add a one-line `# INFO: ...` comment immediately above every function and method definition.
3. Enforce relative POSIX paths (`/`), explicit `encoding="utf-8"`, and cross-PC portability.
4. Preserve deterministic `--json` output (`{"ok": true|false, "command": ..., "data"|"error": ...}`) and exit codes (`0`, `1`, `2`, `3`, `4`).

## License & Contributor Terms (DCO 1.1)
- All accepted contributions are licensed under the project's [MIT License](LICENSE).
- Please see [TRADEMARK.md](TRADEMARK.md) regarding brand and fork naming rules.
- Every commit must include a **Developer Certificate of Origin (DCO 1.1)** sign-off (`git commit -s`):

  ```text
  Signed-off-by: Your Name <your.email@example.com>
  ```

## Running Tests

```bash
python -m unittest discover -s tests -t . -v
```
