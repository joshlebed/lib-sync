/* The imported parts are authoritative. A slash in a folder name is ordinary text. */
function playlistTree({root, groups, select, enter}) {
  const top = [], folders = new Map(), items = new Map();
  const fold = text => text.normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase();
  // Index folders before placing playlists. Insert each branch at the position
  // of its first playlist, retaining sibling order and duplicate playlist names.
  for (let i = 0; i < groups.length; i++) {
    const group = groups[i];
    const parts = group.parts?.length ? group.parts : [group.path];
    const item = {
      index: i, parts, label: parts.at(-1), text: fold(parts.join(' ')),
      folder: !!group.folder, children: [], count: group.ids.length
    };
    items.set(i, item);
    if (item.folder) folders.set(JSON.stringify(parts), item);
  }
  function place(item) {
    if (item.placed) return;
    const parent = folders.get(JSON.stringify(item.parts.slice(0,-1)));
    if (parent) place(parent);
    item.parent = parent;
    item.depth = parent ? parent.depth + 1 : 0;
    (parent ? parent.children : top).push(item);
    item.placed = true;
  }
  for (const item of items.values()) place(item);

  // Store opaque folder keys so insertions do not shift expansion to unrelated branches.
  function folderKey(item) {
    let h=2166136261;
    for(const c of JSON.stringify(item.parts))h=Math.imul(h^c.codePointAt(0),16777619);
    return h>>>0;
  }
  const storageKey = 'libsync.tree.expanded.v2';
  let expanded = new Set();
  try {
    const positions = JSON.parse(localStorage.getItem(storageKey));
    if (Array.isArray(positions)) for(const item of folders.values()) if(positions.includes(folderKey(item)))expanded.add(item.index);
  } catch { /* Storage can be disabled in private windows. */ }
  function save() {
    try { localStorage.setItem(storageKey, JSON.stringify([...expanded].map(i=>folderKey(items.get(i))))); } catch {}
  }

  root.innerHTML = `
    <div class="tree-heading">
      <span>Playlists</span>
      <button type="button" aria-label="Expand all folders" title="Expand all folders">
        <svg viewBox="0 0 16 16"><path d="M5 2h9v9M2 5h9v9H2ZM4.5 9.5h4m-2-2v4"/></svg>
      </button>
      <button type="button" aria-label="Collapse all folders" title="Collapse all folders">
        <svg viewBox="0 0 16 16"><path d="M5 2h9v9M2 5h9v9H2ZM4.5 9.5h4"/></svg>
      </button>
    </div>
    <div class="tree-search">
      <svg viewBox="0 0 16 16"><circle cx="6.7" cy="6.7" r="4.6"/><path d="m10.2 10.2 3.8 3.8"/></svg>
      <input type="search" role="combobox" aria-autocomplete="list" aria-haspopup="tree"
        aria-controls="playlistTree" aria-expanded="true" placeholder="Find playlist" aria-label="Find playlist" autocomplete="off" spellcheck="false">
    </div>
    <div id="playlistTree" role="tree" aria-label="Playlists"></div>
    <div class="tree-empty" role="status" hidden></div>`;
  const [show, hide] = root.querySelectorAll('button');
  const input = root.querySelector('input');
  const tree = root.querySelector('[role=tree]');
  const empty = root.querySelector('[role=status]');
  const closedBySearch = new Set();
  let active, cursor, visible = [], candidates = [], query = '', type = '', typedAt = 0;
  const isOpen = item => query ? !closedBySearch.has(item.index) : expanded.has(item.index);
  function reveal(item) {
    for (let parent = item?.parent; parent; parent = parent.parent) {
      expanded.add(parent.index);
      closedBySearch.delete(parent.index);
    }
  }

  for (const item of items.values()) {
    const row = item.row = document.createElement('div');
    row.setAttribute('role', 'treeitem');
    row.setAttribute('aria-level', item.depth + 1);
    row.setAttribute('aria-label', item.label);
    row.setAttribute('aria-description', item.count + (item.count === 1 ? ' track' : ' tracks'));
    row.dataset.index = item.index;
    row.id = 'playlist-' + item.index;
    row.style.setProperty('--depth', item.depth);
    row.title = item.parts.join(' / ');
    const branch = item.children.length > 0;
    const glyph = item.folder
      ? '<path d="M1.5 4V3h5l1.5 2h6.5v8h-13Z"/>'
      : '<path d="M2 3h12M2 7h12M2 11h7"/><path d="M12 10v4l3-2Z" fill="currentColor"/>';
    row.innerHTML = `
      <span class="tree-toggle" aria-hidden="true">${branch ? '<svg viewBox="0 0 16 16"><path d="m6 4 4 4-4 4"/></svg>' : ''}</span>
      <svg class="tree-icon" viewBox="0 0 16 16" aria-hidden="true">${glyph}</svg>
      <span class="tree-name"></span><small></small>`;
    row.querySelector('.tree-name').textContent = item.label;
    row.querySelector('small').textContent = item.count.toLocaleString();
    row.onclick = event => {
      focusItem(item);
      if (branch && event.target.closest('.tree-toggle')) toggle(item);
      else choose(item);
    };
    row.onkeydown = event => navigate(event, item);
  }

  function highlight() {
    if (document.activeElement === input && cursor) {
      input.setAttribute('aria-activedescendant', cursor.row.id);
      cursor.row.scrollIntoView({block:'nearest'});
    } else input.removeAttribute('aria-activedescendant');
  }
  input.onfocus = input.onblur = highlight;
  function setCursor(item) {
    if (cursor) cursor.row.tabIndex = -1;
    cursor = item;
    if (cursor) cursor.row.tabIndex = 0;
    highlight();
  }
  function focusItem(item) {
    if (!item) return;
    setCursor(item);
    item.row.focus({preventScroll:true});
    item.row.scrollIntoView({block:'nearest'});
  }
  function render() {
    const restoreFocus = tree.contains(document.activeElement);
    const scroll = tree.scrollTop;
    const terms = query.split(/\s+/);
    const matches = new Set(), direct = new Set();
    if (query) {
      for (const item of items.values()) {
        if (!terms.every(term => item.text.includes(term))) continue;
        direct.add(item);
        for (let p = item; p; p = p.parent) matches.add(p);
      }
    }
    const fragment = document.createDocumentFragment();
    visible = [];
    function walk(children) {
      const siblings = query ? children.filter(item => matches.has(item)) : children;
      siblings.forEach((item, i) => {
        const row = item.row;
        row.classList.remove('tree-containing');
        row.tabIndex = -1;
        row.setAttribute('aria-selected', item === active);
        row.setAttribute('aria-posinset', i+1);
        row.setAttribute('aria-setsize', siblings.length);
        if (item.children.length) row.setAttribute('aria-expanded', isOpen(item));
        visible.push(item);
        fragment.append(row);
        if (item.children.length && isOpen(item)) walk(item.children);
      });
    }
    walk(query ? top : top.filter(item=>item.index>=3));
    tree.replaceChildren(fragment);
    tree.scrollTop = scroll;
    while (cursor && !visible.includes(cursor)) cursor = cursor.parent;
    candidates = query ? visible.filter(item => direct.has(item)) : visible;
    setCursor(cursor || candidates[0] || visible[0]);
    if (restoreFocus && cursor) focusItem(cursor);
    empty.hidden = !!visible.length;
    empty.textContent = query ? 'No matching playlists' : 'No playlists';
    const branches = visible.filter(item => item.children.length);
    show.disabled = !branches.some(item => !isOpen(item));
    hide.disabled = !branches.some(isOpen);
    for (let p = active?.parent; p; p = p.parent) {
      if (visible.includes(p) && !isOpen(p)) p.row.classList.add('tree-containing');
    }
  }

  function toggle(item) {
    if (!item.children.length) return;
    const state = query ? closedBySearch : expanded;
    if (!state.delete(item.index)) state.add(item.index);
    if (!query) save();
    render();
  }
  function all(open) {
    const restoreFocus = document.activeElement === (open ? show : hide);
    for (const item of items.values()) {
      if (!item.children.length) continue;
      if (query) {
        if (open) closedBySearch.delete(item.index);
        else closedBySearch.add(item.index);
      } else if (open) expanded.add(item.index);
      else expanded.delete(item.index);
    }
    if (!query) save();
    render();
    if (restoreFocus) (open ? hide : show).focus();
    cursor?.row.scrollIntoView({block:'nearest'});
  }
  show.onclick = () => all(true);
  hide.onclick = () => all(false);

  function choose(item) {
    if (item.children.length && !isOpen(item)) toggle(item);
    select(item.index);
  }
  function commitChoice(item) {
    if (input.value) {
      input.value = query = '';
      closedBySearch.clear();
      reveal(item);
      save();
      render();
    }
    focusItem(item);
    choose(item);
    enter();
  }
  function search() {
    query = fold(input.value.trim());
    closedBySearch.clear();
    cursor = query ? null : active;
    render();
    if (!cursor) tree.scrollTop = 0;
  }
  input.oninput = search;
  input.onkeydown = event => {
    if (event.isComposing) return;
    if (event.key === 'Escape') {
      input.value = '';
      search();
      focusItem(cursor);
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      const i = candidates.indexOf(cursor);
      const next = event.key === 'ArrowDown' ? i + 1 : i < 0 ? candidates.length - 1 : i - 1;
      if (candidates[next]) setCursor(candidates[next]);
    } else if (event.key === 'Enter' && cursor) commitChoice(cursor);
    else return;
    event.preventDefault();
    event.stopPropagation();
  };

  function navigate(event, item) {
    if (event.altKey || event.metaKey || event.ctrlKey || event.isComposing) return;
    const i = visible.indexOf(item);
    switch (event.key) {
      case 'ArrowDown': focusItem(visible[i+1]); break;
      case 'ArrowUp':
        if(i>0)focusItem(visible[i-1]);
        else document.querySelector('#views button:last-child')?.focus();
        break;
      case 'Home': focusItem(visible[0]); break;
      case 'End': focusItem(visible.at(-1)); break;
      case 'ArrowRight':
        if (!item.children.length) {
          if (item !== active) choose(item);
          enter();
        } else if (!isOpen(item)) toggle(item);
        else focusItem(visible[i+1]);
        break;
      case 'ArrowLeft':
        if (item.children.length && isOpen(item)) toggle(item);
        else focusItem(item.parent);
        break;
      case ' ': choose(item); break;
      case 'Enter': commitChoice(item); break;
      case 'Escape':
        if (!query) return;
        input.value = '';
        search();
        break;
      default: {
        if (event.key.length !== 1 || '/ ?[],.'.includes(event.key)) return;
        const now = performance.now(), letter = fold(event.key);
        type = now - typedAt > 700 || type === letter ? letter : type + letter;
        typedAt = now;
        const next = [...visible.slice(i+1), ...visible.slice(0,i+1)];
        focusItem(next.find(candidate => fold(candidate.label).startsWith(type)));
      }
    }
    event.preventDefault();
    event.stopPropagation();
  }

  render();
  return {
    activate(index) {
      active = items.get(index);
      if (active) {
        // Back/forward or a playlist picker can select a row hidden by the query.
        if (query && !visible.includes(active)) {
          query = input.value = '';
          closedBySearch.clear();
        }
        reveal(active);
        cursor = active;
        save();
      }
      render();
      if (active && visible.includes(active)) active.row.scrollIntoView({block:'nearest'});
    },
    focus() {
      if (cursor) focusItem(cursor);
      else input.focus();
    },
    first() { if(visible.length)focusItem(visible[0]);else input.focus(); },
    find() {
      input.focus();
      input.select();
    },
    destroy() { root.replaceChildren(); }
  };
}
