/**
 * Runs the real pipeline. The web layer never decides anything: it hands
 * photographs to `main.py` and prints what the rules engine returns.
 */
import { spawn } from 'node:child_process';
import { mkdtemp, rm, writeFile, readFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import type { PanelId, Report } from '../data/sheet';
import { redactReport } from './redact';
import { ExamineError, extensionFor, validateShots, type Shot } from './upload';

// Re-exported so callers and tests keep one import site for the upload gate.
export {
  ExamineError, MAX_FILES, MAX_BYTES, MAX_TOTAL_BYTES, extensionFor, validateShots,
} from './upload';
export type { Shot } from './upload';


/**
 * Find the pipeline. `import.meta.url` is useless here: the bundler moves this
 * module into dist/server/chunks/, so a path relative to it points at the wrong
 * tree in a built server and the right one in dev. Walk up from the working
 * directory looking for the pipeline itself instead, and let the environment
 * override when the two are deployed apart.
 */
function findRoot(): string {
  const holdsPipeline = (dir: string) =>
    existsSync(path.join(dir, 'main.py')) && existsSync(path.join(dir, 'rules_engine.py'));

  if (process.env.VERIFIER_ROOT) {
    const named = path.resolve(process.env.VERIFIER_ROOT);
    if (holdsPipeline(named)) return named;
    throw new ExamineError(
      'The verifier is not where this server was told to look.',
      `VERIFIER_ROOT is ${named}, which holds no main.py. Point it at the ` +
        'pipeline checkout and restart.',
    );
  }

  const seen: string[] = [];
  let dir = process.cwd();
  for (let up = 0; up < 6; up += 1) {
    seen.push(dir);
    if (holdsPipeline(dir)) return dir;
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  // A deployment that shipped the web app without the pipeline beside it. The
  // buyer gets a plain notice rather than a generic failure, and the operator
  // gets the fix.
  throw new ExamineError(
    'The verifier is not installed beside this server.',
    `main.py was not found above ${process.cwd()}. Set VERIFIER_ROOT to the ` +
      'pipeline checkout and restart.',
  );
}

let cachedRoot: string | null = null;
function root(): string {
  cachedRoot ??= findRoot();
  return cachedRoot;
}

function python(): string {
  if (process.env.VERIFIER_PYTHON) return process.env.VERIFIER_PYTHON;
  const venv = path.join(root(), '.venv', 'bin', 'python');
  return existsSync(venv) ? venv : 'python3';
}

const TIMEOUT_MS = 300_000;

/**
 * What the engine needs to re-score a record without another vision call.
 *
 * SERVER ONLY. The extraction carries the serials the model read, so this is
 * never serialised into a response: the job route and the page pick
 * `report`, `panels` and `variant` by name, and test_web_contract.py fails if
 * either starts spreading the whole result. It lives as long as the job does
 * (ten minutes after it finishes) and is never recorded.
 */
export interface Evidence {
  extraction: string;
  local: string | null;
}

export interface Examination {
  report: Report;
  panels: PanelId[];
  variant: string | null;
  evidence?: Evidence;
  /** The anonymous record this examination wrote, so answers can be attached to it. */
  recordId?: string;
  /** How many times answers have been applied. Bounded in lib/answers.ts. */
  answered?: number;
}

function run(args: string[]): Promise<{ code: number; stdout: string; stderr: string }> {
  return new Promise((resolve, reject) => {
    const child = spawn(python(), args, {
      cwd: root(),
      env: { ...process.env, PYTHONUNBUFFERED: '1' },
    });
    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => {
      child.kill('SIGKILL');
      reject(
        new ExamineError(
          'The vision model did not answer within five minutes.',
          'This is free-tier congestion, not your photographs. Wait a minute and ' +
            'run it again; the ones you added are still attached.',
        ),
      );
    }, TIMEOUT_MS);
    child.stdout.on('data', (d) => (stdout += d));
    child.stderr.on('data', (d) => (stderr += d));
    child.on('error', (err) =>
      reject(
        new ExamineError(
          `The verifier could not be started (${err.message}).`,
          `Check that ${python()} exists and that the project's requirements are installed.`,
        ),
      ),
    );
    child.on('close', (code) => {
      clearTimeout(timer);
      resolve({ code: code ?? -1, stdout, stderr });
    });
  });
}

export async function examine(shots: Shot[]): Promise<Examination> {
  validateShots(shots);

  const dir = await mkdtemp(path.join(tmpdir(), 'airpods-exam-'));
  try {
    const images: string[] = [];
    for (const [i, { panel, file }] of shots.entries()) {
      const name = `${String(i).padStart(2, '0')}-${panel}${extensionFor(file) ?? '.jpg'}`;
      const full = path.join(dir, name);
      await writeFile(full, Buffer.from(await file.arrayBuffer()));
      images.push(full);
    }

    const extractionPath = path.join(dir, 'extraction.json');
    const localPath = path.join(dir, 'local.json');
    const { code, stdout, stderr } = await run([
      'main.py',
      ...images,
      '--json',
      '--lite-only',
      '--save-extraction',
      extractionPath,
      '--save-local',
      localPath,
    ]);

    if (!stdout.trim()) {
      const missingKey = /GEMINI_API_KEY|API key/i.test(stderr);
      const tail = stderr.trim().split('\n').filter(Boolean).slice(-1)[0];
      if (!missingKey) console.error('[examine] no report, status', code, '\n', stderr);
      throw new ExamineError(
        missingKey
          ? 'The vision backend is not configured on this server.'
          : `The verifier exited without a report (status ${code}).`,
        missingKey
          ? 'Set GEMINI_API_KEY in the server environment and restart.'
          : (tail ?? 'Check the server log.'),
      );
    }

    // Masked here, at the one boundary every report crosses.
    const report = redactReport(JSON.parse(stdout) as Report);
    let panels: PanelId[] = [];
    let variant: string | null = null;
    let evidence: Evidence | undefined;
    try {
      const text = await readFile(extractionPath, 'utf-8');
      const ex = JSON.parse(text);
      panels = ex.visible_panels ?? [];
      variant = ex.claimed_model_variant ?? null;
      const local = existsSync(localPath) ? await readFile(localPath, 'utf-8') : null;
      evidence = { extraction: text, local };
    } catch {
      // The plot degrades to the panels the visitor said they shot, and the
      // record simply cannot take answers.
      panels = [...new Set(shots.map((s) => s.panel))];
    }
    return { report, panels, variant, evidence };
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

/**
 * Re-score a finished examination with what the buyer reported.
 *
 * No vision call: the saved extraction and pixel measurements go back through
 * the same rules with `--answers`, so the only thing that can differ is what
 * the answers moved. Python validates the answers; anything malformed exits
 * without a report and surfaces here as a notice.
 */
export async function answer(evidence: Evidence, answers: object): Promise<Report> {
  const dir = await mkdtemp(path.join(tmpdir(), 'airpods-answer-'));
  try {
    const extractionPath = path.join(dir, 'extraction.json');
    const answersPath = path.join(dir, 'answers.json');
    await writeFile(extractionPath, evidence.extraction);
    await writeFile(answersPath, JSON.stringify(answers));
    const args = ['main.py', '--extraction', extractionPath, '--answers', answersPath, '--json'];
    if (evidence.local) {
      const localPath = path.join(dir, 'local.json');
      await writeFile(localPath, evidence.local);
      args.push('--local', localPath);
    }
    const { code, stdout, stderr } = await run(args);
    if (!stdout.trim()) {
      console.error('[answer] no report, status', code, '\n', stderr);
      throw new ExamineError(
        'Those answers could not be applied.',
        'The record above still stands. Choose your answers again and resubmit.',
      );
    }
    // Masked at the same boundary as every other report.
    return redactReport(JSON.parse(stdout) as Report);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

/** Reads the multipart body the sheet posts. */
export function shotsFrom(form: FormData): Shot[] {
  const shots: Shot[] = [];
  for (const [key, value] of form.entries()) {
    if (!key.startsWith('panel_')) continue;
    if (!(value instanceof File) || value.size === 0) continue;
    shots.push({ panel: key.slice('panel_'.length) as PanelId, file: value });
  }
  return shots;
}
