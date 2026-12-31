#!/usr/bin/env bash
# Print the command on stdin without the bodies of its heredocs. A body is text rather than a command, so a hook that
# reads the result does not judge a probe that quotes a command as running it.

awk '/<<-?.?EOF/ {print; skip=1; next} skip && /^EOF$/ {skip=0; next} !skip'
