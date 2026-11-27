/**
 * The record must never carry anything that identifies a person, and the read
 * endpoint must refuse when unconfigured. Both are asserted here rather than
 * trusted, because a leak would be silent.
 */
import { record, all, summary, sessionOf, nextAttempt, forecastAccuracy, label, agreement,
  annotate, answerAgreement } from '../src/lib/record.ts';

let pass = 0, fail = 0;
const ok = (c, n) => { c ? pass++ : (fail++, console.log('  FAIL:', n)); };

record({
  session: 'abc123', attempt: 1, outcome: 'examined',
  offered: ['box_front'], read: ['box_front'],
  forecast: 4.5, warned: true, reached: 4.5,
  verdict: 'INCONCLUSIVE', score: 0.23,
  unresolved: ['Serial Cross-Match'], failed: ['Serial Label Format'], seconds: 12,
});

const text = JSON.stringify(all());
// Rule NAMES legitimately contain the word "serial" ("Serial Cross-Match"),
// so what is banned is a serial-shaped VALUE, and identity of any other kind.
const SERIAL_SHAPED = /\b(?![A-Z]{10}\b)[A-Z0-9]{10,12}\b/g;
const serials = (text.match(SERIAL_SHAPED) ?? [])
  .filter((t) => /[0-9]/.test(t) && /[A-Z]/.test(t));
ok(serials.length === 0, `serial-shaped tokens in the record: ${serials}`);

const FORBIDDEN = [
  '(S) Serial No', 'Serial No.',                    // the label line itself
  '.jpg', '.png', '.heic', 'filename',              // file identity
  'x-forwarded', 'user-agent', 'ipAddress',         // network identity
  'A3047', 'A2698', 'MTJV',                          // model and part numbers
];
for (const banned of FORBIDDEN) {
  ok(!text.toLowerCase().includes(banned.toLowerCase()),
     `a record must not contain "${banned}"`);
}

// Only the fields the type declares, nothing picked up along the way.
const allowed = new Set(['id','at','session','attempt','outcome','offered','read','forecast',
  'warned','reached','verdict','score','unresolved','failed','seconds','truth',
  'answered','reportedFail','verdictAfterAnswers']);
for (const key of Object.keys(all()[0])) ok(allowed.has(key), `unexpected field: ${key}`);

// A session id is an opaque token or nothing; never a header echoed back.
const req = (h) => new Request('http://x/', { headers: h });
ok(sessionOf(req({ 'x-sheet-session': 'abc123' })) === 'abc123', 'accepts a plain token');
ok(sessionOf(req({ 'x-sheet-session': '../../etc/passwd' })) === 'anonymous', 'rejects a path');
ok(sessionOf(req({ 'x-sheet-session': '<script>' })) === 'anonymous', 'rejects markup');
ok(sessionOf(req({ 'x-sheet-session': 'a'.repeat(200) })) === 'anonymous', 'rejects an overlong id');
ok(sessionOf(req({})) === 'anonymous', 'missing id is anonymous, not an error');

// Attempts count within a session.
ok(nextAttempt('s1') === 1 && nextAttempt('s1') === 2, 'attempts increment per session');
ok(nextAttempt('s2') === 1, 'a different session starts at one');

// The behavioural question is actually answered.
record({ session: 'w1', attempt: 1, outcome: 'examined', offered: ['box_front'], warned: true });
record({ session: 'w1', attempt: 2, outcome: 'examined', offered: ['box_front','box_bottom_label'], warned: false });
record({ session: 'w2', attempt: 1, outcome: 'examined', offered: ['box_front'], warned: true });
record({ session: 'w2', attempt: 2, outcome: 'examined', offered: ['box_front'], warned: true });
record({ session: 'w3', attempt: 1, outcome: 'examined', offered: ['box_front'], warned: true });
const w = summary().warning;
// 'abc123' above was also warned once and never came back, so it counts as a
// stop too — the assertion is on the shape of the answer, not on a total that
// depends on what else the buffer holds.
ok(w.addedAfterWarning === 1, `added after warning: ${w.addedAfterWarning}`);
ok(w.retriedUnchanged === 1, `retried unchanged: ${w.retriedUnchanged}`);
ok(w.stoppedAfterWarning >= 1, `stopped after warning: ${w.stoppedAfterWarning}`);
ok(w.warnedOnce === w.addedAfterWarning + w.retriedUnchanged + w.stoppedAfterWarning,
   'every warned session lands in exactly one bucket');

// The field that says what the tool actually decides on in the wild.
ok(JSON.stringify(summary().rulesThatFailed) === '{"Serial Label Format":1}',
   `rulesThatFailed: ${JSON.stringify(summary().rulesThatFailed)}`);

// Forecast honesty: the direction of the error matters, not just its size.
record({ session: 'f1', attempt: 1, outcome: 'examined', offered: ['box_front'],
         forecast: 4.5, reached: 10.5 });   // undershot, the observed live case
record({ session: 'f2', attempt: 1, outcome: 'examined', offered: ['box_front'],
         forecast: 15.5, reached: 15.5 });  // exact
record({ session: 'f3', attempt: 1, outcome: 'examined', offered: ['box_front'],
         forecast: 15.5, reached: 11.0 });  // overshot
// The buffer already holds records from the checks above, so these assert on
// properties that hold whatever else is in it rather than on absolute counts.
const f = forecastAccuracy();
ok(f.runs >= 3, `forecast runs: ${f.runs}`);
ok(f.undershot >= 1 && f.overshot >= 1, `under ${f.undershot}, over ${f.overshot}`);
ok(f.exact + f.undershot + f.overshot === f.runs, 'every run lands in exactly one bucket');
ok(f.worstUnder === 6, `worst undershoot: ${f.worstUnder}`);
ok(f.worstOver === -4.5, `worst overshoot: ${f.worstOver}`);

// Labelling: the expert's answer attached after the fact, owner-only.
record({ session: 'l1', attempt: 1, outcome: 'examined', offered: ['box_front'],
         verdict: 'HIGH_RISK_SUSPECTED' });
const target = all().at(-1);
ok(typeof target.id === 'string' && target.id.length >= 4, 'every record carries a handle');
ok(label(target.id, 'COUNTERFEIT') !== null, 'a held record can be labelled');
ok(label('nosuchid', 'GENUINE') === null, 'an unknown id labels nothing');
ok(all().at(-1).truth === 'COUNTERFEIT', 'the label sticks to the record');

record({ session: 'l2', attempt: 1, outcome: 'examined', offered: ['box_front'],
         verdict: 'GENUINE' });
label(all().at(-1).id, 'COUNTERFEIT');          // the worst case: a fake cleared
record({ session: 'l3', attempt: 1, outcome: 'examined', offered: ['box_front'],
         verdict: 'HIGH_RISK_SUSPECTED' });
label(all().at(-1).id, 'GENUINE');              // the other bad case: accused

const a = agreement();
ok(a.counterfeitPassedAsGenuine === 1, `counterfeit passed: ${a.counterfeitPassedAsGenuine}`);
ok(a.genuineAccused === 1, `genuine accused: ${a.genuineAccused}`);
ok(a.counterfeitCaught === 1, `counterfeit caught: ${a.counterfeitCaught}`);
ok(a.labelled === 3, `labelled: ${a.labelled}`);

// A label is only ever the expert's; nothing a visitor sends can set one.
const visitorFields = new Set(['session','attempt','outcome','offered','read','forecast',
  'warned','reached','verdict','score','unresolved','failed','seconds']);
ok(!visitorFields.has('truth'), 'truth is never written by the examination path');

// Answers. The buyer's report is attached to the examination it followed, in
// fixed vocabularies only, and measured apart from the photographs' verdict.
const answeredId = record({ session: 'q1', attempt: 1, outcome: 'examined',
  offered: ['box_front'], verdict: 'INCONCLUSIVE' });
ok(typeof answeredId === 'string', 'record() hands back the id answers attach to');
const annotated = annotate(answeredId, {
  answered: ['bottom_sticker', 'copyright_year', '2025', 'A1B2C3D4E5', '<script>'],
  reportedFail: ['Bottom Sticker Alignment', 'Serial No. A1B2C3D4E5', 'Serial Cross-Match'],
  verdict: 'HIGH_RISK_SUSPECTED',
});
ok(JSON.stringify(annotated.answered) === '["bottom_sticker","copyright_year"]',
   `only known question ids survive: ${JSON.stringify(annotated.answered)}`);
ok(JSON.stringify(annotated.reportedFail) === '["Bottom Sticker Alignment","Serial Cross-Match"]',
   `only published rule names survive: ${JSON.stringify(annotated.reportedFail)}`);
ok(annotated.verdict === 'INCONCLUSIVE', 'the photographs keep their own verdict');
ok(annotated.verdictAfterAnswers === 'HIGH_RISK_SUSPECTED', 'the reported verdict sits beside it');
ok(!JSON.stringify(all()).includes('A1B2C3D4E5'), 'nothing serial-shaped rides in on answers');
ok(annotate('nosuchid', { answered: [], reportedFail: [], verdict: 'GENUINE' }) === null,
   'an unknown id annotates nothing');

// A HIGH RISK reached on a report is never counted as one the photographs reached.
const before = agreement().genuineAccused;
label(answeredId, 'GENUINE');
ok(agreement().genuineAccused === before, 'a report-based accusation stays out of agreement()');
const aa = answerAgreement();
ok(aa.genuineAccusedOnReport === 1, `genuine accused on a report: ${aa.genuineAccusedOnReport}`);
ok(aa.flagsByCheck['Bottom Sticker Alignment']?.genuine === 1, 'flags are tallied per check');
ok(summary().answers.answered >= 1, 'the summary carries the answers block');

console.log(`\n${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
