"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const num = (v, digits) => (digits == null ? String(v) : v.toFixed(digits)).replace(".", ",");
const plural = (n, one, few, many) => {
  const d = n % 10, h = n % 100;
  return `${n} ${d === 1 && h !== 11 ? one : d >= 2 && d <= 4 && (h < 12 || h > 14) ? few : many}`;
};
const KIND = { vor: "Ведомость объёмов работ", spec: "Спецификация", other: "Без таблицы" };
const SHORT = { vor: "ВОР", spec: "Спец.", other: "" };  // подпись вида рядом с номером листа

// ---------- значки этапов разбора ----------
const ICON = {
  open: `<svg class="ico ico-open" viewBox="0 0 40 40" aria-hidden="true"><rect class="sheet a" x="6" y="11" width="18" height="24" rx="2"/>
    <rect class="sheet" x="11" y="8" width="18" height="24" rx="2"/><g class="b"><rect class="sheet" x="16" y="5" width="18" height="24" rx="2"/>
    <rect class="m" x="19" y="10" width="12" height="4"/><path d="M20 12h10M20 18h10M20 23h6"/></g></svg>`,
  read: `<svg class="ico ico-read" viewBox="0 0 40 40" aria-hidden="true"><g class="turn"><rect class="sheet" x="9" y="5" width="22" height="30" rx="2"/>
    <rect class="m" x="12" y="10" width="16" height="5"/><path d="M14 12.500h12M14 17.500h12M14 22.500h12M14 27.500h7"/></g></svg>`,
  tables: `<svg class="ico ico-table" viewBox="0 0 40 40" aria-hidden="true"><rect class="sheet" x="5" y="7" width="30" height="26" rx="2"/>
    <rect class="m" x="6" y="14" width="28" height="6"/><rect class="m" x="6" y="20" width="28" height="6"/><rect class="m" x="6" y="26" width="28" height="6"/>
    <path d="M5 13.500h30M5 20h30M5 26.500h30M25 7v26"/></svg>`,
  drawings: `<svg class="ico ico-draw" viewBox="0 0 40 40" aria-hidden="true"><rect class="m" x="13" y="5" width="18" height="6"/>
    <path class="lead" pathLength="1" d="M14 23 L14 11 H31"/><path class="route" pathLength="1" d="M5 32 L14 23 L24 29 L35 18"/>
    <circle class="dot" cx="5" cy="32" r="2"/><circle class="dot" cx="14" cy="23" r="2"/><circle class="dot" cx="24" cy="29" r="2"/><circle class="dot" cx="35" cy="18" r="2"/></svg>`,
  assemble: `<svg class="ico ico-join" viewBox="0 0 40 40" aria-hidden="true"><rect class="m" x="25" y="8" width="12" height="6"/><rect class="m" x="25" y="17" width="12" height="6"/>
    <rect class="m" x="25" y="26" width="12" height="6"/><path d="M4 11h9M4 20h9M4 29h9M27 11h8M27 20h8M27 29h8"/>
    <g><path class="link" pathLength="1" d="M16 11h8"/><path class="link" pathLength="1" d="M16 20h8"/><path class="link" pathLength="1" d="M16 29h8"/></g></svg>`,
};
const TICK = `<svg class="tick" viewBox="0 0 18 18" aria-hidden="true"><path pathLength="1" d="M4 9.500 7.500 13 14 5.500"/></svg>`;
const STEPS = [["open", "Открываем PDF"], ["read", "Читаем листы"], ["tables", "Разбираем таблицы"],
               ["drawings", "Читаем чертежи"], ["assemble", "Собираем ответ"]];

let job = null;    // id открытого задания
let data = null;   // результат разбора
let run = null;    // состояние показа хода разбора

function view(name) {
  document.body.dataset.view = name;
  if (name === "home") { document.title = "Сметчик"; rain.play(); }
}

// ---------- главная: фон ----------
// Поток знаков; там, где он прошёл, проступают строки ведомости. Строки выдуманные: к документам отношения не имеют.
const CALM = matchMedia("(prefers-reduced-motion: reduce)");
const NOISE = "0123456789АБВГДЕЖЗИКЛМНПРСТУФШЭЯ#%*+=/<>";
const atHome = () => document.body.dataset.view === "home";

const rain = (() => {
  const W = 9, H = 18, SHADES = 32, FRAME = 50, GHOST = .06;  // клетка в px, число оттенков, мс на кадр, плотность таблицы в покое
  const ROWS = [["Труба ПНД 110×6,3", "м"], ["Песок строительный", "м³"], ["Кабель силовой 3×2,5", "км"], ["Бетон В25", "м³"],
    ["Засыпка траншеи", "м³"], ["Арматура А500С Ø12", "т"], ["Кирпич керамический М150", "шт"], ["Монтаж опоры", "шт"],
    ["Щебень фр. 20–40", "м³"], ["Лента сигнальная", "м"], ["Окраска стен", "м²"], ["Муфта соединительная", "шт"],
    ["Разработка грунта", "м³"], ["Лист стальной 4 мм", "т"], ["Укладка плитки", "м²"], ["Швеллер 16П", "м"], ["Грунтовка", "кг"]];
  const cv = $("rain"), cx = cv.getContext("2d");
  const CHARS = [...new Set(NOISE + "│─┼ ." + ROWS.flat().join("") )], CODE = new Map(CHARS.map((c, i) => [c, i]));
  const NOISE_CODES = [...NOISE].map(c => CODE.get(c)), RULES = new Set([..."│─┼"].map(c => CODE.get(c)));
  let dpr = 0, cols = 0, rows = 0, cw, ch, atlas, text, noisy, mask, shown, streams, timer = 0, last = 0, clock = 20, open = 0, wide = false, mouse = null;

  // бесконечная ведомость: строка таблицы, под ней линейка
  function line(r) {
    let s = "";
    for (let b = 0; s.length < cols; b++) {
      if (r % 2) { s += "┼──────┼────────────────────────────┼──────┼─────────"; continue; }
      const k = r / 2, [name, unit] = ROWS[(k * 5 + b * 7) % ROWS.length], q = (k * 7919 + b * 104729 + 37) % 997;
      s += `│ ${`${b + 1}.${k + 1}`.padEnd(4)} │ ${name.padEnd(26)} │ ${unit.padEnd(4)} │ ${(q % 3 ? String(q) : num(q / 10, 1)).padStart(7)} `;
    }
    return s;
  }
  function glyphs() {  // все знаки во всех оттенках рисуются один раз
    atlas = document.createElement("canvas"); atlas.width = CHARS.length * cw; atlas.height = SHADES * ch;
    const a = atlas.getContext("2d");
    a.font = `${15 * dpr}px ui-monospace, "SF Mono", Menlo, Consolas, "DejaVu Sans Mono", monospace`;
    a.textAlign = "center"; a.textBaseline = "middle";
    for (let v = 1; v < SHADES; v++) {
      const g = Math.round(243 - 226 * v / (SHADES - 1)); a.fillStyle = `rgb(${g} ${g} ${g})`;
      CHARS.forEach((c, i) => { a.save(); a.beginPath(); a.rect(i * cw, v * ch, cw, ch); a.clip(); a.fillText(c, (i + .5) * cw, (v + .5) * ch); a.restore(); });
    }
  }
  function layout() {
    const box = $("home").getBoundingClientRect();
    const clear = [$("hero"), $("credits")].map(e => e.getBoundingClientRect());
    if (!box.width) return;
    if (dpr !== devicePixelRatio) { dpr = devicePixelRatio; cw = Math.round(W * dpr); ch = Math.round(H * dpr); glyphs(); }
    cv.width = Math.round(box.width * dpr); cv.height = Math.round(box.height * dpr);
    const n = Math.ceil(cv.width / cw), m = Math.ceil(cv.height / ch);
    if (n !== cols || !streams) streams = Array.from({ length: n }, () => ({ v: 1 + Math.random() * 1.5, len: 12 + Math.random() * 18, at: Math.random() * 400 }));
    cols = n; rows = m;
    text = new Uint16Array(cols * rows); noisy = text.map(() => NOISE_CODES[Math.random() * NOISE_CODES.length | 0]); mask = new Float32Array(cols * rows); shown = new Uint32Array(cols * rows);
    for (let r = 0; r < rows; r++) {
      const s = line(r);
      for (let c = 0; c < cols; c++) {
        text[r * cols + c] = CODE.get(s[c]);
        // вокруг логотипа с надписью и кнопкой и подписи внизу — чистое поле с мягким краем
        const x = (c + .5) * cw / dpr + box.left, y = (r + .5) * ch / dpr + box.top;
        const d = Math.min(...clear.map(b => Math.hypot(Math.max(b.left - x, 0, x - b.right), Math.max(b.top - y, 0, y - b.bottom))));
        const k = Math.min(1, Math.max(0, (d - 24) / 120));
        mask[r * cols + c] = k * k * (3 - 2 * k);
      }
    }
    draw();
  }
  function draw() {
    const blank = CODE.get(" ");
    for (let c = 0; c < cols; c++) {
      const s = streams[c], span = rows * 2.2 + s.len, head = (clock * s.v + s.at) % span;
      for (let r = 0; r < rows; r++) {
        const i = r * cols + c, d = head - r;
        let v = GHOST, code = text[i];
        if (d >= 0 && d < s.len) {
          if (d < 5) {
            if (Math.random() < .06) noisy[i] = NOISE_CODES[Math.random() * NOISE_CODES.length | 0];
            code = noisy[i];
          }
          if (!RULES.has(code)) v = d < 1 ? .55 : GHOST + .3 * (1 - d / s.len) ** 1.6;  // линейки не загораются: шумят
        }
        if (open) v = Math.max(v, (RULES.has(code) ? .2 : .45) * open);
        if (mouse) {
          const near = 1 - Math.hypot((c + .5) * cw / dpr - mouse.x, (r + .5) * ch / dpr - mouse.y) / 110;
          if (near > 0) { code = text[i]; v = RULES.has(code) ? Math.max(GHOST, .2 * near) : Math.max(v, Math.min(.65, near * 1.2)); }
        }
        const shade = code === blank ? 0 : Math.round(v * mask[i] * (SHADES - 1)), key = shade ? code * SHADES + shade : 0;
        if (key === shown[i]) continue;
        shown[i] = key;
        cx.clearRect(c * cw, r * ch, cw, ch);
        if (key) cx.drawImage(atlas, code * cw, shade * ch, cw, ch, c * cw, r * ch, cw, ch);
      }
    }
  }
  function step(now) {
    timer = 0;
    if (!atHome() || CALM.matches) return;
    timer = requestAnimationFrame(step);
    if (now - last < FRAME) return;
    const dt = Math.min(now - last, 100) / 1000; last = now;
    clock += dt * (wide ? .35 : 1);
    open += ((wide ? 1 : 0) - open) * .25; if (open < .01) open = 0;
    if (dpr !== devicePixelRatio) layout(); else if (cols) draw();
  }
  const watch = new ResizeObserver(layout); watch.observe($("home")); watch.observe($("hero"));
  $("home").addEventListener("pointermove", e => { const b = cv.getBoundingClientRect(); mouse = { x: e.clientX - b.left, y: e.clientY - b.top }; });
  $("home").addEventListener("pointerleave", () => { mouse = null; });
  const play = () => { if (!timer) timer = requestAnimationFrame(step); };
  CALM.addEventListener("change", play);
  return { play, reveal(on) { wide = on; } };
})();

// ---------- главная: выбор файла ----------
const go = $("go"), goText = $("go-text");
let scan = 0;
function decode(text) {  // линия проходит по кнопке, шум за ней складывается в надпись
  clearInterval(scan);
  goText.innerHTML = [...text].map(c => `<i>${c}</i>`).join("");
  go.classList.remove("scan");
  if (CALM.matches) return;
  void go.offsetWidth; go.classList.add("scan");
  const cells = [...goText.children].filter(c => c.textContent !== " "), from = performance.now();
  const paint = () => {
    const at = (performance.now() - from) / 1800 * 1.3;  // линия выходит за край раньше, чем складывается последний знак
    cells.forEach((c, i) => {
      const k = .15 + .7 * i / cells.length;
      if (at > k && at < k + .3) c.dataset.g = "0123456789+=/<>"[Math.random() * 15 | 0]; else delete c.dataset.g;
    });
    if (at > 1.3) { clearInterval(scan); scan = 0; go.classList.remove("scan"); }
  };
  scan = setInterval(paint, 45);
}
const GO = "Выбрать файл";
decode(GO);
go.addEventListener("pointerenter", () => { if (!scan) decode(GO); });
setInterval(() => { if (atHome() && !document.hidden && !dragDepth && !scan) decode(GO); }, 10000);

let dragDepth = 0;
function dragging(on) {
  $("home").classList.toggle("over", on); rain.reveal(on);
  decode(on ? "Отпустите файл" : GO);
}
document.addEventListener("dragenter", e => { e.preventDefault(); if (atHome() && ++dragDepth === 1) dragging(true); });
document.addEventListener("dragleave", () => { if (atHome() && --dragDepth <= 0) { dragDepth = 0; dragging(false); } });
document.addEventListener("dragover", e => e.preventDefault());
document.addEventListener("drop", e => {
  e.preventDefault(); if (dragDepth) dragging(false); dragDepth = 0;
  if (atHome() && e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]);
});
$("file").addEventListener("change", e => { if (e.target.files[0]) upload(e.target.files[0]); e.target.value = ""; });

function fail(text) {
  stopRun(); job = null;
  history.replaceState(null, "", location.pathname);
  view("home");
  $("err").textContent = text; $("err").hidden = false;
}

async function upload(file) {
  $("err").hidden = true;
  if (!/\.pdf$/i.test(file.name) && file.type !== "application/pdf") return fail("Это не PDF. Выберите файл с расширением .pdf.");
  startRun(file.name);
  const mine = run;
  try {
    const r = await fetch("/api/jobs", { method: "POST", body: file,
      headers: { "Content-Type": "application/pdf", "X-Filename": encodeURIComponent(file.name) } });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    if (run !== mine) return;  // за время загрузки ушли на другой экран
    job = j.id;
    history.pushState(null, "", "#" + job);
    poll(mine);
  } catch (e) { if (run === mine) fail("Не удалось загрузить файл: " + e.message); }
}

// адрес хранит задание: «назад» и перезагрузка страницы возвращают к документу
function route() {
  const id = location.hash.slice(1);
  if (id === (job || "")) return;
  stopRun(); job = null; $("err").hidden = true;
  if (!id) return view("home");
  job = id; startRun(""); poll(run);
}
window.addEventListener("popstate", route);
document.querySelectorAll('a[href="#"]:not([download])').forEach(a => a.addEventListener("click", e => {
  e.preventDefault(); history.pushState(null, "", location.pathname); route(); if (!job) { stopRun(); view("home"); }
}));

// ---------- ход разбора ----------
// Сервер отдаёт события с отметкой времени; показываем их в том же темпе с задержкой LAG, чтобы
// порции опроса не дёргались. Если отстали (страницу перезагрузили, вкладка спала) — догоняем сразу.
const LAG = 350, POLL = 250, LATE = 2000;
const HOLD = { lines: 550, labels: 600, table: 220, row: 30, step: 0, page: 0, raw: 0 };
const SHARE = { open: [0, .02], read: [.02, .62], tables: [.62, .78], drawings: [.78, .98], assemble: [.98, 1] };

function startRun(name) {
  stopRun();
  run = { queue: [], since: 0, hold: 0, zero: Infinity, fails: 0, step: "open", of: {}, i: {}, began: { open: 0 }, sub: {}, took: {},
          pages: new Map(), page: null, seen: { lines: 0, rows: 0, tables: 0, labels: 0 }, done: null, name, at: 0 };
  $("doc-name").textContent = name; $("doc-meta").textContent = "";
  $("rail").innerHTML = ""; $("feed").innerHTML = ""; $("caption").innerHTML = "";
  clearSheet(); $("page").hidden = true;
  $("steps").innerHTML = STEPS.map(([k, t]) => `<li class="step idle" data-k="${k}">${ICON[k]}<div><div class="t">${t}</div><div class="s"></div></div><div class="n"></div></li>`).join("");
  run.sub.open = "Загружаем файл"; drawSteps();
  view("run");
  run.timer = setInterval(tick, 30);
}
function stopRun() { if (run) { clearInterval(run.timer); clearTimeout(run.next); run = null; } }

async function poll(me) {
  let r, s;
  try { r = await fetch(`/api/jobs/${job}?since=${me.since}`); s = await r.json(); }
  catch {
    // сбой одного запроса (сервер занят, соединение сброшено) — не повод бросать задание
    if (run !== me) return;
    if (++me.fails > 3) sub(me.step, "Нет связи с сервером, пробуем снова…");
    me.next = setTimeout(poll, Math.min(POLL * 2 ** me.fails, 5000), me);
    return;
  }
  if (run !== me) return;
  me.fails = 0;
  if (r.status === 404) return fail("Документ не найден: сервер перезапускали. Загрузите файл ещё раз.");
  if (s.status === "error") return fail(/pdfium/i.test(s.error) ? "Не удалось открыть PDF: файл повреждён или защищён паролем." : "Не удалось разобрать документ: " + s.error);
  if (s.name) { me.name = s.name; $("doc-name").textContent = s.name; }
  if (s.status === "done" && me.since === 0) return showResult(s);  // открыли готовый документ
  if (s.status === "queued") sub("open", s.stage);
  if (s.elapsed != null && s.status === "running") me.zero = Math.min(me.zero, performance.now() - s.elapsed * 1000);
  me.queue.push(...(s.events || [])); me.since += (s.events || []).length;
  if (s.status === "done") { me.done = s; me.deadline = performance.now() + 1500; return; }
  me.next = setTimeout(poll, POLL, me);
}

function tick() {
  const me = run, now = performance.now();
  while (me.queue.length) {
    const e = me.queue[0], due = me.zero + e.at * 1000 + LAG;
    const behind = now - Math.max(due, me.hold) > LATE || (me.deadline && now > me.deadline);
    if (!behind && now < Math.max(due, me.hold)) break;
    me.queue.shift(); me.at = e.at;
    const extra = play(e);
    me.hold = behind ? 0 : now + (extra ?? HOLD[e.t] ?? 0);
  }
  if (!me.done && me.zero < Infinity) $("doc-meta").textContent = `Разбираем, ${Math.round((now - me.zero) / 1000)} с`;
  if (me.done && !me.queue.length && now >= me.hold) {
    if (!me.finished) {
      const { materials: m, works: w } = me.done.result;
      me.sub.assemble = `${plural(m.length, "материал", "материала", "материалов")}, ${plural(w.length, "работа", "работы", "работ")}`;
      finishStep(me.done.elapsed); drawSteps(); progress(1); clearBusy(); me.finished = now;
    } else if (now - me.finished > 700) showResult(me.done);
  }
}

function finishStep(at) { run.took[run.step] = at - (run.began[run.step] ?? at); run.step = null; }
function sub(step, text) { if (run.sub[step] !== text) { run.sub[step] = text; drawSteps(); } }
function progress(f) { $("total").style.transform = `scaleX(${f})`; if (f < 1) document.title = `${Math.round(f * 100)}% · ${run.name}`; }

function drawSteps() {
  STEPS.forEach(([k], n) => {
    const li = $("steps").children[n];
    const state = k === run.step ? "active" : k in run.took ? "done" : "idle";
    if (!li.classList.contains(state)) {
      li.className = "step " + state;
      if (state === "active") $("live").textContent = STEPS[n][1];
    }
    li.querySelector(".s").textContent = run.sub[k] || "";
    const of = run.of[k], box = li.querySelector(".n");
    if (state === "active") box.textContent = of > 1 ? `${run.i[k] || 1} из ${of}` : "";
    else if (state === "done" && !box.querySelector(".tick")) box.innerHTML = (run.took[k] >= .05 ? num(run.took[k], 1) + " с " : "") + TICK;
  });
}

function group(key, title) {
  let g = $("feed").querySelector(`[data-g="${key}"]`);
  if (!g) {
    $("feed").insertAdjacentHTML("beforeend", `<div data-g="${key}"><h3>${title}<span></span></h3></div>`);
    g = $("feed").lastElementChild;
  }
  return g;
}
function feed(key, title, count, html) {
  const box = $("feed"), stick = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  const g = group(key, title);
  g.querySelector("h3 span").textContent = count;
  g.insertAdjacentHTML("beforeend", html);
  if (stick) box.scrollTop = box.scrollHeight;
}

// Одно событие разбора на экране. Возвращает, сколько мс дать на него посмотреть (если не HOLD).
function play(e) {
  const p = run.pages.get(e.page);
  switch (e.t) {
    case "step": {
      if (run.step !== e.step) { finishStep(e.at); run.step = e.step; run.began[e.step] = e.at; }
      run.of[e.step] = e.of; run.i[e.step] = 0;
      const s = run.seen;
      if (e.step === "open") run.sub.open = "Готовим изображения листов";
      if (e.step === "read") run.sub.open = plural(run.pages.size, "лист", "листа", "листов");
      if (e.step === "tables") run.sub.read = plural(s.lines, "строка текста", "строки текста", "строк текста");
      if (e.step === "drawings") {
        run.sub.tables = `${plural(s.tables, "таблица", "таблицы", "таблиц")}, ${plural(s.rows, "строка", "строки", "строк")}`;
        if (!e.of) run.sub.drawings = "Листов без таблиц нет";
      }
      if (e.step === "assemble") {
        if (run.of.drawings) run.sub.drawings = plural(s.labels, "надпись", "надписи", "надписей");
        run.sub.assemble = "Сверяем спецификацию, ведомость и чертежи";
        clearBusy();
      }
      drawSteps(); progress(SHARE[e.step][0]);
      return;
    }
    case "raw":
      run.pages.set(e.page, { n: e.page, w: e.w, h: e.h, src: `/api/jobs/${job}/page/${e.page}.raw.jpg` });
      ready(run.pages.get(e.page));
      $("rail").insertAdjacentHTML("beforeend", thumb(e.page, "wait"));
      return;
    case "page": {
      run.i[e.step] = e.i; run.page = e.page;
      const [a, b] = SHARE[e.step]; progress(a + (b - a) * (e.i - 1) / Math.max(run.of[e.step], 1));
      run.sub[e.step] = `Лист ${e.page}: ` + { read: "проверяем поворот и наклон", tables: "ищем таблицу", drawings: "ищем надписи" }[e.step];
      drawSteps(); clearBusy();
      sheetTo(p); $("page").classList.add("busy");
      const t = railItem(e.page); t.classList.remove("wait"); t.classList.add("busy", "on"); t.scrollIntoView({ block: "nearest", behavior: "smooth" });
      caption(p);
      return;
    }
    case "upright": {
      const quarter = (e.quarter % 4 + 4) % 4, what = [];
      if (quarter) what.push(quarter === 2 ? "перевернули на 180°" : "повернули на 90°");
      if (Math.abs(e.angle) > .05) what.push(`выпрямили на ${num(Math.abs(e.angle), 1)}°`);
      p.fixed = what.join(", ");
      sub("read", `Лист ${e.page}: ${what.length ? p.fixed + ", " : ""}читаем текст`);
      const from = { w: p.w, h: p.h };
      Object.assign(p, { w: e.w, h: e.h, src: `/api/jobs/${job}/page/${e.page}.jpg` });
      railItem(e.page).querySelector("img").src = `/api/jobs/${job}/page/${e.page}.thumb.jpg?upright`;
      return turnSheet(p, from, quarter, e.angle);
    }
    case "lines": {
      p.kind = e.kind; run.seen.lines += e.boxes.length; clearBusy();
      paintBoxes(p, e.boxes);
      kindTo(p);
      feed("read", "Листы", `${run.i.read} из ${run.of.read}`, `<div class="item"><b>${p.n}</b><span class="x">${KIND[p.kind]}${p.fixed ? ` <em>— ${p.fixed}</em>` : ""}</span>
        <em>${plural(e.boxes.length, "строка", "строки", "строк")} текста</em></div>`);
      return;
    }
    case "table": {
      p.kind = e.kind; p.table = e; run.seen.tables++; clearBusy(); kindTo(p);
      clearMarks(); paintGrid(p, e);
      sub("tables", `Лист ${e.page}: ${plural(e.ys.length - 1 - e.header, "строка", "строки", "строк")} в таблице`);
      return;
    }
    case "row": {
      const { xs, ys, header } = p.table;
      mark(p, "rw", xs[0], ys[e.row], xs[xs.length - 1], ys[e.row + 1]);
      sub("tables", `Лист ${e.page}: строка ${e.row - header + 1} из ${ys.length - 1 - header}`);
      if (!e.name && !e.mark) return;
      run.seen.rows++;
      const title = !e.qty && !e.unit && !e.mark;
      feed("tables", "Строки таблиц", run.seen.rows, `<div class="item ${title ? "head" : ""}"><b>${p.n}</b><span class="x">${esc(e.name)}${e.mark ? ` <em>${esc(e.mark)}</em>` : ""}</span>
        <span class="q">${esc(e.qty)} <small>${esc(e.unit)}</small></span></div>`);
      return;
    }
    case "labels": {
      run.seen.labels += e.boxes.length; clearBusy(); clearMarks(); paintBoxes(p, e.boxes);
      const top = e.lengths.slice(0, 6), all = plural(e.boxes.length, "надпись", "надписи", "надписей");
      sub("drawings", `Лист ${e.page}: ${all}`);
      feed("drawings", "Надписи на чертежах", run.seen.labels, top.map(t => `<div class="item"><b>${p.n}</b><span class="x">${esc(t)}</span></div>`).join("")
        + `<div class="item"><b>${p.n}</b><em>${all} на листе${top.length ? `, с длинами ${e.lengths.length}` : ""}</em></div>`);
      return;
    }
  }
}

// ---------- список листов ----------
const thumb = (n, cls, version = "") => `<button class="thumb ${cls}" data-n="${n}" disabled><span class="pic"><img src="/api/jobs/${job}/page/${n}.thumb.jpg${version}" alt=""></span><span class="cap"><b>${n}</b> <span class="k"></span></span></button>`;
// изображение листа, готовое к показу: подмена без пустого кадра
function ready(p) {
  if (p.pre?.dataset.src !== p.src) { p.pre = new Image(); p.pre.dataset.src = p.pre.src = p.src; }
  return p.pre.decode().catch(() => {});
}
const railItem = (n) => $("rail").querySelector(`[data-n="${n}"]`);
function kindTo(p) { railItem(p.n).querySelector(".k").textContent = SHORT[p.kind]; caption(p); }
function clearBusy() {
  $("page").classList.remove("busy");
  $("rail").querySelectorAll(".busy, .on").forEach(t => t.classList.remove("busy", "on"));
}
function caption(p) { $("caption").innerHTML = p ? `<b>Лист ${p.n}</b><span>${p.kind ? KIND[p.kind] : "Определяем вид листа"}</span>` : ""; }

// ---------- лист: размер, поворот, пометки ----------
// auto — по ширине листа или таблицы (want подбирает масштаб под выбранную строку), fit — целиком, free — вручную
const zoom = { page: null, mode: "auto", scale: 1, want: null };
const PAD = 24, FULL = 96 / 300;  // листы измеряются в точках 300 dpi: FULL — натуральная величина
function scales(p) {
  const s = $("stage"), pad = parseFloat(getComputedStyle(s).paddingLeft) || PAD;
  const width = (s.clientWidth - 2 * pad) / p.w;
  return { width, fit: Math.min(width, (s.clientHeight - 2 * pad) / p.h) };
}
function layout() {
  const p = zoom.page;
  if (!p) return;
  const s = scales(p);
  if (zoom.mode === "fit" || document.body.dataset.view === "run") zoom.scale = s.fit;
  else if (zoom.mode === "auto") zoom.scale = zoom.want ? zoom.want(s) : s.width;
  $("page").style.width = p.w * zoom.scale + "px"; $("page").style.height = p.h * zoom.scale + "px";
  $("z-val").textContent = Math.round(zoom.scale / FULL * 100) + "%";
  $("z-fit").setAttribute("aria-pressed", zoom.mode === "fit"); $("z-width").setAttribute("aria-pressed", zoom.mode === "auto");
  $("stage").classList.toggle("grab", zoom.scale > s.width * 1.01 || p.h * zoom.scale > $("stage").clientHeight);
}
new ResizeObserver(layout).observe($("stage"));

function clearMarks() { $("marks").innerHTML = ""; $("grid").innerHTML = ""; }
function clearSheet() { clearMarks(); zoom.page = zoom.want = null; $("page").classList.remove("turning", "busy"); $("page").style.transform = ""; $("img").removeAttribute("src"); }
function sheetTo(p) {
  clearMarks();
  const page = $("page");
  page.hidden = false; page.classList.remove("turning"); page.style.transform = "";
  if ($("img").getAttribute("src") !== p.src) $("img").src = p.src;
  $("img").alt = `Лист ${p.n}`;
  zoom.page = p; layout();
}
// Лист до выпрямления поворачивается на экране ровно так, как его повернул разбор, затем подменяется выпрямленным.
function turnSheet(p, from, quarter, angle) {
  const swap = () => { if (run && run.page === p.n) { const busy = $("page").classList.contains("busy"); sheetTo(p); $("page").classList.toggle("busy", busy); } };
  if (!quarter && Math.abs(angle) <= .05) { ready(p).then(swap); return 0; }
  const deg = -((quarter === 3 ? -1 : quarter) * 90 + angle);
  const k = quarter % 2 ? scales(p).fit / scales(from).fit : 1;
  $("page").classList.add("turning"); $("page").style.transform = `rotate(${deg}deg) scale(${k})`;
  const loaded = ready(p);
  setTimeout(() => loaded.then(swap), 520);
  return 620;
}
function mark(p, cls, x0, y0, x1, y1, delay) {
  $("marks").insertAdjacentHTML("beforeend", `<i class="${cls}" style="left:${x0 / p.w * 100}%;top:${y0 / p.h * 100}%;width:${(x1 - x0) / p.w * 100}%;height:${(y1 - y0) / p.h * 100}%`
    + (delay ? `;animation-delay:${delay.toFixed(0)}ms` : "") + `"></i>`);
}
function paintBoxes(p, boxes) { boxes.forEach(b => mark(p, "ln", ...b, b[1] / p.h * 380)); }
function paintGrid(p, { xs, ys }) {
  const [x0, x1, y0, y1] = [xs[0], xs[xs.length - 1], ys[0], ys[ys.length - 1]], g = $("grid");
  g.setAttribute("viewBox", `0 0 ${p.w} ${p.h}`);
  g.innerHTML = ys.map(y => `<path pathLength="1" d="M${x0} ${y}H${x1}"/>`).join("") + xs.map(x => `<path pathLength="1" d="M${x} ${y0}V${y1}"/>`).join("");
}

// ---------- результат ----------
const STATUS = { differs: "Расходится", missing: "Нет пары", close: "В пределах запаса", ok: "Сходится" };
const STATUS_ICON = { differs: "M3 3l6 6M9 3l-6 6", missing: "M3 6h6", close: "M2 7c1.500-2.500 2.500-2.500 4-1s2.500 1.500 4-1", ok: "M2.500 6.500 5 9l4.500-6" };
const ORDER = Object.keys(STATUS);
const CHECK_KIND = { "spec-vor": "Спецификация и ведомость", "drawing-length": "Длина на чертеже", "drawing-total": "Сумма длин листа",
  "drawing-count": "Число на чертежах", "drawing-mark": "Марка на чертеже", "drawing-only": "Только на чертеже" };
const EMPTY = { materials: ["Материалов нет", "Спецификация в документе не найдена."], works: ["Работ нет", "Ведомость объёмов работ в документе не найдена."],
  checks: ["Сверять нечего", "Для сверки нужны спецификация и ведомость или надписи на чертежах."], report: ["Всё прочитано", "Строк, которые не удалось разобрать, нет."] };
let tab = "materials", selected = null, sheetOf = null, status = null, shown = [];  // sheetOf — открытый лист строки сверки

function showResult(s) {
  stopRun();
  data = s.result; selected = null; status = null; $("q").value = "";
  data.kinds = Object.fromEntries(data.pages.map(p => [p.n, p.kind]));
  data.pages.forEach(p => { p.src = `/api/jobs/${job}/page/${p.n}.jpg`; });
  data.checks = (data.checks || []).map((c, k) => [c, k]).sort((a, b) => ORDER.indexOf(a[0].status) - ORDER.indexOf(b[0].status) || a[1] - b[1]).map(x => x[0]);
  document.title = `${s.name} · Сметчик`;
  $("doc-name").textContent = s.name;
  const tables = data.pages.filter(p => p.table).length;
  $("doc-meta").textContent = `${plural(data.pages.length, "лист", "листа", "листов")}, ${plural(tables, "таблица", "таблицы", "таблиц")}, ${num(s.elapsed, 0)} с`;
  $("download").href = `/api/jobs/${job}/result.xlsx`;
  $("download").setAttribute("download", s.name.replace(/\.pdf$/i, "") + ".xlsx");
  if ($("rail").children.length !== data.pages.length) $("rail").innerHTML = data.pages.map(p => thumb(p.n, "", "?upright")).join("");
  $("rail").querySelectorAll(".thumb").forEach(b => {
    const p = data.pages.find(x => x.n === +b.dataset.n);
    b.className = "thumb"; b.disabled = false; b.title = `Лист ${p.n}: ${KIND[p.kind].toLowerCase()}`; b.querySelector(".k").textContent = SHORT[p.kind];
    b.addEventListener("click", () => { select(null); openSheet(p.n); });
  });
  clearMarks(); $("page").classList.remove("turning", "busy"); $("page").style.transform = "";
  zoom.page = zoom.want = null; zoom.mode = "auto";
  view("result");
  openTab(data.materials.length || !data.works.length ? "materials" : "works");
  if (!shown.length && data.pages.length) openSheet((data.pages.find(p => p.table) || data.pages[0]).n);
}

function openTab(k) { tab = k; selected = null; status = null; drawTabs(); drawRows(); $("rows").scrollTop = 0; if (shown.length) pick(shown[0].i); else { opening++; clearMarks(); } }

function drawTabs() {
  const issues = data.checks.filter(c => c.status === "differs" || c.status === "missing").length;
  $("tabs").innerHTML = [["materials", "Материалы", data.materials.length], ["works", "Работы", data.works.length],
    ["checks", "Сверка", issues, "Сколько позиций расходится или осталось без пары"], ["report", "Не прочитано", data.report.length]]
    .map(([k, label, n, hint]) => `<button class="tab ${(k === "checks" || k === "report") && n ? "warn" : ""}" role="tab" aria-selected="${k === tab}" data-k="${k}" ${hint ? `title="${hint}"` : ""}>${label}<i>${n}</i></button>`).join("");
  $("tabs").querySelectorAll(".tab").forEach(b => b.addEventListener("click", () => openTab(b.dataset.k)));
  const have = tab === "checks" ? ORDER.filter(s => data.checks.some(c => c.status === s)) : [];
  $("filters").innerHTML = have.map(s => `<button aria-pressed="${status === s}" data-s="${s}">${STATUS[s]} ${data.checks.filter(c => c.status === s).length}</button>`).join("");
  $("filters").querySelectorAll("button").forEach(b => b.addEventListener("click", () => {
    status = status === b.dataset.s ? null : b.dataset.s; drawTabs(); drawRows(); }));
}

$("q").addEventListener("input", () => drawRows());

const listOf = () => data[tab];
const checkPages = (c) => [...new Set([...c.drawing, ...c.table].map(x => x.page))];
// запись — одна из нескольких, разложенных из двойного значения одной строки документа
const splitNote = (r) => r._split ? `<div class="sub">Из одной строки документа: ${esc(r._split)}</div>` : "";
// графы спецификации, которых нет в ответе: видны под наименованием
const extras = (r) => [["code", "код"], ["supplier", ""], ["mass", "масса ед."], ["note", ""]].filter(([f]) => r[f]).map(([f, t]) => (t ? t + " " : "") + esc(r[f])).join(" · ");

const ROW = {
  materials: (r) => `<td>${r.page}</td><td class="tight">${esc(r.pos)}</td><td>${esc(r.name)}${extras(r) ? `<div class="sub">${extras(r)}</div>` : ""}${splitNote(r)}</td>
    <td class="mark">${esc(r.mark)}</td><td class="tight">${esc(r.unit)}</td><td class="num">${num(r.qty)}</td>`,
  works: (r) => `<td>${r.page}</td><td>${esc(r.name)}${splitNote(r)}</td><td class="tight">${esc(r.unit)}</td><td class="num">${num(r.qty)}</td>`,
  checks: (r) => `<td><span class="st ${r.status}"><svg viewBox="0 0 12 12" aria-hidden="true"><path d="${STATUS_ICON[r.status]}"/></svg>${STATUS[r.status]}</span></td>
    <td>${esc(r.title)}<div class="sub">${CHECK_KIND[r.type]}: ${esc(r.detail)}</div></td>
    <td><div class="pgs">${checkPages(r).map(n => `<button class="pg" data-p="${n}" title="Открыть лист ${n}">${n}${SHORT[data.kinds[n]] ? " " + SHORT[data.kinds[n]] : ""}</button>`).join("")}</div></td>`,
  report: (r) => `<td>${r.page}</td><td>${esc(r.problem)}</td><td>${esc(r.text)}</td>`,
};
const HEAD = {
  materials: `<th>Лист</th><th>Поз.</th><th>Наименование</th><th>Марка</th><th>Ед.</th><th class="num">Кол-во</th>`,
  works: `<th>Лист</th><th>Наименование работы</th><th>Ед.</th><th class="num">Кол-во</th>`,
  checks: `<th>Итог</th><th>Что сверяли</th><th class="num">Листы</th>`,
  report: `<th>Лист</th><th>Что не прочитано</th><th>Текст</th>`,
};

function drawRows() {
  const q = $("q").value.trim().toLowerCase(), all = listOf();
  shown = all.map((r, i) => ({ r, i })).filter(({ r }) => (!q || JSON.stringify(Object.values(r)).toLowerCase().includes(q)) && (!status || tab !== "checks" || r.status === status));
  $("count").textContent = shown.length === all.length ? plural(all.length, "строка", "строки", "строк") : `${shown.length} из ${all.length}`;
  const [t, d] = all.length ? ["Ничего не найдено", "Измените запрос или снимите фильтр."] : EMPTY[tab];
  $("rows").innerHTML = (tab === "checks" && shown.length ? `<p class="note">Сверка — только отчёт: материалы и работы она не меняет.</p>` : "")
    + (shown.length ? `<table><thead><tr>${HEAD[tab]}</tr></thead><tbody>${shown.map(({ r, i }) => `<tr data-i="${i}" aria-selected="${i === selected}">${ROW[tab](r)}</tr>`).join("")}</tbody></table>`
                    : `<div class="empty"><b>${t}</b>${d}</div>`);
  select(selected, sheetOf);
}
$("rows").addEventListener("click", e => {
  const tr = e.target.closest("tbody tr"), pg = e.target.closest("button.pg");
  if (tr && !String(getSelection())) pick(+tr.dataset.i, pg ? +pg.dataset.p : null);
});
// ↑ и ↓ идут по строкам: можно сверять таблицу с листом, не трогая мышь
document.addEventListener("keydown", e => {
  if (document.body.dataset.view !== "result" || !["ArrowDown", "ArrowUp"].includes(e.key) || e.metaKey || e.ctrlKey || e.altKey || !shown.length) return;
  e.preventDefault();
  const at = shown.findIndex(x => x.i === selected), to = at < 0 ? 0 : at + (e.key === "ArrowDown" ? 1 : -1);
  if (!shown[to]) return;
  pick(shown[to].i);
  const tr = $("rows").querySelector('tr[aria-selected="true"]'), box = $("rows"), top = tr.offsetTop, head = 40;
  if (top - head < box.scrollTop) box.scrollTop = top - head;
  else if (top + tr.offsetHeight > box.scrollTop + box.clientHeight) box.scrollTop = top + tr.offsetHeight - box.clientHeight;
});

function select(i, page) {
  selected = i; sheetOf = page;
  $("rows").querySelectorAll("tbody tr").forEach(tr => {
    const on = +tr.dataset.i === i; tr.setAttribute("aria-selected", on);
    tr.querySelectorAll("button.pg").forEach(b => b.classList.toggle("on", on && +b.dataset.p === page));
  });
}
function pick(i, page) {
  const r = listOf()[i];
  if (tab === "checks") {
    const n = page || checkPages(r)[0];
    select(i, n);
    if (n == null) return;
    const t = r.table.find(x => x.page === n && x.rows);
    return openSheet(n, t && t.rows, r.drawing.filter(d => d.page === n).map(d => d.box));
  }
  select(i);
  openSheet(r.page, tab === "report" ? [r.row, r.row] : r._rows);
}

// rows — строки таблицы листа [первая, последняя]; boxes — рамки надписей чертежа [x0, y0, x1, y1]
let opening = 0;
async function openSheet(n, rows, boxes) {
  const p = data.pages.find(x => x.n === n), ticket = ++opening;
  if (!p) return;
  $("rail").querySelectorAll(".thumb").forEach(t => t.classList.toggle("on", +t.dataset.n === n));
  railItem(n).scrollIntoView({ block: "nearest" });
  caption(p);
  if (zoom.page !== p) { await ready(p); if (ticket !== opening || document.body.dataset.view !== "result") return; }
  const same = zoom.page === p, spots = [];
  if (rows && p.table) {
    const { xs, ys } = p.table, a = Math.max(0, rows[0]), b = Math.min(ys.length - 2, rows[1]);
    spots.push(["hl", xs[0], ys[a], xs[xs.length - 1], ys[b + 1]]);
  }
  (boxes || []).forEach(b => spots.push(["hl box", ...b]));
  const old = $("marks").children;
  if (same && spots.length === 1 && old.length === 1 && old[0].className === spots[0][0]) {
    // пометка переезжает на новую строку, а не мигает
    const [, x0, y0, x1, y1] = spots[0];
    Object.assign(old[0].style, { left: x0 / p.w * 100 + "%", top: y0 / p.h * 100 + "%", width: (x1 - x0) / p.w * 100 + "%", height: (y1 - y0) / p.h * 100 + "%" });
  } else {
    if (!same) sheetTo(p); else clearMarks();
    spots.forEach(s => mark(p, ...s));
  }
  const stage = $("stage");
  zoom.page = p; zoom.want = null;
  if (!spots.length) { layout(); if (!same) stage.scrollTo(0, 0); return; }
  const y0 = Math.min(...spots.map(s => s[2])), y1 = Math.max(...spots.map(s => s[4]));
  let x0 = Math.min(...spots.map(s => s[1])), x1 = Math.max(...spots.map(s => s[3]));
  // во всю ширину окна — графы ответа (до количества); мелкую надпись чертежа — заметно крупнее листа
  const row = spots[0][0] === "hl";
  if (row && p.focus) [x0, x1] = p.focus;
  zoom.want = (s) => Math.min(Math.max(s.width, row ? (stage.clientWidth - 2 * PAD) / (x1 - x0 + p.w * .02)
    : Math.min(stage.clientWidth * .5 / (x1 - x0), stage.clientHeight * .4 / (y1 - y0))), s.width * (row ? 2.2 : 3));
  layout();
  const wide = (x1 - x0) * zoom.scale > stage.clientWidth;  // не помещается: по горизонтали оставляем, как было
  stage.scrollTo({ top: PAD + (y0 + y1) / 2 * zoom.scale - stage.clientHeight / 2,
                   left: wide ? (same ? stage.scrollLeft : 0) : PAD + (x0 + x1) / 2 * zoom.scale - stage.clientWidth / 2, behavior: same ? "smooth" : "auto" });
}

// ---------- масштаб и перетаскивание ----------
function zoomBy(k, cx, cy) {
  const p = zoom.page, s = $("stage");
  if (!p) return;
  const w = scales(p), next = Math.min(Math.max(zoom.scale * k, w.fit * .8), w.width * 6);
  const r = $("page").getBoundingClientRect(), b = s.getBoundingClientRect();
  cx ??= b.left + s.clientWidth / 2; cy ??= b.top + s.clientHeight / 2;
  const fx = (cx - r.left) / r.width, fy = (cy - r.top) / r.height;
  zoom.mode = "free"; zoom.scale = next; layout();
  const q = $("page").getBoundingClientRect();
  s.scrollLeft += q.left + fx * q.width - cx; s.scrollTop += q.top + fy * q.height - cy;
}
$("z-in").addEventListener("click", () => zoomBy(1.4));
$("z-out").addEventListener("click", () => zoomBy(1 / 1.4));
const setMode = (m) => { zoom.mode = m; layout(); };
$("z-fit").addEventListener("click", () => setMode("fit"));
$("z-width").addEventListener("click", () => setMode("auto"));
$("stage").addEventListener("wheel", e => {
  if (!(e.ctrlKey || e.metaKey) || document.body.dataset.view !== "result") return;
  e.preventDefault(); zoomBy(Math.exp(-e.deltaY * .01), e.clientX, e.clientY);
}, { passive: false });
$("stage").addEventListener("pointerdown", e => {
  const s = $("stage");
  if (e.button || e.pointerType !== "mouse" || !s.classList.contains("grab") || document.body.dataset.view !== "result") return;
  const from = { x: e.clientX + s.scrollLeft, y: e.clientY + s.scrollTop };
  const move = (m) => { s.classList.add("drag"); s.scrollLeft = from.x - m.clientX; s.scrollTop = from.y - m.clientY; };
  const up = () => { s.classList.remove("drag"); s.removeEventListener("pointermove", move); };
  s.setPointerCapture(e.pointerId); s.addEventListener("pointermove", move);
  s.addEventListener("pointerup", up, { once: true }); s.addEventListener("pointercancel", up, { once: true });
});

if (location.hash.length > 1) route(); else view("home");
