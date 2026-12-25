/* Drafts live only in this tab. Search and sort stay on the committed catalog
   so applying a tag never moves the next track out from under the cursor. */
function taggingStudio(){
  const panel=$('studio'), toggle=$('studioToggle'), dialog=$('draftReview');
  const palette=$('palette'), find=$('findTag'), genre=$('genreDraft');
  const changes=new Map(), undo=[], redo=[], vocab=new Map();
  const fold=s=>s.trim().toLowerCase();
  const original=(id,k)=>tags(id)[k]||(k==='rating'?'0':'');
  const value=(id,k)=>changes.get(id)?.[k]??original(id,k);
  const names=id=>tagNames(value(id,'labels'));
  const targets=()=>selected.size?[...selected]:visible.length?[visible[current]]:[];
  const count=n=>n.toLocaleString()+' track'+(n===1?'':'s');
  const pinKey='libsync.pinned-tags.1';
  let pins=[], signature='', busy=false, version=0, latest=null, baseRevision;
  try {
    const list=JSON.parse(localStorage.getItem(pinKey));
    if(Array.isArray(list))pins=list.filter(k=>typeof k==='string').slice(0,9);
  }catch{}
  function index(){
    if(baseRevision!==catalog.revision){
      undo.length=redo.length=0;
      baseRevision=catalog.revision;
    }
    vocab.clear();
    const genres=new Set();
    for(const id of Object.keys(catalog.tracks)){
      if(tags(id).genre)genres.add(tags(id).genre);
      for(const name of tagNames(tags(id).labels)){
        const key=fold(name);
        if(!vocab.has(key))vocab.set(key,{name,uses:0});
        vocab.get(key).uses++;
      }
    }
    for(const key of pins)if(!vocab.has(key))vocab.set(key,{name:key,uses:0});
    $('studioGenres').replaceChildren(...[...genres].sort(collator.compare).map(g=>new Option(g,g)));
    signature='';
  }
  function show(open){
    if(!catalog||catalog.offline)return;
    panel.hidden=!open;
    document.body.classList.toggle('tagging',open);
    toggle.setAttribute('aria-pressed',open);
    signature='';
    refresh();
    if(open&&mobile())$('hideStudio').focus();
    else if(visible.length)move(current);
    else if(!open)toggle.focus();
  }
  function load(){
    toggle.disabled=!!catalog.offline;
    refresh();
  }
  function markRows(){
    for(const row of rows.children){
      const id=row.dataset.id, fields=changes.get(id);
      if(!fields&&!row.classList.contains('draftRow'))continue;
      row.classList.toggle('draftRow',!!fields);
      for(const k of ['rating','genre','labels']){
        const cell=row.querySelector('.col-'+k);
        if(!cell)continue;
        const v=value(id,k);
        cell.textContent=k==='rating'?'★'.repeat(Math.min(5,Math.max(0,+v||0))):v;
        cell.title=k==='rating'?v+' stars':v;
        if(k==='rating')cell.setAttribute('aria-label',cell.title);
        cell.classList.toggle('draftField',fields?.[k]!==undefined);
      }
    }
  }
  function refresh(){
    if(!catalog)return;
    if(changes.size||rows.querySelector('.draftRow'))markRows();
    const n=changes.size;
    toggle.textContent=n?'Tagging · '+n:'Tagging';
    $('edit').hidden=!!n;
    $('approve').disabled=$('dismiss').disabled=!!n;
    if(panel.hidden)return;
    const ids=targets(), id=ids[0];
    const next=JSON.stringify([view,current,ids,version,visible.length,!!selected.size]);
    if(next===signature)return;
    signature=next;
    $('scope').textContent=selected.size?selected.size+' marked':visible.length?(current+1)+' / '+visible.length:'';
    $('targetName').textContent=!id?'No tracks':ids.length===1?title(id):count(ids.length)+' marked';
    $('targetInfo').textContent=!id?'Adjust your filters':ids.length===1?
      [tags(id).artist,tags(id).key,tags(id).bpm?Number(tags(id).bpm).toFixed(1)+' BPM':''].filter(Boolean).join(' · ')||track(id).name:
      ids.slice(0,3).map(title).join(' · ')+(ids.length>3?' +'+(ids.length-3):'');
    $('targetInfo').title=$('targetInfo').textContent;
    $('priorTarget').hidden=$('nextTarget').hidden=!!selected.size;
    $('priorTarget').disabled=!current;
    $('nextTarget').disabled=current>=visible.length-1;
    $('clearMarks').hidden=!selected.size;
    $('tools').disabled=!id;
    $('rateNext').disabled=!!selected.size;
    $('rateNext').parentElement.title=selected.size?'Clear marks to advance after rating':'Move to the next track after each rating';
    const ratings=new Set(ids.map(i=>value(i,'rating')));
    const score=ratings.size===1?+value(id,'rating'):-1;
    [...$('stars').children].forEach((b,i)=>{
      b.classList.toggle('lit',i>0&&i<=score);
      b.setAttribute('aria-pressed',i===score);
    });
    $('starHint').textContent=score<0?'Mixed':score?score+' / 5':'Unrated';
    const genres=new Set(ids.map(i=>value(i,'genre')));
    genre.value=genres.size===1?value(id,'genre'):'';
    genre.placeholder=genres.size>1?'Mixed genres':'Genre';
    $('setGenre').disabled=true;
    $('draftUndo').disabled=!undo.length;
    $('draftRedo').disabled=!redo.length;
    $('inspect').disabled=!n;
    $('inspect').textContent=n?'Review '+n:'Review';
    $('studioHint').textContent=n?count(n)+' changed · Unsaved in this tab':'0–5 rate · Shift + number toggles a pin';
    renderPalette();
  }
  function renderPalette(){
    const ids=targets(), query=fold(find.value), counts=new Map();
    const active=document.activeElement, key=palette.contains(active)?active.dataset.tagKey:undefined;
    for(const id of ids)for(const k of new Set(names(id).map(fold)))counts.set(k,(counts.get(k)||0)+1);
    const items=[...vocab.keys()].filter(k=>k.includes(query));
    items.sort((a,b)=>Number(b.startsWith(query))-Number(a.startsWith(query)) ||
      Number(counts.has(b))-Number(counts.has(a)) || vocab.get(b).uses-vocab.get(a).uses || collator.compare(a,b));
    const fragment=document.createDocumentFragment();
    const pinned=pins.filter(k=>items.includes(k));
    const group=(caption,list)=>{
      if(!list.length)return;
      const label=node('div','over',caption);
      const group=node('div','tagGroup');
      fragment.append(label,group);
      for(const k of list){
        const {name,uses}=vocab.get(k), used=counts.get(k)||0, hot=pins.indexOf(k);
        const state=used===0?'false':used===ids.length?'true':'mixed';
        const wrap=node('div','tagChip');
        const b=node('button','applyTag',name);
        b.dataset.tagKey=k;
        b.disabled=!ids.length;
        b.setAttribute('aria-pressed',state);
        b.title=(state==='true'?'Remove from ':'Add to ')+count(ids.length)+' · '+uses+' in catalog';
        if(hot>=0)b.prepend(node('kbd','',hot+1));
        if(state==='mixed')b.append(node('small','',used+'/'+ids.length));
        b.title+=' · Option-click to remove from all';
        b.onclick=e=>applyTag(k,e.altKey);
        const pin=node('button','pinTag',hot>=0?'★':'☆');
        pin.title=(hot>=0?'Unpin ':'Pin ')+name;
        pin.setAttribute('aria-label',pin.title);
        pin.dataset.tagKey=k;
        pin.disabled=hot<0&&pins.length===9;
        pin.onclick=()=>{
          pins=hot>=0?pins.filter(t=>t!==k):[...pins,k];
          try{localStorage.setItem(pinKey,JSON.stringify(pins));}catch{}
          renderPalette();
        };
        wrap.append(b,pin);
        group.append(wrap);
      }
    };
    group('Pinned',pinned);
    group('On these tracks',items.filter(k=>!pins.includes(k)&&counts.has(k)));
    group('Available',items.filter(k=>!pins.includes(k)&&!counts.has(k)));
    $('newTag').hidden=!query||vocab.has(query)||query.includes(',');
    if(!items.length)fragment.append(node('small','',query?'No matching tags':'Type above to create your first tag.'));
    palette.replaceChildren(fragment);
    if(key!==undefined){
      const buttons=palette.querySelectorAll(active.classList.contains('pinTag')?'.pinTag':'.applyTag');
      [...buttons].find(b=>b.dataset.tagKey===key)?.focus({preventScroll:true});
    }
  }
  function applyStep(step,forward){
    for(const [id,old,next] of step){
      const v=forward?next:old;
      if(v)changes.set(id,v);else changes.delete(id);
    }
    version++;
    refresh();
  }
  function stage(field,get){
    if(busy||catalog.offline)return;
    const step=[];
    for(const id of targets()){
      const v=get(id), prior=changes.get(id);
      if(v.length>4096){notify('That change exceeds the field length limit.',true);return;}
      if(v===value(id,field))continue;
      const patch={...prior,[field]:v};
      if(v===original(id,field))delete patch[field];
      step.push([id,prior,Object.keys(patch).length?patch:null]);
    }
    if(!step.length)return;
    undo.push(step);
    redo.length=0;
    applyStep(step,true);
  }
  function applyTag(key,forceRemove=false){
    const ids=targets(), remove=forceRemove||ids.every(id=>names(id).some(name=>fold(name)===key));
    stage('labels',id=>{
      const values=names(id);
      if(remove)return values.filter(n=>fold(n)!==key).join(', ');
      return values.some(n=>fold(n)===key)?value(id,'labels'):[...values,vocab.get(key).name].join(', ');
    });
  }
  function rate(n){
    stage('rating',()=>String(n));
    if($('rateNext').checked&&!selected.size&&current+1<visible.length)jump(current+1);
  }
  // Browser preferences contain only user-named sets, never track identifiers.
  const setsKey='libsync.tag-sets.1';
  let sets=[],common=[];
  try{
    const stored=JSON.parse(localStorage.getItem(setsKey));
    if(Array.isArray(stored))sets=stored.filter(s=>typeof s?.name==='string'&&Array.isArray(s.tags)&&
      s.tags.every(t=>typeof t==='string'&&t.trim()&&!t.includes(',')));
  }catch{}
  function storeSets(next){
    try{localStorage.setItem(setsKey,JSON.stringify(next));}
    catch{$('setError').textContent='Browser storage is unavailable.';return;}
    sets=next;
    drawSets();
  }
  function drawSets(){
    const list=$('setList');
    list.replaceChildren();
    for(const set of sets){
      const row=node('div','line'), use=node('button','useSet',set.name), remove=node('button','','Delete');
      use.append(node('small','',set.tags.join(', ')));
      use.onclick=()=>{
        for(const name of set.tags)if(!vocab.has(fold(name)))vocab.set(fold(name),{name,uses:0});
        stage('labels',id=>{
          const have=names(id), seen=new Set(have.map(fold));
          const extra=set.tags.filter(t=>!seen.has(fold(t)));
          return extra.length?[...have,...extra].join(', '):value(id,'labels');
        });
        $('sets').close();
      };
      remove.setAttribute('aria-label','Delete '+set.name);
      remove.onclick=()=>{
        if(remove.textContent==='Confirm')storeSets(sets.filter(s=>s!==set));
        else remove.textContent='Confirm';
      };
      row.append(use,remove);
      list.append(row);
    }
  }
  $('openSets').onclick=()=>{
    const ids=targets();
    if(!ids.length)return;
    const counts=new Map();
    for(const id of ids)for(const k of new Set(names(id).map(fold)))counts.set(k,(counts.get(k)||0)+1);
    common=[...counts].filter(([,n])=>n===ids.length).map(([k])=>vocab.get(k).name);
    $('commonTags').textContent=common.length?'Shared tags · '+common.join(', '):'No shared tags to save.';
    $('saveSet').disabled=$('setName').disabled=!common.length;
    $('setName').value=$('setError').textContent='';
    $('setsTitle').textContent='Tag sets · '+count(ids.length);
    drawSets();
    $('sets').showModal();
  };
  $('closeSets').onclick=()=>$('sets').close();
  $('setForm').onsubmit=e=>{
    e.preventDefault();
    const name=$('setName').value.trim();
    if(!name||!common.length)return;
    if(sets.some(s=>fold(s.name)===fold(name))){
      $('setError').textContent='That name is taken.';return;
    }
    $('setName').value=$('setError').textContent='';
    storeSets([...sets,{name,tags:common}]);
  };
  function historyStep(forward){
    const step=(forward?redo:undo).pop();
    if(!step)return;
    (forward?undo:redo).push(step);
    applyStep(step,forward);
  }
  function review(){
    if(!changes.size||busy)return;
    let conflicts=0;
    $('reviewHeading').textContent='Review '+count(changes.size);
    $('reviewInfo').textContent='All changes across playlists will be saved together in one revision.';
    $('draftError').textContent='';
    $('discardDraft').textContent='Discard draft';
    const fragment=document.createDocumentFragment();
    for(const [id,patch] of changes){
      const row=node('div','diff');
      const fresh=latest?.tracks[id];
      if(latest&&(!fresh||fresh.sha256!==track(id).sha256)){
        row.append(node('p','error','Removed or replaced on the hub. Revert this track to continue.'));
        conflicts++;
      }
      row.append(node('b','',title(id)),node('small','',tags(id).artist||track(id).name));
      for(const [k,v] of Object.entries(patch)){
        const line=node('div','diffLine');
        line.append(node('span','',k==='labels'?'Tags':k==='genre'?'Genre':'Rating'),
          node('del','',original(id,k)||'—'),node('span','','→'),node('ins','',v||'—'));
        row.append(line);
        if(fresh){
          const incoming=fresh.tags[k]||(k==='rating'?'0':'');
          if(incoming!==original(id,k)&&incoming!==v){
            conflicts++;
            row.append(node('p','error','Changed on the hub to “'+(incoming||'—')+'”. Revert this track to continue.'));
          }
        }
      }
      const drop=node('button','','Revert');
      drop.setAttribute('aria-label','Revert '+title(id));
      drop.onclick=()=>{
        const step=[[id,patch,null]];
        undo.push(step);redo.length=0;
        applyStep(step,true);
        if(changes.size)review();else dialog.close();
      };
      row.prepend(drop);
      fragment.append(row);
    }
    $('diffs').replaceChildren(fragment);
    $('commitDraft').disabled=!!conflicts;
    if(latest)$('draftError').textContent=conflicts?
      'Conflicting edits are blocked. Your draft has not been saved.':
      'The library changed. No conflicting fields remain. Review and save again.';
    if(!dialog.open){dialog.showModal();$('returnDraft').focus();}
  }
  function clear(rebuilding=false){
    changes.clear();undo.length=redo.length=0;version++;
    dialog.close();
    if(latest){
      const fresh=latest;
      latest=null;
      showCatalog(fresh);
    }else if(!rebuilding)refresh();
  }
  $('commitDraft').onclick=async()=>{
    if(busy||!changes.size)return;
    if($('commitDraft').disabled)return;
    busy=true;
    let recheck=false;
    $('diffs').inert=true;
    for(const b of dialog.querySelectorAll('button'))b.disabled=true;
    try{
      const payload={revision:latest?.revision??catalog.revision,patches:Object.fromEntries(changes)};
      if(new Blob([JSON.stringify(payload)]).size>1024*1024){
        $('draftError').textContent='This draft exceeds 1 MB. Revert some tracks and save a smaller batch.';
        return;
      }
      const result=await request('/edit',payload);
      if(latest){catalog=latest;latest=null;}
      for(const [id,patch] of changes)Object.assign(tags(id),patch);
      const n=changes.size;
      catalog.revision=result.revision;
      clear(true);
      rebuild(false,true);
      notify('Saved '+count(n)+' · Revision '+result.revision);
      if(visible.length)move(current);
    }catch(e){
      $('draftError').textContent='Save could not be confirmed. Your draft is still open.';
      if(e.status===409){
        try{
          const fresh=await request('/catalog');
          if(!fresh.offline){latest=fresh;recheck=true;}
        }catch{}
      }
    }finally{
      busy=false;
      $('diffs').inert=false;
      for(const b of dialog.querySelectorAll('button'))b.disabled=false;
      if(recheck)review();
    }
  };
  dialog.oncancel=e=>{if(busy)e.preventDefault();};
  $('discardDraft').onclick=()=>{
    if($('discardDraft').textContent==='Confirm discard')clear();
    else $('discardDraft').textContent='Confirm discard';
  };
  $('returnDraft').onclick=()=>dialog.close();
  $('inspect').onclick=review;
  $('draftUndo').onclick=()=>historyStep(false);
  $('draftRedo').onclick=()=>historyStep(true);
  $('clearMarks').onclick=()=>{selectAll(false);move(current);};
  $('priorTarget').onclick=()=>jump(current-1);
  $('nextTarget').onclick=()=>jump(current+1);
  toggle.onclick=()=>show(panel.hidden);
  $('hideStudio').onclick=()=>show(false);
  for(let n=0;n<=5;n++){
    const b=node('button','',n?'★':'×');
    b.title=n?'Rate '+n+' stars':'Clear rating';
    b.setAttribute('aria-label',b.title);
    b.onclick=()=>rate(n);
    $('stars').append(b);
  }
  genre.oninput=()=>{$('setGenre').disabled=false;};
  $('genreForm').onsubmit=e=>{
    e.preventDefault();
    if(!$('setGenre').disabled)stage('genre',()=>genre.value.trim());
  };
  find.oninput=()=>{palette.scrollTop=0;renderPalette();};
  $('newTag').onclick=()=>{
    const name=find.value.trim(), k=fold(name);
    if(!k||k.includes(',')||vocab.has(k))return;
    vocab.set(k,{name,uses:0});
    find.value='';applyTag(k);
    find.focus();
  };
  find.onkeydown=e=>{
    if(e.isComposing)return;
    const first=palette.querySelector('.applyTag');
    if(e.key==='ArrowDown'){e.preventDefault();first?.focus();}
    if(e.key==='Enter'){
      e.preventDefault();
      if(!find.value.trim()||e.repeat)return;
      const exact=[...palette.querySelectorAll('.applyTag')].find(b=>b.dataset.tagKey===fold(find.value));
      if(exact||first)(exact||first).click();
      else if(!$('newTag').hidden)$('newTag').click();
    }
  };
  panel.addEventListener('keydown',e=>{
    if(e.key==='Escape'){
      e.preventDefault();
      if(e.target===find&&find.value){find.value='';find.oninput();}
      else if(mobile())show(false);else move(current);
    }
    if(e.target.matches('.applyTag')&&['ArrowUp','ArrowDown','ArrowLeft','ArrowRight'].includes(e.key)){
      e.preventDefault();
      const list=[...palette.querySelectorAll('.applyTag')], i=list.indexOf(e.target);
      const next=i+(['ArrowUp','ArrowLeft'].includes(e.key)?-1:1);
      (list[next]||find).focus();
    }
  });
  function keyboard(e){
    if(!catalog||catalog.offline||e.target.closest('#lists'))return false;
    if(!panel.hidden&&(e.metaKey||e.ctrlKey)&&e.key==='Enter'&&e.target===find){
      e.preventDefault();review();return true;
    }
    if(e.target.matches('input:not([type=checkbox]),select,textarea'))return false;
    const key=e.key.toLowerCase(), cmd=e.metaKey||e.ctrlKey;
    if(key==='b'&&!cmd&&!e.altKey&&!e.repeat)show(panel.hidden);
    else if(panel.hidden)return false;
    else if(cmd&&key==='z')historyStep(e.shiftKey);
    else if(cmd&&key==='enter')review();
    else if(cmd||e.altKey)return false;
    else if(!e.repeat&&e.shiftKey&&/^Digit[1-9]$/.test(e.code)){
      const k=pins[Number(e.code.slice(-1))-1];
      if(k)applyTag(k);
    }else if(!e.repeat&&/^[0-5]$/.test(key))rate(key);
    else if(key==='g'){find.focus();find.select();}
    else return false;
    e.preventDefault();return true;
  }
  window.addEventListener('beforeunload',e=>{
    if(changes.size){e.preventDefault();e.returnValue=true;}
  });
  return {load,index,refresh,keyboard,review,close:()=>show(false),pending:()=>changes.size};
}
