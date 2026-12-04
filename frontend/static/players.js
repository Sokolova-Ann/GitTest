(function(root){
function source(raw){
 const s=String(raw||'').trim(); if(!s) throw Error('Укажите ссылку на видео');
 if(/^\/media\/[\w./-]+\.(mp4|webm|ogg)$/i.test(s)&&!s.includes('..')) return {kind:'local',url:s};
 const u=new URL(s); if(!['https:','http:'].includes(u.protocol)||u.username||u.password) throw Error('Недопустимая ссылка');
 const h=u.hostname.toLowerCase();
 if(['rutube.ru','www.rutube.ru'].includes(h)){
  const m=u.pathname.match(/^\/(?:video(?:\/private)?|shorts|play\/embed)\/([a-f0-9]{32})\/?$/i); if(!m)throw Error('Нужна ссылка на конкретное видео RUTUBE');
  const out=new URL('https://rutube.ru/play/embed/'+m[1]+'/'); if(u.searchParams.has('p'))out.searchParams.set('p',u.searchParams.get('p')); return {kind:'rutube',url:out.href};
 }
 if(['youtube.com','www.youtube.com','m.youtube.com','youtu.be','www.youtube-nocookie.com'].includes(h)){
  const id=h==='youtu.be'?u.pathname.slice(1):u.pathname==='/watch'?u.searchParams.get('v'):u.pathname.match(/^\/(?:embed|shorts)\/([^/]+)\/?$/)?.[1];
  if(!/^[\w-]{11}$/.test(id||''))throw Error('Нужна ссылка на конкретное видео YouTube'); return {kind:'youtube',id,url:'https://www.youtube.com/embed/'+id};
 }
 return {kind:'mp4',url:u.href};
}
function youtubeAPI(){if(window.YT?.Player)return Promise.resolve(window.YT); if(!youtubeAPI.promise)youtubeAPI.promise=new Promise((resolve,reject)=>{const s=document.createElement('script');s.src='https://www.youtube.com/iframe_api';window.onYouTubeIframeAPIReady=()=>resolve(window.YT);s.onerror=reject;document.head.append(s);setTimeout(()=>reject(Error('YouTube API недоступен')),15000);});return youtubeAPI.promise;}
function create(container,src,change,error){
 let current=0,playing=false,ready=false,dead=false,quiet=0,pending=null,cleanup=()=>{},command=()=>{},ad=false;
 const report=()=>{if(ready&&!dead&&!ad&&Date.now()>quiet)change(playing,current);};
 function updateTime(t){if(!Number.isFinite(t)||t<0)return;const jump=Math.abs(t-current)>3;current=t;if(jump)report();}
 const apply=(p,b)=>{pending=[Math.max(0,Number(p)||0),!!b];if(!ready||ad)return;quiet=Date.now()+1800;command(...pending);pending=null;};
 const loaded=()=>{ready=true;if(pending)apply(...pending);};
 if(src.kind==='mp4'||src.kind==='local'){
  const v=document.createElement('video');v.controls=true;v.playsInline=true;v.preload='metadata';v.src=src.url;container.append(v);
  command=(p,b)=>{if(Math.abs(v.currentTime-p)>1)v.currentTime=p;if(b)v.play().catch(()=>error('Нажмите Play для начала просмотра'));else v.pause();};
  v.addEventListener('loadedmetadata',loaded);v.addEventListener('timeupdate',()=>{current=v.currentTime;});for(const e of ['play','pause','seeked'])v.addEventListener(e,()=>{current=v.currentTime;playing=!v.paused;report();});v.addEventListener('error',()=>error('Видео недоступно: проверьте прямую ссылку.'));cleanup=()=>{v.pause();v.remove();};
 }else if(src.kind==='rutube'){
  const f=document.createElement('iframe');f.src=src.url;f.allow='autoplay; fullscreen; encrypted-media; clipboard-write';f.allowFullscreen=true;f.title='RUTUBE';container.append(f);
  const send=(type,data={})=>f.contentWindow?.postMessage(JSON.stringify({type,data}),'https://rutube.ru');
  command=(p,b)=>{if(Math.abs(current-p)>1)send('player:setCurrentTime',{time:p});send(b?'player:play':'player:pause');};
  const listener=e=>{if(e.origin!=='https://rutube.ru'||e.source!==f.contentWindow)return;let m;try{m=typeof e.data==='string'?JSON.parse(e.data):e.data;}catch{return;}const d=m?.data||{};switch(m?.type){case 'player:ready':loaded();break;case 'player:currentTime':if(!ad)updateTime(d.time);break;case 'player:changeState':if(!ad&&['playing','paused','stopped'].includes(d.state)){playing=d.state==='playing';report();}break;case 'player:rollState':ad=d.state==='play';if(!ad&&pending)apply(...pending);break;case 'player:error':error('RUTUBE: видео недоступно или запрещено встраивание');break;}};
  window.addEventListener('message',listener);cleanup=()=>{window.removeEventListener('message',listener);f.remove();};
 }else{
  const f=document.createElement('iframe');f.src=src.url+'?enablejsapi=1&origin='+encodeURIComponent(location.origin);f.allow='autoplay; fullscreen; encrypted-media';f.allowFullscreen=true;f.title='YouTube';container.append(f);let yt,timer;
  youtubeAPI().then(YT=>{if(dead)return;yt=new YT.Player(f,{events:{onReady:()=>{loaded();timer=setInterval(()=>{if(!dead)updateTime(yt.getCurrentTime());},500);},onStateChange:e=>{if([0,1,2].includes(e.data)){playing=e.data===1;current=yt.getCurrentTime()||0;report();}},onError:()=>error('YouTube: видео недоступно или запрещено встраивание')}});}).catch(()=>{if(!dead)error('YouTube API недоступен');});
  command=(p,b)=>{if(Math.abs(current-p)>1)yt.seekTo(p,true);if(b)yt.playVideo();else yt.pauseVideo();};cleanup=()=>{clearInterval(timer);yt?.destroy();f.remove();};
 }
 const timeout=setTimeout(()=>{if(!ready&&!dead)error('Плеер ещё не готов. Проверьте доступность видео и сеть.');},20000);
 return {apply, get currentTime(){return current;},get paused(){return !playing;},get ready(){return ready&&!ad;},remove(){dead=true;clearTimeout(timeout);cleanup();}};
}
root.CinemaPlayers={source,create};if(typeof module!=='undefined')module.exports={source};
})(typeof window==='undefined'?globalThis:window);
