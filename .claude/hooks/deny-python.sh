#!/usr/bin/env bash
# Deny starting a Python interpreter other than through `just py` (see the Running and rewriting code section of
# CLAUDE.md): a python of its own, or one that `uv run` starts on a module or a script. `uv run` stays allowed for
# another tool, where no recipe fits.

command=$(jq -r '.tool_input.command' | "$(dirname "$0")"/strip-heredocs.sh)

# Where a command starts, the variables it sets, and the commands that run it.
start='(^[[:space:]]*|[;&|][[:space:]]+|\$\()'
assignments='([A-Za-z_][A-Za-z0-9_]*=[^[:space:]]*[[:space:]]+)*'
wrappers='(sudo[[:space:]]+|env[[:space:]]+|time[[:space:]]+|xargs[[:space:]]+)*'
interpreter='(/?([[:alnum:]_.-]+/)*)?python(3[0-9.]*)?'
# `uv run` and its options. An option that takes a value takes it too, so the command uv runs follows them.
uv_run='uv[[:space:]]+run([[:space:]]+(--(project|directory|with|with-requirements|python|group|extra|package|env-file|index)|-p)[[:space:]]+[^[:space:]]+|[[:space:]]+-[^[:space:]]*)*'
started="${start}${assignments}${wrappers}${assignments}"

if printf '%s\n' "$command" | grep -qE "${started}(${interpreter}|${uv_run}[[:space:]]+(${interpreter}|[^[:space:];&|]+\.py|(-m|--module)))([[:space:]]|=|$)"; then
    jq -nc '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason:
        "Run Python with just PACKAGE py, such as just update-time py, which puts the package on the path; never a python of its own, the system one or the one in .venv/bin, nor one that uv run starts on a module or a script. Run another tool with uv run --all-packages --directory packages/PACKAGE where no recipe fits (see the Running and rewriting code section of CLAUDE.md). To run Python in another directory, change to it and call just --justfile <repository>/packages/PACKAGE/justfile py."}}'
fi
