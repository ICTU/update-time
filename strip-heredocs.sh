#!/usr/bin/env bash
# Print the command on stdin without the bodies of its heredocs. A body is text rather than a command, so a hook that
# reads the result does not judge a probe that quotes a command as running it. A heredoc ends at the line holding its
# own delimiter, whatever word it uses and whether or not it quotes it. A here-string (`<<<`) has no body.

awk '
skip { if ($0 ~ ("^\t*" delimiter "$")) skip = 0; next }
{ print; line = $0; gsub(/<<</, "", line) }
match(line, /<<-?[[:space:]]*[^[:space:][:alnum:]_]?[A-Za-z_][A-Za-z0-9_]*/) {
    delimiter = substr(line, RSTART, RLENGTH)
    sub(/^<<-?[[:space:]]*[^[:space:][:alnum:]_]?/, "", delimiter)
    skip = 1
}'
