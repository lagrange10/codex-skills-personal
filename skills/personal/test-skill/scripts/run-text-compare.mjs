import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const argv = process.argv.slice(2);
const options = {};
for (let i = 0; i < argv.length; i++) {
  if (argv[i] === '--execute') options.execute = true;
  else if (['--spec', '--out', '--variant', '--attempt'].includes(argv[i]) && argv[i + 1]) options[argv[i].slice(2)] = argv[++i];
  else throw new Error(`Unknown or incomplete argument: ${argv[i]}`);
}
if (!options.spec || !options.out || !options.variant) throw new Error('Usage: node run-text-compare.mjs --spec FILE --out NEW_DIRECTORY --variant ID [--attempt ID --execute]');

const readJson = filename => JSON.parse(fs.readFileSync(filename, 'utf8').replace(/^\uFEFF/, ''));
const sha256 = value => crypto.createHash('sha256').update(value).digest('hex');
const json = value => JSON.stringify(value, null, 2) + '\n';
const writeJson = (filename, value) => fs.writeFileSync(filename, json(value), { flag: 'wx' });
const specPath = path.resolve(options.spec);
const relative = filename => path.resolve(path.dirname(specPath), filename);
const spec = readJson(specPath);
const variant = spec.variants?.find(item => item.id === options.variant);
if (!variant || !/^[a-zA-Z0-9_-]+$/.test(variant.id)) throw new Error('Unknown or invalid variant');
const promptPath = relative(variant.prompt);
const promptSource = fs.readFileSync(promptPath, 'utf8').replace(/^\uFEFF/, '');
const developer = promptSource.replace(/^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)/, '');
if (!developer.trim()) throw new Error('Empty developer instruction body');
const casesPath = relative(variant.casesFile ?? spec.casesFile);
const casesDocument = readJson(casesPath);
const cases = Array.isArray(casesDocument) ? casesDocument : casesDocument.cases;
if (!Array.isArray(cases) || !cases.length) throw new Error('No cases provided');
const caseIds = new Set();
for (const item of cases) {
  if (!/^[a-zA-Z0-9_-]+$/.test(item.id) || caseIds.has(item.id) || !Array.isArray(item.turns) || !item.turns.length || item.turns.some(turn => typeof turn !== 'string' || !turn.trim())) throw new Error('Invalid case id or turns');
  caseIds.add(item.id);
}
const repeats = spec.repeats ?? 1;
const timeoutMs = spec.timeoutMs ?? 180000;
if (!Number.isSafeInteger(repeats) || repeats < 1 || !Number.isSafeInteger(timeoutMs) || timeoutMs < 1000) throw new Error('Invalid repeat or timeout setting');
if (typeof spec.model !== 'string' || typeof spec.reasoningEffort !== 'string') throw new Error('Explicit model and reasoningEffort are required');
const runtime = path.resolve(spec.runtimeRoot ?? 'E:/Codex/tools/test-skill-runtime');
const sdkFile = path.join(runtime, 'node_modules/@openai/codex-sdk/dist/index.js');
const sdkPackage = readJson(path.join(runtime, 'node_modules/@openai/codex-sdk/package.json'));
const cliPackage = readJson(path.join(runtime, 'node_modules/@openai/codex/package.json'));
const nativePackage = readJson(path.join(runtime, 'node_modules/@openai/codex-win32-x64/package.json'));
const cli = path.resolve(spec.cliPath ?? path.join(runtime, 'node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe'));
const sdkSource = fs.readFileSync(sdkFile, 'utf8');
if (!sdkSource.includes('commandArgs.push("resume", args.threadId)') || !sdkSource.includes('child.stdin.write(args.input)')) throw new Error('SDK command construction changed; review required');
const expectedVersion = spec.runtimeVersion ?? '0.162.1';
for (const pkg of [sdkPackage, cliPackage]) if (pkg.version !== expectedVersion) throw new Error(`Runtime version mismatch: ${pkg.name} ${pkg.version}`);
if (nativePackage.version !== `${expectedVersion}-win32-x64`) throw new Error(`Native runtime version mismatch: ${nativePackage.version}`);
const auth = path.resolve(spec.authHome ?? path.join(process.env.USERPROFILE, '.codex'), 'auth.json');
if (!fs.existsSync(auth) || !fs.existsSync(cli)) throw new Error('Missing native CLI or auth source');
const output = path.resolve(options.out);
const privateBase = path.resolve(spec.privateRoot ?? 'E:/Codex/private/test-skill-text');
const privateRun = path.join(privateBase, crypto.randomUUID());
if (!spec.modelMetadataSource) throw new Error('An explicit original model metadata snapshot is required');
const metadataPath = relative(spec.modelMetadataSource);
const originalModel = readJson(metadataPath).models?.find(item => item.slug === spec.model);
if (!originalModel) throw new Error('Requested model absent from original metadata snapshot');
const expectedDefaultBase = originalModel.model_messages?.instructions_template ?? originalModel.base_instructions;
if (typeof expectedDefaultBase !== 'string' || !expectedDefaultBase.trim()) throw new Error('Original default model base unavailable');
const textModel = structuredClone(originalModel);
const toolCapabilityOverrides = { shell_type: 'disabled', apply_patch_tool_type: null, experimental_supported_tools: [], supports_search_tool: false, node_repl_disabled: true, tool_mode: null, multi_agent_version: null, include_skills_usage_instructions: false, include_plugin_usage_instructions: false, include_apps_usage_instructions: false };
Object.assign(textModel, toolCapabilityOverrides);
if (JSON.stringify(textModel.model_messages) !== JSON.stringify(originalModel.model_messages)) throw new Error('Model message text was changed');
const catalog = { models: [textModel] };
const catalogFile = path.join(privateRun, 'model-catalog.json');
const scriptPath = fileURLToPath(import.meta.url);
const hashes = { spec: sha256(fs.readFileSync(specPath)), cases: sha256(fs.readFileSync(casesPath)), sourcePrompt: sha256(fs.readFileSync(promptPath)), developer: sha256(developer), runner: sha256(fs.readFileSync(scriptPath)), cli: sha256(fs.readFileSync(cli)), sdk: sha256(fs.readFileSync(sdkFile)), originalMetadata: sha256(fs.readFileSync(metadataPath)), originalModelMessages: sha256(JSON.stringify(originalModel.model_messages)), defaultBase: sha256(expectedDefaultBase), textCatalog: sha256(JSON.stringify(catalog)) };
const config = {
  model: spec.model, model_reasoning_effort: spec.reasoningEffort,
  model_provider: 'text_eval',
  model_providers: { text_eval: { name: 'OpenAI', wire_api: 'responses', requires_openai_auth: true, supports_websockets: false, request_max_retries: 0, stream_max_retries: 0 } },
  sandbox_mode: 'danger-full-access', approval_policy: 'never',
  developer_instructions: developer, check_for_update_on_startup: false,
  model_catalog_json: catalogFile,
  project_doc_max_bytes: 0, allow_login_shell: false, web_search: 'disabled',
  tools: { experimental_request_user_input: { enabled: false }, update_plan: { enabled: false } },
  skills: { include_instructions: false, max_context_tokens: 1, bundled: { enabled: false } },
  cloud: { skills: { enabled: false } },
  features: {
    shell_tool: false, unified_exec: false, view_image: false,
    hooks: false, apps: false, plugins: false, remote_plugin: false,
    recommended_plugins: false, computer_use: false, browser_use: false,
    browser_use_external: false, browser_use_full_cdp_access: false,
    image_generation: false, multi_agent: false, multi_agent_v2: false,
    sleep_tool: false, goals: false, memories: false, skill_search: false,
    skill_mcp_dependency_install: false, skip_host_skill_discovery: true,
    daemon_auto_start: false, shell_snapshot: false, auth_elicitation: false,
    request_permissions_tool: false, apply_patch_freeform: false,
    js_repl: false, code_mode: false, code_mode_host: false,
    token_budget: false, current_time_reminder: false, unbounded_connection_retries: false
  }
};
hashes.toolConfiguration = sha256(JSON.stringify({ ...config, developer_instructions: '[variable]', model_catalog_json: hashes.textCatalog }));

function tomlObject(value, prefix = '') {
  let text = '';
  for (const [key, item] of Object.entries(value)) if (!item || typeof item !== 'object') text += `${key} = ${JSON.stringify(item)}\n`;
  for (const [key, item] of Object.entries(value)) if (item && typeof item === 'object') {
    const section = prefix ? `${prefix}.${key}` : key;
    text += `\n[${section}]\n` + tomlObject(item, section);
  }
  return text;
}

const plan = {
  mode: 'text-only-developer-injection', execute: Boolean(options.execute), variant: variant.id,
  model: spec.model, reasoningEffort: spec.reasoningEffort, repeats, timeoutMs,
  caseCount: cases.length, caseTurns: cases.reduce((count, item) => count + item.turns.length, 0),
  concurrency: 1, automaticRetry: false, output, privateRun,
  runtime: { node: process.version, sdk: sdkPackage.version, cliPackage: cliPackage.version, nativePackage: nativePackage.version, cli, sdkFile }, hashes,
  baseInstructions: 'CLI default model base retained; no model_instructions_file override',
  injection: 'Frontmatter removed; developer_instructions only; exact user turns via stdin',
  isolation: { osAccountOrAcl: false, requestedModelTools: [], evidenceRequired: 'Actual inference request tools must be empty', windowsSandboxSetup: false, elevation: false },
  modelMetadata: { source: metadataPath, overrides: toolCapabilityOverrides, modelMessagesPreserved: true, expectedDefaultBaseSha256: hashes.defaultBase },
  sdkCommandBasis: 'SDK 0.162.1 exec flags precede resume <threadId>; prompt via stdin, no guessed resume flags',
  config: { ...config, developer_instructions: '[saved verbatim to developer.md during execution]' }
};
if (!options.execute) { console.log(json(plan)); process.exit(0); }
if (!options.attempt || !spec.attemptLedger) throw new Error('Execution requires a controller-approved attempt and ledger');
const ledgerPath = relative(spec.attemptLedger);
const sharedFailurePath = path.join(path.dirname(ledgerPath), `failure-${options.attempt}.json`);
function requireActiveAttempt() {
  const ledger = readJson(ledgerPath);
  const attempt = ledger.attempts?.find(item => item.id === options.attempt);
  if (fs.existsSync(sharedFailurePath) || !Number.isSafeInteger(ledger.limit) || ledger.limit < 1 || ledger.attempts.length > ledger.limit || !attempt || !['authorized', 'running'].includes(attempt.status) || !attempt.approvedVariants?.includes(variant.id)) throw new Error('Attempt is not active, pre-counted, and explicitly authorized for this variant');
  if (attempt.specSha256 !== hashes.spec || attempt.runnerSha256 !== hashes.runner) throw new Error('Approved spec/runner hash mismatch');
  const inputs = attempt.variantInputs?.[variant.id];
  if (!inputs || inputs.casesSha256 !== hashes.cases || inputs.promptSha256 !== hashes.sourcePrompt || inputs.modelMetadataSha256 !== hashes.originalMetadata || inputs.defaultBaseSha256 !== hashes.defaultBase) throw new Error('Controller-locked input hash mismatch');
}
requireActiveAttempt();
if (variant.role !== 'capability-preflight') {
  if (!spec.preflightEvidence) throw new Error('A successful independent neutral capability preflight is required');
  const evidence = readJson(relative(spec.preflightEvidence));
  if (evidence.passed !== true || evidence.model !== spec.model || evidence.reasoningEffort !== spec.reasoningEffort || evidence.runnerSha256 !== hashes.runner || evidence.cliSha256 !== hashes.cli || evidence.toolConfigurationSha256 !== hashes.toolConfiguration) throw new Error('Neutral tools-boundary evidence missing or incompatible');
}
if (fs.existsSync(output)) throw new Error('Output already exists; refusing to overwrite or retry');
fs.mkdirSync(output, { recursive: true });
fs.mkdirSync(privateRun, { recursive: true });
writeJson(catalogFile, catalog);
writeJson(path.join(output, 'plan.json'), plan);
writeJson(path.join(output, 'original-model-metadata.json'), { models: [originalModel] });
writeJson(path.join(output, 'text-model-metadata.json'), catalog);
fs.writeFileSync(path.join(output, 'default-base.md'), expectedDefaultBase, { flag: 'wx' });
fs.writeFileSync(path.join(output, 'developer.md'), developer, { flag: 'wx' });
fs.writeFileSync(path.join(output, 'config.toml'), tomlObject(config), { flag: 'wx' });
const state = { attempt: options.attempt, variant: variant.id, status: 'running', startedAt: new Date().toISOString(), cliLaunches: 0, completedCases: 0, hashes };
const persistState = () => fs.writeFileSync(path.join(output, 'state.json'), json(state));
persistState();
const records = [];

function cleanEnv(home, traceRoot) {
  const allowed = ['SystemRoot', 'SYSTEMROOT', 'WINDIR', 'ComSpec', 'COMSPEC', 'PATH', 'PATHEXT', 'TEMP', 'TMP', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'PROGRAMDATA', 'HOMEDRIVE', 'HOMEPATH', 'USERNAME', 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY', 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'NODE_EXTRA_CA_CERTS'];
  const env = Object.fromEntries(allowed.filter(key => process.env[key] !== undefined).map(key => [key, process.env[key]]));
  return { ...env, CODEX_HOME: home, CODEX_ROLLOUT_TRACE_ROOT: traceRoot, NO_COLOR: '1' };
}

function createTrial() {
  const root = path.join(privateRun, crypto.randomUUID());
  const home = path.join(root, 'home');
  const work = path.join(root, 'work');
  fs.mkdirSync(home, { recursive: true });
  fs.mkdirSync(work);
  fs.copyFileSync(auth, path.join(home, 'auth.json'), fs.constants.COPYFILE_EXCL);
  fs.writeFileSync(path.join(home, 'config.toml'), tomlObject(config), { flag: 'wx' });
  return { home, work, root };
}

function callCli(trial, args, label, prompt = '') {
  return new Promise((resolve, reject) => {
    requireActiveAttempt();
    const command = ['--no-daemon', ...args];
    const traceRoot = path.join(trial.root, crypto.randomUUID());
    fs.mkdirSync(traceRoot);
    writeJson(path.join(output, `${label}.command.json`), { cli, args: command, cwd: trial.work, home: trial.home, traceRoot, prompt, windowsHide: true, timeoutMs, attempt: options.attempt });
    fs.appendFileSync(path.join(path.dirname(ledgerPath), `launches-${options.attempt}.jsonl`), JSON.stringify({ at: new Date().toISOString(), variant: variant.id, label, command, output }) + '\n');
    state.cliLaunches++;
    persistState();
    const stdoutFile = path.join(output, `${label}.jsonl`);
    const stderrFile = path.join(output, `${label}.stderr.txt`);
    const stdoutFd = fs.openSync(stdoutFile, 'wx');
    const stderrFd = fs.openSync(stderrFile, 'wx');
    const child = spawn(cli, command, { cwd: trial.work, env: cleanEnv(trial.home, traceRoot), windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
    let stdout = '', stderr = '', timedOut = false, spawnError;
    const timer = setTimeout(() => { timedOut = true; child.kill(); }, timeoutMs);
    const heartbeat = setInterval(() => console.log(JSON.stringify({ event: 'waiting', variant: variant.id, label, at: new Date().toISOString() })), 15000);
    child.stdout.on('data', chunk => { stdout += chunk.toString('utf8'); fs.writeSync(stdoutFd, chunk); });
    child.stderr.on('data', chunk => { stderr += chunk.toString('utf8'); fs.writeSync(stderrFd, chunk); });
    child.on('error', error => { spawnError = error; });
    child.stdin.on('error', error => { spawnError ??= error; });
    child.on('close', (code, signal) => {
      clearTimeout(timer); clearInterval(heartbeat); fs.closeSync(stdoutFd); fs.closeSync(stderrFd);
      writeJson(path.join(output, `${label}.exit.json`), { code, signal, timedOut, error: spawnError ? String(spawnError) : null });
      if (spawnError || timedOut || code !== 0 || signal) reject(new Error(`CLI ${label} failed; see saved exit/stderr evidence`));
      else resolve({ stdout, stderr, traceRoot });
    });
    child.stdin.end(prompt);
  });
}

function filesUnder(root) {
  return fs.readdirSync(root, { withFileTypes: true }).flatMap(item => item.isDirectory() ? filesUnder(path.join(root, item.name)) : [path.join(root, item.name)]);
}

function checkMessages(messages, expectedPrompt, label) {
  if (!Array.isArray(messages)) throw new Error(`No message list in ${label}`);
  const developers = messages.filter(item => item.role === 'developer').flatMap(item => item.content ?? []).filter(item => typeof item.text === 'string').map(item => item.text);
  const exact = developers.filter(text => text === developer);
  if (exact.length !== 1) throw new Error(`Developer body missing, duplicated, or changed in ${label}`);
  const extras = developers.filter(text => text !== developer && text !== expectedDefaultBase);
  const allowedExtraPrefixes = ['<permissions instructions>', '<collaboration_mode>', '<multi_agent_role>', '<multi_agent_mode>'];
  if (extras.some(text => !allowedExtraPrefixes.some(prefix => text.startsWith(prefix)))) throw new Error(`Unexpected developer instruction in ${label}`);
  if (messages.some(item => item.role === 'user' && (item.content ?? []).some(part => typeof part.text === 'string' && /<INSTRUCTIONS>|# AGENTS\.md|## Skills|<skills_instructions>/.test(part.text) && part.text !== expectedPrompt))) throw new Error(`Unexpected AGENTS/skill input in ${label}`);
  if (!messages.some(item => item.role === 'user' && (item.content ?? []).some(part => part.text === expectedPrompt))) throw new Error(`Exact user prompt absent from ${label}`);
  return developers;
}

function inspectRequest(request, expectedPrompt, label) {
  if (!Array.isArray(request.input)) throw new Error(`No actual input array in ${label}`);
  if (request.previous_response_id || request.conversation) throw new Error(`External conversation state reference in ${label}`);
  const declarations = [];
  const executionItems = [];
  function scan(value, location = '$') {
    if (!value || typeof value !== 'object') return;
    if (typeof value.type === 'string' && (value.type.endsWith('_call') || value.type === 'tool_result')) executionItems.push({ location, type: value.type });
    if (['namespace', 'function', 'custom', 'web_search', 'web_search_preview', 'file_search', 'computer', 'computer_use_preview', 'mcp', 'image_generation', 'tool_search'].includes(value.type)) declarations.push({ location, name: value.name ?? value.type, type: value.type });
    if (value.type === 'additional_tools' && !Array.isArray(value.tools)) throw new Error(`Malformed additional_tools in ${label}`);
    for (const [key, child] of Object.entries(value)) {
      if (key === 'tools') {
        if (!Array.isArray(child)) throw new Error(`Malformed tool declaration array in ${label}`);
        declarations.push(...child.map(tool => ({ location: `${location}.tools`, name: tool.name ?? tool.type ?? '[unknown]', type: tool.type ?? '[unknown]' })));
      }
      if (child && typeof child === 'object') scan(child, `${location}.${key}`);
    }
  }
  scan(request);
  if (declarations.length || executionItems.length) throw new Error(`Model tool boundary failed in ${label}: ${JSON.stringify({ declarations, executionItems })}`);
  if (request.model !== spec.model) throw new Error(`Actual request model mismatch in ${label}`);
  if (request.reasoning?.effort !== spec.reasoningEffort) throw new Error(`Actual request reasoning effort mismatch in ${label}`);
  const developers = checkMessages(request.input, expectedPrompt, label);
  const baseCopies = developers.filter(text => text === expectedDefaultBase).length + (request.instructions === expectedDefaultBase ? 1 : 0);
  if (baseCopies !== 1 || (request.instructions !== undefined && request.instructions !== expectedDefaultBase)) throw new Error(`Actual default model base differs from frozen original in ${label}`);
  return { topLevelToolsFieldPresent: Object.hasOwn(request, 'tools'), additionalToolsItemCount: request.input.filter(item => item.type === 'additional_tools').length, effectiveModelTools: [], model: request.model, reasoningEffort: request.reasoning.effort, defaultBase: expectedDefaultBase, defaultBaseLocation: request.instructions === expectedDefaultBase ? 'instructions' : 'developer message', developerMessages: developers };
}

function verifyRequests(traceRoot, expectedPrompt, label) {
  const requests = [];
  for (const traceFile of filesUnder(traceRoot).filter(filename => path.basename(filename) === 'trace.jsonl')) {
    const events = fs.readFileSync(traceFile, 'utf8').split(/\r?\n/).filter(Boolean).map(line => JSON.parse(line));
    for (const event of events) if (event.payload?.type === 'inference_started') {
      const reference = event.payload.request_payload;
      if (reference?.kind?.type !== 'inference_request' || typeof reference.path !== 'string') throw new Error(`Missing concrete inference payload reference in ${label}`);
      const source = path.resolve(path.dirname(traceFile), reference.path);
      requests.push({ source, request: readJson(source) });
    }
  }
  if (!requests.length) throw new Error(`No actual inference request payload found for ${label}; tools boundary unverified`);
  if (requests.length !== 1) throw new Error(`Unexpected inference request count in ${label}; no automatic retry is permitted`);
  const evidence = requests.map(({ source, request }, index) => {
    writeJson(path.join(output, `${label}.request-${index + 1}.json`), request);
    return { requestIndex: index + 1, privateSource: source, ...inspectRequest(request, expectedPrompt, label), requestSha256: sha256(JSON.stringify(request)) };
  });
  writeJson(path.join(output, `${label}.request-check.json`), { passed: true, actualInferenceRequestCount: requests.length, permissionIsolationClaim: false, evidence });
  return evidence;
}

function isKnownDiagnostic(item) {
  return item?.type === 'error' && /^Under-development features enabled: skip_host_skill_discovery\. Under-development features are incomplete and may behave unpredictably\. To suppress this warning, set .*suppress_unstable_features_warning.* in .+config\.toml\.$/.test(item.message);
}

async function runTurn(trial, prompt, threadId, label) {
  const args = ['exec', '--strict-config', '--json', '--color', 'never', '--model', spec.model, '--sandbox', 'danger-full-access', '--cd', trial.work, '--skip-git-repo-check', '--ignore-rules', '--config', `model_reasoning_effort=${JSON.stringify(spec.reasoningEffort)}`, '--config', 'web_search="disabled"', '--config', 'approval_policy="never"'];
  if (threadId) args.push('resume', threadId);
  console.log(JSON.stringify({ event: 'turn_started', variant: variant.id, label }));
  const raw = await callCli(trial, args, label, prompt);
  const events = raw.stdout.split(/\r?\n/).filter(Boolean).map(line => JSON.parse(line));
  const failures = events.filter(event => event.type === 'error' || event.type === 'turn.failed');
  if (failures.length) throw new Error(`Turn failed ${label}: ${JSON.stringify(failures)}`);
  const completed = events.find(event => event.type === 'turn.completed');
  const id = events.find(event => event.type === 'thread.started')?.thread_id ?? threadId;
  if (!completed || !id || (threadId && id !== threadId)) throw new Error(`Missing completion or changed thread in ${label}`);
  const diagnostics = events.filter(event => isKnownDiagnostic(event.item)).map(event => event.item);
  if (diagnostics.length) writeJson(path.join(output, `${label}.diagnostics.json`), diagnostics);
  const toolItems = events.filter(event => event.item && !['agent_message', 'reasoning'].includes(event.item.type) && !isKnownDiagnostic(event.item));
  if (toolItems.length) throw new Error(`Unexpected tool item in ${label}`);
  const requestEvidence = verifyRequests(raw.traceRoot, prompt, label);
  const answer = events.filter(event => event.type === 'item.completed' && event.item?.type === 'agent_message').map(event => event.item.text).join('\n\n');
  if (!answer.trim()) throw new Error(`Empty answer in ${label}`);
  const record = { user: prompt, assistant: answer, threadId: id, model: spec.model, reasoningEffort: spec.reasoningEffort, usage: completed.usage, toolCalls: [], diagnostics, requestEvidence: requestEvidence.map(item => ({ requestIndex: item.requestIndex, requestSha256: item.requestSha256, topLevelToolsFieldPresent: item.topLevelToolsFieldPresent, effectiveModelTools: item.effectiveModelTools })) };
  writeJson(path.join(output, `${label}.turn.json`), record);
  fs.writeFileSync(path.join(output, `${label}.txt`), answer, { flag: 'wx' });
  console.log(JSON.stringify({ event: 'turn_completed', variant: variant.id, label, threadId: id, usage: completed.usage }));
  return record;
}

try {
  for (const item of cases) for (let repeat = 1; repeat <= repeats; repeat++) {
    const trial = createTrial();
    const turns = [];
    let threadId = null;
    for (let turn = 0; turn < item.turns.length; turn++) {
      const result = await runTurn(trial, item.turns[turn], threadId, `${item.id}.repeat-${repeat}.turn-${turn + 1}`);
      threadId = result.threadId;
      turns.push({ turn: turn + 1, ...result });
    }
    const record = { id: item.id, title: item.title, repeat, threadId, turns };
    records.push(record);
    state.completedCases++;
    persistState();
    fs.writeFileSync(path.join(output, 'responses.partial.json'), json({ variant: variant.id, cases: records }));
  }
  writeJson(path.join(output, 'responses.json'), { variant: variant.id, cases: records });
  if (variant.role === 'capability-preflight') writeJson(path.join(output, 'tools-boundary.json'), { passed: true, model: spec.model, reasoningEffort: spec.reasoningEffort, effectiveModelTools: [], runnerSha256: hashes.runner, cliSha256: hashes.cli, toolConfigurationSha256: hashes.toolConfiguration, defaultBaseSha256: hashes.defaultBase, osAccountOrAclIsolation: false });
  state.status = 'complete';
  state.completedAt = new Date().toISOString();
  persistState();
  console.log(JSON.stringify({ event: 'run_finished', variant: variant.id, status: state.status, output }));
} catch (error) {
  state.status = 'failed'; state.error = String(error); state.failedAt = new Date().toISOString();
  persistState();
  if (!fs.existsSync(sharedFailurePath)) writeJson(sharedFailurePath, { attempt: options.attempt, variant: variant.id, output, error: state.error, failedAt: state.failedAt, stopAllSubsequentLaunches: true });
  console.error(JSON.stringify({ event: 'run_failed', variant: variant.id, error: state.error, output }));
  process.exitCode = 1;
}
