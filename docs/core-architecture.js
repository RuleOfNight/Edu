// Sơ đồ và mô phỏng dùng chung câu hỏi, số liệu và giới hạn của từng nguồn.
(() => {
  'use strict';
  const byId = name => document.getElementById('ca-' + name);
  const core = document.getElementById('core-architecture');
  const diagram = byId('diagram');
  const icons = {
    chat: 'M4 4h16v13h-9l-5 4v-4H4zM8 9h8M8 12h5',
    shield: 'M12 2 3 6v5q1 7 9 11 8-4 9-11V6zM8 12l3 3 5-6',
    plan: 'M4 4h6v6H4zM14 14h6v6h-6zM4 14h6v6H4zM10 7h7v7M7 10v4',
    db: 'M3 6a9 3.5 0 1 0 18 0 9 3.5 0 1 0-18 0M3 6v12a9 3.5 0 0 0 18 0V6M3 12a9 3.5 0 0 0 18 0',
    table: 'M3 4h18v16H3zM3 10h18M3 15h18M10 10v10',
    file: 'M5 2h9l5 5v15H5zM14 2v5h5M9 12h6M9 16h5',
  };
  let state;
  let steps = [];
  let index = 0;
  let timer = null;

  function stop() {
    clearInterval(timer);
    timer = null;
    byId('play').textContent = '▶ Tự chạy';
    byId('play').setAttribute('aria-pressed', 'false');
  }
  function show(value) {
    index = Math.max(0, Math.min(value, steps.length - 1));
    const last = index === steps.length - 1;
    if (last) stop();
    const s = steps[index];
    for (const [i, node] of Array.from(diagram.children).entries()) {
      node.classList.toggle('ca-past', i < index);
      if (i === index) node.setAttribute('aria-current', 'step');
      else node.removeAttribute('aria-current');
    }
    byId('position').textContent = `Bước ${index + 1} / ${steps.length}`;
    byId('meter').max = steps.length;
    byId('meter').value = index + 1;
    byId('info').innerHTML = `<h2>${s.title}</h2><p>${s.description}</p><h3>${s.label}</h3>${s.exhibit}<p class="ca-hint">${s.note}</p>`;
    byId('back').disabled = index === 0;
    byId('next').textContent = last ? 'Xem lại ↺' : 'Tiếp →';
    byId('result').textContent = last ? 'Về đầu ↑' : 'Xem kết quả ↓';
  }
  function jump(value) {
    stop();
    show(value);
  }
  function draw(start = 0) {
    const key = byId('scenario').value;
    const sample = queryCases[key];
    steps = sample.steps(state);
    byId('flow').href = `luong-truy-van.html#${key}`;
    byId('case').textContent = sample.run;
    byId('heading').textContent = sample.question;
    // Two columns follow a continuous path, with the DOM in reading and tab order.
    diagram.innerHTML = steps.map((s, i) => {
      const row = Math.floor(i / 2);
      const column = row % 2 ? 2 - i % 2 : 1 + i % 2;
      const direction = i % 2 ? 'down' : (row % 2 ? 'left' : 'right');
      return `<button type="button" data-dir="${direction}" style="grid-area:${row+1}/${column}">
        <svg aria-hidden="true" viewBox="0 0 24 24"><path d="${icons[s.icon]}"/></svg>
        <span><strong>${s.short}</strong><small>${s.nodes[1]}</small></span><b>${i+1}</b>
      </button>`;
    }).join('');
    jump(start);
  }
  function selectCase() {
    const key = location.hash.slice(1);
    state = { restricted: false };
    const fallback = queryCases.mixed ? 'mixed' : 'chat';
    byId('scenario').value = Object.hasOwn(queryCases, key) ? key : key === 'ddl' ? 'offline' : fallback;
    draw();
  }
  byId('scenario').replaceChildren(...Object.entries(queryCases).map(([key, item]) => new Option(item.label, key)));
  byId('scenario').onchange = event => { location.hash = event.target.value; };
  byId('info').addEventListener('click', event => {
    const choice = event.target.closest('[data-role]');
    if (!choice) return;
    state.restricted = choice.dataset.role === 'one';
    draw(index);
    byId('info').querySelector('[aria-pressed="true"]')?.focus({ preventScroll: true });
  });
  diagram.addEventListener('click', e => {
    const button = e.target.closest('button');
    if (button) jump(Array.from(diagram.children).indexOf(button));
  });
  byId('result').onclick = () => jump(index === steps.length - 1 ? 0 : steps.length - 1);
  byId('back').onclick = () => jump(index - 1);
  byId('next').onclick = () => jump((index + 1) % steps.length);
  byId('reset').onclick = () => jump(0);
  byId('play').onclick = () => {
    if (timer) return stop();
    if (index === steps.length - 1) show(0);
    byId('play').textContent = 'Ⅱ Dừng';
    byId('play').setAttribute('aria-pressed', 'true');
    timer = setInterval(() => show(index + 1), 4500);
  };
  document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); });
  document.addEventListener('keydown', e => {
    if (core.hidden || e.altKey || e.ctrlKey || e.metaKey || e.target.closest('input, select, textarea')) return;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault();
      jump(index + (e.key === 'ArrowLeft' ? -1 : 1));
    }
  });
  window.addEventListener('hashchange', selectCase);
  selectCase();
})();
