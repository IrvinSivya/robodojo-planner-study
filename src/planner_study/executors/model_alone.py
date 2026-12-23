"""Arm A: WALL-OSS-1.0-lite alone, run by RoboDojo's own evaluator (condition A).

How a launch works (decisions D21, D34, D38, D41, D49; analysis plan A8, A10, A11):

- Starting Isaac Sim and the WallX server takes minutes, so one evaluator process per task runs
  every sealed layout of that task that is still to run. Results wait in memory until the
  runner asks for each job.
- RoboDojo runs exact layout ids through its resume manifest: every other id of the task is
  marked abandoned, so its seed manager keeps only the targets, each with its own id as seed
  (RoboDojo `env/seed_manager/seed_manager.py:41-58`, `src/eval_client/eval_env.py:956`). Each
  launch has a fresh run id, so it never inherits an earlier launch's abandoned or unstable ids.
  RoboDojo prints `[main] resuming from manifest` when it reads the manifest
  (`src/eval_client/main.py:186`); a launch whose log lacks that line, but which ran or ended
  normally, may have run other layouts outside the log, so it is a setup error.
- The launch is RoboDojo's own `scripts/robodojo.sh eval`: it starts XPolicyLab's WallX server
  on a free port, runs `scripts/eval_policy.sh` against it, and stops the server. A WallX server
  serves one evaluation id (the run id), so every launch needs its own server (XPolicyLab
  `client_server/ws/model_server.py:304-313`). `eval_batch` comes from WallX's `deploy.yml`.
  The launch runs in its own process group, which is always stopped afterwards (SIGTERM, then
  SIGKILL after a grace time), also when it runs past `timeout_s`.
- Each target ends as one result: success and score from `_result.json` (score 0 to 1 there,
  reported x100). A layout without a result (RoboDojo marked it unstable or PhysX-broken) or
  with an error recorded raises InfraError when its job runs, so the runner reruns the same
  layout (D21, D38). A layout id that was not a target, a layout recorded twice or a launcher
  that refused its arguments (exit code 2) is a setup error (ConfigError). If the process fails,
  the current job raises InfraError, and layouts without a result are launched again when their
  jobs come up.
- RoboDojo deletes the manifest when an evaluation ends normally (`src/eval_client/main.py`,
  `_delete_resume_manifest`), so the cause of a missing result is only in the launch's log.
- Restart safety: results wait in memory, so the first job of a task after a restart takes
  back every result its launch folders hold that no logged row used yet (same RoboDojo run id
  and layout id) and whose job is not finished. Each launch's targets come from its
  `manifest_start.json`, with the same checks as a launch. A finished episode is never run twice.

Files per launch, in `<run_dir>/model_alone/<task>/launch-<k>/`: `eval.log`, `manifest_start.json`,
and copies of `_result.json` and of the final manifest when RoboDojo left them. Result rows and
error messages name them relative to the run folder. After every launch, RoboDojo's whole output
folder for the run id (videos included) is copied to `robodojo_output/` in the launch folder, so
every arm's data is under the run folder (D59); RoboDojo's own copy stays where it is. A failed
copy is logged and changes no result.

Machine keys: the shared `wallx` section (machine.py) and, under `model_alone`:
  eval_env   conda env of the simulator client (robodojo.sh --eval-env, required)
  env_gpu    GPU id of the simulator, default 0
  timeout_s  seconds before a launch is stopped, default and minimum 14400 (lower only with
             day1_check: true)
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path

from planner_study.executors.machine import (
    ACTION_TYPE,
    BENCHMARK,
    CKPT_LABEL,
    ENV_CFG,
    GPU_ENV,
    POLICY,
    ROBODOJO_PREFIXES,
    SEED,
    STOP_GRACE_S,
    WALLX_ENV,
    Machine,
    check_environment,
    layout_file,
    machine_places,
    require_kit_eula,
    scrub,
    stop_group,
    wallx_settings,
    wallx_setup,
)
from planner_study.runner import ConfigError, InfraError, Job, job_state, read_log

logger = logging.getLogger(__name__)

CONDITION = "A"
ADDITIONAL_INFO = f"ckpt_name={CKPT_LABEL},action_type={ACTION_TYPE}"  # as robodojo.sh builds it
TIMEOUT_S = 14400  # one launch covers up to 10 layouts of a task
RESUME_LINE = "[main] resuming from manifest "
# Variables that change what arm A runs: the client mode (XPolicyLab utils/setup_env_client.sh),
# the number of evaluator restarts (RoboDojo scripts/eval_policy.sh), and those of machine.py.
ARM_A_ENV = WALLX_ENV + GPU_ENV + ("EVAL_ENV_TYPE",)
# RoboDojo's launcher prints one of these when the WallX server did not come up (XPolicyLab
# utils/wait_for_policy_server.sh, which scripts/internal/run_policy_eval.sh calls with the
# label "Policy server"): a setup problem, not a fault of one episode.
SERVER_FAILED = re.compile(
    r"Policy server (?:\(PID=\d+\) exited before opening port"
    r"|timed out after \d+s waiting for port)"
)


class ModelAloneExecutor:
    def __init__(self, cfg, sealed, machine: Machine, run_dir, popen: Callable, run: Callable):
        settings = machine.model_alone
        if not settings.get("eval_env"):
            raise ConfigError("machine file: model_alone needs ['eval_env']")
        self.timeout_s = settings.get("timeout_s", TIMEOUT_S)
        if self.timeout_s < TIMEOUT_S and not machine.day1_check:
            raise ConfigError(f"model_alone.timeout_s below {TIMEOUT_S} needs day1_check: true")
        self.cfg, self.sealed, self.machine = cfg, sealed, machine
        self.popen, self.run = popen, run
        self.settings = settings
        self.wallx = wallx_settings(machine)
        self.root = self.wallx.root
        self.run_dir = Path(run_dir)
        self.cache: dict[str, dict | InfraError] = {}  # job key -> result, or why to rerun
        self.places = machine_places(machine, self.run_dir)  # to keep paths out of messages
        self.recovered: set[str] = set()  # tasks whose earlier launches were read back

    def __call__(self, job: Job) -> dict:
        if job.condition != CONDITION:
            raise ValueError(f"the model-alone executor runs condition A only, not {job.condition}")
        if job.task not in self.recovered:
            self._recover(job.task)
            self.recovered.add(job.task)
        if job.key not in self.cache:
            self._launch(job.task, job.layout_id)
        outcome = self.cache.pop(job.key)
        if isinstance(outcome, InfraError):
            raise outcome  # its source is the launch, so one bad launch counts once (D51)
        return outcome

    def close(self) -> None:
        """Nothing to stop: every launch stops its own processes when it ends."""

    def _recover(self, task: str) -> None:
        """Cache the results of earlier launches that no logged row has used yet."""
        rows = read_log(self.run_dir / "episodes.jsonl")
        state = job_state(rows)
        used = {(r.get("robodojo_run_id"), r.get("layout_id")) for r in rows}
        count = self.sealed["candidates"][task]
        for folder in self._launch_folders(task):
            start = self._read(folder / "manifest_start.json")
            if start is None:
                continue  # stopped before RoboDojo was started
            run_id = start["run_id"]
            targets = sorted(set(range(count)) - set(start["abandoned_layout_ids"]))
            copy = folder / "_result.json"
            # The study may have stopped between RoboDojo's write and the copy.
            result = self._read(copy) or self._copy(self.root / start["save_dir"] / copy.name, copy)
            records = self._records(result or {}, targets, folder)
            self._check_resumed(folder, run_id, targets, records, code=None)
            for lid, record in records.items():
                key = Job(CONDITION, task, lid).key
                if (
                    record.get("error")
                    or lid not in self.sealed["layouts"][task]
                    or state.get(key, {}).get("finished")
                    or (run_id, lid) in used
                ):
                    continue
                self.cache.setdefault(key, self._row(record, run_id, folder))  # earliest first

    def _launch_folders(self, task: str) -> list[Path]:
        base = self.run_dir / "model_alone" / task
        folders = [p for p in base.glob("launch-*") if p.name.removeprefix("launch-").isdigit()]
        return sorted(folders, key=lambda p: int(p.name.removeprefix("launch-")))

    def _launch(self, task: str, layout_id: int) -> None:
        check_environment(ARM_A_ENV, ROBODOJO_PREFIXES)
        require_kit_eula()
        if self.sealed["layout_set"] != f"Assets/Eval_Layout/{BENCHMARK}/{ENV_CFG}/{SEED}":
            raise ConfigError(f"sealed layout set {self.sealed['layout_set']} is not arm A's")
        wallx_setup(self.cfg, self.machine, self.run)
        state = job_state(read_log(self.run_dir / "episodes.jsonl"))
        targets = sorted(
            {layout_id}
            | {
                lid
                for lid in self.sealed["layouts"][task]
                if (key := Job(CONDITION, task, lid).key) not in self.cache
                and not state.get(key, {}).get("finished")
            }
        )
        for lid in targets:
            layout_file(self.machine.assets_dir, self.sealed, task, lid)
        count = self.sealed["candidates"][task]
        self._check_layout_count(task, count)

        earlier = self._launch_folders(task)
        k = int(earlier[-1].name.removeprefix("launch-")) + 1 if earlier else 1
        folder = self.run_dir / "model_alone" / task / f"launch-{k}"
        folder.mkdir(parents=True)
        run_id = f"study-A_{task}_{folder.name}_{uuid.uuid4().hex[:12]}"
        out = self.root / "eval_result" / BENCHMARK / task / POLICY / ENV_CFG
        out = out / f"{SEED}_{ADDITIONAL_INFO}"
        save_dir, manifest = out / run_id, out / f"_resume_{run_id}.json"

        # The fields RoboDojo's own writer uses (eval_env.py:822-839). The evaluator reads
        # save_dir, details, unstable_nums and the abandoned and unstable ids (eval_env.py:
        # 121-186); the rest keeps the file in the shape RoboDojo merges into (result_store.py:
        # 892-907), as XPolicyLab's scripts/run_robodojo_layout_range.sh writes it.
        payload = {
            "run_id": run_id,
            "save_dir": str(save_dir.relative_to(self.root)),  # relative, as RoboDojo writes it
            "task_name": task,
            "policy_name": POLICY,
            "config_name": ENV_CFG,
            "eval_seed": SEED,
            "additional_info": ADDITIONAL_INFO,
            "success_nums": 0,
            "fail_nums": 0,
            "unstable_nums": 0,
            "total_score": 0.0,
            "completed_layout_ids": [],
            "abandoned_layout_ids": [i for i in range(count) if i not in targets],
            "unstable_layout_ids": [],
            "details": {},
            "restart_count": 0,
        }
        text = json.dumps(payload, indent=2)
        out.mkdir(parents=True, exist_ok=True)
        manifest.write_text(text)
        _write(folder / "manifest_start.json", text)

        env = {**self.wallx.environment(), "ROBODOJO_RUN_ID": run_id}
        timed_out, process = False, None
        try:  # the group is stopped even if the study is interrupted right after the start
            with open(folder / "eval.log", "w") as log:
                process = self.popen(
                    self._command(task, len(targets)),
                    cwd=self.root,
                    env=env,
                    stdin=subprocess.DEVNULL,  # a prompt fails at once, never hangs (D56)
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                process.wait(timeout=self.timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            if process is not None:
                stop_group(process, STOP_GRACE_S)
        result = self._copy(save_dir / "_result.json", folder / "_result.json") or {}
        final = self._copy(manifest, folder / "manifest_final.json") or {}
        keep_output(save_dir, folder / "robodojo_output")
        code = None if timed_out else process.returncode
        self._store(task, targets, layout_id, folder, run_id, code, result, final)

    def _store(self, task, targets, layout_id, folder, run_id, code, result, final) -> None:
        """Cache each target's result or the reason it must be rerun. `code` is None after a
        timeout."""
        where = folder.relative_to(self.run_dir)
        if code == 2:
            raise ConfigError(f"{where}: RoboDojo's launcher refused its arguments; see eval.log")
        if code != 0 and SERVER_FAILED.search(_text(folder / "eval.log")):
            raise ConfigError(f"{where}: the WallX server did not start; see eval.log")
        records = self._records(result, targets, folder)
        self._check_resumed(folder, run_id, targets, records, code)
        unstable = set(final.get("unstable_layout_ids", ()))
        source = str(where)  # all faults of one launch are one event (D51)
        for lid in targets:
            key = Job(CONDITION, task, lid).key
            record = records.get(lid)
            if record is not None and record.get("error"):
                error = scrub(str(record["error"]), self.places)
                why = f"RoboDojo recorded an error on layout {lid}: {error}"
            elif record is not None:
                self.cache[key] = self._row(record, run_id, folder)
                continue
            elif lid in unstable:
                why = f"RoboDojo marked layout {lid} unstable ({where})"
            elif code == 0:
                why = (
                    f"RoboDojo recorded no result for layout {lid}: unstable or PhysX-broken "
                    f"(see {where / 'eval.log'})"
                )
            else:
                continue  # no result after a failed run: launched again when its job comes up
            self.cache[key] = InfraError(why, source=source)
        if Job(CONDITION, task, layout_id).key not in self.cache:
            reason = (
                f"timed out after {self.timeout_s} s"
                if code is None
                else f"exited with code {code}"
            )
            raise InfraError(
                f"RoboDojo evaluator {reason} (see {where / 'eval.log'})", source=source
            )

    def _check_resumed(self, folder, run_id, targets, records, code) -> None:
        """A launch that ran or ended normally must show that RoboDojo read its manifest."""
        if (code == 0 or records) and not _resumed(folder / "eval.log", run_id):
            raise ConfigError(
                f"{folder.relative_to(self.run_dir)}: eval.log has no "
                f"'{RESUME_LINE.strip()}' line for this run, so RoboDojo may have run layouts "
                f"other than {targets} outside the log"
            )

    def _records(self, result: Mapping, targets: list[int], folder: Path) -> dict[int, Mapping]:
        """The result's records by layout id; an id twice or outside the targets stops the run."""
        where = folder.relative_to(self.run_dir)
        records = {}
        for record in result.get("details", {}).values():
            lid = int(record["layout_id"])
            if lid not in targets:
                raise ConfigError(
                    f"{where}: RoboDojo ran layout {lid}, not one of {targets}; "
                    "the manifest did not restrict the run"
                )
            if lid in records:
                raise ConfigError(f"{where}: _result.json records layout {lid} twice")
            records[lid] = record
        return records

    def _row(self, record: Mapping, run_id: str, folder: Path) -> dict:
        return {
            "success": bool(record["success"]),
            "score": 100 * float(record["score"]),  # RoboDojo's 0-1 score on the 0-100 scale
            "robodojo_run_id": run_id,
            "launch_dir": str(folder.relative_to(self.run_dir)),
        }

    def _name(self, path: Path) -> str:
        """A file's name for messages: relative to the run folder or to RoboDojo."""
        if path.is_relative_to(self.run_dir):
            return str(path.relative_to(self.run_dir))
        return f"RoboDojo's {path.relative_to(self.root)}"

    def _read(self, path: Path) -> dict | None:
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text())
        except (OSError, json.JSONDecodeError) as error:
            raise ConfigError(f"{self._name(path)} cannot be read: {error}") from error

    def _copy(self, source: Path, target: Path) -> dict | None:
        data = self._read(source)
        if data is not None:
            _write(target, source.read_text())
        return data

    def _command(self, task: str, eval_num: int) -> list[str]:
        return [
            "bash", "scripts/robodojo.sh", "eval",
            "--policy-dir", f"XPolicyLab/policy/{POLICY}",
            "--task", task,
            "--ckpt", CKPT_LABEL,
            "--env-cfg", ENV_CFG,
            "--action-type", ACTION_TYPE,
            "--seed", str(SEED),
            "--eval-num", str(eval_num),
            "--policy-gpu", str(self.wallx.gpu),
            "--env-gpu", str(self.settings.get("env_gpu", 0)),
            "--policy-env", self.wallx.policy_env,
            "--eval-env", str(self.settings["eval_env"]),
        ]  # fmt: skip

    def _check_layout_count(self, task: str, count: int) -> None:
        """RoboDojo numbers the files by sorted position (seed_manager.py:33-45), so the ids
        equal the file numbers only if the files are exactly <task>_0 .. <task>_<count-1>."""
        folder = self.machine.assets_dir / Path(*Path(self.sealed["layout_set"]).parts[1:])
        pattern = re.compile(rf"{re.escape(task)}_\d+\.json")
        names = {p.name for p in folder.iterdir() if pattern.fullmatch(p.name)}
        if names != {f"{task}_{i}.json" for i in range(count)}:
            raise ConfigError(f"{task} layout files are not ids 0 to {count - 1}")


def _text(path: Path) -> str:
    return path.read_text(errors="replace") if path.is_file() else ""


def _resumed(log: Path, run_id: str) -> bool:
    """Whether RoboDojo's evaluator read this launch's manifest (main.py:186)."""
    manifest = f"_resume_{run_id}.json"
    return any(RESUME_LINE in line and manifest in line for line in _text(log).splitlines())


def _write(path: Path, text: str) -> None:
    """Write through a temporary name, so a file that exists is whole after a crash."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text)
    temporary.replace(path)


def make_model_alone_executor(
    cfg: Mapping,
    sealed: Mapping,
    machine: Machine,
    run_dir,
    *,
    popen: Callable = subprocess.Popen,
    run: Callable = subprocess.run,
) -> ModelAloneExecutor:
    """The arm A executor. `cfg` is study.yaml and `sealed` is sealed_layouts.yaml, as loaded.
    Call `close()` when done (nothing is left running between launches)."""
    return ModelAloneExecutor(cfg, sealed, machine, run_dir, popen, run)


def keep_output(save_dir: Path, target: Path) -> None:
    """Copy RoboDojo's output folder of one launch (videos, results) into the launch folder (D59).

    Never raises: RoboDojo's own copy stays in its eval_result folder, so a failed copy loses
    nothing; it is logged.
    """
    if not save_dir.is_dir():
        return
    try:
        shutil.copytree(save_dir, target, dirs_exist_ok=True)
    except (OSError, shutil.Error) as error:
        logger.warning("could not copy RoboDojo's output %s: %s", save_dir.name, error)
