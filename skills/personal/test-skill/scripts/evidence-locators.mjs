import crypto from 'node:crypto';

export const sha256 = value => crypto.createHash('sha256').update(value).digest('hex');

export function buildAnswerEvidence(caseId, side, turn, answer) {
  if (typeof caseId !== 'string' || !['A', 'B'].includes(side) || !Number.isInteger(turn) || turn < 1 || typeof answer !== 'string') throw new Error('Invalid answer evidence identity');
  const answerSha256 = sha256(answer);
  const lines = [];
  const breaks = /\r\n|\n|\r/g;
  let start = 0;
  let match;
  const append = end => {
    const line = lines.length + 1;
    lines.push({ case_id: caseId, side, turn, locator: `${side}.T${turn}.L${String(line).padStart(4, '0')}`, text: answer.slice(start, end), answer_sha256: answerSha256, start_utf16: start, end_utf16: end });
  };
  while ((match = breaks.exec(answer))) {
    append(match.index);
    start = breaks.lastIndex;
  }
  if (start < answer.length || !lines.length) append(answer.length);
  return { case_id: caseId, side, turn, answer_sha256: answerSha256, lines };
}

export function resolveAnswerEvidence(reference, context) {
  const { caseId, side, conversation } = context;
  if (!reference || !Number.isInteger(reference.turn) || reference.turn < 1 || !conversation[reference.turn - 1]) throw new Error('Invalid evidence turn');
  if ((Object.hasOwn(reference, 'case_id') && reference.case_id !== caseId) || (Object.hasOwn(reference, 'side') && reference.side !== side)) throw new Error('Evidence case or side identity mismatch');
  if (typeof reference.locator !== 'string' || !new RegExp(`^${side}\\.T${reference.turn}\\.L[0-9]{4,}$`).test(reference.locator)) throw new Error('Evidence locator has wrong side or turn');
  const answer = conversation[reference.turn - 1][side];
  const table = buildAnswerEvidence(caseId, side, reference.turn, answer);
  const line = table.lines.find(item => item.locator === reference.locator);
  if (!line || !line.text.trim()) throw new Error('Evidence locator does not identify a nonempty original line');
  if (Object.hasOwn(reference, 'quote') && reference.quote !== line.text) throw new Error('Supplied quote is not the exact located original line');
  if (answer.slice(line.start_utf16, line.end_utf16) !== line.text || sha256(answer) !== line.answer_sha256) throw new Error('Evidence offset or answer hash mismatch');
  return { ...reference, case_id: caseId, side, quote: line.text, answer_sha256: line.answer_sha256, start_utf16: line.start_utf16, end_utf16: line.end_utf16 };
}

export function resolveFactIssue(issue, context) {
  if (!issue || !['critical', 'minor', 'uncertain'].includes(issue.severity) || typeof issue.explanation !== 'string' || !issue.explanation.trim()) throw new Error('Invalid factual issue');
  if ((Object.hasOwn(issue, 'case_id') && issue.case_id !== context.caseId) || (Object.hasOwn(issue, 'side') && issue.side !== context.side)) throw new Error('Factual issue case or side identity mismatch');
  if (issue.locator === null) {
    if (typeof issue.requirement_id !== 'string' || !context.requirementIds.includes(issue.requirement_id)) throw new Error('Omission requires a frozen requirement ID for the stated case');
    if (Object.hasOwn(issue, 'quote') && issue.quote !== null) throw new Error('Omission cannot invent a quote');
    if (issue.turn !== null && (!Number.isInteger(issue.turn) || issue.turn < 1 || !context.conversation[issue.turn - 1])) throw new Error('Invalid omission turn');
    return { ...issue, case_id: context.caseId, side: context.side, quote: null, answer_sha256: null, start_utf16: null, end_utf16: null, evidence_kind: 'omission_against_frozen_requirement' };
  }
  return { ...resolveAnswerEvidence(issue, context), evidence_kind: 'exact_answer_line' };
}

export function resolveSideEvidence(references, context) {
  if (!Array.isArray(references) || !references.length) throw new Error('Each side requires actual answer evidence');
  const evidence = references.map(reference => {
    if (typeof reference.criterion !== 'string' || !reference.criterion.trim() || typeof reference.analysis !== 'string' || !reference.analysis.trim()) throw new Error('Missing evidence criterion or analysis');
    return resolveAnswerEvidence(reference, context);
  });
  if (context.conversation.length >= 2 && new Set(evidence.map(reference => reference.turn)).size < 2) throw new Error('Multi-turn evidence must cover at least two distinct turns');
  return evidence;
}
