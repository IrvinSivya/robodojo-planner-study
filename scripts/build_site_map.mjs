// Makes site/map.html, the clickable map of this codebase, from the page that Whybox (a separate
// local tool) made in .whybox/index.html:
//   node scripts/build_site_map.mjs
// It is the same page, with a licence line at the top and the corrections in site_map_fixes.json.
// It stops if the map quotes a file that is not in git.
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const ROOT = path.resolve(import.meta.dirname, '..');
const read = (file) => fs.readFileSync(path.join(ROOT, file), 'utf8');
const CREDIT = '<!-- Made with Whybox. MIT License, Copyright (c) 2026 whybox contributors. Full text: THIRD_PARTY.md in the repo. -->';

const swap = (text, was, now) => {
  if (text.split(was).length !== 2) throw new Error(`Not in the page exactly once: ${was}`);
  return text.replace(was, () => now);
};
let page = swap(read('.whybox/index.html'), '<html ', `${CREDIT}\n<html `);
const fixes = JSON.parse(read('scripts/site_map_fixes.json'));
for (const { was, now } of fixes) page = swap(page, was, now);

const { model } = JSON.parse(page.match(/id="whybox-data">(.*?)<\/script>/s)[1]);
const tracked = new Set(execFileSync('git', ['ls-files'], { cwd: ROOT, encoding: 'utf8' }).split('\n'));
const hidden = Object.values(model.evidence).filter((e) => e.path && !tracked.has(e.path));
if (hidden.length) throw new Error(`Quotes files that are not in git: ${hidden.map((e) => e.path).join(', ')}`);

fs.writeFileSync(path.join(ROOT, 'site/map.html'), page);
console.log(`site/map.html: map of commit ${model.project.commit}, ${fixes.length} corrections`);
