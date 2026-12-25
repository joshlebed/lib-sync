/* Hosted only. The page can read the hub cache. Only a deliberate sync contacts playlists. */
function spotifyPanel() {
  const dialog=$('spDialog'), list=$('spRows'), find=$('spSearch'), filter=$('spFilter');
  const action=$('spAction'), tabs=dialog.querySelector('.spTabs');
  const views={find:'To find',review:'Needs review',owned:'Already owned',lists:'Playlists'};
  let data, selectedIds, index, tab='find', busy=false, timer, epoch=0;
  const fullName=p=>p.parts.join(' / ');
  const date=t=>new Date(t*1000).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
  const linked=id=>selectedIds.has(id);
  const matches=text=>text.toLowerCase().includes(find.value.trim().toLowerCase());
  const sources=row=>Object.keys(row.sources).filter(linked);
  const incomplete=p=>p.error||!p.fetched||p.expires*1000<=Date.now();
  function warning(text=''){
    $('spAlert').textContent=text;
    $('spAlert').hidden=!text;
  }
  async function call(path, body){
    const response=await fetch('/spotify/'+path,body?{
      method:'POST',headers:{'Content-Type':'application/json','X-libsync':'1'},body:JSON.stringify(body)
    }:{cache:'no-store'});
    if(!response.headers.get('Content-Type')?.includes('application/json'))throw Error('Open the library on the private network.');
    const result=await response.json();
    if(!response.ok)throw Error(result.error||'Could not reach the library.');
    return result;
  }
  function summary(){
    const j=data.job, retry=data.retry*1000>Date.now(), connected=data.name&&!data.reauth;
    const included=data.lists.filter(p=>linked(p.id));
    const fresh=included.filter(p=>!incomplete(p)).length;
    $('spAccount').textContent=data.name||'';
    $('spDisconnect').hidden=!data.name;
    $('spDisconnect').disabled=busy;
    $('spReload').disabled=busy;
    action.hidden=false;
    action.disabled=busy||!!j.running||retry||!data.configured||!!(connected&&!included.length);
    const resume=j.message&&(!j.pilot||linked(j.pilot));
    action.textContent=!connected?(data.name?'Reconnect':'Connect Spotify'):
      j.running?'Syncing…':resume?(j.pilot?'Retry test':'Resume'):'Sync Spotify';
    let heading='Find music missing from your library';
    let detail='Read-only access to your playlists. Connecting does not start a sync.';
    if(connected){
      heading=fresh+' of '+included.length+' selected playlists cached';
      detail=j.id?('Last run '+date(j.started)+' · '+j.changed+' fetched · '+j.reused+' unchanged · '+j.blocked+' blocked'):
        'Try one playlist with Test, or sync the entire selection.';
      if(j.running){
        heading='Checking playlists · '+(j.checked+j.blocked)+' of '+j.total;
        detail='You can close this window. The hub will keep working.';
      }
    }
    $('spHeading').textContent=heading;
    $('spDetail').textContent=detail;
    warning([!data.configured?'Spotify needs a client ID on the hub.':'',data.notice,
      j.message,retry?'Retry after '+date(data.retry)+'.':'',
      connected&&!j.running&&j.id&&fresh<included.length?'Incomplete coverage. Check Playlists for stale or missing data.':''
    ].filter(Boolean).join(' '));
    if(retry&&!j.running)timer=setTimeout(()=>{if(dialog.open)render();},Math.min(60000,data.retry*1000-Date.now()+100));
  }
  function checkbox(label, ids){
    const box=node('input');
    box.type='checkbox';
    box.checked=ids.every(linked);
    box.indeterminate=!box.checked&&ids.some(linked);
    box.disabled=busy||data.job.running||!data.name;
    box.onchange=()=>{
      for(const id of ids)box.checked?selectedIds.add(id):selectedIds.delete(id);
      const top=list.scrollTop, position=[...list.querySelectorAll('input')].indexOf(box);
      render();
      list.scrollTop=top;
      list.querySelectorAll('input')[position]?.focus({preventScroll:true});
    };
    label.append(box);
  }
  function playlists(){
    const folders=new Map();
    for(const p of data.lists){
      const path=p.parts.slice(0,-1);
      for(let n=1;n<=path.length;n++){
        const key=JSON.stringify(path.slice(0,n));
        if(!folders.has(key))folders.set(key,[]);
        folders.get(key).push(p.id);
      }
    }
    const shown=new Set();
    for(const p of data.lists){
      if(!matches(fullName(p)))continue;
      for(let n=1;n<p.parts.length;n++){
        const path=p.parts.slice(0,n), key=JSON.stringify(path);
        if(shown.has(key))continue;
        shown.add(key);
        const label=node('label','spGroup');
        checkbox(label,folders.get(key));
        label.append(node('span','',path.join(' / ')+' · '+folders.get(key).length));
        list.append(label);
      }
      const line=node('div','spList'), label=node('label'), status=node('div');
      checkbox(label,[p.id]);
      const link=node('a','',p.parts.at(-1));
      link.href='https://open.spotify.com/playlist/'+p.id;
      link.target='_blank';link.rel='noreferrer';
      label.append(link);
      status.append(node('small',p.error?'spWarning':'',p.error||(
        p.fetched?p.count+' items · Checked '+date(p.checked):'Never fetched')));
      if(p.fetched)status.append(node('small',p.error?'spWarning':'',(p.error?'Stale · ':'')+'Fetched '+date(p.fetched)));
      for(const [reason,n] of Object.entries(p.skipped))status.append(node('small','',n+' skipped · '+reason));
      const test=node('button','','Test');
      test.title='Read only '+fullName(p);
      test.disabled=action.disabled||!linked(p.id)||!data.name||data.reauth;
      test.onclick=()=>sync(p.id);
      line.append(label,status,test);
      list.append(line);
    }
    const issues=data.issues.filter(p=>matches(p.name));
    if(issues.length)list.append(node('div','spGroup','Unlinked · '+issues.length));
    for(const p of issues){
      const line=node('div','spIssue');
      line.append(node('span','',p.name),node('small','',p.reason));
      list.append(line);
    }
  }
  function song(row){
    const line=node('div','spSong'), track=node('div'), where=node('div');
    track.append(node('b','',row.title+(row.explicit?' · E':'')),node('small','',row.artist));
    for(const name of row.candidates)track.append(node('small','',name));
    for(const id of sources(row)){
      const p=index.get(id), n=row.sources[id].length;
      const detail=[fullName(p),n>1?'×'+n:'',row.addedTo.includes(id)?'Added since prior snapshot':'',row.gaps.includes(id)?'Missing from playlist':'',
        incomplete(p)?'Stale':''].filter(Boolean).join(' · ');
      where.append(node('small',incomplete(p)||row.gaps.includes(id)?'spWarning':'',detail));
    }
    const link=node('a','','Open in Spotify ↗');
    link.href='https://open.spotify.com/track/'+row.uri.split(':').at(-1);
    link.target='_blank';link.rel='noreferrer';
    line.append(track,where,link);
    list.append(line);
  }
  function render(){
    if(!data)return;
    if(!linked(filter.value))filter.value='';
    clearTimeout(timer);
    summary();
    const scope=tab==='lists';
    find.placeholder=scope?'Search playlists…  /':'Search tracks or artists…  /';
    filter.hidden=scope;
    for(const id of ['spAll','spNone']){
      $(id).hidden=!scope;
      $(id).disabled=busy||data.job.running||!data.name;
    }
    const groups={find:[],review:[],owned:[],lists:data.lists.filter(p=>linked(p.id))};
    for(const row of data.rows){
      if(!sources(row).length||(!scope&&filter.value&&!sources(row).includes(filter.value)))continue;
      if(!scope&&!matches([row.title,row.artist,...row.candidates].join(' ')))continue;
      groups[row.group].push(row);
    }
    for(const button of tabs.children){
      const view=button.dataset.view;
      button.setAttribute('aria-pressed',tab===view);
      button.textContent=views[view]+' · '+groups[view].length;
    }
    list.replaceChildren();
    if(scope)playlists();
    else for(const row of groups[tab])song(row);
    if(!list.children.length)list.append(node('div','spEmpty',
      find.value?'No matches.':!data.name?'Connect Spotify to compare your playlists.':
      !groups.lists.some(p=>p.fetched)?'Test one playlist or sync your selection to get started.':
      'No tracks in this view for the cached playlists.'));
    $('spNote').textContent=scope?
      'Selection saves on sync. Test reads one playlist. Unlinked playlists are skipped.':
      'Shared results · Read-only · '+(data.revision?'Library revision '+data.revision+' · ':'')+'↑ ↓ Navigate · / Search';
    if(data.job.running&&!busy)timer=setTimeout(progress,1500);
  }
  async function progress(){
    const turn=epoch;
    try{
      const status=await call('status');
      if(turn!==epoch)return;
      if(!status.job.running)return load(true);
      Object.assign(data,status);
      summary();
      timer=setTimeout(progress,1500);
    }catch{if(turn===epoch)warning('Connection lost. Reload results to check progress.');}
  }
  async function load(reset=false){
    const turn=++epoch;
    clearTimeout(timer);
    busy=true;
    dialog.querySelectorAll('.spTools, .spTabs').forEach(el=>el.hidden=!data);
    $('spReload').disabled=true;
    action.disabled=true;
    try{
      const fresh=await call('results');
      if(turn!==epoch)return;
      data=fresh;
      dialog.querySelectorAll('.spTools, .spTabs').forEach(el=>el.hidden=false);
      index=new Map(data.lists.map(p=>[p.id,p]));
      selectedIds=new Set(data.lists.filter(p=>p.selected).map(p=>p.id));
      const value=filter.value;
      filter.replaceChildren(new Option('All playlists',''));
      for(const p of data.lists)filter.add(new Option(fullName(p),p.id));
      filter.value=linked(value)?value:'';
      if(reset||!data.name||!data.rows.length)tab=data.rows.length?'find':'lists';
      busy=false;
      render();
    }catch{
      if(turn!==epoch)return;
      busy=false;
      $('spReload').disabled=false;
      $('spHeading').textContent='Spotify needs a connection to the hub';
      $('spDetail').textContent='Check your private network, then reload results.';
      action.hidden=true;
      warning();
    }
  }
  async function perform(task){
    if(busy||!data)return;
    const turn=++epoch;
    busy=true;
    render();
    try{
      const result=await task();
      if(turn!==epoch)return;
      if(result.url){location.assign(result.url);return;}
      find.value='';filter.value='';
      await load(true);
    }catch(error){
      if(turn===epoch){busy=false;render();warning(error.message);}
    }
  }
  function sync(pilot=null){
    perform(()=>call('sync',{selected:[...selectedIds],pilot}));
  }
  action.onclick=()=>{
    if(!data.name||data.reauth){
      if(studio.pending())return warning('Save or discard your tag draft before connecting.');
      return perform(()=>call('connect',{}));
    }
    sync(data.job.message&&linked(data.job.pilot)?data.job.pilot:null);
  };
  $('spDisconnect').onclick=()=>{
    if(confirm('Disconnect Spotify and clear shared Spotify results? Your music and mappings will stay intact.'))
      perform(()=>call('disconnect',{}));
  };
  for(const key of Object.keys(views)){
    const button=node('button','',views[key]);
    button.dataset.view=key;
    button.onclick=()=>{tab=key;find.value='';render();list.scrollTop=0;};
    tabs.append(button);
  }
  $('spAll').onclick=()=>{selectedIds=new Set(index.keys());render();};
  $('spNone').onclick=()=>{selectedIds.clear();filter.value='';render();};
  $('spReload').onclick=()=>load();
  $('spClose').onclick=()=>dialog.close();
  find.oninput=filter.onchange=()=>{render();list.scrollTop=0;};
  dialog.onkeydown=e=>{
    if(e.key==='/'&&e.target!==find){e.preventDefault();find.focus();find.select();}
    if(!['ArrowDown','ArrowUp'].includes(e.key)||e.target===filter)return;
    const controls=[...list.querySelectorAll(tab==='lists'?'input:enabled':'a')];
    const pos=controls.indexOf(e.target);
    if(pos<0&&e.target!==find)return;
    e.preventDefault();
    controls[Math.max(0,Math.min(controls.length-1,pos+(e.key==='ArrowDown'?1:-1)))]?.focus();
  };
  function open(){
    dialog.showModal();
    load(true);
  }
  dialog.onclose=()=>{
    ++epoch;clearTimeout(timer);
    data=null;index=null;selectedIds=null;
    list.replaceChildren();filter.replaceChildren();find.value='';
    action.hidden=true;
    $('spDisconnect').hidden=true;
    $('spAccount').textContent=$('spDetail').textContent=$('spNote').textContent='';
    $('spHeading').textContent='Loading shared results…';
    warning();
  };
  for(const id of ['spOpen','spMobile']){$(id).hidden=false;$(id).onclick=open;}
  if(location.hash==='#spotify'){history.replaceState(null,'',location.pathname);open();}
}
