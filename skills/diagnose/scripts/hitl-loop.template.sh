#!/usr/bin/env bash
# Human-in-the-loop reproduction loop.
# The agent copies this file and edits the steps below.
# The user runs the copy in their own terminal (Git Bash on Windows) and follows the prompts.
#
# Usage:
#   bash hitl-loop.sh [ANSWERS_FILE]
#
# Two helpers:
#   step "<instruction>"          → show instruction, wait for Enter
#   capture VAR "<question>"      → show question, save the response as VAR=response
#
# The answers go to ANSWERS_FILE as KEY=VALUE lines for the agent to read.
# By default that is this script's own path followed by `.answers`. Each run starts the file again.
#
# The agent reads every answer, so capture observations,
# and leave signing in to the user as a `step`.

set -euo pipefail

answers="${1:-$0.answers}"
: > "$answers"

step() {
  printf '\n>>> %s\n' "$1"
  read -r -p "    [Enter when done] " _
}

capture() {
  local var="$1" question="$2" answer
  printf '\n>>> %s\n' "$question"
  read -r -p "    > " answer
  printf '%s=%s\n' "$var" "$answer" >> "$answers"
}

# --- edit below ---------------------------------------------------------

step "Open the app at http://localhost:3000 and sign in."

capture ERRORED "Click the 'Export' button. Did it throw an error? (y/n)"

capture ERROR_MSG "Paste the error message, one line, without any password or token (or 'none'):"

# --- edit above ---------------------------------------------------------

printf '\n--- Captured in %s ---\n' "$answers"
cat "$answers"
