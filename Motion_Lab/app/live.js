'use strict';
let selected='A',feeds={},latestPacket=null,ended=false,busy=false,sessionKey='',dual=false;
const cache={A:[],B:[]};
function header(q){
  dual=!!q.receivers.B;
  $('live').innerHTML='<div class="recordbar"><b id="run"></b><small id="destination"></small><button id="finish">Stop recording</button></div><div class="feeds"></div><div class="pairinfo" id="paired"></div>';
  const cards=$('live').querySelector('.feeds');
  for(const id of Object.keys(q.receivers)){
    const card=document.createElement('article');
    card.innerHTML='<div class="feedhead"><strong>Receiver '+id+'</strong><small id="port'+id+'"></small>'+
    (dual?'<button id="sel'+id+'">Inspect '+id+'</button>':'')+'</div>'+
    (dual?'<div class="series" id="series'+id+'"><small>Paired epoch</small><small>X</small><small>Y</small><small>Z</small>'+
    ['Raw (m)','Filtered (m)','Velocity (m/s)'].map((s,i)=>'<small>'+s+'</small>'+[0,1,2].map(j=>'<span id="cell'+id+i+j+'">—</span>').join('')).join('')+'</div><small class="health" id="sum'+id+'"></small>':'')+
    '<small class="health" id="health'+id+'"></small>';
    cards.append(card);
    if(dual)$('sel'+id).onclick=()=>{selected=id;renderLive()};
  }
  $('finish').onclick=async()=>{
    if(busy||!confirm('Stop recording and close all files for this session?'))return;
    busy=true;
    try{
      const res=await fetch('/stop',{method:'POST',headers:{'X-Session':q.token}});
      if(!res.ok)throw Error();
      ended=true;
      $('finish').disabled=true;
      $('finish').textContent='Stop requested';
      clearLive('Stopping · Check the console for the file audit');
    }catch{alert('Could not stop from the browser. Press S in the recording console.')}
    finally{busy=false}
  };
}
function clearLive(message){
  offline=true;latestPacket=null;
  if($('paired')){
    put('run',ended?'Stop requested':'Recording status unavailable');put('paired',message);
    document.querySelectorAll('.series span, .health, [id^=port]').forEach(e=>e.textContent='—');
  }
  put('state',ended?'Stopping':'Disconnected');$('state').className='status warn';
  put('info',message);draw()
}
function renderLive(){
  if(!latestPacket)return;
  const q=latestPacket,feed=feeds[selected];
  data=cache[selected];age=feed.age;
  put('destination',(q.udp?'UDP 127.0.0.1 · '+q.udp:'Offline test')+'  /  '+q.errors+' send errors');
  put('run',(q.udp?'Session ':'Offline verification ')+q.session);
  for(const [id,f] of Object.entries(feeds)){
    const r=q.latest?.[id];
    put('port'+id,[f.port,f.message,f.age==null?'':fmt(f.age,1)+' s ago'].filter(Boolean).join('  ·  '));
    put('health'+id,'UBX packets   ·   RAWX '+f.rawx+'   ·   SFRBX '+f.sfrbx);
    if(dual){
      $('sel'+id).setAttribute('aria-pressed',String(id===selected));
      ['rawxyz','xyz','vxyz'].forEach((k,i)=>[0,1,2].forEach(j=>put('cell'+id+i+j,fmt(r?.[k]?.[j],i===2?3:4))));
      put('sum'+id,r?r.mode+'   ·   '+r.kf+'   ·   Ground speed '+fmt(r.speed,3)+' m/s':'Awaiting a current pair');
    }
  }
  const pair=q.latest?.A;
  const good=pair&&Object.values(q.latest).every(r=>r.pos_valid&&r.vel_valid);
  put('paired',(dual?'A + B   /   ':'')+(pair?'GPS week '+week(pair.t)+'   ·   iTOW '+pair.t%604800000+' ms'+(good?'':'   ·   Incomplete solution'):'No current '+(dual?'pair':'epoch'))+
    '   ·   '+q.pairs+(dual?' paired   ·   '+q.pending+' pending   ·   '+q.dropped+' unmatched':' epochs'));
  $('paired').className='pairinfo'+(good?'':' wait');
  put('info','Receiver '+selected+'  /  Individual observations'+(dual?'  ·  Charts follow the selected receiver, including unpaired epochs.':''));
  put('logging','UBX + CSV  ·  '+q.session+'_'+selected);
  const old=age==null||age>2.5;
  put('state',old?'Waiting for data':'Receiving '+selected);
  $('state').className='status'+(old?' warn':'');
  labels();draw()
}
async function updateLive(){
  if(ended)return;
  try{
    const query=new URLSearchParams(Object.entries(cache).map(([k,v])=>[k,v.at(-1)?.t||0]));
    const res=await fetch('/data?'+query,{cache:'no-store',signal:AbortSignal.timeout(2200)});
    if(!res.ok)throw Error();
    const q=await res.json();
    if(ended)return;
    if(sessionKey&&sessionKey!==q.session){location.reload();return}
    if(!sessionKey)header(q);
    sessionKey=q.session;mode=q.profile;feeds=q.receivers;latestPacket=q;offline=false;
    for(const [id,f] of Object.entries(feeds))cache[id]=cache[id].concat(f.rows).slice(-3600);
    renderLive();
  }catch(e){if(!ended){console.warn(e);clearLive('Check the Motion Lab console. Last plots are historical.')}}
  finally{if(!ended)setTimeout(updateLive,300)}
}
updateLive();
