const get = id => document.getElementById('bt-' + id);
const {trees, sheets, catalogs} = JSON.parse(document.getElementById('behavior-data').textContent);
const assetSelect = get('asset');
const motionSelect = get('motion');
const diagram = get('diagram');
const canvas = get('canvas');
const context = canvas.getContext('2d');
const transport = ['reset', 'prev', 'play', 'next', 'seek'].map(get);
const [reset, previous, play, next, seek] = transport;
let tree, branches, facts, active = null, tested = false, winner = null, source, record;
let track, ends = [], index = 0, elapsed = 0, started = 0, animation = null, revision = 0;
let looping = false, autoplayPending = false;
const decoded = new Map();

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function imageFor(name) {
  if (!decoded.has(name)) {
    const image = new Image();
    const ready = new Promise((resolve, reject) => {
      image.onload = () => resolve(image);
      image.onerror = reject;
      image.src = sheets[name];
    });
    decoded.set(name, ready);
    ready.catch(() => { if (decoded.get(name) === ready) decoded.delete(name); });
    if (decoded.size > 16) decoded.delete(decoded.keys().next().value);
  }
  return decoded.get(name);
}

function setPlayback(playing) {
  const label = playing ? '일시정지' : '재생';
  play.dataset.playing = String(playing);
  play.title = label;
  play.setAttribute('aria-label', label);
}

function stop() {
  autoplayPending = false;
  if (animation !== null) cancelAnimationFrame(animation);
  animation = null;
  setPlayback(false);
}

function drawTrajectory(image, x, y, width, height, trajectory, time) {
  const {points, step_ms, foot_row, ground_y, bounds: [minX, minY, maxX, maxY]} = trajectory;
  const cursor = Math.min(points.length - 1, time / step_ms);
  const sample = Math.floor(cursor);
  const [px, py] = points[sample];
  const [nx, ny] = points[Math.min(sample + 1, points.length - 1)];
  const u = cursor - sample;
  const sceneWidth = maxX - minX + width;
  const sceneHeight = maxY - minY + height;
  const scale = Math.min(2, (canvas.width - 40) / sceneWidth, (canvas.height - 36) / sceneHeight);
  const left = (canvas.width - sceneWidth * scale) / 2;
  const top = (canvas.height - sceneHeight * scale) / 2;
  const ground = top + (ground_y - minY + foot_row) * scale;
  context.fillStyle = '#879b89';
  context.fillRect(20, Math.round(ground), canvas.width - 40, 1);
  context.drawImage(image, x, y, width, height,
                    Math.round(left + (px + (nx - px) * u - minX) * scale),
                    Math.round(top + (py + (ny - py) * u - minY) * scale),
                    Math.round(width * scale), Math.round(height * scale));
}

function paint(frame) {
  index = frame;
  seek.value = frame;
  const [id, x, y, width, height, , note] = track.frames[frame];
  const label = (frame + 1) + ' / ' + ends.length + (note ? ' · ' + note : '');
  get('frame').value = label;
  get('frame').title = label;
  const request = ++revision;
  const time = elapsed;
  imageFor(id).then(image => {
    if (request !== revision) return;
    context.clearRect(0, 0, canvas.width, canvas.height);
    context.imageSmoothingEnabled = false;
    if (track.trajectory) {
      drawTrajectory(image, x, y, width, height, track.trajectory, time);
    } else {
      const zoom = track.kind.includes('고정 위치') ? 6 : 2;
      const scale = Math.min(zoom, (canvas.width - 40) / width, (canvas.height - 36) / height);
      const w = Math.max(1, Math.round(width * scale));
      const h = Math.max(1, Math.round(height * scale));
      context.drawImage(image, x, y, width, height,
                        Math.round((canvas.width - w) / 2), Math.round((canvas.height - h) / 2), w, h);
    }
    canvas.hidden = false;
    get('empty').hidden = true;
    transport.forEach(control => { control.disabled = ends.length < 2; });
    if (autoplayPending) {
      autoplayPending = false;
      startPlayback();
    }
  }).catch(() => {
    if (request !== revision) return;
    stop();
    canvas.hidden = true;
    get('empty').textContent = '모션 이미지를 읽지 못했습니다.';
    get('empty').hidden = false;
    transport.forEach(control => { control.disabled = true; });
  });
}

function selectMotion(key) {
  const selected = catalogs[tree.code][key];
  const changed = selected !== track;
  motionSelect.value = key;
  if (changed) {
    stop();
    revision++;
    track = selected;
    looping = Boolean(track?.loop);
    elapsed = 0;
    index = 0;
    ends = [];
    seek.max = 0;
    canvas.hidden = true;
    get('empty').hidden = false;
    transport.forEach(control => { control.disabled = true; });
  }
  const detail = get('motion-detail');
  const timing = get('motion-duration');
  detail.replaceChildren();
  if (!track) {
    timing.textContent = '';
    get('empty').textContent = source === 'test' || record
      ? '이 결과에 연결된 모션이 없습니다.'
      : '모션 또는 행동을 선택하세요.';
    get('frame').value = '—';
    get('frame').removeAttribute('title');
    seek.value = 0;
    return;
  }
  canvas.setAttribute('aria-label', track.label + ' 미리보기');
  let duration = 0;
  ends = track.frames.map(row => duration += row[5]);
  const view = {right:'오른쪽 뷰', left:'왼쪽 뷰', arc:'선회 호', sequence:'시퀀스'}[track.view] || track.view;
  timing.textContent = (duration / 1000).toFixed(3) + '초';
  detail.append(element('p', key + ' · ' + track.kind),
                element('p', view + ' · ' + ends.length + '프레임 · ' + (track.loop ? '반복 재생' : '1회 재생')));
  if (track.shared?.length) {
    detail.append(element('p', '공통 포즈 · ' + track.shared.join(', ') + '와 이미지 및 재생 시간이 같습니다.'));
  }
  if (track.events.length) {
    detail.append(element('p', track.events.map(([event, t]) => event + ' ' + t.toFixed(3) + '초').join(' · ')));
  }
  if (changed) {
    get('empty').textContent = '모션을 불러오는 중';
    seek.max = ends.length - 1;
    paint(0);
  } else if (canvas.hidden) {
    paint(index);
  }
}

function jumpTo(frame) {
  stop();
  const target = Math.max(0, Math.min(ends.length - 1, frame));
  elapsed = target ? ends[target - 1] : 0;
  paint(target);
}

function tick(now) {
  const total = ends.at(-1);
  elapsed = Math.max(0, now - started);
  if (!looping && elapsed >= total) {
    elapsed = total;
    if (index !== ends.length - 1 || track.trajectory) paint(ends.length - 1);
    stop();
    return;
  }
  const frame = ends.findIndex(end => end > elapsed % total);
  if (index !== frame || track.trajectory) paint(frame);
  animation = requestAnimationFrame(tick);
}

function startPlayback() {
  if (animation !== null || ends.length < 2) return;
  const total = ends.at(-1);
  started = performance.now() - (looping ? elapsed % total : elapsed >= total ? 0 : elapsed);
  setPlayback(true);
  animation = requestAnimationFrame(tick);
}
play.addEventListener('click', () => {
  if (animation !== null) stop();
  else startPlayback();
});
reset.addEventListener('click', () => jumpTo(0));
previous.addEventListener('click', () => jumpTo(index - 1));
next.addEventListener('click', () => jumpTo(index + 1));
seek.addEventListener('input', () => jumpTo(Number(seek.value)));
document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); });
new MutationObserver(() => {
  if (!document.getElementById('motion').hidden) return;
  stop();
  setNodeMenu(false);
})
  .observe(document.getElementById('motion'), {attributes:true, attributeFilter:['hidden']});

const guard = branch => branch.any_of.map(group => group.length ? group.join(' + ') : '항상').join(' 또는 ');

const nodeList = get('node-list');
const nodeSearch = get('node-search');
const nodeMenu = get('node-menu');
const finder = get('node-finder');
const supportsPopover = typeof nodeMenu.showPopover === 'function';
let highlightedOption = null;
let nodeMenuRequested = false;

function markOption(option) {
  highlightedOption?.removeAttribute('data-highlight');
  highlightedOption = option;
  if (!option) {
    nodeSearch.removeAttribute('aria-activedescendant');
    return;
  }
  option.dataset.highlight = '';
  nodeSearch.setAttribute('aria-activedescendant',option.id);
  const row = option.getBoundingClientRect(), bounds = nodeList.getBoundingClientRect();
  if (row.top < bounds.top) nodeList.scrollTop += row.top - bounds.top;
  else if (row.bottom > bounds.bottom) nodeList.scrollTop += row.bottom - bounds.bottom;
}

function showNodeMenu(visible) {
  if (visible) {
    nodeMenu.hidden = false;
    if (supportsPopover && !nodeMenu.matches(':popover-open')) nodeMenu.showPopover();
  } else {
    if (supportsPopover && nodeMenu.matches(':popover-open')) nodeMenu.hidePopover();
    nodeMenu.hidden = true;
  }
  nodeSearch.setAttribute('aria-expanded',String(visible));
  if (!visible) markOption(null);
}

function setNodeMenu(open) {
  nodeMenuRequested = open;
  if (open) positionNodeMenu();
  else showNodeMenu(false);
}

function positionNodeMenu() {
  if (!nodeMenuRequested) return;
  if (!supportsPopover) {
    showNodeMenu(true);
    return;
  }
  const input = nodeSearch.getBoundingClientRect();
  const pane = get('tree-panel').getBoundingClientRect();
  const viewport = window.visualViewport;
  const viewportTop = viewport?.offsetTop ?? 0;
  const viewportBottom = viewportTop + (viewport?.height ?? innerHeight);
  const viewportLeft = viewport?.offsetLeft ?? 0;
  const viewportRight = viewportLeft + (viewport?.width ?? document.documentElement.clientWidth);
  const toolbarBottom = panelSwitch.offsetHeight ? panelSwitch.getBoundingClientRect().bottom : 0;
  const sticky = get('root').getBoundingClientRect().bottom;
  const pageTop = Math.max(viewportTop, document.fullscreenElement ? 0 : sidebar.offsetHeight, toolbarBottom);
  const visibleTop = Math.max(pageTop, pane.top, sticky);
  if (!input.width || input.bottom <= visibleTop || input.top >= Math.min(pane.bottom,viewportBottom)) {
    showNodeMenu(false);
    return;
  }
  const below = viewportBottom - input.bottom - 10;
  const above = input.top - pageTop - 10;
  const placeAbove = below < 200 && above > below;
  const available = placeAbove ? above : below;
  const left = Math.max(viewportLeft + 4,input.left);
  const right = Math.min(viewportRight - 4,input.right);
  if (available < 36 || right - left < 40) {
    showNodeMenu(false);
    return;
  }
  nodeMenu.dataset.side = placeAbove ? 'above' : 'below';
  nodeMenu.style.left = left + 'px';
  nodeMenu.style.width = right - left + 'px';
  nodeMenu.style.top = (placeAbove ? input.top - 4 : input.bottom + 4) + 'px';
  nodeMenu.style.setProperty('--node-menu-height',Math.min(200,available) + 'px');
  showNodeMenu(true);
}

function chooseBranch(branch, fromSearch = false) {
  source = 'manual';
  showBranch(branch);
  if (panelSwitch.offsetHeight) openPanel('preview');
  else if (fromSearch) focusBranch(branch);
  if (ends.length < 2) return;
  looping = Boolean(track?.loop);
  if (canvas.hidden) autoplayPending = true;
  else startPlayback();
}

function showBranch(branch, key = branch?.motion || '') {
  active = branch;
  for (const [node, button] of branches) {
    button.setAttribute('aria-pressed', String(node === branch));
    button.tabIndex = node === (branch || branches[0][0]) ? 0 : -1;
  }
  for (const button of nodeList.children) {
    const selected = button.dataset.action === branch?.action;
    button.setAttribute('aria-selected',String(selected));
  }
  get('graph-current').disabled = !branch;
  get('path').textContent = branch
    ? '분기 ' + (tree.branches.indexOf(branch) + 1) + '/' + branches.length + ' · ' + branch.action
    : branches.length + '개 분기 · 선택 없음';
  const detail = get('action');
  detail.replaceChildren();
  if (branch) {
    const list = element('ol', '');
    list.className = 'bt-phases';
    list.append(...branch.phases.map(phase => element('li', phase)));
    const observed = tree.trace.some(row => row.action === branch.action);
    detail.append(element('h4', branch.action), element('p', '진입 조건 · ' + guard(branch)), list,
                  element('p', tree.code === 'C011' ? '실행 제어 · 플레이어 상태 머신'
                    : observed ? '검증 · 게임 실행 기록 있음' : '검증 · 별도 장면 확인 필요'));
    if (tested) {
      const row = branches.find(([node]) => node === branch)[2];
      const enabled = new Set(facts.filter(input => input.checked).map(input => input.value));
      const groups = element('ul', '');
      groups.className = 'bt-match';
      for (const group of branch.any_of) {
        const missing = group.filter(fact => !enabled.has(fact));
        const evaluated = row.dataset.state !== 'skipped';
        const result = missing.length ? '누락 · ' + missing.join(', ') : '충족';
        const label = evaluated ? result : '미평가 · 현재 입력에서 ' + result;
        groups.append(element('li', (group.join(' + ') || '항상') + ' — ' + label));
      }
      detail.append(groups);
    }
  } else {
    detail.append(element('p', '행동 노드를 선택하면 진입 조건과 단계가 표시됩니다.'));
  }
  if (branch && !key) detail.append(element('p','미리보기 미제작 · 행동 정의만 표시합니다.'));
  fillMotions(key);
  selectMotion(key);
  updatePreviewSource();
  revealBranch(active);
  const previewPane = get('preview-panel');
  if (get('tree-panel').contains(document.activeElement) && previewPane.scrollTop) previewPane.scrollTop = 0;
  if (active && previewPane.contains(document.activeElement)) revealInTree(active);
}

function updatePreviewSource() {
  const label = {
    test:'조건 시험 미리보기',
    intent:'기록의 의도 미리보기', execution:'기록의 실제 실행 모션',
  }[source];
  const status = get('preview-source');
  status.replaceChildren();
  if (label) status.append(element('p',label + ' · ' + (active?.action || '선택 없음')));
  if (tested) status.append(element('p', '시험 의도 · ' + (winner?.action || '조건 미충족')));
  if (record) {
    const time = record.second.toFixed(3) + '초';
    status.append(element('p', '기록 · ' + record.scenario + ' · 장면 시각 ' + time),
                  element('p', '기록 의도 · ' + (record.intent || '없음') + ' / 실행 · ' + (record.action || '대기')));
  }
  get('record-intent').hidden = !record || source === 'intent';
  get('record-execution').hidden = !record || source === 'execution';
  get('use-result').hidden = !tested || source === 'test';
  get('preview-status').hidden = !tested && !record;
}

function revealBranch(branch) {
  const button = branches.find(([node]) => node === branch)?.[1];
  if (!button || !diagram.clientWidth) return;
  const view = diagram.getBoundingClientRect();
  const bounds = button.getBoundingClientRect();
  const left = view.left + diagram.clientLeft, top = view.top + diagram.clientTop;
  const right = left + diagram.clientWidth, bottom = top + diagram.clientHeight;
  if (bounds.left < left) diagram.scrollLeft -= left - bounds.left + 14;
  else if (bounds.right > right) diagram.scrollLeft += bounds.right - right + 14;
  if (bounds.top < top) diagram.scrollTop -= top - bounds.top + 8;
  else if (bounds.bottom > bottom) diagram.scrollTop += bounds.bottom - bottom + 8;
}

function updateGraphArrows() {
  get('graph-prev').disabled = diagram.scrollLeft <= 1;
  get('graph-next').disabled = diagram.scrollLeft + diagram.clientWidth >= diagram.scrollWidth - 1;
}

function setBranchState(row, state) {
  row.dataset.state = state;
  row.querySelector('.bt-status').textContent = {
    ready:'시험 대기', running:'의도 선택', failed:'조건 미충족', skipped:'미평가',
  }[state];
}

function assess(mode = 'test', entry = null) {
  tested = true;
  source = mode;
  if (entry !== record) {
    const rows = get('trace').children;
    rows[tree.trace.indexOf(record)]?.removeAttribute('aria-current');
    rows[tree.trace.indexOf(entry)]?.setAttribute('aria-current','true');
  }
  record = entry;
  const enabled = new Set(facts.filter(input => input.checked).map(input => input.value));
  const chosen = tree.branches.findIndex(branch => branch.any_of.some(group => group.every(fact => enabled.has(fact))));
  winner = tree.branches[chosen] || null;
  get('result').value = winner?.action || '조건 미충족';
  branches.forEach(([, , row], index) => {
    setBranchState(row, index === chosen ? 'running' : chosen >= 0 && index > chosen ? 'skipped' : 'failed');
  });
  const action = mode === 'execution' ? entry.action : mode === 'intent' ? entry.intent : winner?.action;
  showBranch(tree.branches.find(branch => branch.action === action) || null);
}

function fillMotions(selected) {
  const linked = new Set(tree.branches.map(branch => branch.motion));
  const groups = new Map(['행동과 연결', '추가 모션'].map(name => {
    const group = document.createElement('optgroup');
    group.label = name;
    return [name, group];
  }));
  for (const [key, clip] of Object.entries(catalogs[tree.code])) {
    const group = groups.get(linked.has(key) ? '행동과 연결' : '추가 모션');
    group.append(new Option(clip.label === key ? key : clip.label + ' · ' + key, key));
  }
  motionSelect.replaceChildren(new Option('모션 선택', ''),
                               ...[...groups.values()].filter(group => group.children.length));
  motionSelect.value = selected;
}

function selectAsset() {
  tree = trees.find(item => item.code === assetSelect.value);
  tested = false;
  winner = record = null;
  source = 'default';
  diagram.setAttribute('aria-label',tree.code + ' · ' + tree.name + ' 행동 분기');
  const list = get('branches');
  list.replaceChildren();
  branches = tree.branches.map((branch, i) => {
    const row = document.createElement('li');
    row.className = 'bt-branch';
    const sequence = element('div', '');
    sequence.className = 'bt-node bt-sequence';
    sequence.append(element('b', 'Sequence'), element('span', '#' + (i + 1)));
    const condition = element('div', '');
    condition.className = 'bt-node bt-condition';
    condition.id = 'bt-guard-' + i;
    condition.append(element('b', '조건 · Guard'), element('span', guard(branch)));
    const button = element('button', '');
    button.type = 'button';
    button.className = 'bt-node bt-action-node';
    button.dataset.action = branch.action;
    button.setAttribute('aria-describedby', condition.id);
    const status = element('small', '');
    status.className = 'bt-status';
    button.append(element('small', 'Action'), element('strong', branch.action), status);
    button.addEventListener('click', () => chooseBranch(branch));
    row.append(sequence, condition, button);
    setBranchState(row, 'ready');
    list.append(row);
    return [branch, button, row];
  });
  const names = [...new Set(tree.branches.flatMap(branch => branch.any_of.flat()))].sort((a, b) => a.localeCompare(b, 'ko'));
  nodeSearch.value = '';
  setNodeMenu(false);
  get('no-nodes').hidden = true;
  get('node-list').replaceChildren(...tree.branches.map((branch,i) => {
    const button = element('button','');
    button.type = 'button';
    button.id = 'bt-option-' + i;
    button.setAttribute('role','option');
    button.tabIndex = -1;
    button.dataset.action = branch.action;
    button.dataset.search = (branch.action + ' ' + guard(branch)).toLowerCase();
    button.append(element('small',String(i+1)), element('span',branch.action));
    button.addEventListener('click', () => {
      setNodeMenu(false);
      nodeSearch.value = '';
      filterNodeOptions();
      chooseBranch(branch,true);
    });
    return button;
  }));
  get('facts').replaceChildren();
  facts = names.map(name => {
    const label = element('label', '');
    const input = element('input', '');
    input.type = 'checkbox';
    input.value = name;
    input.addEventListener('change', () => assess());
    label.append(input, element('span', name));
    get('facts').append(label);
    return input;
  });
  const evidence = get('evidence');
  evidence.hidden = tree.trace.length === 0;
  evidence.open = false;
  get('trace').replaceChildren(...tree.trace.map(row => {
    const tr = element('tr', '');
    const contact = 'contacts' in row ? '접촉 후보 ' + row.contacts + '회' : '재입수 ' + row.reentries + '회';
    tr.append(element('td', row.scenario + ' (' + row.second.toFixed(3) + '초)'),
              element('td', row.facts.join(', ')));
    for (const [mode, action, label] of [['intent', row.intent, '의도'], ['execution', row.action, '실행']]) {
      const cell = element('td', '');
      const button = element('button', action || (mode === 'intent' ? '없음' : '대기'));
      button.type = 'button';
      button.setAttribute('aria-label', row.scenario + ' · ' + row.second.toFixed(3) + '초 · ' + label + ' · ' + button.textContent);
      button.addEventListener('click', () => {
        const snapshot = new Set(row.facts);
        facts.forEach(input => { input.checked = snapshot.has(input.value); });
        assess(mode, row);
        openPanel('preview');
      });
      cell.append(button);
      tr.append(cell);
    }
    tr.append(element('td', '명중 ' + row.hits + '회 · ' + contact));
    return tr;
  }));
  for (const source of document.querySelectorAll('.bt-sources')) source.hidden = source.dataset.asset !== tree.code;
  get('result').value = '시험 대기';
  const initial = tree.branches.find(branch => ['idle', 'rest_on_surface', 'rest_crouch'].includes(branch.action));
  showBranch(initial || tree.branches.at(-1));
  updateGraphArrows();
}

get('graph-prev').addEventListener('click', () => diagram.scrollBy({left:-diagram.clientWidth * .8}));
get('graph-next').addEventListener('click', () => diagram.scrollBy({left:diagram.clientWidth * .8}));
function revealInTree(branch) {
  const pane = get('tree-panel');
  const button = branches.find(([node]) => node === branch)?.[1];
  if (!button || !pane.clientHeight || getComputedStyle(pane).overflowY !== 'auto') return;
  const bounds = button.getBoundingClientRect(), area = pane.getBoundingClientRect();
  const top = area.top + get('root').offsetHeight + 6;
  if (bounds.bottom > area.bottom) pane.scrollTop += bounds.bottom - area.bottom + 8;
  else if (bounds.top < top) pane.scrollTop += bounds.top - top;
}
function focusBranch(branch) {
  const button = branches.find(([node]) => node === branch)?.[1];
  if (!button) return;
  for (const [, other] of branches) other.tabIndex = other === button ? 0 : -1;
  button.focus({preventScroll:true});
  revealBranch(branch);
  revealInTree(branch);
  const bounds = button.getBoundingClientRect();
  const root = get('root');
  const headerBottom = Math.max(parseFloat(getComputedStyle(root).top),document.fullscreenElement ? 0 : sidebar.offsetHeight) + root.offsetHeight;
  const scroller = document.fullscreenElement || window;
  if (bounds.bottom > innerHeight) scroller.scrollBy(0, bounds.bottom - innerHeight + 8);
  else if (bounds.top < headerBottom) scroller.scrollBy(0, bounds.top - headerBottom - 8);
}
get('graph-current').addEventListener('click', () => focusBranch(active));
diagram.addEventListener('scroll', updateGraphArrows, {passive:true});
new ResizeObserver(() => {
  if (!diagram.clientWidth) return;
  const focused = branches.find(([, button]) => button === document.activeElement);
  if (focused) focusBranch(focused[0]);
  else revealBranch(active);
  updateGraphArrows();
}).observe(diagram);
get('branches').addEventListener('keydown', event => {
  const index = branches.findIndex(([, button]) => button === event.target);
  if (index === -1) return;
  const target = {ArrowLeft:index - 1, ArrowRight:index + 1, Home:0, End:branches.length - 1}[event.key];
  if (target === undefined) return;
  event.preventDefault();
  focusBranch(branches[Math.max(0, Math.min(branches.length - 1, target))][0]);
});
get('clear-facts').addEventListener('click', () => {
  facts.forEach(input => { input.checked = false; });
  assess();
});
for (const [id, mode] of [['use-result','test'], ['record-intent','intent'], ['record-execution','execution']]) {
  get(id).addEventListener('click', () => {
    assess(mode,record);
    motionSelect.focus({preventScroll:true});
  });
}

const layout = document.getElementById('behavior-explorer');
nodeSearch.addEventListener('focus', () => {
  nodeMenuRequested = true;
  requestAnimationFrame(positionNodeMenu);
});
nodeSearch.addEventListener('click', () => setNodeMenu(true));
function filterNodeOptions() {
  const query = nodeSearch.value.trim().toLowerCase();
  const buttons = [...nodeList.children];
  for (const button of buttons) button.hidden = !button.dataset.search.includes(query);
  get('no-nodes').hidden = buttons.some(button => !button.hidden);
  markOption(null);
  nodeList.scrollTop = 0;
}
nodeSearch.addEventListener('input', () => {
  filterNodeOptions();
  setNodeMenu(true);
});
nodeSearch.addEventListener('keydown', event => {
  if (event.isComposing) return;
  if (event.key === 'Tab') {
    setNodeMenu(false);
    return;
  }
  if (event.key === 'Escape' && nodeMenuRequested) {
    setNodeMenu(false);
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    setNodeMenu(true);
    const options = [...nodeList.children].filter(option => !option.hidden);
    const at = options.indexOf(highlightedOption);
    if (options.length) {
      markOption(event.key === 'ArrowDown' ? options[(at + 1) % options.length] :
        options[at < 1 ? options.length - 1 : at - 1]);
    }
  } else if (event.key === 'Enter' && !nodeMenu.hidden) {
    (highlightedOption || nodeList.querySelector('button:not([hidden])'))?.click();
  } else return;
  event.preventDefault();
});
finder.addEventListener('focusout', event => {
  if (event.relatedTarget && !finder.contains(event.relatedTarget)) setNodeMenu(false);
});
document.addEventListener('pointerdown', event => {
  if (nodeMenuRequested && !finder.contains(event.target)) setNodeMenu(false);
});
document.addEventListener('scroll',positionNodeMenu,{capture:true,passive:true});
window.addEventListener('resize',positionNodeMenu);
window.addEventListener('blur',() => setNodeMenu(false));
window.visualViewport?.addEventListener('resize',positionNodeMenu);
window.visualViewport?.addEventListener('scroll',positionNodeMenu);
new ResizeObserver(positionNodeMenu).observe(nodeSearch);
nodeList.addEventListener('mousedown', event => {
  if (event.target.closest('button')) event.preventDefault();
});
const previewStage = layout.querySelector('.bt-stage');
const expand = get('expand');
const fullscreenStatus = get('fullscreen-status');
expand.hidden = !document.fullscreenEnabled;
expand.addEventListener('click', async () => {
  setNodeMenu(false);
  fullscreenStatus.hidden = true;
  try {
    if (document.fullscreenElement === previewStage) await document.exitFullscreen();
    else await previewStage.requestFullscreen();
  } catch {
    fullscreenStatus.textContent = '전체 화면으로 전환할 수 없습니다.';
    fullscreenStatus.hidden = false;
  }
});
document.addEventListener('fullscreenchange', () => {
  const full = document.fullscreenElement === previewStage;
  expand.title = full ? '전체 화면 종료' : '전체 화면';
  expand.setAttribute('aria-label',expand.title);
  expand.setAttribute('aria-pressed',String(full));
  positionNodeMenu();
});
const sidebar = document.querySelector('.sidebar');
const panelSwitch = layout.querySelector('.bt-panel-switch');
const bars = new ResizeObserver(() => {
  layout.style.setProperty('--navigation-height', sidebar.offsetHeight + 'px');
  layout.style.setProperty('--switch-height', panelSwitch.offsetHeight + 'px');
});
bars.observe(sidebar);
bars.observe(panelSwitch);

function markPanel(panel) {
  layout.dataset.panel = panel;
  for (const name of ['tree', 'preview']) get('jump-' + name).setAttribute('aria-pressed', String(name === panel));
}
function openPanel(panel) {
  markPanel(panel);
  if (panel !== 'preview' && panelSwitch.offsetHeight) stop();
  if (panel === 'tree') {
    if (active) { focusBranch(active); return; }
  }
  const target = panel === 'preview' ? motionSelect : assetSelect;
  const pane = get(panel + '-panel');
  pane.scrollTop = 0;
  target.focus({preventScroll:true});
  const switchHeight = panelSwitch.offsetHeight;
  const headerHeight = document.fullscreenElement === previewStage ? 0 : sidebar.offsetHeight;
  if (pane.getBoundingClientRect().top < headerHeight + switchHeight ||
      target.getBoundingClientRect().bottom > innerHeight ||
      (panel === 'preview' && switchHeight && canvas.getBoundingClientRect().bottom > innerHeight)) {
    columns.scrollIntoView({block:'start'});
  }
}
markPanel('tree');
for (const name of ['tree', 'preview']) {
  get('jump-' + name).addEventListener('click', () => openPanel(name));
  get(name + '-panel').addEventListener('focusin', () => markPanel(name));
}
new ResizeObserver(() => {
  if (!get('preview-panel').offsetWidth) stop();
}).observe(get('preview-panel'));

const columns = get('columns');
const divider = get('divider');
const heightDivider = get('height');
function setHeight(value) {
  const min = Number(heightDivider.getAttribute('aria-valuemin'));
  const max = Number(heightDivider.getAttribute('aria-valuemax'));
  columns.style.setProperty('--manual-height',Math.round(Math.max(min,Math.min(max,value))) + 'px');
  if (active) revealInTree(active);
}
heightDivider.addEventListener('dblclick', () => {
  columns.style.removeProperty('--manual-height');
});
heightDivider.addEventListener('keydown', event => {
  const height = columns.offsetHeight;
  const next = {ArrowUp:height - 24, ArrowDown:height + 24,
    Home:Number(heightDivider.getAttribute('aria-valuemin')), End:Number(heightDivider.getAttribute('aria-valuemax'))}[event.key];
  if (next === undefined) return;
  setHeight(next);
  heightDivider.scrollIntoView({block:'nearest'});
  event.preventDefault();
});
let responsiveFocus;
const isResizeControl = target => target === divider || target === heightDivider || panelSwitch.contains(target);
document.addEventListener('focusin', event => {
  responsiveFocus = isResizeControl(event.target) ? event.target : null;
});
document.addEventListener('pointerdown', event => {
  if (!isResizeControl(event.target)) responsiveFocus = null;
});
let desktopDivider = divider;
const defaultWidth = 57;
let width = defaultWidth;
let preferredWidth = defaultWidth;
function resize(value = preferredWidth) {
  if (!divider.offsetWidth) return;
  const available = columns.clientWidth - divider.offsetWidth;
  const minimum = Math.max(28, Math.ceil(30000 / available));
  const maximum = 100 - minimum;
  width = Math.round(Math.max(minimum, Math.min(maximum, value)));
  columns.style.setProperty('--graph-width', width + 'fr');
  columns.style.setProperty('--preview-width', 100 - width + 'fr');
  divider.setAttribute('aria-valuenow', String(width));
  divider.setAttribute('aria-valuemin', String(minimum));
  divider.setAttribute('aria-valuemax', String(maximum));
  divider.setAttribute('aria-valuetext', '행동 트리 ' + width + '%, 미리보기 ' + (100 - width) + '%');
}
function bindHandle(handle, axis, readValue, updateValue) {
  let drag = null;
  handle.addEventListener('pointerdown', event => {
    if (event.button !== 0 || drag !== null) return;
    drag = {id:event.pointerId, position:event[axis], value:readValue()};
    handle.setPointerCapture(drag.id);
    handle.focus({preventScroll:true});
    event.preventDefault();
  });
  handle.addEventListener('pointermove', event => {
    if (drag?.id === event.pointerId) {
      updateValue(drag.value,event[axis] - drag.position);
    }
  });
  handle.addEventListener('lostpointercapture', () => { drag = null; });
}
bindHandle(divider,'clientX',() => width,(original,delta) => {
  const available = columns.clientWidth - divider.offsetWidth;
  if (available <= 0) return;
  resize(original + 100 * delta / available);
  preferredWidth = width;
});
bindHandle(heightDivider,'clientY',() => columns.offsetHeight,(original,delta) => setHeight(original + delta));
divider.addEventListener('keydown', event => {
  const change = {ArrowLeft:width - 3, ArrowRight:width + 3, Home:28, End:72}[event.key];
  if (change === undefined) return;
  resize(change);
  preferredWidth = width;
  event.preventDefault();
});
divider.addEventListener('dblclick', () => { preferredWidth = defaultWidth; resize(); });
new ResizeObserver(() => {
  if (!columns.clientWidth) return;
  resize();
  if (divider.offsetWidth) {
    heightDivider.setAttribute('aria-valuenow',String(columns.offsetHeight));
    heightDivider.setAttribute('aria-valuetext',columns.offsetHeight + '픽셀');
  }
  if (responsiveFocus && !responsiveFocus.offsetWidth) {
    if (responsiveFocus === divider || responsiveFocus === heightDivider) desktopDivider = responsiveFocus;
    const target = divider.offsetWidth ? desktopDivider : get('jump-' + layout.dataset.panel);
    target.focus({preventScroll:true});
  }
}).observe(columns);

assetSelect.append(...trees.map(item => new Option(item.code + ' · ' + item.name, item.code)));
assetSelect.addEventListener('change', selectAsset);
motionSelect.addEventListener('change', () => {
  const key = motionSelect.value;
  source = 'manual';
  showBranch(active?.motion === key ? active : tree.branches.find(branch => branch.motion === key) || null, key);
});
selectAsset();
