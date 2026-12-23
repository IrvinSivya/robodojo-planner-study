// The words on the site. Results come from data/site.json (tests/test_site.py checks the ones repeated here);
// the other numbers have their source in docs/decisions.md (D68 to D72).
'use strict';

const TITLE = 'Can Claude and GPT help a robot pack a toolbox?';
const REPO = 'https://github.com/IrvinSivya/robodojo-planner-study';

// The demo video, a walkthrough of this site. Paste its Loom share link here.
const WALKTHROUGH = '';

// Average thinking tokens per task on public tests, at the level each planner ran at (docs/decisions.md D70, D74).
const THINKING = { astra: 26500, luna: 35400, opus56: 11700, opus: 24600, sonnet: 18400, haiku: 43000 };

// Why RoboDojo didn't pass each run, from its rules, the saved arm positions and the last picture (docs/decisions.md D77).
const WHY = {
  'robot': 'The tools are piled on top of each other, not in their own slots',
  'astra': 'At least one tool wasn’t placed exactly enough. The planner said all four were in',
  'astra-robot': 'At least one tool wasn’t placed exactly enough. The planner said all four were in',
  'luna': 'The tape measure is in the wrong place, and the other three tools are still on the table',
  'luna-robot': 'All four tools are in the box, but none sits properly in its own slot. The planner said they all did',
  'opus56': 'At least one tool wasn’t placed exactly enough. The planner said all four were in',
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
    'On another task, I ran the robot model alone 5 times on each of two layouts. It succeeded 3 times on one and 4 times on the other.',
    'Run every setup on 10 layouts of 8 tasks.'],
  ['One task and one starting layout',
    'A planner that does well with a toolbox may struggle with other tasks.',
    'Every run started with the same four tools in the same positions.',
    'Test on RoboDojo’s 8 long-horizon tasks, which take many steps to finish.'],
  ['The robot model’s effect is still unclear',
    'Whether a planner and a robot model work better together is the main question.',
    'GPT-6.3 Astra and Opus 5.6 never used the robot model. The other four planners did, but placed no tools with or without it.',
    'Test on tasks the robot model can already solve some of the time.'],
  ['Thinking is only roughly matched',
    'Part of a gap could come from how long a model thinks, not how good it is.',
    'GPT-6.3 Astra at max and Opus 5.5 at medium use a similar number of thinking tokens on public tests. On the toolbox task without the robot model, GPT-6.3 Astra used about 5,200 and Opus 5.5 about 76,900.',
    'Run the same planner at several thinking levels and compare.'],
];

// [mistake, why it mattered, fix]
const MISTAKES = [
  ['One starting layout only worked for the robot model',
    'RoboDojo refused to start it for the planners, so they would all have scored 0 without getting to try.',
    'I tested the egg holder layouts for both, and replaced the one that failed.'],
  ['“Medium” thinking isn’t the same amount for every model',
    'A thinking level isn’t a set number of tokens, and each model has its own scale. On the same public tests at medium, Opus 5.5 uses about 24,600 thinking tokens per task and GPT-6.3 Astra uses about 1,300.',
    'I picked levels that use a similar number of tokens on those tests. That put GPT-6.3 Astra at max and Opus 5.5 at medium.'],
];

const NEXT = [
  ['Repeat the toolbox task', 'Run each setup several times to see which gaps hold up.'],
  ['Run the full study', 'Compare the same setups on RoboDojo’s 8 long-horizon tasks, with 10 layouts each.'],
  ['Start the data flywheel', 'I haven’t run this part yet. Keep the runs where a planner and the robot model succeed, train the robot model on them, then test it alone on new layouts. A better robot model should lead to more good runs to train on.'],
];
