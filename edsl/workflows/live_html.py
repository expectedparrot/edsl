"""Small, dependency-free browser renderer for live workflow work items."""

PARTICIPANT_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>EDSL experiment</title>
<style>
:root{font-family:system-ui,sans-serif;color:#192b38;background:#f3f6f7;line-height:1.6}
body{max-width:720px;margin:48px auto;padding:0 22px}header{border-bottom:1px solid #d7e0e4;padding-bottom:20px}
.eyebrow{color:#486d73;font-size:13px;letter-spacing:.1em;text-transform:uppercase}h1{font-size:30px;line-height:1.2}
main{background:white;border:1px solid #d7e0e4;border-radius:12px;padding:28px;margin-top:24px}
fieldset{border:0;padding:0;margin:24px 0;min-width:0}legend{font-weight:600;white-space:pre-wrap;margin-bottom:12px;max-width:100%;box-sizing:border-box;overflow-wrap:anywhere}
input[type=number],textarea,select{box-sizing:border-box;width:100%;padding:12px;border:1px solid #80949e;border-radius:6px;font:inherit}
textarea{min-height:110px}.option{display:block;padding:8px 0}input[type=radio],input[type=checkbox]{margin-right:10px}
button{background:#125b60;color:white;border:0;border-radius:6px;padding:12px 24px;font:inherit;cursor:pointer}
button:disabled{opacity:.5;cursor:wait}#error{color:#a22727;white-space:pre-wrap}#connection{color:#5e6c73;font-size:14px}
#timeout-notice{border-left:3px solid #986e26;background:#fff8eb;padding:10px 14px;margin-top:16px;font-size:14px}#timeout-notice p{margin:3px 0}
.hint{font-size:14px;color:#596d78}.question-instructions{margin:0 0 12px;font-size:14px}.question-instructions summary{cursor:pointer;color:#125b60}.question-instructions p{white-space:pre-wrap;max-height:260px;overflow:auto;margin:8px 0;font-weight:400;overflow-wrap:anywhere}#identity{color:#596d78}
.round-result{padding:4px 0 24px}.round-result h2{font-size:24px;margin:0 0 20px}.payoff-summary{border-left:4px solid #125b60;background:#edf5f3;border-radius:0 10px 10px 0;padding:20px 24px}.payoff-label{margin:0;color:#486d73;font-size:15px}.payoff-amount{margin:4px 0;line-height:1.2;display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}.payoff-amount strong{font-size:52px;letter-spacing:-.03em}.payoff-amount span{font-size:20px;color:#486d73}.result-note{font-size:14px;color:#596d78;margin:12px 0 0}.acknowledgement{margin:0 0 24px;white-space:pre-wrap}form.ack-form{margin:0}form.ack-form button{min-width:160px}
.outcome{padding-bottom:20px}.outcome .round-label{display:inline-block;background:#edf5f3;color:#125b60;padding:4px 10px;border-radius:5px;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:.06em}.outcome h2{font-size:30px;line-height:1.2;margin:14px 0 22px;letter-spacing:-.025em}.outcome-players{display:grid;grid-template-columns:1fr 1fr;gap:14px}.outcome-player{border:1px solid #d3dfe1;border-radius:10px;padding:18px;background:#f7f9fa}.outcome-player:first-child{background:#edf5f3;border-color:#b6d2cd}.outcome-player .player-label{margin:0;color:#596d78;font-size:13px}.outcome-player h3{font-size:25px;margin:4px 0 16px;line-height:1.3;overflow-wrap:anywhere}.earned{border-top:1px solid #cddcdd;padding-top:12px;display:flex;gap:6px;align-items:baseline;flex-wrap:wrap}.earned strong{font-size:27px;line-height:1.2}.earned span{font-size:14px;color:#596d78}.outcome-explanation{font-size:16px;margin:20px 0 22px}.outcome-matrix{width:100%;border-collapse:separate;border-spacing:0;table-layout:fixed;font-size:14px}.outcome-matrix caption{text-align:left;font-weight:650;margin-bottom:10px}.outcome-matrix th,.outcome-matrix td{text-align:center;padding:12px 8px;border-bottom:1px solid #d7e0e4}.outcome-matrix th{font-size:12px;color:#596d78;font-weight:600}.outcome-matrix th[scope=row]{text-align:left}.outcome-matrix td{color:#839197}.outcome-matrix .realized{background:#125b60;color:white;border-radius:8px;border-color:#125b60;font-weight:700}.realized span{display:block;font-size:10px;letter-spacing:.03em;font-weight:500;text-transform:uppercase}.outcome-key{font-size:12px;color:#596d78;margin:8px 0 0}@media(max-width:520px){.outcome h2{font-size:25px}.outcome-players{gap:10px}.outcome-player{padding:14px 12px}.outcome-player h3{font-size:22px}.outcome-matrix th,.outcome-matrix td{padding:10px 5px}}
#observation{border-bottom:1px solid #d7e0e4;margin-bottom:20px;padding-bottom:16px}
#observation-text{white-space:pre-wrap;font-size:14px}#observation-tables{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(240px,100%),1fr));gap:14px;margin-top:12px}.observation-table{overflow:auto;max-height:250px;overscroll-behavior:contain}.observation-table table{width:100%;border-collapse:collapse;font-size:13px;line-height:1.4}.observation-table caption{text-align:left;font-weight:650;padding:0 0 6px}.observation-table th,.observation-table td{text-align:left;padding:5px 7px;border-bottom:1px solid #d7e0e4;white-space:pre-wrap;overflow-wrap:anywhere}.observation-table thead th{background:#f3f6f7;position:sticky;top:0;overflow-wrap:normal;word-break:normal}.observation-table td:last-child{font-variant-numeric:tabular-nums}#observation h2{font-size:20px;margin-top:0}#observation-updates{white-space:pre-wrap;padding:10px 12px;border-left:3px solid #125b60;background:#edf5f3;font-weight:600;font-size:14px}.new-observation-row{background:#edf5f3}
.matrix-wrap{overflow-x:auto;max-width:100%;overscroll-behavior-x:contain}.matrix{width:100%;border-collapse:collapse;font-size:14px}
.matrix th,.matrix td{border-bottom:1px solid #d7e0e4;padding:10px;text-align:center}
.matrix th:first-child{text-align:left;font-weight:400;position:sticky;left:0;background:white;z-index:1}.matrix thead th{background:#f3f6f7}
.matrix label{display:block;padding:8px;cursor:pointer}.matrix input{margin:0}
.payoff-wrap{overflow-x:auto;margin:12px 0 20px}.payoff{width:100%;border-collapse:collapse;text-align:center;font-size:16px}.payoff caption{text-align:left;font-size:14px;color:#486d73;padding:0 0 10px}.payoff th,.payoff td{border:1px solid #c8d8d9;padding:15px 10px}.payoff th{background:#edf5f3;font-size:14px}.payoff td{font-size:21px}.payoff .your-payoff{font-weight:750;color:#125b60}.payoff th[scope=row]{text-align:left}.payoff-help{font-size:14px;color:#486d73}.original-question{margin:14px 0;color:#596d78;font-size:13px}.original-question summary{cursor:pointer}.original-question p{white-space:pre-wrap}@media(max-width:520px){body{margin:24px auto;padding:0 12px}main{padding:18px}.payoff th,.payoff td{padding:12px 6px}.payoff td{font-size:19px}}
.scoreboard{margin-top:22px}.scorebar{display:grid;grid-template-columns:1fr 1fr;gap:12px}.scorebox{background:#fff;border:1px solid #d7e0e4;border-radius:9px;padding:14px 18px}.scorebox:first-child{background:#edf5f3;border-color:#bdd7d2}.scorebox span{display:block;color:#486d73;font-size:13px}.scorebox strong{font-size:29px;line-height:1.3}.scorebox small{font-size:13px;color:#596d78;margin-left:7px}.score-caption{font-size:12px;color:#596d78;margin:8px 0 12px}.game-history{background:#fff;border:1px solid #d7e0e4;border-radius:8px;padding:12px 16px;font-size:14px}.game-history summary{cursor:pointer;font-weight:600}.history-scroll{max-height:280px;overflow:auto;overscroll-behavior:contain;overflow-wrap:anywhere;padding:0 8px 0 0;margin-top:12px}.history-entry{border-bottom:1px solid #dce5e8;padding:12px 0}.history-entry:first-child{padding-top:0}.history-entry:last-child{border:0}.history-entry h3{font-size:14px;margin:0 0 6px}.history-entry p{font-size:13px;color:#596d78;white-space:pre-wrap;margin:6px 0}.history-entry .history-scores{font-weight:600;color:#192b38}.original-question p{max-height:240px;overflow:auto;overscroll-behavior:contain;overflow-wrap:anywhere;padding-right:6px}
.game-guide-button{background:transparent;color:#125b60;border:1px solid #9bbabc;padding:8px 12px;font-size:14px;margin-top:14px}.game-guide{max-width:620px;width:calc(100% - 32px);max-height:85vh;overflow:auto;border:1px solid #c8d8d9;border-radius:14px;padding:28px;color:#192b38}.game-guide::backdrop{background:#192b3870}.game-guide h2{margin-top:0;font-size:26px}.game-guide p{font-size:16px;line-height:1.6}.turn-status{margin:18px 0 0;padding:12px 16px;border-radius:8px;background:#e4f0ee;color:#125b60;font-size:15px;font-weight:650}.commitment{border:1px solid #a7ccc5;border-radius:10px;background:#edf5f3;padding:18px;margin-bottom:22px;overflow-wrap:anywhere}.commitment h2{font-size:22px;margin:0 0 10px}.commitment p{font-size:14px;margin:8px 0;color:#486d73}.commitment blockquote{white-space:pre-wrap;margin:10px 0 0;padding:12px 16px;border-left:3px solid #125b60;background:white;max-height:240px;overflow:auto}.commitment .message-label{font-weight:650;color:#192b38}
.table-layout{max-width:1100px}.table-layout #content{display:grid;grid-template-columns:minmax(0,1fr) minmax(250px,310px);column-gap:24px;align-items:start}.table-layout #observation{grid-column:1;grid-row:1}.table-layout #content>form{grid-column:2;grid-row:1;position:sticky;top:16px;margin-top:0}.table-layout #content>form fieldset:first-of-type{margin-top:0}#observation-more{grid-column:1/-1;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(240px,100%),1fr));gap:8px 16px;margin-top:16px}#observation-more:empty{display:none}.observation-details{font-size:13px;min-width:0}.observation-details summary{cursor:pointer;border-bottom:1px solid #d7e0e4;padding:7px 0;font-weight:600}.observation-details .observation-table{margin-top:8px}.table-layout #content>.game-history{grid-column:1/-1;margin-top:16px}@media(max-width:760px){.table-layout #content{display:block}.table-layout #content>form{position:static}.table-layout #observation{margin-bottom:14px}#observation-more{display:block}.observation-details{margin-top:7px}}
</style></head><body>
<header><div class="eyebrow">Research session</div><h1 id="title">Your experiment</h1><div id="identity"></div></header>
<button id="guide-button" class="game-guide-button" type="button" hidden>Game guide</button>
<dialog id="game-guide" class="game-guide" aria-labelledby="guide-title"><h2 id="guide-title">Before you play</h2><div id="guide-text"></div><button id="guide-close" type="button">Start playing</button></dialog>
<div id="turn-status" class="turn-status" role="status" hidden></div>
<section id="game-progress" class="scoreboard" aria-label="Running score and game history" hidden></section>
<section id="timeout-notice" role="status" aria-label="Time limit record" hidden></section>
<main><div id="content" aria-live="polite">Connecting…</div><p id="error" role="alert"></p></main>
<p id="connection" role="status"></p>
<script>
const content=document.querySelector('#content'),error=document.querySelector('#error');
let displayed=null,busy=false,observationId=null,generation=0,dueAt=null,serverOffset=0,releasing=false;
let progressKey=null;
let timeoutKey=null;
const observedTableRows=new Map(),observationNotices=new Map(),newRowStarts=new Map();
let guideKey=null,guideSeen=false;
const guideDialog=document.querySelector('#game-guide'),guideButton=document.querySelector('#guide-button');
function closeGuide(){guideSeen=true;try{localStorage.setItem(guideKey,'seen');}catch(e){}guideDialog.close();document.querySelector('#guide-close').textContent='Back to game';}
document.querySelector('#guide-close').onclick=closeGuide;
guideDialog.addEventListener('cancel',event=>{event.preventDefault();closeGuide();});
guideButton.onclick=()=>guideDialog.showModal();
function renderExperience(data){
  const guide=data.game_guide,experience=data.game_experience,status=document.querySelector('#turn-status');
  guideButton.hidden=!guide;status.hidden=!experience;
  if(experience)status.textContent='Round '+experience.round+' of '+experience.total_rounds+' · '+experience.role+' · '+experience.status;
  if(guide&&guideKey!=='edsl-game-guide:'+guide.key){
    guideKey='edsl-game-guide:'+guide.key;const text=document.querySelector('#guide-text');text.replaceChildren();
    node('p','You are '+guide.role+'. Your partner is '+guide.partner+'.',text);
    for(const line of guide.introduction)node('p',line,text);
    try{guideSeen=localStorage.getItem(guideKey)==='seen';}catch(e){guideSeen=false;}
    if(!guideSeen&&data.status==='running')guideDialog.showModal();
    document.querySelector('#guide-close').textContent=guideSeen?'Back to game':'Start playing';
  }
}
function commitmentCard(value){
  if(!value)return;
  const panel=node('section',undefined,content);panel.className='commitment';panel.setAttribute('aria-label',value.own?'Saved choice and message':'Incoming choice and message');
  node('h2',(value.own?'You committed to ':'Player 1 committed to ')+value.choice,panel);
  node('p',value.own?'Your choice is saved and cannot be changed.':'Player 1 cannot revise this choice.',panel);
  node('p',value.own?'Your saved message':'Message from Player 1',panel).className='message-label';
  node('blockquote',value.message.trim()?value.message:'No message sent',panel);
  node('p','Participant message — it does not change the game rules.',panel);
}
function updateClock(){
  const clock=document.querySelector('#deadline');
  if(!clock||dueAt===null)return;
  const remaining=Math.max(0,dueAt-(Date.now()+serverOffset));
  clock.textContent=remaining>0?(releasing?'Next task in: ':'Time remaining: ')+Math.ceil(remaining/1000)+' seconds.':(releasing?'Opening the next task…':'Time is up. Waiting for the next task…');
  const button=content.querySelector('button[type=submit]');
  if(button)button.disabled=busy||remaining===0;
}
function node(tag,text,parent){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(parent)parent.append(n);return n;}
function questionText(q){return q.display_text??q.question_text;}
function updateObservation(observation){
  document.querySelector('#observation-text').textContent=observation.prose??observation.text;
  const root=document.querySelector('#observation-tables'),more=document.querySelector('#observation-more'),tables=observation.tables??[],key=JSON.stringify(tables);
  if(root.dataset.value===key)return;
  root.dataset.value=key;
  const positions=new Map([...root.querySelectorAll('.observation-table'),...more.querySelectorAll('.observation-table')].map(n=>[n.dataset.name,{top:n.scrollTop,left:n.scrollLeft,focused:n===document.activeElement,open:n.parentElement.tagName==='DETAILS'?n.parentElement.open:null}]));
  root.replaceChildren();more.replaceChildren();
  for(const data of tables){
    if(data.announce_new_rows){
      const previous=observedTableRows.get(data.name),prefix=previous&&previous.length<=data.rows.length&&previous.every((row,i)=>JSON.stringify(row)===JSON.stringify(data.rows[i]));
      if(prefix&&data.rows.length>previous.length){
        newRowStarts.set(data.name,previous.length);
        observationNotices.set(data.name,data.rows.slice(previous.length).map(row=>data.title+': '+row.map((value,i)=>data.columns[i]+': '+value).join('; ')).join('\n'));
      }else if(!prefix){
        newRowStarts.delete(data.name);
        if(data.rows.length){const row=data.rows[data.rows.length-1];observationNotices.set(data.name,'Latest recorded in '+data.title+': '+row.map((value,i)=>data.columns[i]+': '+value).join('; '));}
        else observationNotices.delete(data.name);
      }
      observedTableRows.set(data.name,data.rows);
    }
    let parent=root;if(data.collapsed){parent=node('details',undefined,more);parent.className='observation-details';parent.open=positions.get(data.name)?.open??false;node('summary',data.title+' ('+data.rows.length+')',parent);}
    const wrap=node('div',undefined,parent);wrap.className='observation-table';wrap.dataset.name=data.name;wrap.tabIndex=0;wrap.setAttribute('role','region');wrap.setAttribute('aria-label',data.title);
    const table=node('table',undefined,wrap);node('caption',data.title,table);
    if(data.rows.length){const head=node('tr',undefined,node('thead',undefined,table));
    for(const column of data.columns)node('th',column,head).scope='col';}
    const body=node('tbody',undefined,table);
    if(!data.rows.length){const cell=node('td',data.empty_text,node('tr',undefined,body));cell.colSpan=data.columns.length;cell.className='hint';}
    for(const [index,row] of data.rows.entries()){const tr=node('tr',undefined,body);if(data.announce_new_rows&&index>=(newRowStarts.get(data.name)??Infinity))tr.className='new-observation-row';for(const value of row)node('td',value,tr);}
    const position=positions.get(data.name);if(position){wrap.scrollTop=position.top;wrap.scrollLeft=position.left;if(position.focused)wrap.focus({preventScroll:true});}
  }
  const updates=document.querySelector('#observation-updates');
  updates.textContent=tables.filter(t=>t.announce_new_rows).map(t=>observationNotices.get(t.name)).filter(Boolean).join('\n');updates.hidden=!updates.textContent;
}
function questionHeading(q,field,presentation){
  if(!presentation){node('legend',questionText(q),field);return;}
  node('legend',presentation.label,field);
  const details=node('details',undefined,field);details.className='question-instructions';details.open=!presentation.collapsed;
  node('summary',presentation.details_title,details);node('p',questionText(q),details);
}
function historyBox(parent,label){
  const details=node('details',undefined,parent);details.className='game-history';node('summary',label,details);
  const scroll=node('div',undefined,details);scroll.className='history-scroll';scroll.tabIndex=0;scroll.setAttribute('role','region');scroll.setAttribute('aria-label','Game history');return {details,scroll};
}
function renderProgress(p){
  const root=document.querySelector('#game-progress');
  if(!p){root.hidden=true;progressKey=null;return;}
  root.hidden=false;const key=JSON.stringify(p);if(progressKey===key)return;progressKey=key;
  const wasOpen=root.querySelector('details')?.open||false,scrollTop=root.querySelector('.history-scroll')?.scrollTop||0;
  root.replaceChildren();const bar=node('div',undefined,root);bar.className='scorebar';
  for(const [label,total,cls] of [['Your total',p.own_total,'own-total'],[p.peer_label+' total',p.peer_total,'peer-total']]){
    const box=node('div',undefined,bar);box.className='scorebox';node('span',label,box);node('strong',String(total),box).className=cls;node('small','points',box);
  }
  node('p',p.rounds.length+' completed '+(p.rounds.length===1?'round':'rounds'),root).className='score-caption';
  const {details,scroll}=historyBox(root,'Game history ('+p.rounds.length+' '+(p.rounds.length===1?'round':'rounds')+')');details.open=wasOpen;
  if(!p.rounds.length)node('p','Completed rounds will appear here.',scroll);
  for(const r of p.rounds){const entry=node('article',undefined,scroll);entry.className='history-entry';node('h3',r.label,entry);node('p','You: '+r.own_choice+' · '+r.own_payoff+' points\n'+p.peer_label+': '+r.peer_choice+' · '+r.peer_payoff+' points',entry).className='history-scores';node('p',r.feedback,entry);}
  scroll.scrollTop=scrollTop;
}
function renderRecall(entries){
  const {scroll}=historyBox(content,'Previous decisions and feedback');
  for(const r of entries){const entry=node('article',undefined,scroll);entry.className='history-entry';node('p',r.question_text,entry);if(r.question_options)node('p','Displayed options: '+JSON.stringify(r.question_options),entry);node('p',(r.response_source==='timeout'?'Automatic timeout answer: ':'Your answer: ')+(typeof r.answer==='string'?r.answer:JSON.stringify(r.answer)),entry);}
}
function acknowledgement(q,form,presentation){
  if(presentation){const field=node('fieldset',undefined,form);questionHeading(q,field,presentation);return;}
  // Format only the already-authorized, rendered feedback. No outcome is
  // inferred from a score and no additional participant data is requested.
  const match=questionText(q).match(/^Round (\d+) results\. Your payoff is (-?\d+(?:\.\d+)?) tokens\.$/);
  if(!match){const field=node('fieldset',undefined,form);field.className='acknowledgement';node('legend',questionText(q),field);return;}
  const section=node('section',undefined,form);section.className='round-result';
  const heading=node('h2','Round '+match[1]+' complete',section);heading.id='result-heading';section.setAttribute('aria-labelledby',heading.id);
  const summary=node('div',undefined,section);summary.className='payoff-summary';
  node('p','Your payoff',summary).className='payoff-label';
  const amount=node('p',undefined,summary);amount.className='payoff-amount';
  node('strong',match[2],amount);node('span',Number(match[2])===1?'token':'tokens',amount);
  node('p','Recorded for this round.',summary).className='result-note';
}
function outcomeFeedback(p,form){
  const section=node('section',undefined,form);section.className='outcome';section.setAttribute('aria-label',p.round_label);
  node('div',p.round_label,section).className='round-label';
  node('h2',p.title,section);
  const players=node('div',undefined,section);players.className='outcome-players';
  for(const [label,choice,payoff] of [['You chose',p.own_choice,p.own_payoff],[p.peer_label+' chose',p.peer_choice,p.peer_payoff]]){
    const card=node('div',undefined,players);card.className='outcome-player';
    node('p',label,card).className='player-label';node('h3',choice,card);
    const earned=node('div',undefined,card);earned.className='earned';node('strong',String(payoff),earned);node('span',Number(payoff)===1?'token earned':'tokens earned',earned);
  }
  node('p',p.text,section).className='outcome-explanation';
  const table=node('table',undefined,section);table.className='outcome-matrix';node('caption','Where this round landed',table);
  const head=node('tr',undefined,node('thead',undefined,table));node('th','You ↓ / '+p.peer_label+' →',head).scope='col';
  for(const choice of p.columns)node('th',choice,head).scope='col';
  const body=node('tbody',undefined,table);
  p.rows.forEach((choice,r)=>{const row=node('tr',undefined,body);node('th',choice,row).scope='row';p.cells[r].forEach((pair,c)=>{const cell=node('td',pair[0]+' / '+pair[1],row);if(r===p.selected_row&&c===p.selected_column){cell.className='realized';cell.setAttribute('aria-label','This round: you '+pair[0]+', '+p.peer_label+' '+pair[1]);node('span','This round',cell)}})});
  node('p','Each cell: your tokens / '+p.peer_label+' tokens. Highlight = actual outcome.',section).className='outcome-key';
}
function payoffTable(q,field){
  const p=q.payoff_table;node('legend',p.title,field);
  node('p','Rows are your choice. Columns are '+p.column_label.toLowerCase()+"’s choice.",field).className='payoff-help';
  const wrap=node('div',undefined,field);wrap.className='payoff-wrap';
  const table=node('table',undefined,wrap);table.className='payoff';
  node('caption',p.caption,table);
  const head=node('thead',undefined,table),axis=node('tr',undefined,head);
  const own=node('th',p.row_label,axis);own.rowSpan=2;own.scope='col';
  const other=node('th',p.column_label,axis);other.colSpan=p.columns.length;other.scope='colgroup';
  const labels=node('tr',undefined,head);for(const label of p.columns)node('th',label,labels).scope='col';
  const body=node('tbody',undefined,table);
  p.rows.forEach((label,r)=>{const row=node('tr',undefined,body);node('th',label,row).scope='row';p.cells[r].forEach(pair=>{const cell=node('td',undefined,row);cell.append('(');node('span',String(pair[0]),cell).className='your-payoff';cell.append(', '+pair[1]+')')})});
  node('p','Each cell shows (your points, their points). Choose your action below.',field).className='payoff-help';
  if(p.feedback_disclosure)node('p','After both players choose, you’ll see both choices and both payoffs.',field).className='payoff-help';
  const details=node('details',undefined,field);details.className='original-question';node('summary','Full instructions',details);node('p',questionText(q),details);
}
async function api(path,options={}){
  const response=await fetch(path,{...options,headers:{'Content-Type':'application/json','X-EDSL-Submit':'1'}});
  const data=await response.json();
  if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:'Could not save your response.');
  return data;
}
function render(data){
  const summary=data.timeout_summary??{},notice=document.querySelector('#timeout-notice');
  const nextTimeoutKey=JSON.stringify(summary);
  if(timeoutKey!==nextTimeoutKey){
    timeoutKey=nextTimeoutKey;notice.replaceChildren();notice.hidden=!summary.answer&&!summary.skip;
    if(!notice.hidden){
      node('strong','Time limit record',notice);
      if(summary.answer)node('p','The experiment applied its default answer for '+summary.answer+' timed task'+(summary.answer===1?'':'s')+'. These were automatic defaults, not submitted choices.',notice);
      if(summary.skip)node('p',summary.skip+' timed task'+(summary.skip===1?' was':'s were')+' skipped without an answer when time expired.',notice);
    }
  }
  document.querySelector('#title').textContent=data.title;
  document.querySelector('#identity').textContent='Participant: '+data.participant;
  renderExperience(data);
  renderProgress(data.game_progress);
  const item=data.items[0];
  if(data.server_time)serverOffset=Date.parse(data.server_time)-Date.now();
  releasing=!item&&data.status==='running'&&!!data.next_release_at;
  dueAt=item?.deadline?Date.parse(item.deadline.due_at):releasing?Date.parse(data.next_release_at):null;
  const key=item?item.id:data.status+':waiting:'+(releasing?data.next_release_at:'')+JSON.stringify(data.game_experience??null);
  if(displayed===key){
    // Refresh only the information panel; inputs and focus remain untouched.
    if(item?.observation&&observationId!==item.observation.id){
      updateObservation(item.observation);
      observationId=item.observation.id;
    }
    updateClock();return;
  }
  displayed=key;content.replaceChildren();error.textContent='';
  document.body.classList.toggle('table-layout',!!(item?.observation?.tables?.length||item?.view_tables?.length));
  observationId=null;
  if(!item){
    if(releasing){
      node('h2','Waiting for the next period',content);
      const clock=node('p','',content);clock.id='deadline';clock.setAttribute('role','timer');
      node('p','This page will update when the scheduled period begins.',content);updateClock();return;
    }
    const messages={completed:['Thank you','Your participation is complete.'],paused:['Session paused','Please wait for the experimenter.'],attention:['Session needs attention','Your recorded responses are safe. Please wait for the experimenter.']};
    if(data.status==='running'&&data.game_experience?.waiting){
      node('h2',data.game_experience.status,content);node('p',data.game_experience.waiting,content);commitmentCard(data.game_experience.commitment);return;
    }
    const message=messages[data.status]||['Waiting for other participants','Your response has been recorded if you submitted one. This page will update automatically when your next task is ready.'];
    node('h2',message[0],content);node('p',message[1],content);return;
  }
  commitmentCard(data.game_experience?.commitment);
  if(item.observation||item.view_tables){
    const observation=item.observation??{title:'Information for this decision',text:'',tables:item.view_tables};
    const panel=node('section',undefined,content);panel.id='observation';
    node('h2',observation.title,panel);
    node('div',undefined,panel).id='observation-text';
    const updates=node('p',undefined,panel);updates.id='observation-updates';updates.setAttribute('role','status');updates.hidden=true;
    node('div',undefined,panel).id='observation-tables';
    node('section',undefined,content).id='observation-more';
    updateObservation(observation);
    observationId=item.observation?.id??null;
  }
  if(!data.game_progress&&item.participant_history?.length)renderRecall(item.participant_history);
  const form=node('form',undefined,content),readers={};
  const more=document.querySelector('#observation-more');if(more)form.after(more);
  // A single Continue option is an acknowledgement, still submitted only
  // after an explicit click through the ordinary durable answer endpoint.
  const ack=item.questions.length===1&&item.questions[0].question_type==='multiple_choice'&&item.questions[0].question_options?.length===1&&item.questions[0].question_options[0]==='Continue';
  if(ack)form.className='ack-form';
  if(item.deadline){
    const clock=node('p','',form);clock.id='deadline';clock.setAttribute('role','timer');
    node('p',item.deadline.on_expiry==='skip'?'Unsubmitted answers are skipped when time expires.':'The experiment’s stated default action applies when time expires.',form).className='hint';
  }
  for(const q of item.questions){
    if(ack){if(item.matrix_feedback)outcomeFeedback(item.matrix_feedback,form);else acknowledgement(q,form,item.question_presentation?.[q.question_name]);readers[q.question_name]=()=>q.question_options[0];continue;}
    const field=node('fieldset',undefined,form);if(q.payoff_table)payoffTable(q,field);else questionHeading(q,field,item.question_presentation?.[q.question_name]);
    const id='answer-'+q.question_name;
    if(q.question_type==='numerical'||q.question_type==='free_text'){
      const input=node(q.question_type==='numerical'?'input':'textarea',undefined,field);
      input.id=id;input.name=q.question_name;input.required=!(q.question_type==='free_text'&&item.optional_text_questions?.includes(q.question_name));input.setAttribute('aria-label',item.question_presentation?.[q.question_name]?.label??questionText(q));
      if(q.question_type==='numerical'){
        input.type='number';input.step='any';
        if(q.min_value!=null)input.min=q.min_value;if(q.max_value!=null)input.max=q.max_value;
        if(q.min_value!=null&&q.max_value!=null)node('p','Enter a number from '+q.min_value+' to '+q.max_value+'.',field).className='hint';
      }
      readers[q.question_name]=()=>q.question_type==='numerical'?Number(input.value):input.value;
    }else if(q.question_type==='rank'){
      const inputs=[];
      for(let rank=0;rank<q.num_selections;rank++){
        const label=node('label','Rank '+(rank+1),field);label.className='option';
        const select=node('select',undefined,label);select.required=true;select.name=q.question_name+'-'+rank;
        const placeholder=node('option','Choose an option',select);placeholder.value='';placeholder.disabled=true;placeholder.selected=true;
        for(const [i,value] of q.question_options.entries())node('option',String(value),select).value=i;
        inputs.push(select);
      }
      function validateRanks(){
        for(const input of inputs)input.setCustomValidity(input.value!==''&&inputs.filter(other=>other.value===input.value).length>1?'Rank each option at most once.':'');
      }
      for(const input of inputs)input.onchange=validateRanks;
      node('p','Rank 1 is your first choice. Use each option at most once.',field).className='hint';
      readers[q.question_name]=()=>inputs.map(input=>q.question_options[Number(input.value)]);
    }else if(q.question_type==='matrix'){
      const wrap=node('div',undefined,field);wrap.className='matrix-wrap';wrap.tabIndex=0;wrap.setAttribute('role','region');wrap.setAttribute('aria-label','Decision table; scroll horizontally for more options');
      const table=node('table',undefined,wrap);table.className='matrix';
      const head=node('tr',undefined,node('thead',undefined,table));node('th','Decision',head).scope='col';
      for(const value of q.question_options){
        const label=q.option_labels?.[value];node('th',String(value)+(label?' — '+label:''),head).scope='col';
      }
      const body=node('tbody',undefined,table),rows=[];
      for(const [r,item] of q.question_items.entries()){
        const row=node('tr',undefined,body);node('th',String(item),row).scope='row';const inputs=[];
        for(const [i,value] of q.question_options.entries()){
          const label=node('label',undefined,node('td',undefined,row));
          const input=node('input',undefined,label);input.type='radio';input.name=q.question_name+'-'+r;input.value=i;input.required=true;
          input.setAttribute('aria-label',String(item)+' — '+String(value));inputs.push(input);
        }
        rows.push(inputs);
      }
      readers[q.question_name]=()=>Object.fromEntries(q.question_items.map((item,r)=>[item,q.question_options[Number(rows[r].find(i=>i.checked).value)]]));
    }else if(q.question_type==='budget'){
      const inputs=[];
      const wholeNumbers=item.response_constraints?.[q.question_name]?.whole_numbers===true;
      for(const [i,target] of q.question_options.entries()){
        const label=node('label',String(target),field);label.className='option';
        const input=node('input',undefined,label);input.type='number';input.min=0;input.max=q.budget_sum;input.step=wholeNumbers?'1':'any';input.required=true;
        input.name=q.question_name+'-'+i;input.value=0;inputs.push(input);
      }
      const hint=node('p','',field);hint.className='hint';
      function updateBudget(){const total=inputs.reduce((s,i)=>s+Number(i.value),0);hint.textContent='Allocated '+total+' of '+q.budget_sum+'. '+(q.permissive?'Unused points are allowed.':'Allocate the full budget.')+(wholeNumbers?' Use whole numbers.':'');}
      for(const input of inputs)input.oninput=updateBudget;updateBudget();
      readers[q.question_name]=()=>Object.fromEntries(q.question_options.map((target,i)=>[target,Number(inputs[i].value)]));
    }else{
      const multiple=q.question_type==='checkbox',inputs=[];
      for(const [i,value] of q.question_options.entries()){
        const label=node('label',undefined,field);label.className='option';
        const input=node('input',undefined,label);input.type=multiple?'checkbox':'radio';input.name=q.question_name;input.value=i;input.required=!multiple;
        const optionLabel=q.option_labels?.[value];node('span',String(value)+(optionLabel?' — '+optionLabel:''),label);inputs.push(input);
      }
      readers[q.question_name]=()=>multiple?inputs.filter(i=>i.checked).map(i=>q.question_options[Number(i.value)]):q.question_options[Number(inputs.find(i=>i.checked).value)];
    }
  }
  const button=node('button',ack?'Continue':'Submit',form);button.type='submit';
  form.onsubmit=async event=>{
    event.preventDefault();if(busy||dueAt!==null&&Date.now()+serverOffset>=dueAt)return;busy=true;generation++;button.disabled=true;error.textContent='';
    try{const answers=Object.fromEntries(Object.entries(readers).map(([key,read])=>[key,read()]));
      render(await api('/api/items/'+encodeURIComponent(item.id)+'/submit',{method:'POST',body:JSON.stringify({answers,...(observationId?{observation_id:observationId}:{})})}));
    }catch(e){error.textContent=e.message;}finally{busy=false;button.disabled=false;updateClock();}
  };
  updateClock();
}
async function poll(){
  if(!busy){try{const started=generation,data=await api('/api/state');if(!busy&&started===generation)render(data);document.querySelector('#connection').textContent='';}
    catch(e){document.querySelector('#connection').textContent=e.message==='Invalid participant link.'?'Open the private participant link provided by the experimenter.':'Connection interrupted. Reconnecting…';}}
  setTimeout(poll,750);
}
setInterval(updateClock,250);poll();
</script></body></html>"""
