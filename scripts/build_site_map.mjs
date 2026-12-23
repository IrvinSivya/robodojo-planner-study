// Makes site/map.html, the clickable map of this codebase, with Whybox (a separate local tool):
//   node scripts/build_site_map.mjs <folder of Whybox>
// The page is Whybox's own. Three things change: a licence line at the top, the corrections in site_map_fixes.json (now only
// commas in lists) and quotes from files that are not in git, which are left out.
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const ROOT = path.resolve(import.meta.dirname, '..');
if (!process.argv[2]) throw new Error('Give the folder of Whybox.');
const SKILL = path.resolve(process.argv[2], 'plugins/whybox/skills/whybox');
const lib = (name) => import(pathToFileURL(path.join(SKILL, 'scripts/lib', `${name}.mjs`)));
const [{ buildPage }, { layouts }, { loadLibrary }, { validateModel }] =
  await Promise.all(['build', 'layout', 'library', 'validate'].map(lib));
const read = (file) => JSON.parse(fs.readFileSync(path.join(ROOT, file), 'utf8'));

const saved = read('.whybox/model.json');
const model = saved.model ?? saved;
const { set, drop } = read('scripts/site_map_fixes.json');
for (const { at, was, now } of set) {
  const keys = at.split('.'), last = keys.pop();
  const holder = keys.reduce((value, key) => value?.[key], model);
  if (JSON.stringify(holder?.[last] ?? null) !== JSON.stringify(was)) throw new Error(`${at} has changed. Check this correction again.`);
  holder[last] = now;
}
for (const title of drop) {
  const i = model.more.findIndex((m) => m.title === title);
  if (i < 0) throw new Error(`Not in the map any more: ${title}`);
  model.more.splice(i, 1);
}

const tracked = new Set(execFileSync('git', ['ls-files'], { cwd: ROOT, encoding: 'utf8' }).split('\n'));
const gone = Object.keys(model.evidence).filter((id) => model.evidence[id].path && !tracked.has(model.evidence[id].path));
gone.forEach((id) => delete model.evidence[id]);
const left = gone.filter((id) => JSON.stringify(model).includes(`"${id}"`));
if (left.length) throw new Error(`Still used, but from files that are not in git: ${left.join(', ')}`);

const library = loadLibrary(path.join(SKILL, 'library'));
const { errors } = validateModel(model, library);
if (errors.length) throw new Error(errors.join('\n'));
const credit = '<!-- Made with Whybox. MIT License, Copyright (c) 2026 whybox contributors. Full text: THIRD_PARTY.md in the repo. -->';
const html = buildPage({ model, layouts: layouts(model), library, assetsDir: path.join(SKILL, 'assets') })
  .replace('<html', `${credit}\n<html`);
fs.writeFileSync(path.join(ROOT, 'site/map.html'), html);
console.log(`site/map.html: ${Math.round(html.length / 1000)} kB, ${set.length + drop.length} corrections, ${gone.length} quotes left out`);
