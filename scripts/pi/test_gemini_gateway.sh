#!/usr/bin/env bash
# Run on the VPS as the Pi user. The model only sees synthetic data.
# This calls Pi's provider library directly. No agent session or tools are executed.
# Pass model IDs as arguments. Defaults to all three models, sequentially.
set -euo pipefail
if (( $# == 0 )); then set -- gemini-auto gemini-helium gemini-neon; fi
cd "$HOME/.pi/agent/install/releases/$(cat "$HOME/.pi/agent/install/current-version")/node_modules/@earendil-works/pi-ai"
if ! curl --max-time 5 -fsS http://127.0.0.1:8000/health >/dev/null; then
    echo "Gateway unavailable. No model requests sent. Check gemini-fastapi.service." >&2
    exit 1
fi
sudo python3 -c '
import json
with open("/etc/gemini-fastapi/config.yaml") as config:
    data = json.load(config)
if not data["gemini"]["clients"][0].get("cookies"):
    raise SystemExit("Guest configuration. Sign in before testing.")
print(data["server"]["api_key"])
' |
node --input-type=module -e '
import assert from "node:assert/strict";
import {stream} from "./dist/api/openai-completions.js";
import fs from "node:fs";
const apiKey = fs.readFileSync(0,"utf8").trim();
if (!apiKey) process.exit(1);
const model = {
  id: "", provider: "gemini-web", api: "openai-completions",
  baseUrl: "http://127.0.0.1:8000/v1", reasoning: false, input: ["text"],
  contextWindow: 131072, maxTokens: 4096,
  cost: {input:0, output:0, cacheRead:0, cacheWrite:0},
  compat: {supportsDeveloperRole:false, supportsStore:false}
};
const tool = (name, keys) => ({
  name, description: name+" a file",
  parameters: {
    type:"object", properties:Object.fromEntries(keys.map(k=>[k,{type:"string"}])),
    required:keys, additionalProperties:false
  }
});
const baseHeaders = {Authorization:"Bearer "+apiKey};
const catalog = await fetch(model.baseUrl+"/models",{headers:baseHeaders,signal:AbortSignal.timeout(10000)});
assert.ok(catalog.ok, "Model catalog HTTP "+catalog.status);
const available = new Set((await catalog.json()).data.map(m=>m.id));
const newText = "<title>Công ty &amp; Co</title>";
const system = {role:"system",timestamp:Date.now(),content:"You are a coding assistant. Call the host tools.",
  toolsAdded:[tool("read",["path"]),tool("edit",["path","oldText","newText"])]};
const sessionKey="pi:"+crypto.randomUUID();
async function step(context, name, args, kind) {
  const id = crypto.randomUUID();
  const start = Date.now();
  const signal = AbortSignal.timeout(165000);
  const label = model.id+" "+kind+" pi-smoke:"+id;
  console.log(new Date().toISOString(),label,"started");
  try {
    const response = await stream(model,context,{
      apiKey, onPayload:p=>({...p,prompt_cache_key:sessionKey}), headers:{"X-Pi-Smoke":id}, signal, maxRetries:0
    }).result();
    if(response.stopReason!==(name ? "toolUse" : "stop")) {
      const msg = response.errorMessage || "";
      const code = msg.match(/\b(?:400|401|403|404|422|429|500|502|503|504)\b/)?.[0];
      throw new Error(signal.aborted ? "client deadline" :
        "stop="+response.stopReason+" "+(code ? "HTTP "+code : "")+
        (/quota|rate limit/i.test(msg) ? " quota or rate limit" : ""));
    }
    const calls = response.content.filter(x=>x.type==="toolCall");
    if (!name) {
      assert.equal(calls.length,0);
      const answer=response.content.filter(x=>x.type==="text").map(x=>x.text).join("");
      assert.equal(answer,args,"gateway must unwrap answer");
      console.log(label,"PASS",Date.now()-start,"ms");
      return;
    }
    assert.equal(calls.length,1,"expected exactly one call");
    const [call] = calls;
    assert.equal(call.name,name,"unexpected tool");
    assert.ok(call.id,"missing ID");
    assert.deepEqual(call.arguments,args,"argument mismatch");
    assert.ok(response.usage.totalTokens>0,"missing usage");
    context.messages.push(response);
    console.log(label,"PASS",Date.now()-start,"ms");
    return call.id;
  } catch(e) {
    process.exitCode=1;
    console.error(label,"FAIL",Date.now()-start,"ms",e.message.slice(0,120));
  }
}
for (const id of process.argv.slice(1)) {
  if (!available.has(id)) {
    console.error(id,"not in signed-in catalog");
    process.exitCode=1;
    continue;
  }
  model.id=id;
  const path="views/"+crypto.randomUUID()+".xml";
  const oldText="<title>"+crypto.randomUUID()+"</title>";
  const user = content=>({role:"user",timestamp:Date.now(),content});
  const edit="Replace the complete title line with exactly this literal XML line including the entity: "+newText;
  const context={messages:[system,user("Read "+path+" first. Then edit it. "+edit)]};
  const toolCallId=await step(context,"read",{path},"read");
  if (toolCallId) {
    context.messages.push({role:"toolResult",toolCallId,toolName:"read",isError:false,timestamp:Date.now(),
      content:[{type:"text",text:"<root>\n"+oldText+"\n</root>"}]});
    const editId=await step(context,"edit",{path,oldText,newText},"edit-after-read");
    if (editId && editId!==toolCallId) {
      context.messages.push({role:"toolResult",toolCallId:editId,toolName:"edit",isError:false,timestamp:Date.now(),
        content:[{type:"text",text:"Edit succeeded."}]});
      const expected="XML title updated.";
      context.messages.push(user("Done. No more calls. Set answer to this exact JSON string value including punctuation: "+JSON.stringify(expected)));
      await step(context,null,expected,"answer");
    }
    if (editId===toolCallId) {
      console.error(id,"FAIL reused tool call ID");
      process.exitCode=1;
    }
  } else {
    const standalone={messages:[system,user("Call edit directly on "+path+". Current title line: "+oldText+"\n"+edit)]};
    await step(standalone,"edit",{path,oldText,newText},"edit-only");
  }
}
' -- "$@"
