"""Run only RoboDojo's start-up stability check on given layouts (analysis plan A17, D72).

On the GPU machine, in RoboDojo's own environment and from the RoboDojo folder:

    python <study>/scripts/start_check.py --task fill_egg_holder --scenes 1  --ids 10,11 --out a.jsonl
    python <study>/scripts/start_check.py --task fill_egg_holder --scenes 10 --ids 10,11 --out b.jsonl

`--scenes 1` loads layouts as arms B and C do, `--scenes 10` as arm A does. It starts RoboDojo's
own evaluator (src/eval_client/main.py) with a policy that is never called, stops each batch right
after `check_layout_stability`, and writes the rejected ids. No episode runs and no score exists.
"""  # noqa: E501

from __future__ import annotations

import argparse
import json
import os
import runpy
import sys
import traceback
from pathlib import Path

KIT_ARGS = (
    " --enable isaacsim.replicator.behavior --enable isaacsim.sensors.camera"  # eval_policy.sh
)


class Checked(Exception):
    """Carries the check's answer out of RoboDojo's reset."""


class NoPolicy:
    def __init__(self, **kwargs):
        pass

    def call(self, func_name, **kwargs):
        if func_name != "reset":
            raise RuntimeError("the start-up check never asks a policy for actions")

    def close(self):
        pass


def batches(ids: list[int], scenes: int) -> list[list[int]]:
    return [ids[i : i + scenes] for i in range(0, len(ids), scenes)]


def rejected_ids(batch: list[int], answer: tuple[bool, list[int]]) -> list[int]:
    """Layout ids for the scene numbers check_layout_stability reports (it can repeat one, and
    unused scenes repeat a layout of the batch)."""
    ok, scenes = answer
    bad = sorted({batch[int(s)] for s in scenes if int(s) < len(batch)})
    if not ok and not bad:  # RoboDojo then rejects every scene (eval_env.py, setup_scene)
        return sorted(batch)
    return bad


def check_all(env, ids: list[int], scenes: int, log) -> None:
    manager = env.scene_manager.layout_manager
    check = manager.check_layout_stability

    def wrapped(*args, **kwargs):
        raise Checked(check(*args, **kwargs))

    manager.check_layout_stability = wrapped
    for batch in batches(ids, scenes):
        row = {"scenes": scenes, "batch": batch}
        try:
            env.reset(seed=list(batch))
            row["error"] = "reset ended without a stability check"
        except Checked as answer:
            row["rejected"] = rejected_ids(batch, answer.args[0])
        except Exception as error:  # noqa: BLE001 - recorded; the batch has no verdict
            row["error"] = repr(error)[:300]
            traceback.print_exc()
        log(row)
        env.close()
    log({"done": True})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--task", required=True)
    parser.add_argument("--scenes", type=int, choices=(1, 10), required=True)
    parser.add_argument("--ids", required=True, help="layout ids, comma separated")
    parser.add_argument("--out", type=Path, required=True, help="a new .jsonl file")
    args = parser.parse_args()
    ids = sorted({int(i) for i in args.ids.split(",")})
    out = open(args.out.resolve(), "x")  # never over an earlier check

    def log(row):
        print(json.dumps(row), file=out, flush=True)

    import isaaclab.app as isaac

    real = isaac.AppLauncher

    def launcher(*a, **k):
        app = real(*a, **k)
        from src.eval_client import eval_env  # only importable once the simulator runs

        create = eval_env.create_eval_env
        eval_env.WsModelClient = NoPolicy

        def create_and_check(cfg, *x, **y):
            check_all(create(cfg, *x, **y), ids, args.scenes, log)
            out.close()
            os._exit(0)  # RoboDojo's evaluation loop must not start

        eval_env.create_eval_env = create_and_check
        return app

    launcher.add_app_launcher_args = real.add_app_launcher_args
    isaac.AppLauncher = launcher
    root = Path.cwd()
    os.environ["ROBODOJO_RUN_ID"] = f"startcheck-{os.getpid()}"
    sys.path[:0] = [str(root), str(root / "XPolicyLab"), str(root / "src/eval_client")]
    sys.argv = [
        "src/eval_client/main.py", "--task_name", args.task, "--num_envs", str(args.scenes),
        "--env_cfg_type", "arx_x5", "--device_id", "0", "--policy_name", "WallX", "--port", "1",
        "--additional_info", "startcheck", "--seed", "0", "--headless", "--enable_cameras",
        "--kit_args", KIT_ARGS,
    ]  # fmt: skip
    runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main()
