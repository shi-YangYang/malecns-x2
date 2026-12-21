// Short enough for the touch display. Each topic owns its icon and both language versions.
const topics = [
  ['fly', [
    ['被困在人类身体里是什么感觉？', 'What’s it like being in a human body?'],
    ['果蝇的脚也能尝味道吗？', 'Can fruit flies taste with their feet?'],
    ['能量不够时，你会变成什么样？', 'What happens when you run low on energy?'],
    ['一只复眼，看见的是一幅画面吗？', 'Does a compound eye see one picture?'],
  ]],
  ['pulse', [
    ['带我看看中央脑', 'Show me the central brain'],
    ['脑图上的一根线代表什么？', 'What does one line on the brain map mean?'],
    ['果蝇的六条腿怎么配合？', 'How does a fly coordinate six legs?'],
    ['你怎么用果蝇控制机器人？', 'How do you use a fly to control a robot?'],
  ]],
  ['spark', [
    ['来玩猜脑区，你先出题', 'Give me a brain-region riddle'],
    ['比较 L2 和 PFL2', 'Compare L2 and PFL2'],
    ['带我看看左视叶', 'Show me the left optic lobe'],
    ['在脑图里找找 L1 细胞', 'Find L1 cells on the brain map'],
  ]],
  ['info', [
    ['最近有什么有趣的科学新闻？', 'Any interesting science news?'],
    ['今天深圳要带伞吗？', 'Will I need an umbrella in Shenzhen today?'],
    ['上海明天天气怎么样？', 'What’s the forecast for Shanghai tomorrow?'],
    ['脑机赛车也是你研究的？', 'Did you develop brain-controlled racing?'],
    ['你的意念能控制阿刚和阿城吗？', 'Can your mind control A-Gang and A-Cheng?'],
    ['你最近好奇什么？', 'What are you curious about lately?'],
  ]],
];

export const starterTranslations = Object.fromEntries(topics.flatMap(([, pairs]) => pairs));
const storageKey = 'pip.starters.recent';
let recent = [];
try {
  const saved = JSON.parse(sessionStorage.getItem(storageKey));
  if (Array.isArray(saved)) recent = saved.slice(-6);
} catch { /* A private kiosk can still rotate suggestions in memory. */ }

const pick = items => items[Math.floor(Math.random() * items.length)];
export function drawStarterPair() {
  const groups = topics.map(([icon, pairs]) => ({icon, labels:pairs.map(([zh]) => zh).filter(zh => !recent.includes(zh))}))
    .filter(group => group.labels.length);
  const first = pick(groups);
  const pair = [first, pick(groups.filter(group => group !== first))]
    .map(({icon, labels}) => ({icon, text:pick(labels)}));
  recent = [...recent, ...pair.map(({text}) => text)].slice(-6);
  try { sessionStorage.setItem(storageKey, JSON.stringify(recent)); } catch { /* Memory is sufficient. */ }
  return pair;
}
