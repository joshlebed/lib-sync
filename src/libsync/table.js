'use strict';

// Positions belong to playlist entries. Editing and playback use the track ID.
const columns = {
  position:['#',44],title:['Title',232],artist:['Artist',153],bpm:['BPM',68],key:['Key',60],
  duration:['Time',64],rating:['Rating',88],labels:['Tags',169],genre:['Genre',125],
  added:['Date added',108],plays:['Plays',61],album:['Album',170],comments:['Comments',210],
  year:['Year',65],label:['Record label',145],mix:['Mix',120],remixer:['Remixer',145],
  composer:['Composer',135],bitrate:['kbps',63],sampleRate:['Hz',72],trackNumber:['Track no.',90],
  kind:['Format',110],filename:['Filename',260]
};
const numeric = new Set(['position','bpm','duration','rating','plays','year','bitrate','sampleRate','trackNumber']);
const collator = new Intl.Collator(undefined,{numeric:true,sensitivity:'base'});
const defaults = () => ({order:Object.keys(columns),show:Object.keys(columns).slice(0,9),width:{},height:28,sidebar:245});
let uniqueVisible=0,playOrigin=null,followCursor=false;
let layout = defaults(), tree, filters, entries=[], sorting=[], pageStart=-1, pendingFrame=0;
let navigating=false, past=[], future=[], restoring=false, rangeBase=null, beforeFilter=null;
const positions=new Map(), sorts=new Map();
function saveLayout() {
  try { localStorage.setItem('libsync.table.1',JSON.stringify(layout)); } catch {}
}
function readLayout() {
  try {
    const x=JSON.parse(localStorage.getItem('libsync.table.1'));
    if (!x || ![28,34,42].includes(x.height) || !x.show.includes('title') ||
        !Number.isFinite(x.sidebar) || !Object.keys(columns).every(k=>Number.isFinite(x.width[k]??0))) return;
    const order=[...new Set([...x.order,...Object.keys(columns)])].filter(k=>Object.hasOwn(columns,k));
    layout={order,show:order.filter(k=>x.show.includes(k)),height:x.height,width:x.width,sidebar:x.sidebar};
  } catch {}
}
const narrowScreen=matchMedia('(max-width:650px)');
const mobile=()=>narrowScreen.matches;
const rowHeight=()=>mobile()?44:layout.height;
const shown=()=>mobile()?['title','bpm','key']:layout.order.filter(k=>layout.show.includes(k));
const minimum=k=>k==='title'?120:Math.min(columns[k][1],70);
function sizeTable() {
  const style=document.documentElement.style;
  layout.sidebar=Math.max(180,Math.min(460,layout.sidebar));
  style.setProperty('--side',layout.sidebar+'px');
  $('split').setAttribute('aria-valuenow',layout.sidebar);
  style.setProperty('--rh',rowHeight()+'px');
  // Let the default text columns contract on laptops. Explicit widths stay fixed.
  const compact={title:184,artist:112,labels:108,genre:90};
  let total=28;
  const widths=shown().map(key=>{
    const width=Math.max(minimum(key),Math.min(650,layout.width[key]||columns[key][1]));
    const floor=layout.width[key]?width:compact[key]||width;
    total+=floor;
    if(key==='title')return 'minmax('+floor+'px,1fr)';
    return floor===width?width+'px':'minmax('+floor+'px,'+width+'px)';
  });
  style.setProperty('--tableSize',mobile()?'100%':total+'px');
  style.setProperty('--cols',mobile()?'36px minmax(0,1fr) 54px 44px':'28px '+widths.join(' '));
}
function resizeHandle(handle,key,startSize) {
  const apply=value=>{
    if (key) layout.width[key]=Math.round(Math.min(650,Math.max(minimum(key),value)));
    else layout.sidebar=value;
    sizeTable();
  };
  handle.onpointerdown=e=>{
    if(e.button!==0) return;
    e.preventDefault();
    const left=e.clientX, initial=startSize();
    handle.setPointerCapture(e.pointerId);
    handle.onpointermove=event=>apply(initial+event.clientX-left);
    handle.onlostpointercapture=()=>{handle.onpointermove=null;saveLayout();};
  };
  handle.ondblclick=()=>{apply(key?columns[key][1]:245);saveLayout();};
}
function field(id,key) {
  if (key==='title') return title(id);
  if (key==='filename') return track(id).name;
  if (key==='comments' && /^\s*\/\*[^*]*\*\/\s*$/.test(tags(id).comments)) return '';
  return tags(id)[key]??'';
}
function clockTime(seconds) {
  const n=Math.round(Number(seconds));
  if (!(n>0)) return '';
  const pad=x=>String(x).padStart(2,'0');
  return (n>=3600?Math.floor(n/3600)+':'+pad(Math.floor(n/60)%60):Math.floor(n/60))+':'+pad(n%60);
}
function display(id,k,pos) {
  const v=field(id,k);
  if(k==='position') return pos+1;
  if(k==='duration') return clockTime(v);
  if(k==='rating') return '★'.repeat(Math.min(5,Math.max(0,Number(v)||0)));
  if(k==='bpm') return Number(v)>0 ? Number(v).toFixed(1) : '';
  return v;
}
function compare(a,b) {
  for(const {key,dir} of sorting) {
    const x=field(a.id,key), y=field(b.id,key);
    const missing=v=>v==='' || (numeric.has(key) && (!Number.isFinite(+v) || (+v===0 && ['bpm','year','duration'].includes(key))));
    if(missing(x)!==missing(y)) return missing(x)?1:-1;
    if(missing(x)) continue;
    const delta=numeric.has(key)?Number(x)-Number(y):collator.compare(x,y);
    if(delta) return dir*delta;
  }
  return a.pos-b.pos;
}
function orderBy(key,append=false,dir) {
  const previous=sorting.find(s=>s.key===key);
  const next=dir??(!previous?1:previous.dir===1?-1:0);
  sorting=append?sorting.filter(s=>s.key!==key):[];
  if(key!=='position' && next) {
    const idx=append&&previous?sorts.get(view).indexOf(previous):sorting.length;
    sorting.splice(idx,0,{key,dir:next});
  }
  if(key==='position') sorting=[];
  sorts.set(view,sorting);
  render('sort');
  headings();
}
let headerStop='title';
function headings() {
  const head=$('head'), focused=document.activeElement.dataset.sort;
  head.replaceChildren($('all').parentElement);
  if(headerStop && !shown().includes(headerStop))headerStop='title';
  const controls=()=>[...head.querySelectorAll('input,button')];
  head.onfocusin=e=>{
    headerStop=e.target.dataset.sort||'';
    for(const el of controls())el.tabIndex=el===e.target?0:-1;
  };
  head.onkeydown=e=>{
    if(e.altKey||e.ctrlKey||e.metaKey)return;
    const items=controls(), index=items.indexOf(e.target);
    const next={ArrowLeft:index-1,ArrowRight:index+1,Home:0,End:items.length-1}[e.key];
    if(e.key==='ArrowDown')move(current);
    else if(Number.isInteger(next)){
      const target=items[next];
      if(target){
        target.focus({preventScroll:true});
        const sc=$('scroll');
        if(target===$('all')||target.dataset.sort==='position')sc.scrollLeft=0;
        else {
          const pinned=head.querySelector('.pinned').getBoundingClientRect();
          const rect=target.getBoundingClientRect();
          if(rect.left<pinned.left)sc.scrollLeft=0;
          else if(rect.left<pinned.right)sc.scrollLeft+=rect.left-pinned.right;
          else if(rect.right>sc.getBoundingClientRect().left+sc.clientWidth)target.scrollIntoView({inline:'end',block:'nearest'});
        }
      }
    }else return;
    e.preventDefault();
  };
  $('all').tabIndex=headerStop?-1:0;
  $('scroll').setAttribute('aria-colcount',shown().length+1);
  for(const key of shown()) {
    const cell=node('div','heading');
    cell.setAttribute('role','columnheader');
    const button=node('button','clip',columns[key][0]);
    const n=sorting.findIndex(s=>s.key===key);
    button.dataset.sort=key;
    button.tabIndex=key===headerStop?0:-1;
    if(key==='title')cell.classList.add('pinned');
    const direction=n===-1?'':sorting[n].dir===1?'ascending':'descending';
    if(n===0)cell.setAttribute('aria-sort',direction);
    button.setAttribute('aria-label',columns[key][0]+(direction?', '+direction:''));
    button.title=key==='position'?'Restore original order':'Sort by '+columns[key][0]+' · Shift to combine';
    if(direction) button.append(node('span','arrow',(sorting[n].dir===1?' ↑':' ↓')+(sorting.length>1?n+1:'')));
    button.onclick=e=>orderBy(key,e.shiftKey);
    const grip=node('span','grip');
    grip.title='Drag to resize · Double-click to reset';
    resizeHandle(grip,key,()=>cell.offsetWidth);
    cell.append(button,grip);
    head.append(cell);
    if(key===focused) button.focus({preventScroll:true});
  }
  $('resetSort').hidden=!sorting.length;
  $('resetSort').textContent=sorting.map(s=>columns[s.key][0]+(s.dir===1?' ↑':' ↓')).join(' · ')+'  ×';
  $('resetSort').title='Restore original order';
}
function makeRow({id,pos},i) {
  const row=node('div','grid track');
  row.setAttribute('role','row');
  row.setAttribute('aria-rowindex',i+2);
  row.dataset.id=id;
  row.dataset.index=i;
  row.style.top=(i*rowHeight())+'px';
  const check=node('input');
  check.type='checkbox'; check.tabIndex=-1;
  check.setAttribute('aria-label','Select '+title(id));
  const mark=node('span','mark');
  mark.setAttribute('role','gridcell');
  mark.append(check);
  row.append(mark);
  for(const key of shown()) {
    const value=display(id,key,pos);
    const cell=node('span','clip col-'+key);
    cell.setAttribute('role','gridcell');
    if(key==='title') {
      const art=node('span','art'), play=node('button','', '▶');
      cover(id,art);
      play.tabIndex=-1;
      play.setAttribute('aria-label','Play or pause '+title(id));
      art.append(play);
      const text=node('span','clip');
      text.append(node('b','clip',value));
      if(mobile()) text.append(node('small','clip',tags(id).artist||'Unknown artist'));
      cell.append(art,text);
      cell.title=title(id)+' · '+(tags(id).artist||track(id).name);
    } else {
      cell.textContent=value;
      cell.title=key==='rating'?(+tags(id).rating||0)+' stars':String(value);
      if(key==='rating')cell.setAttribute('aria-label',cell.title);
      if(key==='key' && /^(1[0-2]|[1-9])[AB]$/.test(value)) {
        const badge=node('span','keybadge',value);
        badge.style.setProperty('--hue',parseInt(value)*30+(value.endsWith('A')?100:115));
        cell.replaceChildren(badge);
      }
    }
    row.append(cell);
  }
  row.onfocus=()=>{followCursor=true; if(current!==i) {current=anchor=i; paint();}};
  row.onmousedown=e=>{if(e.button===0)e.preventDefault();};
  row.onclick=e=>{
    const from=anchor;
    move(i);
    if(e.target.closest('button')) {if(e.detail<2) listen(id);}
    else if(e.shiftKey) {anchor=from;range();}
    else if(e.target.closest('.mark')||e.metaKey||e.ctrlKey) toggle(id);
    else {anchor=current; rangeBase=null;}
  };
  row.ondblclick=e=>{if(!e.target.closest('button,.mark'))listen(id);};
  return row;
}
function paint() {
  const reference=filters?.snapshot().reference;
  for(const row of rows.children) {
    const on=selected.has(row.dataset.id);
    row.tabIndex=+row.dataset.index===current?0:-1;
    row.setAttribute('aria-selected',on);
    row.classList.toggle('reference',!!reference && reference.id===row.dataset.id && reference.pos===+row.dataset.pos);
    row.querySelector('input').checked=on;
  }
  updateActions();
}
function windowRows(force=false,reuse=false) {
  const focused=rows.contains(document.activeElement);
  const sc=$('scroll'), h=rowHeight();
  const start=Math.max(0,Math.floor(sc.scrollTop/h)-8);
  if(!force && pageStart===start) return;
  pageStart=start;
  const end=Math.min(entries.length,start+Math.ceil(sc.clientHeight/h)+18);
  const indexes=new Set();
  for(let i=start;i<end;i++) indexes.add(i);
  if(entries.length) indexes.add(current);
  const rendered=new Map();
  for(const row of [...rows.children]) {
    const i=+row.dataset.index;
    if(!indexes.has(i)||(force && !(reuse && row.dataset.id===entries[i].id && +row.dataset.pos===entries[i].pos))) row.remove();
    else rendered.set(i,row);
  }
  let before=null;
  for(const i of [...indexes].sort((a,b)=>b-a)) {
    let row=rendered.get(i);
    if(!row) {row=makeRow(entries[i],i); row.dataset.pos=entries[i].pos; rows.insertBefore(row,before);}
    before=row;
  }
  paint(); playback();
  if(focused && !rows.contains(document.activeElement)) rows.querySelector('[tabindex="0"]')?.focus({preventScroll:true});
}
function updateActions() {
  transport();
  studio.refresh();
  const count=selected.size;
  $('edit').textContent=count?'Edit '+count+(count===1?' track':' tracks'):'Edit tags';
  $('inLists').disabled=!visible.length;
  const matching=!!filters?.snapshot().reference;
  $('match').setAttribute('aria-pressed',matching);
  $('match').disabled=!matching&&(!visible.length||!(+tags(visible[current]).bpm>0));
  $('approve').classList.toggle('primary',view===1);
  $('edit').classList.toggle('primary',view!==1);
  $('count').textContent=count?count+' selected':visible.length.toLocaleString()+' tracks';
  $('all').checked=!!count&&count===uniqueVisible;
  $('all').indeterminate=!!count&&!$('all').checked;
  $('all').disabled=$('edit').disabled=!visible.length;
  $('approve').hidden=$('dismiss').hidden=view!==1||!visible.length;
}
function move(i,focus=true) {
  if(!entries.length) return;
  current=Math.max(0,Math.min(entries.length-1,i));
  const sc=$('scroll'), top=current*rowHeight();
  const bottom=top+rowHeight()-sc.clientHeight+$('head').offsetHeight;
  if(sc.scrollTop>top) sc.scrollTop=top;
  else if(sc.scrollTop<bottom) sc.scrollTop=bottom;
  windowRows();
  if(!rows.querySelector('[data-index="'+current+'"]')) {pageStart=-1; windowRows();}
  paint();
  if(focus && filters.active())beforeFilter=entries[current];
  if(focus) rows.querySelector('[data-index="'+current+'"]').focus({preventScroll:true});
}
function jump(i,focus=true) {
  move(i,focus);
  anchor=current;
  rangeBase=null;
}
function range() {
  if(!rangeBase)rangeBase=new Set(selected);
  selected.clear();
  for(const id of rangeBase)selected.add(id);
  for(const id of visible.slice(Math.min(anchor,current),Math.max(anchor,current)+1))selected.add(id);
  paint();
}
function toggle(id) {
  rangeBase=null;
  if(!selected.delete(id))selected.add(id);
  anchor=current; paint();
}
function selectAll(active) {
  rangeBase=null;
  selected.clear();
  if(active)visible.forEach(id=>selected.add(id));
  paint();
}
function render(mode='filter') {
  if(!groups || restoring) return;
  const previous=entries[current], old=current, sc=$('scroll');
  const prevAnchor=entries[anchor];
  const source=groups[view].ids;
  entries=source.map((id,pos)=>({id,pos})).filter(item=>filters.matches(item.id));
  if(sorting.length)entries.sort(compare);
  visible=entries.map(e=>e.id);
  uniqueVisible=new Set(visible).size;
  rangeBase=null;
  if(mode==='refresh'||mode==='edit'||mode==='filter') {
    const remaining=new Set(visible);
    for(const id of selected) if(!remaining.has(id)) selected.delete(id);
  }else if(mode!=='sort'&&mode!=='layout') selected.clear();
  const prior=positions.get(view);
  current=0;
  if(mode==='view'||mode==='filter')followCursor=false;
  if(mode==='filter' && filters.active() && !beforeFilter)beforeFilter=previous;
  if(mode==='filter' && !filters.active() && beforeFilter) {
    current=Math.max(0,entries.findIndex(e=>e.id===beforeFilter.id&&e.pos===beforeFilter.pos));
    beforeFilter=null;
  }
  if(mode==='view' && prior) current=Math.max(0,entries.findIndex(e=>e.pos===prior.pos&&e.id===prior.id));
  if(['sort','layout','edit','refresh'].includes(mode)&&previous) {
    current=entries.findIndex(e=>e.id===previous.id&&e.pos===previous.pos);
    if(current<0) current=visible.indexOf(previous.id);
    if(current<0) current=Math.min(old,Math.max(0,visible.length-1));
  }
  const keepCursor=followCursor||selected.size>0;
  if(mode==='sort' && !keepCursor)current=0;
  anchor=mode==='sort'&&keepCursor&&prevAnchor?entries.findIndex(e=>e.pos===prevAnchor.pos):current;
  if(anchor<0)anchor=current;
  $('scroll').setAttribute('aria-rowcount',entries.length+1);
  rows.style.height=(entries.length*rowHeight())+'px';
  $('empty').hidden=!!entries.length;
  $('empty').textContent=filters.active()?'No matching tracks':'No tracks here';
  const library=$('allMatches');
  library.hidden=true;
  if(view>=3 && entries.length && filters.snapshot().reference){
    const count=groups[0].ids.filter(id=>filters.matches(id)).length;
    library.hidden=!count;
    library.textContent=count.toLocaleString()+' in Library';
    library.onclick=()=>{
      const state=filters.snapshot(), id=state.reference.id;
      state.reference={...state.reference,pos:groups[0].ids.indexOf(id)};
      choose(0);
      filters.restore(state,true);
      jump(visible.indexOf(id));
    };
  }
  if(view>=3 && !entries.length && filters.active()) {
    const total=groups[0].ids.filter(id=>filters.matches(id)).length;
    if(total) {
      const all=node('button','', 'Show '+total.toLocaleString()+' in Library');
      all.onclick=()=>{
        const state=filters.snapshot();
        choose(0);
        filters.restore(state,true);
        jump(0);
      };
      $('empty').append(all);
    }
  }
  const secs=visible.reduce((n,id)=>n+(+tags(id).duration||0),0);
  $('summary').textContent=[visible.length.toLocaleString()+(filters.active()?' of '+source.length.toLocaleString():'')+' tracks',clockTime(secs)].filter(Boolean).join('  ·  ');
  if(mode==='initial'||mode==='view'||mode==='filter')sc.scrollTop=mode==='view'&&prior?prior.scroll:0;
  windowRows(true,mode==='filter');
  if(mode==='sort'||mode==='edit'||(mode==='filter'&&!filters.active()))move(current,false);
}

function remember() {
  const entry=entries[current];
  positions.set(view,{...entry,scroll:$('scroll').scrollTop,query:filters.snapshot?.()});
}
function choose(i,mode='view') {
  if(!groups[i])return;
  if(mode==='view'&&view===i&&$('head').children.length>1){tree.activate(i);return;}
  if(mode==='view'&&view!==i) {
    remember();
    beforeFilter=null;
    if(!navigating) {past.push(view);future=[];}
    filters.reset(false);
    if(positions.get(i)?.query)filters.restore(positions.get(i).query);
  }
  view=i;
  sorting=sorts.get(view)||[];
  const group=groups[i];
  search.placeholder='Search '+group.parts.at(-1)+'…  /';
  $('back').disabled=!past.length;
  $('forward').disabled=!future.length;
  $('view').value=String(i);
  $('title').textContent=group.parts.at(-1);
  $('heading').title=group.path;
  $('crumb').textContent=group.parts.slice(0,-1).join('  ›  ');
  $('crumb').hidden=group.parts.length<2;
  document.querySelectorAll('#views button').forEach((b,j)=>b.setAttribute('aria-pressed',j===i));
  tree.activate(i);
  headings();
  render(mode);
}
function navigate(from,to) {
  if(!from.length)return;
  const focus=rows.contains(document.activeElement);
  navigating=true;
  to.push(view);
  choose(from.pop());
  navigating=false;
  if(focus)move(current);
}
function rebuild(initial,refresh=false) {
  const hadFocus=rows.contains(document.activeElement);
  const oldGroups=groups;
  studio.index();
  $('revision').textContent='Revision '+catalog.revision;
  groups=collections.map(path=>({path,parts:[path],ids:[]}));
  for(const [id,t] of Object.entries(catalog.tracks)) {
    const status=t.tags.review;
    groups[status==='pending'?1:status==='dismissed'?2:0].ids.push(id);
  }
  for(const g of groups)g.ids.sort((a,b)=>collator.compare(title(a),title(b)));
  const folders=new Map();
  function folder(parts) {
    const key=JSON.stringify(parts);
    if(!folders.has(key))folders.set(key,{parts,path:parts.join(' / '),folder:true,ids:new Set()});
    return folders.get(key);
  }
  for(const parts of catalog.folders||[])folder(parts);
  for(const list of catalog.playlists) {
    const parts=list.parts?.length?list.parts:list.path.split(' / ');
    const ids=list.ids.filter(id=>Object.hasOwn(catalog.tracks,id));
    groups.push({path:list.path,parts,ids});
    for(let n=1;n<parts.length;n++) {
      const parent=folder(parts.slice(0,n));
      for(const id of ids) parent.ids.add(id);
    }
  }
  for(const f of folders.values())groups.push({...f,ids:[...f.ids]});
  // A re-import can move a playlist even if its tracks did not change.
  if(refresh && oldGroups) {
    const key=g=>JSON.stringify([!!g.folder,g.parts]);
    const previous=oldGroups.map(key), next=groups.map(key);
    if(previous.length!==next.length||previous.some((k,i)=>k!==next[i])) {
      const remap=i=>i<3?i:next.indexOf(previous[i],3);
      for(const store of [sorts,positions]) {
        const saved=[...store];store.clear();
        for(const [i,value] of saved)if(remap(i)>=0)store.set(remap(i),value);
      }
      past=past.map(remap).filter(i=>i>=0);
      future=future.map(remap).filter(i=>i>=0);
      if(playOrigin)playOrigin.view=remap(playOrigin.view);
      view=remap(view);
      if(view<0){view=0;selected.clear();filters.reset(false);}
    }
  }
  $('views').replaceChildren();
  $('view').replaceChildren();
  groups.forEach((group,i)=>{
    $('view').add(new Option((group.folder?'▸ ':'')+group.path,i));
    if(i>=3)return;
    const button=node('button');
    button.append(node('span','clip',group.path),node('small','',group.ids.length.toLocaleString()));
    button.onclick=()=>choose(i);
    button.onkeydown=e=>{
      if(e.key==='ArrowDown'||e.key==='ArrowUp'){
        e.preventDefault();
        if(i===2&&e.key==='ArrowDown')tree.first();
        else $('views').children[i+(e.key==='ArrowDown'?1:-1)]?.focus();
      }else if(e.key==='ArrowRight'){
        e.preventDefault();choose(i);jump(current);
      }
    };
    $('views').append(button);
  });
  if(!tree || initial || refresh) {
    tree?.destroy();
    tree=playlistTree({root:$('lists'),groups,select:i=>choose(i),enter:()=>move(current)});
  }
  restoring=true;
  filters.update(catalog.tracks);
  restoring=false;
  choose(groups[view]?view:0,initial?'initial':refresh?'refresh':'edit');
  if(hadFocus && visible.length)move(current);
}
function memberships() {
  if(!visible.length)return;
  const id=visible[current], options=$('memberOptions');
  $('memberTrack').textContent=[tags(id).artist,title(id)].filter(Boolean).join(' · ');
  options.replaceChildren();
  groups.forEach((group,i)=>{
    if(i<3||group.folder||!group.ids.includes(id))return;
    const button=node('button','',group.parts.join('  ›  '));
    button.onclick=()=>{
      $('members').close();
      choose(i);
      if(!visible.includes(id))filters.reset();
      jump(visible.indexOf(id));
    };
    options.append(button);
  });
  if(!options.children.length)options.textContent='No imported playlists contain this track.';
  $('members').showModal();
}
function reveal() {
  if(!playerId)return;
  const origin=playOrigin && groups[playOrigin.view]?.ids[playOrigin.pos]===playerId
    ?playOrigin.view:groups.findIndex(g=>g.ids.includes(playerId));
  if(origin<0){notify('The playing track is no longer in this library.',true);return;}
  if(view!==origin)choose(origin);
  if(!visible.includes(playerId))filters.reset();
  const i=entries.findIndex(e=>e.pos===playOrigin?.pos&&e.id===playerId);
  jump(i<0?visible.indexOf(playerId):i);
}
function configure() {
  $('density').value=layout.height;
  $('sortBy').replaceChildren(new Option('Original order','position'));
  for(const [k,[label]] of Object.entries(columns))if(k!=='position')$('sortBy').add(new Option(label,k));
  $('sortBy').value=sorting[0]?.key||'position';
  $('direction').value=sorting[0]?.dir||1;
  $('direction').disabled=!sorting.length;
  $('fieldsList').replaceChildren();
  layout.order.forEach((key,i)=>{
    const line=node('div','setting'), label=node('label'), check=node('input');
    check.type='checkbox'; check.checked=layout.show.includes(key);check.disabled=key==='title';
    check.onchange=()=>{
      layout.show=layout.show.filter(k=>k!==key);
      if(check.checked)layout.show.push(key);
      relayout();
    };
    label.append(check,document.createTextNode(columns[key][0]));
    const width=node('input');width.type='number';width.min=minimum(key);width.max=650;
    width.value=layout.width[key]||columns[key][1];
    width.setAttribute('aria-label',columns[key][0]+' width');
    width.onchange=()=>{
      width.value=layout.width[key]=Math.min(650,Math.max(minimum(key),Math.round(+width.value)));
      sizeTable();saveLayout();
    };
    line.append(label,width);
    for(const d of [-1,1]) {
      const b=node('button','',d<0?'↑':'↓');
      b.disabled=!layout.order[i+d];
      b.setAttribute('aria-label','Move '+columns[key][0]+(d<0?' left':' right'));
      b.onclick=()=>{
        layout.order.splice(i,1); layout.order.splice(i+d,0,key);
        relayout();configure();
        const target=$('fieldsList').children[i+d].querySelectorAll('button');
        (target[+(d>0)].disabled?target[+(d<0)]:target[+(d>0)]).focus();
      };
      line.append(b);
    }
    $('fieldsList').append(line);
  });
}
function relayout() {
  sizeTable();saveLayout();headings();
  if(groups)render('layout');
}
function wireControls() {
  readLayout();sizeTable();
  resizeHandle($('split'),null,()=>$('split').previousElementSibling.offsetWidth);
  $('split').onkeydown=e=>{
    if(!['ArrowLeft','ArrowRight'].includes(e.key))return;
    e.preventDefault();layout.sidebar+=e.key==='ArrowLeft'?-12:12;sizeTable();saveLayout();
  };
  $('columns').onclick=()=>{configure();$('layout').showModal();};
  $('doneLayout').onclick=()=>$('layout').close();
  $('density').onchange=()=>{layout.height=+$('density').value;relayout();move(current,false);};
  $('defaults').onclick=()=>{layout=defaults();relayout();configure();};
  $('direction').onchange=$('sortBy').onchange=()=>{
    if(!groups)return;
    orderBy($('sortBy').value,false,+$('direction').value);
    $('direction').disabled=!sorting.length;
  };
  $('resetSort').onclick=()=>orderBy('position');
  $('view').onchange=()=>choose(+$('view').value);
  $('back').onclick=()=>navigate(past,future);
  $('forward').onclick=()=>navigate(future,past);
  $('reveal').onclick=reveal;
  $('inLists').onclick=memberships;
  $('closeMembers').onclick=()=>$('members').close();
  $('memberOptions').onkeydown=e=>{
    if(!['ArrowUp','ArrowDown'].includes(e.key))return;
    e.preventDefault();
    (e.key==='ArrowUp'?e.target.previousElementSibling:e.target.nextElementSibling)?.focus();
  };
  $('match').onclick=()=>{
    const state=filters.snapshot();
    if(state.reference && (!entries[current] ||
        (state.reference.id===entries[current].id && state.reference.pos===entries[current].pos)))
      return unmatch(state.reference);
    if(!visible.length)return;
    const t=tags(visible[current]), bpm=Number(t.bpm);
    if(!(bpm>0))return;
    const {id,pos}=entries[current];
    const prior=state.reference?.prior||{min:state.min,max:state.max,key:state.key,compatible:state.compatible};
    state.min=String(Math.floor(bpm*9.7)/10);
    state.max=String(Math.ceil(bpm*10.3)/10);
    state.key=(t.key||'').toLowerCase();
    state.compatible=/^(?:1[0-2]|[1-9])[ab]$/.test(state.key);
    const caption=['Matching '+title(id),bpm.toFixed(1)+' BPM',t.key].filter(Boolean).join(' · ');
    state.reference={id,pos,caption,prior,min:state.min,max:state.max,key:state.key,compatible:state.compatible};
    filters.restore(state,true);
    jump(entries.findIndex(e=>e.pos===pos));
  };
  $('all').onchange=()=>selectAll($('all').checked);
  $('scroll').onscroll=()=>{
    if(!pendingFrame) pendingFrame=requestAnimationFrame(()=>{pendingFrame=0;windowRows();});
  };
  new ResizeObserver(()=>{pageStart=-1;windowRows();}).observe($('scroll'));
  narrowScreen.onchange=relayout;
  search.onkeydown=e=>{
    if(['ArrowDown','Enter'].includes(e.key)){e.preventDefault();jump(0);}
    if(e.key==='Escape'){e.preventDefault();if(search.value){search.value='';search.dispatchEvent(new Event('input'));}else move(current);}
  };
  rows.onkeydown=e=>{
    const key=e.key.toLowerCase();
    if((e.ctrlKey||e.metaKey)&&key==='a')selectAll(true);
    else if((e.ctrlKey||e.metaKey)&&key==='c'){
      const ids=selected.size?[...new Set(visible.filter(id=>selected.has(id)))]:[visible[current]];
      const text=ids.map(id=>[tags(id).artist,title(id)].filter(Boolean).join(' – ')).join('\n');
      navigator.clipboard?.writeText(text).then(()=>notify('Copied '+ids.length+' tracks')).catch(()=>notify('Clipboard unavailable.',true));
    }
    else if(e.ctrlKey||e.metaKey||e.altKey)return;
    else if(key==='arrowleft'&&!matchMedia('(max-width:860px)').matches)tree.focus();
    else if(['arrowdown','arrowup','home','end','pageup','pagedown'].includes(key)){
      const step=Math.max(1,Math.floor($('scroll').clientHeight/rowHeight())-2);
      const amount=key.startsWith('page')?step:1;
      move(key==='home'?0:key==='end'?visible.length-1:current+(key.endsWith('down')?amount:-amount));
      if(e.shiftKey)range();else {anchor=current;rangeBase=null;}
    }else if(key==='x')toggle(visible[current]);
    else if(key==='enter')listen(visible[current]);
    else if(key===' ')listen(playerId||visible[current]);
    else if(key==='escape')selectAll(false);
    else return;
    e.preventDefault();
  };
  document.onkeydown=e=>{
    if(!groups||e.defaultPrevented||document.querySelector('dialog[open]')||e.isComposing)return;
    const key=e.key.toLowerCase();
    if((e.ctrlKey||e.metaKey)&&key==='k'){
      e.preventDefault();
      if(!$('studio').hidden&&!$('lists').offsetWidth)studio.close();
      if(!$('lists').offsetWidth)$('view').focus();else tree.find();
      return;
    }
    if(studio.keyboard(e))return;
    if(e.target.matches('input:not([type=checkbox]),select,textarea,audio'))return;
    if(e.altKey&&['ArrowLeft','ArrowRight'].includes(e.key)){
      e.preventDefault();if(key==='arrowleft')navigate(past,future);else navigate(future,past);return;
    }
    if(e.ctrlKey||e.metaKey||e.altKey)return;
    if(key==='['||key===']'){e.preventDefault();stepTrack(key==='['?-1:1);return;}
    if((key===','||key==='.')&&Number.isFinite(audio.duration)){
      e.preventDefault();
      audio.currentTime=Math.max(0,Math.min(audio.duration,audio.currentTime+(key===','?-10:10)));
      return;
    }
    if(key===' ' && !e.target.closest('button,[role=treeitem]') && playerId){e.preventDefault(); listen(playerId);}
    else if(key==='/'){e.preventDefault();search.focus();search.select();}
    else if(key==='?')$('keys').showModal();
    else if(e.target.closest('#lists'))return;
    else if(key==='m'){
      if($('match').disabled)notify('Choose a track with a BPM to match.');
      else $('match').click();
    }
    else if(key==='t'&&visible.length){e.preventDefault();openTagPicker();}
    else if((key==='a'||key==='d')&&view===1&&visible.length&&!e.repeat){
      e.preventDefault();$(key==='a'?'approve':'dismiss').click();
    }
    else if(visible.length && !e.target.closest('#head,[role=separator]') &&
      ['x','arrowup','arrowdown','pageup','pagedown','home','end'].includes(key)){
      move(current);rows.onkeydown(e);
    }
    else if(key==='f'){e.preventDefault();filters.focus();}
    else if(key==='j')reveal();
    else if(key==='p')memberships();
    else if(key==='e'&&visible.length){e.preventDefault();openEdit();}
  };
}
function showCatalog(data,local=false) {
  const first=!catalog, same=!first&&catalog.revision===data.revision;
  if(!first && catalog.revision>data.revision) {
    notify('Hub is behind the saved revision. Showing the read-only copy.',true);
    return;
  }
  const marked=selected.size;
  catalog=data;
  if(!same)rebuild(first,!first);
  document.body.classList.toggle('readonly',!!data.offline);
  notify(local?'Saved library · Connecting…':data.offline?'Offline · Saved revision '+data.revision+' · Read only. Reload to reconnect.':'');
  if(marked!==selected.size)notify('Library changed. Check the remaining selection before editing.',true);
  studio.load();
  connectionStatus();
  if(first && local) $('revision').textContent='Saved · '+data.revision;
  else $('revision').textContent='Revision '+data.revision;
}
function unmatch({id,pos,prior}) {
  filters.restore({...filters.snapshot(),...prior,reference:null},true);
  jump(entries.findIndex(e=>e.id===id&&e.pos===pos));
  return true;
}
function startLibrary() {
  wireControls();
  filters=libraryFilters({root:$('filters'),search,onChange:()=>render(),onExit:()=>visible.length?move(current):search.focus(),onUnmatch:unmatch,onResults:()=>visible.length?jump(0):search.focus()});
  if(central && 'serviceWorker' in navigator)navigator.serviceWorker.register('/worker.js').catch(()=>{});
  const live=request('/catalog');
  const snapshot=(central||location.origin===helperOrigin)?
    request((central?helperOrigin:'')+'/snapshot').catch(()=>null):Promise.resolve(null);
  let settled=false;
  snapshot.then(data=>{
    if(!data)return;
    if(central)savedTracks=data.tracks;
    if(!settled)showCatalog(data,true);
    else if(catalog)connectionStatus();
  });
  live.then(data=>{settled=true;showCatalog(data);}).catch(async error=>{
    settled=true;
    const stored=await snapshot;
    if(stored){showCatalog(stored);return;}
    $('empty').textContent='Unable to load the library. Reload to try again.';
    notify(error.message,true);
  });
}
