#!/usr/bin/env bash
# uv_exec.sh - start a long-lived Python program from a synced environment WITHOUT holding uv's
# cache lock for its lifetime.
#
# `uv run` keeps a shared lock on the uv cache until its child exits, so `uv cache prune` cannot
# take the lock while a long-running `uv run` service is alive. This helper syncs first (the lock
# is held for the sync only), then execs the program straight from the environment: no uv process
# stays behind, so no lock does either.
#
#   uv_exec.sh project <project-dir> <entry> [args...]
#       uv sync --locked --no-dev --inexact into <project-dir>/.venv, then exec .venv/bin/<entry>
#       (<entry> is a console script installed there, or `python`). --inexact leaves packages it
#       did not ask for (a checkout's dev tools) in place, so a launch does not strip a shared .venv.
#   uv_exec.sh script <script.py> [args...]
#       a PEP 723 script: uv sync --script into a persistent environment OUTSIDE the uv cache
#       (<script_envs>/<name>-<path hash>), then exec its python on the script. Environments inside
#       the cache are not used, because `uv cache prune` may delete them under a running program.
#
# Config file (optional): $UV_EXEC_AF_CONFIG, else ${XDG_CONFIG_HOME:-~/.config}/uv-exec-af/config.
# See config.example. Without one, script_envs is ${XDG_STATE_HOME:-~/.local/state}/uv-exec-af/script-envs.
#
# Exit 2: usage or config error, uv missing, or the entry is not in the synced environment. A sync
# failure exits with uv's own code before anything starts.
set -euo pipefail
unset CDPATH

die() { echo "[ERROR] uv_exec.sh: $*" >&2; exit 2; }

# The config file is parsed, never sourced: lines are `key=value`, blank, or start with `#`.
load_config() {
    local file line
    if [ -n "${UV_EXEC_AF_CONFIG:-}" ]; then
        file="$UV_EXEC_AF_CONFIG"
        [ -f "$file" ] || die "UV_EXEC_AF_CONFIG points to a missing file: $file"
    else
        file="${XDG_CONFIG_HOME:-${HOME:-}/.config}/uv-exec-af/config"
    fi
    script_envs=""
    if [ -f "$file" ]; then
        while IFS= read -r line || [ -n "$line" ]; do
            case "$line" in
                ''|'#'*) ;;
                script_envs=*) script_envs="${line#script_envs=}" ;;
                *) die "unknown line in $file: $line" ;;
            esac
        done < "$file"
    fi
    if [ -z "$script_envs" ]; then
        [ -n "${XDG_STATE_HOME:-${HOME:-}}" ] || die "HOME is not set: set script_envs in a config file"
        script_envs="${XDG_STATE_HOME:-$HOME/.local/state}/uv-exec-af/script-envs"
    fi
    case "$script_envs" in
        /*) ;;
        *) die "script_envs must be an absolute path, got '$script_envs'" ;;
    esac
}

# Absolute path of a directory. A directory named `-` would otherwise mean $OLDPWD to cd.
abs_dir() {
    local dir="$1"
    [ "$dir" != - ] || dir=./-
    cd -- "$dir" && pwd
}

path_hash() {
    if command -v sha256sum >/dev/null; then printf '%s' "$1" | sha256sum | cut -c1-12
    elif command -v shasum >/dev/null; then printf '%s' "$1" | shasum -a 256 | cut -c1-12
    else die "neither sha256sum nor shasum is installed"
    fi
}

run_project() {
    [ $# -ge 2 ] || die "usage: uv_exec.sh project <project-dir> <entry> [args...]"
    local project_dir entry venv
    project_dir="$(abs_dir "$1")" || die "no project directory $1"
    entry="$2"; shift 2
    [ -f "$project_dir/pyproject.toml" ] || die "$project_dir has no pyproject.toml"
    case "$entry" in
        */*) die "entry must be a command name in .venv/bin, not a path: $entry" ;;
    esac
    venv="$project_dir/.venv"
    unset VIRTUAL_ENV
    UV_PROJECT_ENVIRONMENT="$venv" uv sync --quiet --locked --no-dev --inexact --project "$project_dir"
    [ -f "$venv/bin/$entry" ] && [ -x "$venv/bin/$entry" ] || die "$entry is not in $venv/bin after the sync"
    exec "$venv/bin/$entry" "$@"
}

run_script() {
    [ $# -ge 1 ] || die "usage: uv_exec.sh script <script.py> [args...]"
    local script env_dir hash
    [ -f "$1" ] || die "no script $1"
    script="$(abs_dir "$(dirname -- "$1")")/$(basename -- "$1")"
    shift
    load_config
    hash="$(path_hash "$script")"
    env_dir="$script_envs/$(basename -- "$script" .py)-$hash"
    mkdir -p "$script_envs"
    VIRTUAL_ENV="$env_dir" uv sync --quiet --script "$script" --active
    unset VIRTUAL_ENV
    [ -x "$env_dir/bin/python" ] || die "no python in $env_dir after the sync"
    exec "$env_dir/bin/python" "$script" "$@"
}

command -v uv >/dev/null || die "uv is not on PATH ($PATH)"
mode="${1:-}"; [ $# -gt 0 ] && shift
case "$mode" in
    project) run_project "$@" ;;
    script) run_script "$@" ;;
    *) die "first argument must be project or script, got '${mode}'" ;;
esac
