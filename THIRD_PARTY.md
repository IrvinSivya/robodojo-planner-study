# Third-party code, weights and data

Nothing below is copied into this repo except the fork diffs in `patches/` and the two small metadata files in
`tests/fixtures/` (from the dataset, Apache-2.0). Everything else is downloaded at the pinned
version on the machine that runs it. Licences read 2026-12-10.

| Name | What we use it for | Licence | Pinned version |
|---|---|---|---|
| [RoboDojo](https://github.com/RoboDojo-Benchmark/RoboDojo) | Simulator tasks, evaluator | MIT | `ee67a1468510da7624a089164402359f2afc72c8` (the version uni-robot-agent requires; see docs/integration_notes.md) |
| [XPolicyLab](https://github.com/XPolicyLab/XPolicyLab) | WallX adapter, model server | Apache-2.0 | `6baccd57ff958570d0db1588370289ee36c8bb70` (pinned by uni-robot-agent); main read at `a286899bb8abf79184fcf7648769dfda78c63462` |
| [uni-robot-agent](https://github.com/Open-RUA/uni-robot-agent) | Planner harness, Direct and Hybrid modes | MIT | upstream `5e97206af530228bfcb5678a59800fefe3f4a55c` |
| [uni-robot-agent fork](https://github.com/IrvinSivya/uni-robot-agent/tree/planner-study) | What arms B and C actually run: upstream + the 2 commits in `patches/` | MIT | `7859dfbaec6b3dd4e001bdfd0777e43684e89a1d` |
| [wall-x](https://github.com/StarrickLiu/wall-x) | WALL-OSS serving and training | Apache-2.0 | `starrick/oss-training` at `b18112d879bbc524363ddce32eb7c5b18448124a` |
| [WALL-OSS-1.0-lite RoboDojo weights](https://huggingface.co/x-square-robot/wall-oss-1.0-lite-robodojo) | Robot model | Apache-2.0 | `9b20e7051e60d9a9cf9da085a93874ea5f55f9e0` |
| [RoboDojo dataset](https://huggingface.co/datasets/RoboDojo-Benchmark/RoboDojo) | Official demos, format reference | Apache-2.0 | `7289160159f99f9a65d3dc56921b053e14676326` |
| Isaac Sim 5.1.0 | Simulator runtime | NVIDIA software licence | 5.1.0 |

Pins are updated only with a note in the analysis plan's change log, before any main run.
Planner models (Claude Opus 5.5, Sonnet 5.5 and Haiku 5.5; GPT-6.3 Astra and GPT-6 Luna) are hosted
services; their exact model string and
CLI versions are recorded per episode.
