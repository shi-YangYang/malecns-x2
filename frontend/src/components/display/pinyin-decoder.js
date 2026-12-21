// A spelling can lead to several words. Keep a few cheap paths at each input
// offset rather than greedily committing the longest prefix. No input leaves the browser.
import {syllables} from '../../vendor/pinyin-syllables.js';

const words = new Map();
let maxSpelling=1, loading=null;
function add(key,word,cost) {
  if(!words.has(key))words.set(key,[]);
  const list=words.get(key), known=list.find(x=>x.word===word);
  if(known)known.cost=Math.min(known.cost,cost);else list.push({word,cost});
  maxSpelling=Math.max(maxSpelling,key.length);
}
// Seed common and exhibit-specific vocabulary even while the general dictionary is loading.
const exhibit={
  nihao:'你好', qingwen:'请问', xiexie:'谢谢', diandian:'点点', guoying:'果蝇', naotu:'脑图',
  agang:'阿刚', acheng:'阿城', naojisaiche:'脑机赛车', shenmililiang:'神秘力量', yinian:'意念', waixing:'外星',
  danao:'大脑', shenjing:'神经', shenjingyuan:'神经元', xibao:'细胞', shiye:'视叶', chujiao:'触角',
  fuyan:'复眼', jiqiren:'机器人', qianjin:'前进', daotui:'倒退', houtui:'后退', zuozhuan:'左转',
  youzhuan:'右转', xiangyouzhuan:'向右转', xiangzuozhuan:'向左转', jitiaotui:'几条腿', zhuanxiang:'转向', jitiao:'几条', yixia:'一下',
};
for(const [key,word] of Object.entries(exhibit))add(key,word,780);
export function loadPinyin() {
  return loading ||= import('../../vendor/pinyin-lexicon.js').then(({lexicon})=>{
    for(const row of lexicon.split('\n')) {
      const parts=row.split(' ');
      for(let i=1;i<parts.length;i+=2)add(parts[0],parts[i],Number(parts[i+1]));
    }
    for(const list of words.values())list.sort((a,b)=>a.cost-b.cost);
  }).catch(error=>{loading=null;throw error;});
}
const alternatives=4;
function keep(paths,text,cost) {
  if(paths.length===alternatives && paths.at(-1).cost<=cost)return;
  const same=paths.findIndex(v=>v.text===text);
  if(same>=0) {if(paths[same].cost<=cost)return;paths.splice(same,1);}
  const k=paths.findIndex(v=>v.cost>cost);paths.splice(k<0?paths.length:k,0,{text,cost});
  if(paths.length>alternatives)paths.pop();
}
export function candidates(raw) {
  if(!raw)return [];
  const n=raw.length, at=Array.from({length:n+1},()=>[]), prefixes=[];
  at[0].push({text:'',cost:0});
  let deepest=0;
  for(let i=0;i<n;i++) {
    if(!at[i].length)continue;
    if(raw[i]==="'") {
      for(const p of at[i])keep(at[i+1],p.text,p.cost);
      deepest=Math.max(deepest,i+1);continue;
    }
    for(let end=i+1;end<=Math.min(n,i+Math.max(maxSpelling,6));end++) {
      const k=raw.slice(i,end);if(k.endsWith("'"))break;
      const entries=words.get(k);
      if(!entries && !Object.hasOwn(syllables,k))continue;
      const chars=syllables[k] || '';
      const choices=entries || Array.from(chars.slice(0,alternatives),(word,j)=>({word,cost:1400+j*25}));
      if(i===0)prefixes.push([end,entries,chars]);
      for(const p of at[i])for(let j=0;j<Math.min(alternatives,choices.length);j++){
        const v=choices[j];keep(at[end],p.text+v.word,p.cost+v.cost);
      }
      deepest=Math.max(deepest,end);
    }
  }
  const result=[], seen=new Set();
  const push=(word,length)=>{const id=length+':'+word;if(word && !seen.has(id)){seen.add(id);result.push([word,length]);}};
  for(const p of at[deepest])push(p.text,deepest);
  // Keep partial choices too: selecting a different first word leaves the tail editable.
  for(const [len,entries,chars] of prefixes.reverse()){
    if(entries)for(const item of entries)push(item.word,len);
    for(const ch of chars)push(ch,len);
  }
  return result;
}
