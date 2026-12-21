// The words on the site. Results come from data/site.json (tests/test_site.py checks the ones repeated here);
// the other numbers have their source in docs/decisions.md (D67 to D70).
'use strict';

const TITLE = 'Can Claude and GPT help a robot pack a toolbox?';
const REPO = 'https://github.com/IrvinSivya/robodojo-planner-study';

// The demo video, a walkthrough of this site. Paste its Loom share link here.
const WALKTHROUGH = '';

// Average thinking tokens per task on public tests, at the level each planner ran at (docs/decisions.md D70).
const THINKING = { astra: 26500, luna: 35400, opus: 24600, sonnet: 18400, haiku: 43000 };

// One line per run: what the last picture and the planner's final message show.
const WHAT_HAPPENED = {
  'robot': 'All four tools ended up in the box, piled on top of each other',
  'astra': 'Three of the four tools counted. Astra said all four were in place',
  'astra-robot': 'Three of the four tools counted. Astra never used the robot model',
  'luna': 'Only the tape measure made it into the box',
  'luna-robot': 'All four tools are in the box, but none in its own slot. Luna said it was done',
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
    'A second try could score differently, so a gap between two setups may be luck.',
    'I ran the robot model alone 5 times on each of two layouts of another task. It succeeded 3 times on one and 4 times on the other.',
    'Run every setup on 10 layouts of 8 tasks.'],
  ['One task and one starting layout',
    'A planner that does well with a toolbox may struggle with other tasks.',
    'Every run starts with the same four tools in the same positions.',
    'Move to RoboDojo’s 8 long-horizon tasks, which take many steps to finish.'],
  ['The robot model’s effect is still unclear',
    'Whether a planner and a robot model work better together is the main question.',
    'Astra never used the robot model. The other four planners did, and scored 0 with it and without it.',
    'Test tasks the robot model can already solve some of the time.'],
  ['Thinking levels are only roughly matched',
    'Part of a score gap could come from how long a model thinks, not how good it is.',
    'On the same public tests, Astra at max uses about 26,500 thinking tokens per task and Opus at medium about 24,600. Each company counts tokens its own way.',
    'Run the same planner at several levels and compare.'],
];

const MISTAKES = [
  ['Four GPT runs that never started were saved with a score of 0',
    'They would have looked like GPT tried the task and failed.',
    'A login setting meant for Claude was also sent to GPT. I fixed it and ran them again. A run now stops with an error if the planner never answers.'],
  ['A usage limit cut a run short and it was saved as a finished run',
    'Astra with the robot model would have been listed at 50. The full run scored 75.',
    'The code now spots the limit, pauses, and starts that run again from the beginning.'],
  ['Claude and GPT were thinking at different default levels',
    'GPT was set to max and Claude to medium, and I hadn’t chosen either one.',
    'I picked the closest match for each model from public test data, and every run now records the level it used.'],
];

const NEXT = [
  ['Repeat the toolbox task', 'Run each setup several times to see which gaps hold up.'],
  ['Run the full study', 'Compare the same setups on RoboDojo’s 8 long-horizon tasks, with 10 layouts each.'],
  ['Train the robot model on good runs', 'Keep the runs where a planner and the robot model succeed, train the robot model on them, then test it alone on new layouts.'],
];
