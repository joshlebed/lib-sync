// Keep the search index and all filter choices on this device.
function libraryFilters({root, search, onChange, onExit, onUnmatch, onResults}) {
  const toggle = document.getElementById('filterToggle');
  root.innerHTML = `
    <div id="filterPanel" role="group" aria-label="Track filters" hidden>
      <div class="filterPair"><span>BPM</span>
        <input id="bpmMin" type="number" min="0" step="any" placeholder="Min" aria-label="Minimum BPM">
        <span>–</span>
        <input id="bpmMax" type="number" min="0" step="any" placeholder="Max" aria-label="Maximum BPM">
      </div>
      <div class="filterPair">
        <select id="keyFilter" aria-label="Key"></select>
        <label title="Same Camelot number or one step either way in the same letter">
          <input type="checkbox" id="compatible" disabled>Compatible
        </label>
      </div>
      <select id="ratingFilter" aria-label="Rating">
        <option value="">Any rating</option><option value="0">Unrated</option>
        <option value="1">1 ★ or more</option><option value="2">2 ★ or more</option>
        <option value="3">3 ★ or more</option><option value="4">4 ★ or more</option>
        <option value="5">5 ★</option>
      </select>
      <select id="genreFilter" aria-label="Genre"></select>
      <div class="filterPair">
        <select id="labelFilter" aria-label="Add tag filter"></select>
        <select id="labelMode" aria-label="Match tags" disabled>
          <option value="all">All</option><option value="any">Any</option>
        </select>
      </div>
      <select id="needs" aria-label="Missing metadata">
        <option value="">Any completeness</option>
        <option value="labels">No tags</option><option value="rating">Unrated</option>
        <option value="genre">No genre</option><option value="any">Needs tags, genre or rating</option>
      </select>
      <button id="savedFilters">Saved filters</button>
    </div>
    <div id="filterSummary" hidden>
      <div id="filterChips" role="group" aria-label="Active filters"></div>
      <span id="filterWarning" role="alert" hidden>Check BPM range</span>
      <button type="button" id="clearFilters">Clear all</button>
    </div>`;
  const get = id => root.querySelector('#' + id);
  const panel = get('filterPanel'), summary = get('filterSummary'), warning = get('filterWarning');
  const needs=get('needs');
  const chips = get('filterChips'), clear = get('clearFilters');
  const min = get('bpmMin'), max = get('bpmMax'), key = get('keyFilter');
  const compatible = get('compatible'), rating = get('ratingFilter'), genre = get('genreFilter');
  const label = get('labelFilter'), mode = get('labelMode');
  const selected = new Set(), index = new Map();
  const sort = new Intl.Collator(undefined, {numeric:true, sensitivity:'base'});
  const fold = value => String(value ?? '').normalize('NFKD').replace(/\p{M}/gu,'').toLowerCase().trim();
  const numbers = new Set(['rating','year','bpm','plays','duration','bitrate']);
  const aliases = new Map([['tag','labels'],['label','recordlabel'],['tags','labels'],
    ['file','filename'],['comment','comments'],['name','title'],['date','added'],['publisher','recordlabel']]);
  const fields = new Set(['title','artist','album','key','genre','labels','comments','filename','added','remixer','composer','kind','mix','recordlabel',...numbers]);
  let tests = [], allowedKeys = new Set(), lower, upper, invalid = false;
  let labels = new Map();
  let useBpm, genreValue, stars, anyLabel;

  function textTest(field, value) {
    if(field==='duration')value=value.replace(/(\d+):([0-5]\d)/g,(_,m,s)=>String(+m*60 + +s));
    if(field==='added'){
      const date=/^(>=|<=|>|<)(\d{4}(?:-\d{2}){0,2})$/.exec(value);
      if(date)return row=>{
        const day=row.added.slice(0,date[2].length);
        return !!day && ({'>':day>date[2],'<':day<date[2],'>=':day>=date[2],'<=':day<=date[2]})[date[1]];
      };
    }
    if (numbers.has(field)) {
      const range = /^(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)$/.exec(value);
      if (range) return row => row[field] !== '' && +row[field] >= +range[1] && +row[field] <= +range[2];
      const match = /^(>=|<=|>|<|=)?(\d+(?:\.\d+)?)$/.exec(value);
      if (match) {
        const bound = +match[2];
        const compare = {'>=':n => n >= bound, '<=':n => n <= bound,
          '>':n => n > bound, '<':n => n < bound, '=':n => n === bound}[match[1] || '='];
        return row => row[field] !== '' && compare(+row[field]);
      }
    }
    if (field === 'labels') return row => row.tags.has(value);
    if (field === 'key') return row => row.key === value;
    return row => row[field].includes(value);
  }

  // A quoted phrase is one token. Incomplete quotes stay useful while typing.
  function parse(query) {
    const tokens = fold(query).match(/(?:[^"\s]+|"[^"]*"?)+/g) || [];
    return tokens.flatMap(token => {
      const exclude = token.startsWith('-') && token.length > 1;
      const term = token.slice(exclude ? 1 : 0);
      const name = term.slice(0, term.indexOf(':'));
      const field = aliases.get(name) || name;
      const scoped = term.includes(':') && fields.has(field);
      const value = (scoped ? term.slice(name.length + 1) : term).replaceAll('"','');
      if (!value) return [];
      const test = textTest(scoped ? field : 'all',value);
      return [exclude ? row => !test(row) : test];
    });
  }

  function options(select, first, choices) {
    const prior = select.value;
    const items = [...choices].sort((a,b) => sort.compare(a[1],b[1]));
    // Preserve an active filter even when an edit removes the last match.
    if (prior && !choices.has(prior)) items.unshift([prior,select.selectedOptions[0].text]);
    select.replaceChildren(new Option(first,''), ...items.map(([value,text]) => new Option(text,value)));
    select.value = prior;
  }

  function update(tracks) {
    const genres = new Map(), keys = new Map();
    labels = new Map();
    index.clear();
    for (const [id,item] of Object.entries(tracks)) {
      const source = item.tags;
      const row = {};
      for (const field of fields) row[field] = fold(source[field]);
      row.filename = fold(item.name);
      row.recordlabel = fold(source.label);
      // Imported My Tag comments duplicate the initial labels. After a label
      // edit, searching them would resurrect removed tags in the results.
      if (/^\/\*[^*]*\*\/$/.test(row.comments) && source.labels != null) row.comments = '';
      row.rating ||= '0';
      if (+row.bpm>0) row.bpm=(+row.bpm).toFixed(1);
      row.tags = new Set();
      for (const text of (source.labels || '').split(',')) {
        const value = fold(text);
        if (value) {
          labels.set(value,text.trim());
          row.tags.add(value);
        }
      }
      if (row.genre) genres.set(row.genre,source.genre.trim());
      if (row.key) keys.set(row.key,source.key.trim());
      row.all = [...fields].filter(f=>!numbers.has(f)||f==='bpm'||f==='year').map(field => row[field]).join('\n');
      index.set(id,row);
    }
    options(key,'Any key',keys);
    options(genre,'Any genre',genres);
    options(label,'Add tag…',labels);
    sync(false);
  }

  function removeChip(text, remove) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = text;
    button.title = button.ariaLabel = 'Remove ' + text;
    button.onclick = () => {
      const index = Array.from(chips.children).indexOf(button);
      if(remove()===true)return;
      sync();
      (chips.children[index] || chips.lastElementChild || toggle).focus();
    };
    chips.append(button);
  }

  let reference=null;
  function sync(emit = true) {
    tests = parse(search.value);
    lower = min.value === '' ? 0 : min.valueAsNumber;
    upper = max.value === '' ? Infinity : max.valueAsNumber;
    useBpm = Boolean(min.value || max.value);
    genreValue = genre.value;
    stars = rating.value;
    anyLabel = mode.value === 'any';
    invalid = !min.validity.valid || !max.validity.valid || lower > upper;
    warning.hidden = !invalid;
    for (const input of [min,max]) input.setAttribute('aria-invalid',String(invalid));
    allowedKeys = new Set();
    const wheel = /^([1-9]|1[012])([ab])$/.exec(key.value);
    compatible.disabled = !wheel;
    if (!wheel) compatible.checked = false;
    if (key.value) allowedKeys.add(key.value);
    if (compatible.checked) {
      const n = Number(wheel[1]), letter = wheel[2];
      allowedKeys.add(n + (letter === 'a' ? 'b' : 'a'));
      allowedKeys.add((n % 12 + 1) + letter);
      allowedKeys.add(((n + 10) % 12 + 1) + letter);
    }
    mode.hidden = mode.disabled = selected.size < 2;
    if(reference && (reference.min!==min.value || reference.max!==max.value ||
      reference.key!==key.value || reference.compatible!==compatible.checked))reference=null;
    for (const option of label.options) option.disabled = selected.has(option.value);
    chips.replaceChildren();
    if(reference) removeChip(reference.caption,()=>onUnmatch(reference));
    else if (min.value || max.value || invalid) {
      const bounds = !min.value ? '≤ ' + max.value : !max.value ? '≥ ' + min.value : min.value + '–' + max.value;
      removeChip('BPM ' + bounds, () => { min.value = max.value = ''; });
    }
    if (!reference && key.value) removeChip(key.selectedOptions[0].text + (compatible.checked ? ' + compatible' : ''), () => { key.value = ''; });
    for (const select of [genre,rating,needs]) {
      if (select.value) removeChip(select.selectedOptions[0].text, () => { select.value = ''; });
    }
    for (const value of selected) removeChip(labels.get(value) || value, () => selected.delete(value));
    const count = chips.childElementCount;
    if(search.value.trim())removeChip(search.value.trim(),()=>{search.value='';});
    toggle.dataset.count = count || '';
    summary.hidden = !count && !search.value.trim();
    if (emit) onChange();
  }

  function matches(id) {
    const row = index.get(id);
    if (!row || invalid) return false;
    if(needs.value){
      const gaps={labels:!row.tags.size,genre:!row.genre,rating:row.rating==='0'};
      if(needs.value==='any'?!Object.values(gaps).some(Boolean):!gaps[needs.value])return false;
    }
    if (useBpm && !(+row.bpm > 0 && +row.bpm >= lower && +row.bpm <= upper)) return false;
    if (allowedKeys.size && !allowedKeys.has(row.key)) return false;
    if (stars && !(stars === '0' ? row.rating === '0' : +row.rating >= +stars)) return false;
    if (genreValue && genreValue !== row.genre) return false;
    if (selected.size) {
      let count = 0;
      for (const value of selected) if (row.tags.has(value)) count++;
      if (anyLabel ? !count : count !== selected.size) return false;
    }
    return tests.every(test => test(row));
  }

  function reset(emit = true) {
    reference=null;
    search.value = min.value = max.value = genre.value = key.value = rating.value = label.value = '';
    compatible.checked = false;
    needs.value='';
    mode.value = 'all';
    selected.clear();
    sync(emit);
  }

  function snapshot() {
    return {
      reference, needs:needs.value, search:search.value, min:min.value, max:max.value, key:key.value, compatible:compatible.checked,
      genre:genre.value, rating:rating.value, labels:[...selected], mode:mode.value
    };
  }

  function restore(state, emit = false) {
    if (!state) return reset(emit);
    reference=state.reference||null;
    search.value = state.search;
    min.value = state.min;
    max.value = state.max;
    for (const [select,value] of [[key,state.key],[genre,state.genre]]) {
      if (value && !Array.from(select.options).some(option => option.value === value)) {
        select.add(new Option(value,value));
      }
      select.value = value;
    }
    needs.value=state.needs||'';
    rating.value = state.rating;
    mode.value = state.mode;
    compatible.checked = state.compatible;
    selected.clear();
    for (const value of state.labels) selected.add(value);
    sync(emit);
  }

  function expand(open) {
    panel.hidden = !open;
    toggle.setAttribute('aria-expanded',String(open));
  }
  function focus() {
    expand(true);
    min.focus();
  }

  toggle.setAttribute('aria-controls','filterPanel');
  toggle.onclick = () => {
    if (panel.hidden) focus();
    else expand(false);
  };
  root.onkeydown = e => {
    if([min,max].includes(e.target) && ['Enter','ArrowDown'].includes(e.key)){
      e.preventDefault();e.stopPropagation();onResults();return;
    }
    if (e.key === 'Escape' && !panel.hidden) {
      e.preventDefault();
      e.stopPropagation();
      expand(false);
      if(onExit)onExit();else toggle.focus();
    }
  };
  search.oninput = () => sync();
  for (const field of [min,max]) field.oninput = () => sync();
  for (const field of [key,compatible,rating,genre,mode,needs]) field.onchange = () => sync();
  label.onchange = () => {
    if (label.value) selected.add(label.value);
    label.value = '';
    sync();
  };
  clear.onclick = () => {
    reset();
    search.focus();
  };
  const presets=$('presets'), storage='libsync.filters.1';
  let saved=[];
  try{
    const parsed=JSON.parse(localStorage.getItem(storage));
    if(Array.isArray(parsed))saved=parsed.filter(p=>typeof p?.name==='string'&&Array.isArray(p.state?.labels));
  }catch{}
  function persist(next){
    try{localStorage.setItem(storage,JSON.stringify(next));}
    catch{$('presetError').textContent='Browser storage is unavailable.';return;}
    saved=next;
    drawSaved();
  }
  function drawSaved(){
    const list=$('presetList');
    list.replaceChildren();
    for(const item of saved){
      const row=node('div','line');
      const use=node('button','clip',item.name), remove=node('button','','Delete');
      use.onclick=()=>{
        restore(item.state,true);
        presets.close();
        onResults();
      };
      remove.setAttribute('aria-label','Delete '+item.name);
      remove.onclick=()=>{
        if(remove.textContent==='Confirm')persist(saved.filter(p=>p!==item));
        else remove.textContent='Confirm';
      };
      row.append(use,remove);
      list.append(row);
    }
    if(!saved.length)list.textContent='No saved filters yet.';
  }
  get('savedFilters').onclick=()=>{
    $('presetError').textContent='';
    $('presetName').value='';
    $('storePreset').disabled=invalid||summary.hidden;
    $('presetName').disabled=invalid||summary.hidden;
    $('presetName').placeholder=invalid||summary.hidden?'Set filters or search first':'Name this filter';
    drawSaved();
    presets.showModal();
  };
  $('presetClose').onclick=()=>presets.close();
  $('presetForm').onsubmit=e=>{
    e.preventDefault();
    const name=$('presetName').value.trim();
    if(!name||summary.hidden||invalid)return;
    if(saved.some(p=>fold(p.name)===fold(name))){
      $('presetError').textContent='That name is taken.';return;
    }
    $('presetError').textContent='';
    persist([...saved,{name,state:{...snapshot(),reference:null}}]);
    $('presetName').value='';
  };
  expand(false);
  sync(false);
  return {update,matches,reset,snapshot,restore,active:() => !summary.hidden,focus};
}
