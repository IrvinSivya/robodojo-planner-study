// The words on the site. Results come from data/site.json (tests/test_site.py checks the ones repeated here);
// the other numbers have their source in docs/decisions.md (D68 to D72).
'use strict';

const TITLE = 'Can Claude and GPT help a robot pack a toolbox?';
const REPO = 'https://github.com/IrvinSivya/robodojo-planner-study';

// The demo video, a walkthrough of this site. Paste its Loom share link here.
const WALKTHROUGH = '';

// Average thinking tokens per task on public tests, at the level each planner ran at (docs/decisions.md D70, D74).
const THINKING = { astra: 26500, luna: 35400, opus56: 11700, opus: 24600, sonnet: 18400, haiku: 43000 };

// One line per run: what the last picture and the planner's final message show.
const WHAT_HAPPENED = {
  'robot': 'All four tools ended up in the box, piled on top of each other',
  'astra': 'At least three of the four tools counted. GPT-6.3 Astra said all four were in place',
  'astra-robot': 'At least three of the four tools counted. GPT-6.3 Astra never used the robot model',
  'luna': 'Only the tape measure made it into the box',
  'luna-robot': 'All four tools are in the box, but none in its own slot. GPT-6 Luna said it was done',
  'opus56': 'At least three of the four tools counted. Opus 5.6 said all four were in place',
  'opus56-robot': 'Two of the four tools counted. Opus 5.6 never used the robot model and ran out of steps',
  'opus': 'All four tools ended up in the box, but none in its own slot',
  'opus-robot': 'Three tools are in the box. The wrench hangs over the edge',
  'sonnet': 'The tape measure and pliers are in the box. The hammer and wrench are not',
  'sonnet-robot': 'All four tools are in the box, but some lie on top of others',
  'haiku': 'Three tools are in the box. The hammer stayed on the table',
  'haiku-robot': 'Only the tape measure made it into the box',
};

const SETTINGS = [
  ['Benchmark', 'RoboDojo', 'https://github.com/RoboDojo-Benchmark/RoboDojo'],
  ['Robot', 'Two ARX X5 arms'],
  ['Robot model', 'WALL-OSS-1.0-lite', 'https://huggingface.co/x-square-robot/wall-oss-1.0-lite-robodojo'],
  ['Planner tools', 'uni-robot-agent', 'https://github.com/Open-RUA/uni-robot-agent'],
  ['Cameras', 'Head and both wrists'],
  ['Memory from earlier runs', 'None'],
];

const LIMITATIONS = [
  ['Each setup ran once',
    'A second try could go differently, so a gap between two setups may be luck.',
    'I ran the robot model alone 5 times on each of two layouts of another task. It succeeded 3 times on one and 4 times on the other.',
    'Run every setup on 10 layouts of 8 tasks.'],
  ['One task and one starting layout',
    'A planner that does well with a toolbox may struggle with other tasks.',
    'Every run starts with the same four tools in the same positions.',
    'Move to RoboDojo’s 8 long-horizon tasks, which take many steps to finish.'],
  ['The robot model’s effect is still unclear',
    'Whether a planner and a robot model work better together is the main question.',
    'GPT-6.3 Astra and Opus 5.6 never used the robot model. The other four planners did, and got no tools counted with it or without it.',
    'Test tasks the robot model can already solve some of the time.'],
  ['Thinking levels are only roughly matched',
    'Part of a gap could come from how long a model thinks, not how good it is.',
    'On the same public tests, GPT-6.3 Astra at max uses about 26,500 thinking tokens per task, Opus 5.5 at medium about 24,600 and Opus 5.6 at medium about 11,700. Each company counts tokens its own way.',
    'Run the same planner at several levels and compare.'],
];

const MISTAKES = [
  ['The same starting layout could work for one setup and fail for another',
    'RoboDojo rejects a layout if the objects shift before the run starts. One egg holder layout for the full study passed with 10 scenes loaded at once, which is how the robot model runs. It failed with one scene, which is how the planners run. Every planner would have scored 0 on it without moving.',
    'I test the egg holder layouts both ways before any scored run and replace the ones that fail either way.'],
  ['A run cut off by a usage limit looked like the planner had given up',
    'The saved files showed a normal stop with two tools placed for GPT-6.3 Astra with the robot model. The full rerun placed at least three.',
    'The code now looks in the planner’s own logs for a usage limit and starts that run again from the beginning.'],
  ['The same thinking level means very different amounts of thinking',
    'On the same public tests at medium, Opus 5.5 uses about 24,600 thinking tokens per task and GPT-6.3 Astra uses about 1,300. Matching the levels by name would have been unfair to it.',
    'I matched the models by thinking tokens instead. That puts GPT-6.3 Astra at max next to Opus 5.5 at medium.'],
];

const NEXT = [
  ['Repeat the toolbox task', 'Run each setup several times to see which gaps hold up.'],
  ['Run the full study', 'Compare the same setups on RoboDojo’s 8 long-horizon tasks, with 10 layouts each.'],
  ['Train the robot model on good runs', 'Keep the runs where a planner and the robot model succeed, train the robot model on them, then test it alone on new layouts.'],
];
