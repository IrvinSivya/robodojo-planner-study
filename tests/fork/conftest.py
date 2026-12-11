"""Tests for the uni-robot-agent fork. They need the fork installed (see
scripts/setup_uni_robot_agent.sh); without it they are not collected."""

import importlib.util

if importlib.util.find_spec("uni_robot_agent") is None:
    collect_ignore_glob = ["test_*.py"]
