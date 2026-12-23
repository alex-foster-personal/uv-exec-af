# uv-exec-af

`uv_exec.sh` is a small bash helper that syncs a Python environment with [uv](https://docs.astral.sh/uv/) and then replaces itself with your program, so no `uv` process keeps the uv cache locked while the program runs. It is for people who run long-lived Python services or daemons with uv and also want `uv cache prune` to work while they are up.

Started Wed 21 Oct 2026 as a private tool. This public copy was cleaned up and published, with a fresh history, on Wed 23 Dec 2026.

![Cleaning the uv cache fails while a program started with uv run is up, works while the same program started with uv_exec.sh is up, and that program keeps answering.](docs/demo.svg)

## The problem

`uv run` stays alive as the parent of your program and holds a shared lock on the uv cache until the program exits. `uv cache prune` needs that lock, so next to a service that never exits it waits and then fails. The tests reproduce this for `uv run --script`, `uv run --project` and `uv run --no-sync --frozen --project`.

## Requirements

- bash and [uv](https://docs.astral.sh/uv/) on `PATH`
- `sha256sum` or `shasum` (script mode)
- Tested on Linux with uv 0.12.8

## Install

It is one file. Clone the repo and call the script where it is, or copy it somewhere you like:

```sh
git clone https://github.com/alex-foster-personal/uv-exec-af.git
cd uv-exec-af
./uv_exec.sh script path/to/your_script.py
```

## Use

### A single-file script with inline (PEP 723) metadata

```sh
cat > hello.py <<'PY'
# /// script
# requires-python = ">=3.10"
# dependencies = ["six"]
# ///
import sys, six
print("hello", six.__version__, sys.argv[1:])
PY

./uv_exec.sh script hello.py one "two words"
```

### A project

The project needs a `pyproject.toml` and an up-to-date `uv.lock`.

```sh
uv init example-service
uv lock --project example-service
./uv_exec.sh project example-service python -c 'print("running")'
```

`<entry>` is `python` or any command present in the project's `.venv/bin`, such as a console script the project installs. The program keeps your current directory, so relative paths in its arguments are resolved from there.

### In a service definition

Use absolute paths, and make sure `uv` is on the service's `PATH`. For example, in a systemd unit:

```ini
[Service]
# include the directory that holds uv
Environment=PATH=/usr/local/bin:/usr/bin:/bin
ExecStart=/opt/uv-exec-af/uv_exec.sh project /srv/example-service python -m http.server --bind 127.0.0.1 --directory /srv/example-service/public 8000
```

## Settings

There is one setting, `script_envs`: the directory for script-mode environments. Without a config file it is `${XDG_STATE_HOME:-~/.local/state}/uv-exec-af/script-envs`. If neither `HOME` nor `XDG_STATE_HOME` is set, as in some service environments, script mode needs `script_envs` set in a config file.

To change it, copy [config.example](config.example) to `${XDG_CONFIG_HOME:-~/.config}/uv-exec-af/config`, or set `UV_EXEC_AF_CONFIG` to the path of your copy.

## How it works

- `project`: runs `uv sync --locked --no-dev --inexact` into `<project-dir>/.venv`, then `exec`s `.venv/bin/<entry>`. A lock file that no longer matches `pyproject.toml` stops the start. `--inexact` leaves extra packages in the environment alone.
- `script`: runs `uv sync --script` into `<script_envs>/<name>-<hash of the script's path>`, then `exec`s that environment's Python on the script. The environment is kept outside the uv cache so that pruning cannot delete it.

Because of `exec`, the program has the same process ID as the helper, so signals from a service manager reach it directly.

Exit code 2 means a usage or config error, uv missing, or an entry that does not exist. If the sync fails, you get uv's exit code and nothing starts.

## Test

```sh
uv run --no-project --with pytest pytest -q -rs tests
```

The tests use real uv with a throwaway cache in a temporary directory. They need network access to fetch pytest and one small test package, and a Python 3.10 or newer already installed.

## Uninstall

Delete the script (or the clone). If you used it, also delete the script environment directory, your config file, and any project `.venv` you no longer want.

## Known gaps

- This is not a full replacement for `uv run`. The environment is not activated: `VIRTUAL_ENV` is unset and `.venv/bin` is not added to `PATH`, so a program that starts `python` by name may get a different one. Use `sys.executable`. No `.env` file is loaded.
- Every start runs a sync first, which may need the network, and a failed sync means the program does not start.
- A sync changes the environment in place. Starting a second copy after dependencies change can affect the copy already running.
- With `UV_LINK_MODE=symlink`, installed packages point into the cache, so pruning or cleaning it can break a running program. Do not use that mode with this helper.
- No options are passed through to `uv sync`: no extras, extra dependency groups or `--python`. `--no-dev` leaves out the `dev` group.
- Moving or renaming a script gives it a new environment. Old environments are never deleted for you.
- CI runs on Linux only. The tests also passed once by hand on macOS 27. Native Windows is not supported.
- `uv cache prune --force` skips the lock instead. This helper is for when you would rather not do that.

## Licence

Apache-2.0, see [LICENSE](LICENSE). Copyright 2026 Alex Foster.
