#!/bin/bash
[ -n "$TMUX_PANE" ] || exit 0
if [ "$1" = "ended" ]; then
    tmux set-option -p -u -t "$TMUX_PANE" @claude_state
else
    tmux set-option -p -t "$TMUX_PANE" @claude_state "$1"
fi
exit 0
