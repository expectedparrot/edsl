"""Operator-only side panel; all trace content is inserted as literal text."""

DEBUG_PANEL = r"""
<style>
body.debug-layout{max-width:none;margin:0;padding:0}#debug-experiment{max-width:720px;margin:48px auto;padding:0 22px}body.debug-open #debug-experiment{margin-left:auto;margin-right:calc(min(46vw,620px) + 28px);max-width:min(720px,calc(54vw - 70px))}#llm-debug{position:fixed;right:0;top:0;bottom:0;width:min(46vw,620px);box-sizing:border-box;background:#fff;border-left:1px solid #d4dfe4;box-shadow:-8px 0 25px #192b380c;z-index:90;padding:22px;overflow:auto;font-size:14px;line-height:1.45;color:#192b38}#llm-debug[hidden]{display:none}#llm-debug header{display:flex;align-items:center;justify-content:space-between;padding-bottom:12px;gap:12px}#llm-debug h2{margin:0;font-size:21px}#llm-debug h3{font-size:15px;margin:18px 0 8px}#llm-debug p{margin:8px 0}#llm-debug .debug-note{color:#596d78;font-size:12px}#llm-debug button,#debug-toggle{font-size:13px;padding:7px 11px;border-radius:5px}#llm-debug .debug-secondary{background:#edf2f4;color:#192b38}#llm-debug select{font:12px ui-monospace,monospace;line-height:1.7;min-height:125px;margin:8px 0;padding:4px;border-color:#ccd8df}#llm-debug option{padding:6px}#llm-debug pre{font:12px/1.6 ui-monospace,monospace;white-space:pre-wrap;overflow-wrap:anywhere;background:#f3f6f7;border:1px solid #dce5e8;border-radius:7px;padding:12px;max-height:330px;overflow:auto;color:#213944}#llm-debug details{margin:12px 0}#llm-debug summary{cursor:pointer;font-weight:600}#llm-debug .debug-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}#llm-debug .debug-meta{background:#edf5f3;border-radius:7px;padding:12px;overflow-wrap:anywhere}#debug-toggle{position:fixed;right:18px;top:16px;z-index:89;box-shadow:0 2px 10px #0002}#debug-error{color:#a22727}#debug-exit{margin-top:18px}#debug-detail{min-height:180px}#llm-debug .trace-status{font-weight:650}#llm-debug input{margin-right:5px}@media(max-width:900px){body.debug-open #debug-experiment,#debug-experiment{max-width:720px;margin:70px auto 30px;padding:0 18px}#llm-debug{width:min(100vw,620px);box-shadow:-15px 0 60px #0003}}@media(max-width:520px){#llm-debug{padding:16px}#llm-debug h2{font-size:19px}}
</style>
<button id="debug-toggle" type="button" aria-controls="llm-debug" aria-expanded="true">LLM debug</button>
<aside id="llm-debug" aria-label="LLM debug panel">
<header><h2>LLM calls</h2><button id="debug-hide" class="debug-secondary" type="button">Hide panel</button></header>
<p class="debug-note">Experimenter view · includes sealed AI choices. Prompts and returned responses; no hidden model reasoning.</p>
<div class="debug-actions"><label><input type="checkbox" id="debug-follow" checked>Follow latest</label><span id="debug-count" class="debug-note" role="status">Loading calls…</span></div>
<select id="debug-calls" size="5" aria-label="LLM calls"></select>
<div class="debug-actions"><button id="debug-prev" type="button" class="debug-secondary">Newer</button><button id="debug-next" type="button" class="debug-secondary">Older</button><span id="debug-page" class="debug-note"></span></div>
<p id="debug-error" role="alert"></p><section id="debug-detail" aria-live="polite"></section>
<button id="debug-exit" class="debug-secondary" type="button">Exit debug mode</button>
</aside>
<script>
(()=>{
const pane=document.querySelector('#llm-debug'),list=document.querySelector('#debug-calls'),detail=document.querySelector('#debug-detail'),follow=document.querySelector('#debug-follow'),toggle=document.querySelector('#debug-toggle');
let selected=null,offset=0,total=0,detailKey='',listKey='',loading=false;
document.body.classList.add('debug-layout','debug-open');
function el(tag,text,parent){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(parent)parent.append(n);return n;}
function visibility(open){pane.hidden=!open;document.body.classList.toggle('debug-open',open);toggle.setAttribute('aria-expanded',String(open));}
document.querySelector('#debug-hide').onclick=()=>visibility(false);toggle.onclick=()=>visibility(pane.hidden);
async function get(path){const r=await fetch(path);if(!r.ok)throw new Error(r.status===401?'Debug access expired. Reopen the experimenter debug link.':'Could not load the call trace.');return r.json();}
function block(label,value,open=false){if(value===undefined||value===null)return;const d=el('details',undefined,detail);d.open=open;el('summary',label,d);el('pre',typeof value==='string'?value:JSON.stringify(value,null,2),d);}
async function show(){
 if(!selected){detail.replaceChildren();el('p','No LLM calls recorded yet. New calls will appear here as the experiment runs.',detail);return;}
 const requested=selected,d=await get('/api/debug/calls/'+encodeURIComponent(selected));if(requested!==selected)return;
 const key=JSON.stringify(d);if(key===detailKey)return;detailKey=key;detail.replaceChildren();
 el('h3',d.step+' · '+d.participant,detail);const meta=el('div',undefined,detail);meta.className='debug-meta';
 el('div',(d.model||'Unknown model')+(d.service?' · '+d.service:''),meta);
 el('div',d.question+' · attempt '+d.attempt_number,meta);
 el('p','Call: '+d.status+' · Work item: '+(d.execution_status||'unknown'),meta).className='trace-status';
 el('div',new Date(d.started_at).toLocaleString()+(d.duration_ms!==null?' · '+(d.duration_ms/1000).toFixed(2)+' s':''),meta).className='debug-note';
 if(d.source==='saved_results')el('p','Imported from saved Results. Earlier internal retries and per-call timing were not captured.',detail).className='debug-note';
 if(d.source==='attempt')el('p','This earlier attempt has no saved prompt/response trace. Missing evidence cannot be reconstructed.',detail).className='debug-note';
 if(d.execution_error)el('p','Execution: '+d.execution_error,detail);
 block('System prompt',d.request?.system_prompt,true);block('User prompt',d.request?.user_prompt,true);
 block('Decoded answer',d.decoded_answers,true);block('Provider response',d.response,true);block('Error',d.error,true);
 block('Model parameters',d.model_parameters);block('Request details',d.request);
 if(d.status==='running')el('p','Waiting for the model response…',detail);
}
async function refresh(){
 if(loading)return;loading=true;
 try{const data=await get('/api/debug/calls?offset='+offset+'&limit=50');total=data.total;
 document.querySelector('#debug-count').textContent=total+' recorded '+(total===1?'entry':'entries');
 document.querySelector('#debug-page').textContent=total?((offset+1)+'–'+Math.min(offset+50,total)+' of '+total):'0 calls';
 document.querySelector('#debug-prev').disabled=offset===0;document.querySelector('#debug-next').disabled=offset+50>=total;
 if(follow.checked&&data.calls.length)selected=data.calls[0].id;
 if(!selected||!data.calls.some(c=>c.id===selected))selected=data.calls[0]?.id||null;
 const key=JSON.stringify(data.calls);if(key!==listKey){listKey=key;list.replaceChildren();let groups=new Map();for(const c of data.calls){let group=groups.get(c.step);if(!group){group=el('optgroup',undefined,list);group.label=c.step;groups.set(c.step,group);}const o=el('option',c.participant+' · '+c.question+' · '+c.status,group);o.value=c.id;}}list.value=selected||'';
 await show();document.querySelector('#debug-error').textContent='';
 }catch(e){document.querySelector('#debug-error').textContent=e.message;}finally{loading=false;}
}
list.onchange=()=>{selected=list.value;follow.checked=false;detailKey='';show().catch(e=>document.querySelector('#debug-error').textContent=e.message);};
follow.onchange=()=>{if(follow.checked)offset=0;refresh();};
document.querySelector('#debug-prev').onclick=()=>{offset=Math.max(0,offset-50);selected=null;follow.checked=false;refresh();};
document.querySelector('#debug-next').onclick=()=>{offset+=50;selected=null;follow.checked=false;refresh();};
document.querySelector('#debug-exit').onclick=async()=>{await fetch('/api/debug/logout',{method:'POST',headers:{'X-EDSL-Submit':'1'}});location.reload();};
refresh();setInterval(()=>{if(!pane.hidden)refresh();},1500);
})();
</script>
"""


def with_debug_panel(html):
    # Wrap only layout; the existing participant form and state API are unchanged.
    return html.replace("<body>", '<body><div id="debug-experiment">', 1).replace(
        "</body>", "</div>" + DEBUG_PANEL + "</body>", 1
    )
