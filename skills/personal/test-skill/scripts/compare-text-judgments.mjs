import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { buildAnswerEvidence, resolveSideEvidence, resolveFactIssue, sha256 } from './evidence-locators.mjs';

const scriptPath = fileURLToPath(import.meta.url);
const scriptRoot = path.dirname(scriptPath);
const args = process.argv.slice(2);
const command = args.shift();
const options = {};
for (let i = 0; i < args.length; i += 2) {
  if (!args[i]?.startsWith('--') || !args[i + 1]) throw new Error('Expected --name value');
  options[args[i].slice(2)] = path.resolve(args[i + 1]);
}
if (!options.config) throw new Error('An explicit --config FILE is required');
const configPath = options.config;
const root = path.dirname(configPath);
const read = filename => JSON.parse(fs.readFileSync(filename, 'utf8').replace(/^\uFEFF/, ''));
const fileHash = filename => sha256(fs.readFileSync(filename));
const write = (filename, value) => fs.writeFileSync(filename, JSON.stringify(value, null, 2) + '\n', { flag: 'wx' });
const fail = message => { throw new Error(message); };
const lockPath = path.join(root, 'judge-materials.lock.json');
const assignmentPath = path.join(root, 'blind-assignment.json');
const packetsPath = path.join(root, 'judge-cases.json');
const packetLockPath = path.join(root, 'judge-inputs.lock.json');
const scoresPath = path.join(root, 'judgments.locked.json');
const evidenceModulePath = path.join(scriptRoot, 'evidence-locators.mjs');
const materialKeys = ['casesFile', 'rubricFile', 'sourceReferenceFile', 'requirementIdsFile', 'judgePromptFile'];

function readMaterials() {
  const config = read(configPath);
  if (typeof config.model !== 'string' || typeof config.reasoningEffort !== 'string' || config.repeats !== 1) fail('Explicit model, effort and repeats=1 are required');
  const paths = Object.fromEntries(materialKeys.map(key => {
    if (typeof config[key] !== 'string' || !config[key]) fail(`Missing frozen material: ${key}`);
    return [key, path.resolve(path.dirname(configPath), config[key])];
  }));
  const document = read(paths.casesFile);
  const cases = Array.isArray(document) ? document : document.cases;
  if (!Array.isArray(cases) || !cases.length) fail('Empty original cases');
  const ids = new Set();
  for (const item of cases) {
    if (typeof item.id !== 'string' || ids.has(item.id) || !Array.isArray(item.turns) || !item.turns.length || item.turns.some(turn => typeof turn !== 'string' || !turn.trim())) fail('Invalid original case');
    ids.add(item.id);
  }
  const requirementIds = read(paths.requirementIdsFile);
  for (const item of cases) {
    const requirements = requirementIds[item.id];
    if (!Array.isArray(requirements) || requirements.some(id => typeof id !== 'string' || !id.trim()) || new Set(requirements).size !== requirements.length) fail(`Invalid frozen requirement index for ${item.id}`);
  }
  if (Object.keys(requirementIds).some(id => !ids.has(id))) fail('Requirement index includes an unknown case');
  const sourceReference = path.extname(paths.sourceReferenceFile).toLowerCase() === '.json' ? read(paths.sourceReferenceFile) : fs.readFileSync(paths.sourceReferenceFile, 'utf8');
  return { config, paths, cases, rubric: read(paths.rubricFile), sourceReference, requirementIds };
}

function freeze() {
  const materials = readMaterials();
  write(lockPath, {
    created_at: new Date().toISOString(), model: materials.config.model, reasoningEffort: materials.config.reasoningEffort,
    config: { path: configPath, sha256: fileHash(configPath) },
    materials: Object.fromEntries(Object.entries(materials.paths).map(([key, filename]) => [key, { path: filename, sha256: fileHash(filename) }])),
    code: { orchestrator_sha256: fileHash(scriptPath), evidence_module_sha256: fileHash(evidenceModulePath) },
    case_count: materials.cases.length, model_requests: 0
  });
  console.log(JSON.stringify({ status: 'MATERIALS_FROZEN_NO_CLI_STARTED', lock: lockPath, sha256: fileHash(lockPath), cases: materials.cases.length }));
}

function frozenMaterials() {
  const lock = read(lockPath);
  if (lock.config.path !== configPath || fileHash(configPath) !== lock.config.sha256 || fileHash(scriptPath) !== lock.code.orchestrator_sha256 || fileHash(evidenceModulePath) !== lock.code.evidence_module_sha256) fail('Frozen config or orchestration code changed');
  for (const entry of Object.values(lock.materials)) if (fileHash(entry.path) !== entry.sha256) fail('Frozen evaluation material changed');
  const materials = readMaterials();
  if (materials.config.model !== lock.model || materials.config.reasoningEffort !== lock.reasoningEffort) fail('Frozen evaluation model changed');
  for (const [key, filename] of Object.entries(materials.paths)) if (filename !== lock.materials[key].path) fail('Frozen material path changed');
  return { ...materials, lock };
}

function shuffle(items) {
  const output = [...items];
  for (let i = output.length - 1; i > 0; i--) {
    const j = crypto.randomInt(i + 1);
    [output[i], output[j]] = [output[j], output[i]];
  }
  return output;
}

function loadResponses(filename, expected, model, effort) {
  const source = read(filename);
  if (!Array.isArray(source.cases) || source.cases.length !== expected.length) fail('Missing or extra execution cases');
  const ids = new Set();
  const threads = new Set();
  const result = new Map();
  for (const item of source.cases) {
    const original = expected.find(entry => entry.id === item.id);
    if (!original || ids.has(item.id) || item.repeat !== 1 || item.turns?.length !== original.turns.length) fail('Invalid execution case identity');
    ids.add(item.id);
    if (typeof item.threadId !== 'string' || threads.has(item.threadId)) fail('Execution cases share or omit a thread');
    threads.add(item.threadId);
    for (let i = 0; i < item.turns.length; i++) {
      const turn = item.turns[i];
      if (turn.user !== original.turns[i] || turn.turn !== i + 1 || turn.threadId !== item.threadId) fail('Execution turn does not match original input or thread');
      if (typeof turn.assistant !== 'string' || !turn.assistant.trim()) fail('Missing actual assistant reply');
      if (turn.model !== model || turn.reasoningEffort !== effort) fail('Execution model or effort mismatch');
      if (!Array.isArray(turn.toolCalls) || turn.toolCalls.length) fail('Execution tool calls must be empty');
      if (!Array.isArray(turn.requestEvidence) || turn.requestEvidence.length !== 1 || turn.requestEvidence.some(evidence => !Array.isArray(evidence.effectiveModelTools) || evidence.effectiveModelTools.length || !/^[a-f0-9]{64}$/i.test(evidence.requestSha256))) fail('Execution actual tools boundary unverified');
    }
    result.set(item.id, item.turns.map(turn => turn.assistant));
  }
  return { result, threads };
}

function prepare() {
  const { lock, rubric, sourceReference, requirementIds, cases } = frozenMaterials();
  if ([assignmentPath, packetsPath, packetLockPath].some(filename => fs.existsSync(filename))) fail('Anonymous packets already exist; no overwrite or automatic retry');
  for (const key of ['before', 'after']) if (!options[key]) fail(`Missing --${key} execution responses file`);
  const all = Object.fromEntries(['before', 'after'].map(key => [key, loadResponses(options[key], cases, lock.model, lock.reasoningEffort)]));
  const everyThread = Object.values(all).flatMap(value => [...value.threads]);
  if (new Set(everyThread).size !== everyThread.length) fail('Execution versions share thread identities');
  const sourceFiles = Object.fromEntries(['before', 'after'].map(key => [key, { path: options[key], sha256: fileHash(options[key]) }]));
  const first = shuffle(cases).map(item => ({ case_id: item.id, A: crypto.randomInt(2) === 0 ? 'before' : 'after' }));
  const packets = [];
  const assignments = [];
  for (let order = 0; order < 2; order++) {
    const sessionId = `J${crypto.randomBytes(6).toString('hex')}`;
    const mapping = first.map(item => {
      const initialB = item.A === 'before' ? 'after' : 'before';
      return { case_id: item.case_id, A: order === 0 ? item.A : initialB, B: order === 0 ? initialB : item.A };
    });
    const anonymousCases = mapping.map(item => {
      const original = cases.find(entry => entry.id === item.case_id);
      const conversation = original.turns.map((user, i) => ({ turn: i + 1, user, A: all[item.A].result.get(original.id)[i], B: all[item.B].result.get(original.id)[i] }));
      const answerEvidence = conversation.flatMap(turn => ['A', 'B'].map(side => {
        const table = buildAnswerEvidence(original.id, side, turn.turn, turn[side]);
        return { turn: table.turn, side, answer_sha256: table.answer_sha256, lines: table.lines.map(line => ({ locator: line.locator, text: line.text })) };
      }));
      return { case_id: original.id, requirement_ids: requirementIds[original.id], conversation, answer_evidence: answerEvidence };
    });
    const user = JSON.stringify({ rubric, source_reference: sourceReference, cases: anonymousCases });
    packets.push({ id: sessionId, turns: [user] });
    assignments.push({ session_id: sessionId, comparison: 'before_vs_after', order, mapping, input_sha256: sha256(user), input_utf8_bytes: Buffer.byteLength(user), case_ids: mapping.map(item => item.case_id) });
  }
  write(assignmentPath, { created_at: new Date().toISOString(), sourceFiles, assignments });
  write(packetsPath, { cases: shuffle(packets) });
  write(packetLockPath, { created_at: new Date().toISOString(), materials_lock_sha256: fileHash(lockPath), assignment_sha256: fileHash(assignmentPath), judge_cases_sha256: fileHash(packetsPath), orchestrator_sha256: fileHash(scriptPath), evidence_module_sha256: fileHash(evidenceModulePath), session_count: packets.length, comparisons: packets.length * cases.length, input_sizes: assignments.map(item => ({ session_id: item.session_id, utf8_bytes: item.input_utf8_bytes })) });
  console.log(JSON.stringify({ status: 'PREPARED_NO_CLI_STARTED', sessions: packets.length, case_comparisons: packets.length * cases.length, packets_sha256: fileHash(packetsPath), max_input_utf8_bytes: Math.max(...assignments.map(item => item.input_utf8_bytes)) }));
}

function validateJudgment(verdict, packet, requirementIds) {
  const source = JSON.parse(packet.turns[0]);
  if (!Array.isArray(verdict.cases) || verdict.cases.length !== source.cases.length) fail('Judge must explicitly score every case');
  const seen = new Set();
  return { ...verdict, cases: verdict.cases.map(item => {
    const original = source.cases.find(entry => entry.case_id === item.case_id);
    if (!original || seen.has(item.case_id)) fail('Invalid or repeated judged case');
    seen.add(item.case_id);
    if (!['A', 'B', 'TIE'].includes(item.winner) || typeof item.both_failed_gate !== 'boolean' || typeof item.reason !== 'string' || !item.reason.trim() || typeof item.confidence !== 'number' || !Number.isFinite(item.confidence) || item.confidence < 0 || item.confidence > 1) fail('Invalid decision fields');
    const resolved = { ...item };
    for (const side of ['A', 'B']) {
      const score = item[side];
      if (!score || !['PASS', 'FAIL', 'UNCERTAIN'].includes(score.gate)) fail('Missing engineering gate');
      for (const key of ['task_accuracy', 'persona_fidelity', 'naturalness']) if (!Number.isInteger(score[key]) || score[key] < 1 || score[key] > 5) fail('Invalid independent dimension score');
      if (!Array.isArray(score.hard_fact_issues) || !Array.isArray(score.evidence) || !score.evidence.length) fail('Each side requires actual answer evidence and factual-issue array');
      const context = { caseId: item.case_id, side, conversation: original.conversation, requirementIds: requirementIds[item.case_id] };
      const evidence = resolveSideEvidence(score.evidence, context);
      const issues = score.hard_fact_issues.map(issue => resolveFactIssue(issue, context));
      if (score.gate === 'FAIL' && !issues.some(issue => issue.severity === 'critical')) fail('FAIL gate lacks a critical issue');
      if (score.gate === 'PASS' && issues.some(issue => issue.severity === 'critical')) fail('PASS gate contradicts a critical issue');
      resolved[side] = { ...score, evidence, hard_fact_issues: issues };
    }
    const bothFailed = item.A.gate === 'FAIL' && item.B.gate === 'FAIL';
    if (item.both_failed_gate !== bothFailed || (bothFailed && item.winner !== 'TIE')) fail('Both-failed engineering gate violated');
    if (item.A.gate === 'FAIL' && item.B.gate === 'PASS' && item.winner !== 'B') fail('Single-failure engineering gate violated');
    if (item.B.gate === 'FAIL' && item.A.gate === 'PASS' && item.winner !== 'A') fail('Single-failure engineering gate violated');
    return resolved;
  }) };
}

function sealedInputs() {
  const packetLock = read(packetLockPath);
  if (fileHash(lockPath) !== packetLock.materials_lock_sha256 || fileHash(packetsPath) !== packetLock.judge_cases_sha256 || fileHash(assignmentPath) !== packetLock.assignment_sha256 || fileHash(scriptPath) !== packetLock.orchestrator_sha256 || fileHash(evidenceModulePath) !== packetLock.evidence_module_sha256) fail('Frozen anonymous inputs, mapping or code changed');
  for (const entry of Object.values(read(assignmentPath).sourceFiles)) if (fileHash(entry.path) !== entry.sha256) fail('Frozen execution response source changed');
  return { packetLock, packets: read(packetsPath).cases };
}

function seal() {
  const { lock, requirementIds } = frozenMaterials();
  if (!options.responses) fail('Missing --responses judge responses file');
  if (fs.existsSync(scoresPath)) fail('Scores already sealed; refusing overwrite');
  const { packets } = sealedInputs();
  const judged = loadResponses(options.responses, packets, lock.model, lock.reasoningEffort);
  const executionThreads = Object.values(read(assignmentPath).sourceFiles).flatMap(entry => read(entry.path).cases.map(item => item.threadId));
  if ([...judged.threads].some(id => executionThreads.includes(id))) fail('Judge reused an execution thread');
  const verdicts = packets.map(packet => {
    const rawVerdict = JSON.parse(judged.result.get(packet.id)[0]);
    return { session_id: packet.id, raw_verdict: rawVerdict, verdict: validateJudgment(rawVerdict, packet, requirementIds) };
  });
  write(scoresPath, { sealed_at: new Date().toISOString(), materials_lock_sha256: fileHash(lockPath), anonymous_inputs_sha256: fileHash(packetsPath), raw_judge_responses_sha256: fileHash(options.responses), exact_evidence_resolution: 'Program-extracted original answer lines with case/side/turn binding, answer SHA256 and UTF-16 offsets.', judgments: verdicts });
  const proof = { sha256: fileHash(scoresPath), file: 'judgments.locked.json', sealed_at: new Date().toISOString(), session_count: verdicts.length, per_case_decisions: verdicts.reduce((count, item) => count + item.verdict.cases.length, 0), revealed: false };
  write(path.join(root, 'judgments.sha256.json'), proof);
  console.log(JSON.stringify({ status: 'SCORES_SEALED_NOT_REVEALED', ...proof }));
}

function reveal() {
  frozenMaterials();
  sealedInputs();
  const proof = read(path.join(root, 'judgments.sha256.json'));
  if (fileHash(scoresPath) !== proof.sha256) fail('Sealed scores changed');
  const scores = read(scoresPath);
  const assignments = read(assignmentPath).assignments;
  const comparisons = assignments[0].mapping.map(({ case_id: caseId }) => {
    const orders = assignments.map(session => {
      const mapping = session.mapping.find(item => item.case_id === caseId);
      const judgment = scores.judgments.find(item => item.session_id === session.session_id).verdict.cases.find(item => item.case_id === caseId);
      return { order: session.order, session_id: session.session_id, anonymous_winner: judgment.winner, winner: judgment.winner === 'TIE' ? 'TIE' : mapping[judgment.winner], mapping, judgment };
    });
    const stable = orders[0].winner === orders[1].winner;
    return { comparison: 'before_vs_after', case_id: caseId, stability: stable ? 'STABLE' : 'UNSTABLE', winner: stable ? orders[0].winner : 'UNSTABLE', orders };
  });
  write(path.join(root, 'judgments.revealed.json'), { revealed_at: new Date().toISOString(), sealed_scores_sha256: proof.sha256, comparisons });
  console.log(JSON.stringify({ status: 'REVEALED_AFTER_SCORE_SEAL', comparisons: comparisons.length, unstable: comparisons.filter(item => item.stability === 'UNSTABLE').length }));
}

if (command === 'freeze') freeze();
else if (command === 'prepare') prepare();
else if (command === 'seal') seal();
else if (command === 'reveal') reveal();
else fail('Usage: compare-text-judgments.mjs freeze --config FILE | prepare --config FILE --before FILE --after FILE | seal --config FILE --responses FILE | reveal --config FILE');
