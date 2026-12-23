# Notes for coding agents

- `uv_exec.sh` is the whole tool; `tests/test_uv_exec.py` covers it.
- Test: `uv run --no-project --with pytest pytest -q -rs tests`. Lint: `shellcheck uv_exec.sh`.
- The invariant: after the helper `exec`s, no uv process remains and `uv cache prune` succeeds. Never start the program through `uv run`.
- Keep the control tests: they show that the prune probe can detect a lock holder.
- The config file is parsed, never sourced.
- Keep the README true: update it with any change in behaviour.
