import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { randomInt } from 'node:crypto';
import { dirname, extname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const options = {};
for (let i = 2; i < process.argv.length; i += 2) {
  const key = process.argv[i];
  if (!['--run', '--input', '--output', '--notes'].includes(key) || !process.argv[i + 1]) throw new Error('Usage: node render-comparison.mjs (--run RUN_DIRECTORY | --input DATA_JSON) --output PAGE.html [--notes NOTES_JSON]');
  options[key.slice(2)] = process.argv[i + 1];
}
if (Boolean(options.run) === Boolean(options.input) || !options.output) throw new Error('Supply exactly one of --run or --input, and --output.');
const output = resolve(options.output);
if (extname(output).toLowerCase() !== '.html') throw new Error('The output must be an HTML file.');
const readJson = async (path) => JSON.parse((await readFile(path, 'utf8')).replace(/^\uFEFF/, ''));
let data;
if (options.input) data = await readJson(resolve(options.input));
else {
  const run = resolve(options.run);
  const controller = join(run, 'controller');
  const spec = await readJson(join(controller, 'spec.json'));
  const manifest = await readJson(join(controller, 'manifest.json'));
  const promptFiles = Object.fromEntries(['before', 'after'].map((version) => [version, spec.targetKind === 'instructions' ? manifest.snapshots[version].snapshot : join(manifest.snapshots[version].snapshot, 'SKILL.md')]));
  const prompts = {};
  for (const version of ['before', 'after']) prompts[version] = { text: (await readFile(promptFiles[version], 'utf8')).replace(/^\uFEFF/, ''), sourceHref: pathToFileURL(promptFiles[version]).href };
  const jobs = await readJson(join(controller, 'version-mapping.json'));
  const summary = await readJson(join(controller, 'execution-promptfoo.json'));
  let frozenPairs;
  let judgingComplete = false;
  try { frozenPairs = await readJson(join(controller, 'pair-mapping.json')); } catch (error) { if (error.code !== 'ENOENT') throw error; }
  try { judgingComplete = (await readJson(join(controller, 'judgments.locked.json'))).length === manifest.plan.judgeTrials; } catch (error) { if (error.code !== 'ENOENT') throw error; }
  const completed = new Map();
  for (const entry of summary.results) {
    if (entry.error || entry.response?.error || !entry.response?.output) continue;
    const value = JSON.parse(entry.response.output);
    if (!/^[0-9a-f-]{36}$/i.test(value.trialId)) throw new Error('Invalid trial id in execution evidence.');
    const source = join(run, 'records', value.trialId, 'conversation.json');
    const recorded = await readJson(source);
    if (JSON.stringify(recorded) !== JSON.stringify(value.turns)) throw new Error(`Execution summary differs from the original conversation: ${value.trialId}`);
    completed.set(entry.vars.jobId, { ...value, source });
  }
  const pairs = [];
  for (const item of spec.cases) for (let repetition = 0; repetition < (spec.repeats ?? 1); repetition++) {
    const mapped = frozenPairs?.find((pair) => pair.caseId === item.id && pair.repetition === repetition);
    let candidates = mapped?.candidates ?? jobs.filter((job) => job.item.id === item.id && job.repetition === repetition);
    if (!mapped && randomInt(2)) candidates = [...candidates].reverse();
    if (candidates.length !== 2 || new Set(candidates.map((job) => job.version)).size !== 2) throw new Error(`Missing version mapping for ${item.id}/${repetition}`);
    const answers = candidates.map((job) => {
      const value = completed.get(job.id);
      if (!value) return { version: job.version, status: 'missing', turns: [] };
      if (value.turns.length !== item.turns.length || value.turns.some((turn, i) => turn.user !== item.turns[i] || typeof turn.output !== 'string')) throw new Error(`Conversation does not match the frozen task: ${job.id}`);
      return { version: job.version, status: 'completed', turns: value.turns.map((turn) => turn.output), sourceHref: pathToFileURL(value.source).href };
    });
    pairs.push({ id: mapped?.id ?? `${item.id}-${repetition + 1}`, caseId: item.id, title: item.title ?? `题目 ${item.id}`, repetition: repetition + 1, questions: item.turns, answers });
  }
  data = {
    schemaVersion: 1, id: manifest.runId, title: '提示词变化与回答对照', model: spec.model, prompts,
    generatedAt: new Date().toISOString(), judgingComplete,
    statusNote: judgingComplete ? '下方是实际执行的原始回答，自动评审记录已完成。' : '下方是实际执行的原始回答。自动盲评尚未完成，本页用于查看改动和前后效果。',
    pairs,
  };
}
if (options.notes) {
  const notes = await readJson(resolve(options.notes));
  if (notes.title) data.title = notes.title;
  if (notes.takeaway) data.takeaway = notes.takeaway;
  for (const key of ['changeSummary', 'observations']) {
    if (notes[key] && (!Array.isArray(notes[key]) || notes[key].some((value) => typeof value !== 'string'))) throw new Error(`${key} must contain text observations only.`);
    if (notes[key]) data[key] = notes[key];
  }
}
if (data.schemaVersion !== 1 || !data.id || !Array.isArray(data.pairs) || !data.pairs.length) throw new Error('Invalid comparison dataset.');
const ids = new Set();
for (const pair of data.pairs) {
  if (!pair.id || ids.has(pair.id) || !pair.caseId || !Number.isInteger(pair.repetition) || pair.repetition < 1 || !Array.isArray(pair.questions) || !pair.questions.length || pair.questions.some((q) => typeof q !== 'string') || pair.answers?.length !== 2) throw new Error('Invalid or duplicate comparison pair.');
  ids.add(pair.id);
  for (const answer of pair.answers) {
    if (!['before', 'after'].includes(answer.version) || !['completed', 'missing'].includes(answer.status) || !Array.isArray(answer.turns) || (answer.status === 'completed' && (answer.turns.length !== pair.questions.length || answer.turns.some((text) => typeof text !== 'string')))) throw new Error('Invalid answer evidence.');
    if (answer.sourceHref && !answer.sourceHref.startsWith('file://')) throw new Error('Evidence links must refer to local files.');
  }
  if (new Set(pair.answers.map((answer) => answer.version)).size !== 2) throw new Error('Each pair must contain both versions.');
  pair.answers.sort((a, b) => a.version === b.version ? 0 : a.version === 'before' ? -1 : 1);
}
if (data.prompts) {
  for (const version of ['before', 'after']) if (typeof data.prompts[version]?.text !== 'string') throw new Error('Both actual prompt texts are required when prompts are supplied.');
  const before = data.prompts.before.text.replace(/\r\n/g, '\n').trimEnd().split('\n');
  const after = data.prompts.after.text.replace(/\r\n/g, '\n').trimEnd().split('\n');
  const lengths = Array.from({ length: before.length + 1 }, () => Array(after.length + 1).fill(0));
  for (let i = before.length - 1; i >= 0; i--) for (let j = after.length - 1; j >= 0; j--) lengths[i][j] = before[i] === after[j] ? lengths[i + 1][j + 1] + 1 : Math.max(lengths[i + 1][j], lengths[i][j + 1]);
  const diff = []; let i = 0; let j = 0;
  while (i < before.length || j < after.length) {
    if (i < before.length && j < after.length && before[i] === after[j]) { diff.push(' ' + before[i++]); j++; }
    else if (i < before.length && (j === after.length || lengths[i + 1][j] >= lengths[i][j + 1])) diff.push('-' + before[i++]);
    else diff.push('+' + after[j++]);
  }
  data.prompts.diff = ['--- 修改前', '+++ 修改后', `@@ -1,${before.length} +1,${after.length} @@`, ...diff].join('\n') + '\n';
}
const payload = JSON.stringify(data).replaceAll('<', '\\u003c').replaceAll('>', '\\u003e').replaceAll('&', '\\u0026').replaceAll('\u2028', '\\u2028').replaceAll('\u2029', '\\u2029');
const template = await readFile(resolve(dirname(fileURLToPath(import.meta.url)), '../assets/comparison-view.html'), 'utf8');
await mkdir(dirname(output), { recursive: true });
await writeFile(output, template.replace('__COMPARISON_DATA__', () => payload));
const dataPath = join(dirname(output), 'comparison-data.json');
if (!options.input || resolve(options.input) !== dataPath) await writeFile(dataPath, JSON.stringify(data, null, 2) + '\n');
if (data.prompts?.diff) await writeFile(join(dirname(output), 'prompt-changes.diff'), data.prompts.diff);
console.log(JSON.stringify({ html: output, data: dataPath, pairs: data.pairs.length, completedAnswers: data.pairs.flatMap((p) => p.answers).filter((a) => a.status === 'completed').length }));
