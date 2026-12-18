// Score saved eval:agent replies, never live visitor history. No credentials or rewrites.
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';

const files = process.argv.slice(2);
if (!files.length) {
  console.error('Usage: npm run eval:style -- runs/pip-before.json [runs/pip-after.json]');
  process.exit(2);
}

// Local sibling checkout by default. The deployed Python service has no Node dependency.
const root = process.env.REMOVE_AI_FEEL_ROOT || resolve(import.meta.dirname, '../../remove-ai-feel');
const source = path => import(pathToFileURL(resolve(root, 'packages', path)));
const {detectAiFlavor, lintSpeech, structureMetrics} = await source('core/src/index.ts');
const {resolveLintLimits} = await source('prompts/src/shared/scenes.ts');

for (const file of files) {
  const {rows, model, prompt} = JSON.parse(readFileSync(file, 'utf8'));
  const replies = rows.filter(row => row.reply?.trim());
  if (!replies.length) throw new Error(`${file}: no model replies to score`);
  const provider = /^(gpt-|chatgpt)/i.test(model) ? 'chatgpt' : 'deepseek';
  let flagged = 0;
  console.log(`${file}: ${model} / ${prompt ?? 'unversioned'} / ${provider} profile`);
  for (const row of replies) {
    const {language, score, hits} = detectAiFlavor(row.reply, {provider});
    const limits = resolveLintLimits('chat', undefined, language);
    const issues = lintSpeech(row.reply, {provider, language, scene: 'chat', ...limits});
    if (issues.length) {
      flagged++;
      console.log(`  #${row.round ?? 1} ${row.case} (${score}):`,
        ...issues.map(i => i.code), ...hits.map(h => h.name));
    }
  }
  const metrics = structureMetrics(replies.map(row => row.reply));
  console.log(JSON.stringify({replies: replies.length, empty: rows.length - replies.length,
    rubricFailures: rows.filter(row => row.errors?.length).length, flagged,
    sentences: metrics.sentenceCount, repeatedOpenings: metrics.repeatOpeningRatio}));
}
