"""Executors: run one study episode and return its result row (runner.Executor).

`model_alone` runs arm A through RoboDojo's own evaluator; `planner` runs arms B and C through
the uni-robot-agent fork. Both read machine paths from a machine file
(`configs/machine.example.yaml`) and check every layout file against the sealed SHA-256.
"""
