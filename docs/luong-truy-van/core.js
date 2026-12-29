'use strict';

(() => {
  const ui = id => document.getElementById('lab-' + id);
  const lab = document.getElementById('core-lab');
  const scene = createCoreScene(ui('network'));
  const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
  const number = value => String(value).padStart(2, '0');
  let state, running, timer, steps;

  function schedule() {
    clearTimeout(timer);
    const finished = state.index === steps.length - 1;
    if (finished) running = false;
    ui('play').textContent = running ? 'Ⅱ Tạm dừng' : '▷ Tự chạy';
    ui('play').disabled = finished;
    ui('play').setAttribute('aria-pressed', String(running));
    if (running && !document.hidden) timer = setTimeout(() => move(state.index + 1, true), 8200);
    scene.play(!motion.matches && !document.hidden && running);
  }

  function show() {
    steps = queryCases[ui('case').value].steps(state);
    const current = steps[state.index];
    ui('steps').innerHTML = steps.map((item, index) => {
      const status = index === state.index ? 'aria-current="step"' : index < state.index ? 'class="visited"' : '';
      return `<button data-step="${index}" ${status}><span>${number(index + 1)}</span><b>${item.short}</b></button>`;
    }).join('');
    ui('counter').textContent = `Bước ${state.index + 1}/${steps.length}`;
    ui('prev').disabled = state.index === 0;
    ui('next').textContent = state.index === steps.length - 1 ? 'Từ đầu ↺' : 'Tiếp →';
    ui('nodes').innerHTML = current.nodes.map(text => `<span>${text}</span>`).join('');
    scene.update(current.nodes);
    ui('copy').innerHTML = `<div class="eyebrow">${number(state.index + 1)} · ${current.short}</div><h2>${current.title}</h2><p>${current.description}</p><div class="lab-hint">${current.note}</div>`;
    ui('evidence').innerHTML = `<h3>${current.label}</h3>${current.exhibit}`;
    schedule();
  }

  function move(index, automatic = false) {
    running = automatic;
    state.index = Math.max(0, Math.min(steps.length - 1, index));
    show();
    const visual = lab.querySelector('.lab-visual');
    if (!automatic && visual.getBoundingClientRect().top < 0) visual.scrollIntoView({ block: 'start' });
  }

  function reset() {
    state = { index: 0, restricted: false };
    running = !motion.matches;
    show();
    if (lab.getBoundingClientRect().top < 0) lab.scrollIntoView({ block: 'start' });
  }

  function selectCase() {
    const route = location.hash.slice(1);
    const key = Object.hasOwn(queryCases, route) ? route : 'chat';
    const sample = queryCases[key];
    ui('case').value = key;
    ui('live').href = sample.live || '/#chat';
    ui('architecture').href = `kientrucdongian.html#${key}`;
    ui('question').textContent = sample.question;
    ui('reference').textContent = sample.reference;
    ui('run').textContent = sample.run;
    document.title = `Luồng truy vấn · ${sample.label}`;
    reset();
  }

  lab.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button || button.disabled) return;
    const { step, role } = button.dataset;
    if (step !== undefined) {
      move(Number(step));
      ui('steps').querySelector('[aria-current]')?.focus({ preventScroll: true });
    } else if (role) {
      running = false;
      state.restricted = role === 'one';
      show();
      ui('evidence').querySelector('[aria-pressed="true"]')?.focus({ preventScroll: true });
    }
  });
  if (queryCases.mixed) {
    const sales = document.createElement('a');
    sales.href = 'luong-truy-van/ban-hang-sqlite.html';
    sales.textContent = 'Bán hàng SQLite';
    document.querySelector('.lab-footer').append(sales);
  }
  ui('case').replaceChildren(...Object.entries(queryCases).map(([key, item]) => new Option(item.label, key)));
  ui('case').onchange = () => { location.hash = ui('case').value; };
  ui('reset').onclick = reset;
  ui('prev').onclick = () => move(state.index - 1);
  ui('next').onclick = () => state.index === steps.length - 1 ? reset() : move(state.index + 1);
  ui('play').onclick = () => { running = !running; schedule(); };
  document.addEventListener('keydown', event => {
    if (event.target.matches('input, textarea, select') || event.altKey || event.ctrlKey || event.metaKey) return;
    if (['ArrowLeft', 'ArrowRight'].includes(event.key)) {
      event.preventDefault();
      move(state.index + (event.key === 'ArrowLeft' ? -1 : 1));
    }
  });
  document.addEventListener('visibilitychange', schedule);
  window.addEventListener('hashchange', selectCase);
  if (window === window.top && ['http:', 'https:'].includes(location.protocol)) ui('live').hidden = false;
  selectCase();
})();
