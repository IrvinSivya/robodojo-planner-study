# Third-party code, weights and data

Nothing below is copied into this repo except the fork diffs in `patches/`, the two small metadata
files in `tests/fixtures/` (from the dataset, Apache-2.0), and Whybox's viewer inside
`site/map.html`. Everything else is downloaded at the pinned
version on the machine that runs it. Licences read 2026-12-10.

| Name | What we use it for | Licence | Pinned version |
|---|---|---|---|
| [RoboDojo](https://github.com/RoboDojo-Benchmark/RoboDojo) | Simulator tasks, evaluator | MIT | `1c1755931445fa74c4ccf3a6dcd240fc9bf2f85e` (all arms, amendment A8; see docs/integration_notes.md) |
| [XPolicyLab](https://github.com/XPolicyLab/XPolicyLab) | WallX adapter, model server | Apache-2.0 | `e17e8b0934d193374a1aa16d90c9f0c64ca46d2e` (RoboDojo's submodule pin); main read at `4973a1a`, 2026-12-14, with the same WallX and client code |
| [uni-robot-agent](https://github.com/Open-RUA/uni-robot-agent) | Planner harness, Direct and Hybrid modes | MIT | upstream `5e97206af530228bfcb5678a59800fefe3f4a55c` |
| [uni-robot-agent fork](https://github.com/IrvinSivya/uni-robot-agent/tree/planner-study) | What arms B and C actually run: upstream + the 10 commits in `patches/` | MIT | `9212a438aa8c63e10305d41a33d79219fc920873` |
| [wall-x](https://github.com/StarrickLiu/wall-x) | WALL-OSS serving (arms A and C) and training (phase 2) | Apache-2.0 | serving: `starrick/robodojo-serving` at `39fa65b9c9e95b0316db0fc9dbe41211e3a0d4cc` (pinned by XPolicyLab's WallX README); training: `starrick/oss-training` at `b18112d879bbc524363ddce32eb7c5b18448124a` |
| [WALL-OSS-1.0-lite RoboDojo weights](https://huggingface.co/x-square-robot/wall-oss-1.0-lite-robodojo) | Robot model | Apache-2.0 | `9b20e7051e60d9a9cf9da085a93874ea5f55f9e0` |
| [RoboDojo dataset](https://huggingface.co/datasets/RoboDojo-Benchmark/RoboDojo) | Simulator assets and layouts for every arm; official demos, format reference | Apache-2.0 | `7289160159f99f9a65d3dc56921b053e14676326` |
| Isaac Sim 5.1.0 | Simulator runtime | NVIDIA software licence | 5.1.0 |
| Whybox | Makes the system map, `site/map.html`, which includes its viewer (licence text below) | MIT | 0.1.0 |

Pins are updated only with a note in the analysis plan's change log, before any main run.
Planner models (Claude Opus 5.5, Sonnet 5.5 and Haiku 5.5; GPT-6.3 Astra and GPT-6 Luna) are hosted
services; their exact model string and
CLI versions are recorded per episode.

## Whybox licence

```
MIT License

Copyright (c) 2026 whybox contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
