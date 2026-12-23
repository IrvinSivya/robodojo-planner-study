// The words on the site. Results come from data/site.json and tests/test_site.py checks the numbers
// repeated here. The other numbers have their source in docs/decisions.md (D58, D70, D74, D77, and D80).
'use strict';

const TITLE = 'Can GPT-6.3 Astra and Opus 5.6 help a robot pack a toolbox?';
const REPO = 'https://github.com/IrvinSivya/robodojo-planner-study';

// The Overview page's video, a walkthrough of this site. Paste its Loom share link here.
const WALKTHROUGH = 'https://www.loom.com/share/7f710218b5f641ecbf3d3e67ad2d3881';

// Average thinking tokens per task on public tests, at the level each planner ran at (docs/decisions.md D70, D74).
const THINKING = { astra: 26500, luna: 35400, opus56: 11700, opus: 24600, sonnet: 18400, haiku: 43000 };

// Why RoboDojo didn't pass each run, from its rules, the saved arm positions, and the last picture (docs/decisions.md D77).
const WHY = {
  'robot': 'The tools are piled on top of each other, not in their own slots',
  'astra': 'The tools are in the right spots, but the hammer is tilted too far',
  'astra-robot': 'The tools are in the right spots, but the wrench and hammer are tilted too far',
  'luna': 'The tape measure is in the wrong place, and the other three tools are still on the table',
  'luna-robot': 'All four tools are in the box, but none sits properly in its own slot. The planner said they all did',
  'opus56': 'The tools are in the right spots, but the hammer is tilted too far',
  'opus56-robot': 'Only two tools counted. The tape measure was still tilted when the run reached the step limit',
  'opus': 'All four tools are in the box, but none sits properly in its own slot. The left arm wasn’t back at the start',
  'opus-robot': 'The wrench hangs over the edge, and none of the other three sits properly in its own slot',
  'sonnet': 'The hammer and wrench aren’t in the box, and the other two don’t sit properly in their own slots',
  'sonnet-robot': 'The wrench and tape measure lie on top of other tools, and none sits properly in its own slot',
  'haiku': 'The hammer is still on the table, and none of the other three sits properly in its own slot',
  'haiku-robot': 'Only the tape measure is in the box, in the wrong place. Neither arm was back at the start',
};

const SETTINGS = [
  ['Benchmark', 'RoboDojo', 'cube', 'https://github.com/RoboDojo-Benchmark/RoboDojo'],
  ['Robot', 'Two ARX X5 arms', 'arm'],
  ['Robot model', 'WALL-OSS-1.0-lite', 'chip', 'https://huggingface.co/x-square-robot/wall-oss-1.0-lite-robodojo'],
  ['Planner tools', 'uni-robot-agent', 'sliders', 'https://github.com/Open-RUA/uni-robot-agent'],
  ['Cameras', 'Head and both wrists', 'camera'],
  ['Memory of earlier runs', 'None', 'reset'],
];

// [limitation, why it matters, evidence, what would address it]
const LIMITATIONS = [
  ['Each setup ran once',
    'A gap between two setups may just be luck.',
    'On another task, a Mahjong move called make_kong, I ran the robot model alone 5 times on each of two layouts. It succeeded 3 times on one and 4 times on the other.',
    'Run every setup on 10 layouts of 8 tasks.'],
  ['One task and one starting layout',
    'A planner that does well with a toolbox may struggle with other tasks.',
    'Every run started with the same four tools in the same positions.',
    'Test on RoboDojo’s 8 long-horizon tasks, which take many steps to finish.'],
  ['The robot model’s effect is still unclear',
    'Whether a planner and a robot model work better together is the main question.',
    'GPT-6.3 Astra and Opus 5.6 never used the robot model. The other four planners did, but placed no tools with or without it.',
    'Test on tasks the robot model can already solve some of the time.'],
  ['The planners didn’t all think the same amount',
    'Thinking more or less can change how well a planner does, so the comparison isn’t completely fair.',
    'On public tests, GPT-6.3 Astra at max thinking and Opus 5.5 at medium thinking use about the same number of tokens. In my runs without the robot model, GPT-6.3 Astra (max) used about 5,200 and Opus 5.5 (medium) used about 76,900. Claude and GPT also count tokens differently.',
    'Run each planner at several thinking levels and compare the results.'],
];

const NEXT = [
  ['Repeat the toolbox task', 'Run each setup several times to see which gaps hold up.'],
  ['Run the full study', 'Compare the same setups on RoboDojo’s 8 long-horizon tasks, with 10 layouts each.'],
  ['Start the data flywheel', 'I haven’t run this part yet. Train the robot model on the runs where it and a planner succeed, then test it alone on new layouts.'],
];
