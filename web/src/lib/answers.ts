/**
 * The buyer's answers, from the form to the engine and back.
 *
 * This decides nothing. Which questions are asked, what an answer means and
 * whether it moves a verdict are all the engine's (`rules_engine.py`, Buyer
 * answers section). This reads the form, refuses what the engine should never
 * see, re-runs the record through `main.py`, and notes the outcome in the
 * anonymous record.
 */
import { answer, ExamineError, type Examination } from './examine';
import { annotate } from './record';
import { QUESTION_IDS } from '../data/sheet';

/**
 * How many times one record can take answers. Enough to correct a slip, few
 * enough that a record cannot be used to spawn pipelines in a loop - answers
 * cost no vision call, so the daily budget does not bound them.
 */
export const MAX_ANSWER_ROUNDS = 3;

export type Answers = { has_item: boolean } & Partial<Record<(typeof QUESTION_IDS)[number], string>>;

/** Only the fields `schema.BuyerAnswers` declares; anything else is dropped here. */
export function answersFrom(form: FormData): Answers {
  const answers: Answers = { has_item: form.get('has_item') === 'yes' };
  for (const id of QUESTION_IDS) {
    const value = form.get(id);
    if (typeof value === 'string' && value.trim()) answers[id] = value.trim();
  }
  return answers;
}

export async function applyAnswers(examination: Examination, form: FormData): Promise<void> {
  if (!examination.evidence) {
    throw new ExamineError(
      'This record cannot take answers.',
      'Its reading was not kept on the server. Run the examination again to answer questions.',
    );
  }
  if ((examination.answered ?? 0) >= MAX_ANSWER_ROUNDS) {
    throw new ExamineError(
      'Answers have already been applied to this record.',
      'Start a new record to answer again.',
    );
  }
  const answers = answersFrom(form);
  if (!answers.has_item) {
    // The engine would ignore them anyway; saying so beats a silent no-op.
    throw new ExamineError(
      'Nothing was applied.',
      'Answer only with the box and AirPods in front of you, and tick the box that says so.',
    );
  }

  const report = await answer(examination.evidence, answers);
  examination.report = report;
  examination.answered = (examination.answered ?? 0) + 1;

  if (examination.recordId) {
    const reported = new Set(report.reported ?? []);
    annotate(examination.recordId, {
      answered: QUESTION_IDS.filter((id) => id in answers),
      reportedFail: report.evidence_ledger
        .filter((item) => item.status === 'FAIL' && reported.has(item.parameter))
        .map((item) => item.parameter),
      verdict: report.summary_verdict,
    });
  }
}
