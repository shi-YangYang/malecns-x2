// Offline GGUF completion for X. Never start an HTTP server or download/build a binding.
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';
const [binding, modelPath] = process.argv.slice(2);
const {getLlama,LlamaChatSession} = await import(pathToFileURL(binding));
const llama = await getLlama({build:'never',skipDownload:true,progressLogs:false,logLevel:'disabled'});
const model = await llama.loadModel({modelPath,gpuLayers:0});
const context = await model.createContext({contextSize:6144,sequences:1});
const seq=context.getSequence();
const send=v=>process.stdout.write(JSON.stringify(v)+'\n');
send({ready:true});
for await(const line of createInterface({input:process.stdin,crlfDelay:Infinity})){
  let session;
  try {
    const {system,visitor}=JSON.parse(line);
    await seq.clearHistory();
    const autonomous=visitor.task==='free_plan'||visitor.task==='free_narration';
    session=new LlamaChatSession({contextSequence:seq,systemPrompt:system,autoDisposeSequence:false});
    // Match the cloud writer: keep context as user data, never invent an earlier reply from X.
    const contextual=visitor.region || visitor.observation || visitor.conversation?.summary ||
      visitor.conversation?.recent?.length || visitor.recent_questions?.length || visitor.free_chat;
    const input=autonomous || contextual ? JSON.stringify(visitor) : visitor.question;
    const words=await session.prompt(input,{temperature:0,topP:.85,
      customStopTriggers:['\n观众','\n用户','\nX 上一句','\n点点上一句','\nUser:','\nAssistant:'],
      signal:AbortSignal.timeout(60000),repeatPenalty:{lastTokens:64,penalty:1.12}});
    const text=words.replace(/<think>[\s\S]*?<\/think>/gi,'').trim();
    if (!text) throw new Error();
    send({text});
  } catch {send({error:'local_completion_failed'});}
  finally{session?.dispose({disposeSequence:false});}
}
await llama.dispose();
