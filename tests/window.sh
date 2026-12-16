#!/bin/bash

set -euo pipefail

# Hermetic: a caller's kit configuration, colour choice and XDG directories
# never reach the code under test; each case sets what it needs.
unset CODING_AGENT_KIT_CONFIG CODING_AGENT_KIT_COLOR CODING_AGENT_KIT_USAGE_FILE CODING_AGENT_KIT_TOKEN_ID CODING_AGENT_KIT_CLAUDE_PID CODING_AGENT_KIT_REPO_URL CODING_AGENT_KIT_GUARD CODING_AGENT_KIT_GUARD_SCRIPT CODING_AGENT_KIT_GUARD_PYTHON XDG_CONFIG_HOME XDG_STATE_HOME NO_COLOR

TEST_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
python3 -I -B -m unittest discover -s "$TEST_DIR" -p test_window.py -v "$@"
python3 -I -B -m unittest discover -s "$TEST_DIR" -p test_window_start.py -v "$@"
python3 -I -B -m unittest discover -s "$TEST_DIR" -p test_window_batch.py -v "$@"
python3 -I -B -m unittest discover -s "$TEST_DIR" -p test_window_schedule.py -v "$@"
