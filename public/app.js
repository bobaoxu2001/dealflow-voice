'use strict';
const $ = id => document.getElementById(id);
const make = (tag, text='', cls='') => {
  const el=document.createElement(tag); el.textContent=text; el.className=cls; return el;
};
const icon = key => '<svg aria-hidden="true"><use href="#i-'+key+'"/></svg>';
const money = n => '$'+n.toLocaleString('en-US');
const logos={
  atlas:'<path fill="#326a53" d="M2 20 12 3l4 7-6 10z"/><path fill="#83b391" d="m12 20 5-8 5 8z"/>',
  beacon:'<path fill="#6964c5" d="M4 5a10 10 0 0 1 15 0L11.5 18z"/><circle cx="11.5" cy="19" r="3" fill="#9c94f4"/>',
  cedar:'<path fill="#bd692e" d="m12 1-8 11h16zm0 9L2 21h20z"/>'
};
let token='', checkpoint, data, model, busy=false, muted=true, speaking=false, utterance, mic, draftTimer;
const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition;
const synth=window.speechSynthesis;
const status = msg => { $('state').textContent=msg; };
const note = msg => { $('notice').textContent=msg; };
const current = () => data.deals.find(d=>d.id===data.selected);
const whatIf = {atlas:'What if legal clears?',beacon:'What if budget clears?',cedar:'What if pilot timing clears?'};
const correction = {atlas:'call legal on Friday',beacon:'call finance tomorrow',cedar:'schedule the pilot next week'};
const intro = 'Which deal is slipping?';
const evidence = 'Show me the evidence';
function suggest(text, label=text, cls=''){
  const el=make('button',label,cls);
  el.onclick=()=>send(text); $('ideas').append(el);
}
function prompts(d) {
  $('ideas').replaceChildren();
  const hold='Put '+d.name+' on hold';
  const next='Set the next step for '+d.name+' to '+correction[d.id];
  const action=d.stage==='On Hold' ? 'Move '+d.name+' to negotiation' : hold;
  if (data.pending) {
    suggest(data.pending.phrase, data.pending.phrase, 'confirm');
    if(data.pending.field==='stage') suggest('Actually, set the next step to '+correction[d.id], 'Actually, '+correction[d.id]);
    suggest('Cancel');
  } else if(data.intent==='confirm') {
    suggest('Read back my next step');suggest('What stage is '+d.name+' in?');
  } else if(data.scenario){
    suggest(action);suggest("What's left?");suggest("Compare deals");
  } else if(!data.turns.length){
    suggest(intro);suggest('Compare deals');suggest(whatIf[d.id]);
  } else if(data.intent==='priority' || data.intent==='summary'){
    suggest(evidence);suggest(whatIf[d.id]);suggest(action);
  } else {
    suggest(whatIf[d.id]);suggest(action);suggest(next,'Set a next step');
  }
}
function record(d) {
  $('tabs').replaceChildren();
  data.deals.forEach(item=>{
    const button=make('button');
    button.innerHTML='<svg aria-hidden="true" viewBox="0 0 24 24">'+logos[item.id]+'</svg>';
    button.append(item.name);
    button.setAttribute('aria-pressed',item.id===d.id);
    button.onclick=()=>send('Tell me about '+item.name);
    $('tabs').append(button);
  });
  const score=data.scenario?.score??d.score;
  document.documentElement.style.setProperty('--risk',score>=70?'#c45432':score>=40?'#ad700e':'#377958');
  $('stage').textContent=d.stage;
  $('value').textContent=money(d.amount);
  $('riskLabel').textContent=data.scenario?'What-if risk':'Risk score';
  $('points').textContent=score;
  $('scenario').textContent=data.scenario?'What-if · '+d.score+' → '+score+' · Unsaved':d.signals.length+' sources';
  $('scenario').classList.toggle('hypo',!!data.scenario);
  $('meter').replaceChildren();
  for(let i=0;i<50;i++) $('meter').append(make('i','',i*2<score?'lit':i*2<d.score?'faded':''));
  $('signals').replaceChildren();
  for (const signal of d.signals){
    const info=make('details');
    const line=make('summary',signal.title);
    line.append(make('em',signal.source),make('b','+'+signal.points));
    info.append(line, make('p', signal.detail));
    if(data.scenario?.removed===signal.title) info.className='removed';
    $('signals').append(info);
  }
  const change=$('update'), title=make('div','','row'), detail=make('p');
  const last=[...data.events].reverse().find(e=>['saved','restored'].includes(e.kind));
  change.className='';
  if (data.pending){
    const p=data.pending;
    change.className='draft';
    title.append(make('span','Pending · '+p.field.replace('_',' '),'eyebrow'),make('small','Not saved'));
    detail.append(make('del',p.before),' → ',p.after);
  } else {
    const committed=data.intent==='confirm';
    change.className=committed?'saved':'';
    title.append(make('span',committed?'Saved · v'+d.version:'Next step','eyebrow'));
    if(last?.kind==='saved' && last.detail.includes(d.name)){
      const undo=make('button','Undo change'); undo.onclick=()=>send('Undo that');title.append(undo);
    }else title.append(make('small',committed?'Next step':'CRM v'+d.version));
    detail.textContent=d.next_step;
  }
  change.replaceChildren(title,detail);
}
function render(state){
  data=state;
  const d=current(),welcome=!data.turns.length;
  $('summary').textContent=data.deals.length+' open deals  ·  '+money(data.deals.reduce((sum,i)=>sum+i.amount,0))+' in pipeline';
  $('count').textContent=data.events.length-1;
  $('question').parentNode.classList.toggle('welcome',welcome);
  $('question').textContent=welcome?'Your voice assistant':data.intent==='interrupt'?'Interrupted':'“'+data.turns.at(-1).user+'”';
  $('reply').textContent=welcome?'What needs your attention today?':data.reply;
  prompts(d); record(d);
  clearTimeout(draftTimer);
  if(data.pending) draftTimer=setTimeout(async()=>{
    if(!busy && data.pending)try{render(await request('snapshot'))}catch{note('Session expired. Use Reset to restart.')}
  },91000);
}
async function request(path,method='POST',text) {
  const options={method,headers:{'Content-Type':'application/json'}};
  if(token) options.headers.Authorization='Bearer '+token;
  if(path!=='session') options.body=JSON.stringify({text,checkpoint});
  const res=await fetch('/api/'+path,options);
  if(!res.ok)throw new Error(res.status===429?'Too many turns. Try again in a minute.':res.status===404?'Session expired. Select Reset.':'Could not reach DealFlow. Retry or reset.');
  const result=await res.json();
  checkpoint=result.checkpoint; delete result.checkpoint; return result;
}
function silence(){
  speaking=false; utterance=null; synth?.cancel(); $('stop').hidden=true;
}
function voiceEnabled(on){
  muted=!on; $('sound').setAttribute('aria-pressed',on);
  $('sound').innerHTML=icon(on?'vol':'mute');
  $('sound').title=on?'Mute replies':'Read replies aloud';
}
function read(text) {
  if(!synth || muted || !text)return;
  silence();
  const u=utterance=new SpeechSynthesisUtterance(text);
  u.lang='en-US'; u.rate=1.01;
  const voice=synth.getVoices().find(v=>/Samantha|Google US English|Ava.*Natural/.test(v.name));
  if(voice)u.voice=voice;
  u.onend=u.onerror=e=>{
    if(u!==utterance)return;
    speaking=false; $('stop').hidden=true;status('Ready');
    if(e.error)note('Speech output unavailable. Replies are shown here.');
  };
  speaking=true;status('Speaking');$('stop').hidden=false;synth.speak(u);
}
function abortMic(){
  const old=mic;mic=null;old?.abort();$('mic').classList.remove('listening');
}
async function interrupt(){
  const playing=speaking;
  silence(); status('Ready');
  if(playing && data.pending) render(await request('interrupt'));
}
function fail(err){note(err.message);status('Try again')}
async function send(text){
  if(!text?.trim() || !token || busy)return;
  busy=true; note(''); abortMic();
  try {
    await interrupt();status('Checking CRM');
    const result=await request('turn','POST',text.trim());
    $('message').value=''; render(result); status('Ready'); read(result.reply);
  }catch(err){fail(err)}finally{busy=false}
}
async function start(){
  if(busy)return;
  busy=true;silence();abortMic();note('');status('Connecting');
  try{
    if(token)await request('session','DELETE').catch(()=>{});
    token='';$('message').value='';
    const result=await request('session');token=result.token;model=result.model;
    $('phone').hidden=!result.number;
    if(result.number){$('phone').href='tel:'+result.number;$('phone').textContent='Call '+result.number}
    render(result);status('Ready');
  }catch(e){fail(e);$('reply').textContent='Select Reset to reconnect.'}finally{busy=false}
}
$('reset').onclick=start;
$('composer').onsubmit=e=>{e.preventDefault();send($('message').value)};
$('sound').onclick=async()=>{
  if(!synth)return note('Speech output is unavailable in this browser.');
  voiceEnabled(muted);
  if(muted){silence();status('Ready')}else if(data && !mic)read(data.reply);
};
$('stop').onclick=()=>interrupt().catch(fail);
$('mic').onclick=async()=>{
  if(!Recognition)return note('Speech recognition needs a supported browser such as Chrome. You can type instead.');
  if(mic){mic.stop();return}
  if(!token || busy)return;
  try{
    await interrupt();voiceEnabled(true);
    const rec=mic=new Recognition();
    rec.lang='en-US';rec.interimResults=true;rec.continuous=false;
    rec.onresult=event=>{
      if(mic!==rec)return;
      const r=event.results[event.resultIndex],words=r[0].transcript;
      $('message').value=words;
      if(r.isFinal){
        if(/^[12][.!?]?$/.test(words.trim())){note('Say the full confirmation phrase or select the button.');return}
        send(words);
      }
    };
    rec.onerror=event=>{
      if(mic===rec)note(event.error==='not-allowed'?'Microphone blocked. Allow access or type a question.':'No speech received. Try again or type a question.');
    };
    rec.onend=()=>{if(mic===rec){mic=null;$('mic').classList.remove('listening');status('Ready')}};
    note('Listening in English. Use fictional details only.');status('Listening');$('mic').classList.add('listening');rec.start();
  }catch(err){abortMic(); fail(err)}
};
function popup(title){
  $('dialogTitle').textContent=title;$('content').replaceChildren();$('drawer').showModal();$('drawer').scrollTop=0;
  return $('content');
}
$('close').onclick=()=>$('drawer').close();
$('history').onclick=()=>{
  const out=popup('Session activity');
  if(!data)return;
  out.append(make('h3','CRM events'));
  for(const event of [...data.events].reverse()){
    const item=make('div','','entry');
    item.append(make('div',event.kind,'eyebrow'),make('p',event.detail));out.append(item);
  }
  out.append(make('h3','Recent conversation'));
  if(!data.turns.length)out.append(make('p','Try asking which deal is slipping.'));
  for(const t of [...data.turns].reverse()){
    const item=make('div','','entry');item.append(make('p','You · '+t.user),make('p',t.agent));out.append(item);
  }
};
$('mode').onclick=$('about').onclick=()=>{
  const out=popup('How it works');
  const section=(h,p)=>out.append(make('h3',h),make('p',p));
  section('Try the sales brief','Tap the mic for one English question or select a prompt. Open each risk signal to check the evidence. Your browser may send audio to its speech service. Use sample details only.');
  section('Rehearse a change','Ask “What if legal clears?” to remove one signal temporarily. Risk is the sum of review points, not a probability. Simulations never change the saved deal.');
  section('Approve one field','Say “Put Atlas on hold,” then “Confirm Atlas.” A draft expires in 90 seconds. Interrupt its readback to discard it. Say “Undo that” and confirm to reverse the last save.');
  section('Browser and phone','This browser demo uses Web Speech. A configured Twilio number uses ConversationRelay. Both use the same '+(model||'local')+' query model and approval rules. Each call or tab starts with a separate sample CRM.');
  section('Privacy','No customer data is needed. A session includes up to 20 recent turns. The hosted demo keeps signed state in this tab for up to one hour of inactivity. Reset starts fresh.');
};
// A line for each phase of a voice pulse. Motion reflects UI state, never mic samples.
const canvas=$('wave'),ctx=canvas.getContext('2d');
const reduced=matchMedia('(prefers-reduced-motion: reduce)');
let then=0;
function wave(ms){
  if(!reduced.matches)requestAnimationFrame(wave);
  if(ms && ms-then<42)return;
  then=ms;
  const w=canvas.clientWidth,h=canvas.clientHeight,scale=Math.min(devicePixelRatio,2);
  if(canvas.width!==Math.round(w*scale)||canvas.height!==Math.round(h*scale)){
    canvas.width=Math.round(w*scale);canvas.height=Math.round(h*scale);
  }
  ctx.setTransform(scale,0,0,scale,0,0);ctx.clearRect(0,0,w,h);
  const active=!!mic||speaking, t=ms*(active?.0036:.00067), pi=Math.PI;
  const glow=ctx.createRadialGradient(w*.52,h*.50,0,w*.52,h*.50,h*.53);
  glow.addColorStop(0,'#b3ff4c11');glow.addColorStop(1,'#d0fc8200');
  ctx.fillStyle=glow;ctx.fillRect(0,0,w,h);
  for(let n=0;n<48;n++){
    const r=n/47, a=r*2-1;
    ctx.beginPath();
    for(let x=0;x<=w+2;x+=2){
      const u=x/w, shape=Math.pow(Math.sin(pi*Math.min(u,1)),1.6);
      const b=(u-.5)*pi, offset=.12*Math.sin(t+2*a);
      const envelope=shape*(.58+.21*Math.cos(4*b+1.5*r+t)+.16*Math.cos(7*b-1.2*r-t));
      const signal=.68*Math.sin(5.1*b-1.7*a+offset+.63*Math.sin(t))+.33*Math.sin(8.8*b+a+1.6*t);
      const y=h*(.50+.42*envelope*signal+.08*a*shape+.015*Math.sin(14*u+t+a*1.3));
      x?ctx.lineTo(x,y):ctx.moveTo(x,y);
    }
    ctx.strokeStyle='rgba('+Math.round(104+111*r)+','+Math.round(208+47*r)+','+Math.round(185-76*r)+','+(.24+.57*Math.pow(Math.abs(a),6))+')';
    ctx.lineWidth=n===47||!n?1.45:.8;ctx.stroke();
  }
}
new ResizeObserver(()=>{if(reduced.matches)wave(0)}).observe(canvas);
wave(0);start();
