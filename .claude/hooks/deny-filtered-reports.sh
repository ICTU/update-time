#!/usr/bin/env bash
# Deny reading a report through a filter or a pipe (rule 6 of the TDD section in CLAUDE.md): the output of just test,
# verify, check, or mutate, and a report under /tmp. A filter can drop the line that matters.

command=$(jq -r '.tool_input.command' | "$(dirname "$0")"/strip-heredocs.sh)

deny() {
    jq -nc --arg reason "$1" \
        '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: $reason}}'
    exit 0
}

matches() {
    printf '%s\n' "$command" | grep -qE "$1"
}

# A recipe of a package or of the shared code has its name in front of it, separated by a space or by `::`.
recipe='just +(([a-z]+-time|shared)( +|::))?(test|verify|check|mutate)'
# A recipe that writes its output to a file leaves nothing to filter here, so only the other ones are judged.
command=$(printf '%s\n' "$command" | sed -E "s#${recipe}[^;|>]*> */tmp/[^[:space:];|&]+##g")
# A recipe piped into another command, where `||` is not a pipe, or a recipe beside a command that filters output.
if matches "${recipe}([[:space:]][^|;]*)?\|([^|]|$)" ||
    { matches "${recipe}([[:space:]]|$)" && matches '(^|[;&|(])[[:space:]]*(grep|head|tail|cut|wc)([[:space:]]|$)'; }; then
    deny "Write the output of just test, verify, check, or mutate to a file under /tmp and read that file with the Read tool, from the first failure or from the end: a filter or a pipe can drop the line that matters (rule 6 of the TDD section in CLAUDE.md)."
fi

# A filter reading a report under /tmp, or a report under /tmp piped into a filter.
filter='(grep|awk|head|tail|cut)'
if matches "(^|[;&|(]|[[:space:]])${filter}[[:space:]][^;&|]*/tmp/[^[:space:]]*\.txt" ||
    matches "/tmp/[^[:space:]]*\.txt[^;&]*\|[[:space:]]*${filter}([[:space:]]|$)"; then
    deny "Read a report under /tmp with the Read tool, from the first failure or from the end, rather than through a filter: a filter can drop the line that matters. To find the end, wc -l the file and read from near there."
fi
