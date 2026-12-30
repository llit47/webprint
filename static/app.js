"use strict";

const $ = (id) => document.getElementById(id);
const form = $("settings");
const maxMb = Number(document.body.dataset.maxMb);
const STATUS_TEXT = {
  active: "W kolejce", done: "Wydrukowano", canceled: "Anulowano", failed: "Błąd druku", unknown: "",
};

let files = []; // {key, name, state: "loading" | "ready" | "failed", id, pages, page, error}
let activeKey = null;
let nextKey = 1;
let printing = false;
let home = false; // widok główny mimo otwartych plików
let homeVisits = 0;

async function api(url, options) {
  let response;
  try {
    // Z tym nagłówkiem Cloudflare Access po wygaśnięciu sesji zwraca 401 zamiast przekierowania.
    response = await fetch(url, { ...options, headers: { ...options?.headers, "X-Requested-With": "XMLHttpRequest" } });
  } catch {
    throw new Error("Brak połączenia z serwerem.");
  }
  if (response.status === 401) throw new Error("Sesja wygasła. Odśwież stronę i zaloguj się ponownie.");
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw new Error(data?.msg || `Błąd serwera (${response.status}).`);
  return data;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function notify(text, ok = false) {
  const box = $("notice");
  box.hidden = !text;
  box.textContent = text || "";
  box.classList.toggle("ok", ok);
  if (text) box.scrollIntoView({ block: "nearest" });
}

function plural(n, one, few, many) {
  if (n === 1) return one;
  return n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? few : many;
}

/** Okienko z pytaniem. Z `value` zwraca wpisany tekst, bez niego true; po anulowaniu null. */
function ask({ title, text = "", ok, value, danger = false }) {
  const dialog = $("dialog");
  const input = $("dialog-input");
  const withInput = value !== undefined;
  $("dialog-title").textContent = title;
  $("dialog-text").textContent = text;
  $("dialog-text").hidden = !text;
  $("dialog-ok").textContent = ok;
  $("dialog-ok").classList.toggle("danger", danger);
  input.hidden = input.disabled = !withInput;
  input.required = withInput;
  input.value = value ?? "";
  dialog.returnValue = "";
  dialog.showModal();
  if (withInput) input.select();
  else $("dialog-cancel").focus();
  return new Promise((resolve) => {
    dialog.onclose = () => {
      const accepted = dialog.returnValue === "ok";
      resolve(accepted ? (withInput ? input.value.trim() : true) : null);
    };
  });
}

/* ---------- pliki ---------- */

const active = () => files.find((f) => f.key === activeKey);
const serverData = ({ id, name, pages, scan, version, edits }) => ({ id, name, pages, scan, version, edits });

async function addFiles(list) {
  notify("");
  const added = [...list].map((blob) => ({ key: nextKey++, name: blob.name, state: "loading", page: 1, blob }));
  if (!added.length) return;
  files.push(...added);
  if (home || !active()) activeKey = added[0].key;
  home = false;
  renderFiles();
  // Po kolei, żeby nie zająć całej pamięci małego serwera.
  for (const file of added) {
    if (!files.includes(file)) continue;
    try {
      if (file.blob.size > maxMb * 1024 * 1024) throw new Error(`Plik jest za duży (limit ${maxMb} MB).`);
      const body = new FormData();
      body.append("file", file.blob);
      const { file: saved } = await api("/api/files", { method: "POST", body });
      Object.assign(file, serverData(saved), { state: "ready" });
    } catch (error) {
      Object.assign(file, { state: "failed", error: error.message });
    }
    delete file.blob;
    renderFiles();
  }
}

async function reopen(id) {
  notify("");
  const open = files.find((f) => f.id === id);
  if (open) {
    activeKey = open.key;
    home = false;
    renderFiles();
    $("workspace").scrollIntoView({ block: "start" });
    return;
  }
  try {
    const { file } = await api(`/api/files/${id}`);
    const entry = { ...serverData(file), key: nextKey++, state: "ready", page: 1 };
    files.push(entry);
    activeKey = entry.key;
    home = false;
    renderFiles();
    $("workspace").scrollIntoView({ block: "start" });
  } catch (error) {
    notify(error.message);
    refreshHistory();
  }
}

function removeFile(key) {
  const index = files.findIndex((f) => f.key === key);
  files.splice(index, 1);
  if (activeKey === key) activeKey = files[Math.min(index, files.length - 1)]?.key ?? null;
  renderFiles();
}

/** Pokazuje widok główny. Otwarte pliki, wysyłanie i skanowanie zostają w tle. */
function goHome() {
  notify("");
  if (files.length && !home) {
    home = true;
    homeVisits += 1;
    renderFiles();
  }
  scrollTo({ top: 0 });
}

function renderFiles() {
  if (!files.length) home = false;
  const working = files.length > 0 && !home;
  $("workspace").hidden = !working;
  $("resume").hidden = !home;
  $("resume").textContent = files.length > 1
    ? `← Wróć do otwartych plików (${files.length})` : `← Wróć do: ${files[0]?.name}`;
  $("tiles").classList.toggle("compact", working);
  $("drop").querySelector(".cta").textContent = working ? "Dodaj pliki" : "Wybierz pliki";
  $("files").replaceChildren(...files.map((file) => {
    const item = el("li", `${file.key === activeKey ? "active" : ""} ${file.state}`);
    const name = el("button", "name", file.state === "loading" ? `${file.name} …` : file.name);
    name.type = "button";
    name.title = file.name;
    name.setAttribute("aria-pressed", file.key === activeKey);
    name.onclick = () => { activeKey = file.key; renderFiles(); };
    const remove = el("button", "remove", "×");
    remove.type = "button";
    remove.setAttribute("aria-label", `Usuń ${file.name}`);
    remove.disabled = printing;
    remove.onclick = () => removeFile(file.key);
    item.append(name, remove);
    return item;
  }));
  // Zakres stron ma sens tylko dla jednego dokumentu.
  $("pages-field").hidden = files.length !== 1 || !(files[0].pages > 1);
  renderPreview();
  renderPrintButton();
  renderScan();
}

/* ---------- skaner ---------- */

let scanning = false;

function renderScan() {
  $("scan").disabled = $("scan-more").disabled = $("arrange").disabled = $("edit").disabled = scanning || printing;
  $("scan").textContent = scanning ? "Skanuję…" : files.length && !home ? "Nowy skan" : "Rozpocznij skanowanie";
  $("scan-more").textContent = scanning ? "Skanuję…" : "Doskanuj stronę";
}

async function waitForScan(id) {
  let misses = 0;
  for (;;) {
    await new Promise((resolve) => setTimeout(resolve, 1500));
    try {
      const job = await api(`/api/scans/${id}`);
      if (job.state === "failed") throw Object.assign(new Error(job.msg), { final: true });
      if (job.state === "done") return job.file;
      misses = 0;
    } catch (error) {
      // Chwilowa utrata zasięgu nie przerywa skanu, który trwa na serwerze.
      if (error.final || ++misses >= 5) throw error;
    }
  }
}

async function scan(target) {
  if (scanning) return;
  scanning = true;
  const visits = homeVisits;
  notify("");
  renderScan();
  const { mode, dpi } = $("scan-form");
  try {
    const { id } = await api("/api/scans", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: mode.value, dpi: Number(dpi.value), append: target?.id }),
    });
    const saved = await waitForScan(id);
    let entry = files.find((f) => f.id === saved.id);
    if (!entry) {
      entry = { key: nextKey++, state: "ready" };
      files.push(entry);
    }
    Object.assign(entry, serverData(saved), { page: saved.pages }); // od razu pokazujemy nową stronę
    activeKey = entry.key;
    if (visits === homeVisits) home = false; // kto w trakcie wyszedł na stronę główną, zostaje na niej
  } catch (error) {
    notify(error.message);
  }
  scanning = false;
  renderFiles();
  refreshScans();
}

const dateTime = (date) => timeFormat.format(date);
let scansJson = "";

async function refreshScans() {
  let scans;
  try {
    scans = await api("/api/scans");
  } catch {
    return; // brak połączenia pokazuje już stan drukarki
  }
  const json = JSON.stringify(scans);
  if (json === scansJson) return;
  scansJson = json;
  $("scans-section").hidden = !scans.length;
  $("scans").replaceChildren(...scans.map((doc) => {
    const item = el("li");
    const what = el("div", "what");
    const title = el("div", "title", doc.name);
    title.title = doc.name;
    const pages = `${doc.pages} ${plural(doc.pages, "strona", "strony", "stron")}`;
    what.append(title, el("div", "meta", `${dateTime(new Date(doc.created * 1000))} · ${pages}`));
    const open = el("button", "", "Otwórz");
    open.type = "button";
    open.setAttribute("aria-label", `Otwórz ${doc.name}`);
    open.onclick = () => reopen(doc.id);
    const download = el("a", "", "Pobierz");
    download.href = `/api/files/${doc.id}/pdf`;
    download.download = "";
    download.setAttribute("aria-label", `Pobierz ${doc.name}`);
    const remove = el("button", "delete", "Usuń");
    remove.type = "button";
    remove.setAttribute("aria-label", `Usuń ${doc.name} z serwera`);
    remove.onclick = () => deleteScan(doc);
    const actions = el("div", "actions");
    actions.append(open, download, remove);
    item.append(what, actions);
    return item;
  }));
}

async function deleteScan(doc) {
  const sure = await ask({ title: `Usunąć „${doc.name}”?`, text: "Skan zniknie z serwera. Tego nie da się cofnąć.", ok: "Usuń", danger: true });
  if (!sure) return;
  notify("");
  try {
    await api(`/api/files/${doc.id}`, { method: "DELETE" });
    const open = files.find((f) => f.id === doc.id);
    if (open) removeFile(open.key);
  } catch (error) {
    notify(error.message);
  }
  refreshScans();
  refreshHistory();
}

async function renameScan() {
  const file = active();
  const name = await ask({ title: "Nazwa skanu", ok: "Zapisz", value: file.name.replace(/\.pdf$/i, "") });
  if (!name) return;
  notify("");
  try {
    const { file: saved } = await api(`/api/files/${file.id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    file.name = saved.name;
    renderFiles();
  } catch (error) {
    notify(error.message);
  }
  refreshScans();
}

/* ---------- kolejność stron ---------- */

let orderFile = null;
let drag = null; // {item, ghost, dx, dy, x, y}
const grid = $("order-grid");
const LONG_PRESS = 280;

const currentOrder = () => [...grid.children].map((item) => Number(item.dataset.page));

function renderOrder() {
  const order = currentOrder();
  [...grid.children].forEach((item, index) => {
    item.querySelector(".number").textContent = index + 1;
    item.setAttribute("aria-label", `Strona ${index + 1} z ${order.length}. Strzałki zmieniają miejsce.`);
    item.querySelector(".drop-page").hidden = order.length === 1;
  });
  const removed = orderFile.pages - order.length;
  $("order-save").disabled = !removed && order.every((page, index) => page === index + 1);
  $("order-save").textContent = removed ? `Zapisz i usuń ${removed} ${plural(removed, "stronę", "strony", "stron")}` : "Zapisz";
}

function openOrder() {
  orderFile = active();
  $("order-error").hidden = true;
  grid.replaceChildren(...Array.from({ length: orderFile.pages }, (_, index) => {
    const item = el("li", "page");
    item.dataset.page = index + 1;
    item.tabIndex = 0;
    const image = el("img");
    image.loading = "lazy";
    image.draggable = false;
    image.alt = "";
    image.src = `/api/files/${orderFile.id}/preview/${index + 1}?thumb=1&scale=100&v=${orderFile.version}`;
    const remove = el("button", "drop-page");
    remove.type = "button";
    remove.setAttribute("aria-label", "Usuń tę stronę");
    remove.onclick = () => { item.remove(); renderOrder(); };
    item.append(image, el("span", "number"), remove);
    return item;
  }));
  renderOrder();
  $("order-dialog").showModal();
  grid.scrollTop = 0;
}

async function saveOrder() {
  const button = $("order-save");
  button.disabled = true;
  try {
    const { file: saved } = await api(`/api/files/${orderFile.id}/pages`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ order: currentOrder(), total: orderFile.pages }),
    });
    Object.assign(orderFile, serverData(saved), { page: 1 });
    form.pages.value = ""; // stary zakres wskazywałby inne strony
    $("order-dialog").close();
    renderFiles();
    refreshScans();
  } catch (error) {
    $("order-error").textContent = error.message;
    $("order-error").hidden = false;
    button.disabled = false;
  }
}

function moveTo(item, target) {
  const items = [...grid.children];
  if (items.indexOf(item) < items.indexOf(target)) target.after(item);
  else target.before(item);
  renderOrder();
}

function startDrag(press) {
  const { item, x, y, pointerId } = press;
  const box = item.getBoundingClientRect();
  const ghost = item.cloneNode(true);
  ghost.classList.add("ghost");
  ghost.style.width = `${box.width}px`;
  $("order-dialog").append(ghost);
  item.classList.add("lifted");
  drag = { item, ghost, dx: x - box.left, dy: y - box.top, x, y };
  grid.setPointerCapture(pointerId); // siatka zostaje w miejscu, a kafelek zmienia pozycję w dokumencie
  navigator.vibrate?.(15);
  updateDrag();
  requestAnimationFrame(autoScroll);
}

function updateDrag() {
  drag.ghost.style.left = `${drag.x - drag.dx}px`;
  drag.ghost.style.top = `${drag.y - drag.dy}px`;
  const target = document.elementFromPoint(drag.x, drag.y)?.closest("#order-grid > .page");
  if (target && target !== drag.item) moveTo(drag.item, target);
}

function autoScroll() {
  if (!drag) return;
  const box = grid.getBoundingClientRect();
  const edge = 56;
  const step = drag.y < box.top + edge ? -8 : drag.y > box.bottom - edge ? 8 : 0;
  if (step) {
    const before = grid.scrollTop;
    grid.scrollTop += step;
    if (grid.scrollTop !== before) updateDrag();
  }
  requestAnimationFrame(autoScroll);
}

let press = null; // wciśnięcie, które może stać się przeciąganiem

function endPress() {
  clearTimeout(press?.timer);
  press = null;
  if (!drag) return;
  drag.ghost.remove();
  drag.item.classList.remove("lifted");
  drag = null;
}

grid.onpointerdown = (event) => {
  const item = event.target.closest(".page");
  if (!item || press || event.button !== 0 || event.target.closest("button")) return;
  press = { item, x: event.clientX, y: event.clientY, pointerId: event.pointerId };
  // Mysz przeciąga od razu, palec dopiero po przytrzymaniu, żeby dało się przewijać.
  if (event.pointerType !== "mouse") press.timer = setTimeout(() => startDrag(press), LONG_PRESS);
};
grid.onpointermove = (event) => {
  if (!press || event.pointerId !== press.pointerId) return;
  if (drag) {
    drag.x = event.clientX;
    drag.y = event.clientY;
    updateDrag();
  } else if (Math.hypot(event.clientX - press.x, event.clientY - press.y) > 6) {
    if (event.pointerType === "mouse") startDrag(press);
    else endPress();
  }
};
grid.onpointerup = grid.onpointercancel = (event) => { if (event.pointerId === press?.pointerId) endPress(); };
grid.addEventListener("touchmove", (event) => { if (drag) event.preventDefault(); }, { passive: false });
grid.oncontextmenu = (event) => event.preventDefault();
grid.onkeydown = (event) => {
  const item = event.target;
  const step = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[event.key];
  if (!step || !item.matches(".page")) return;
  event.preventDefault();
  const target = step < 0 ? item.previousElementSibling : item.nextElementSibling;
  if (target) { moveTo(item, target); item.focus(); }
};
$("order-dialog").onclose = endPress;
$("order-cancel").onclick = () => $("order-dialog").close();
$("order-save").onclick = saveOrder;
$("arrange").onclick = openOrder;

/* ---------- obrót i kadr ---------- */

const FULL = [0, 0, 1, 1];
const HANDLES = ["nw", "n", "ne", "e", "se", "s", "sw", "w"];
const cropBox = $("crop-box");
let editor = null; // {file, page, edits: {numer: {rotate, crop}}, image, width, height, view}

/** Obraca prostokąt (ułamki strony) o wielokrotność 90° w prawo. */
function turnRect([x0, y0, x1, y1], degrees) {
  let rect = [x0, y0, x1, y1];
  for (let i = 0; i < degrees; i += 90) rect = [1 - rect[3], rect[0], 1 - rect[1], rect[2]];
  return rect;
}

const pageEdit = () => editor.edits[editor.page] ?? { rotate: 0, crop: null };

function setPageEdit(rotate, view) {
  const crop = turnRect(view, (360 - rotate) % 360).map((v) => Math.min(1, Math.max(0, Math.round(v * 1e5) / 1e5)));
  const whole = crop[0] <= 0.002 && crop[1] <= 0.002 && crop[2] >= 0.998 && crop[3] >= 0.998;
  editor.edits[editor.page] = { rotate, crop: whole ? null : crop };
}

for (const side of HANDLES) {
  const handle = el("i");
  handle.dataset.side = side;
  handle.style.left = side.includes("w") ? "0" : side.includes("e") ? "100%" : "50%";
  handle.style.top = side.includes("n") ? "0" : side.includes("s") ? "100%" : "50%";
  handle.style.cursor = `${side}-resize`;
  cropBox.append(handle);
}

function openEditor() {
  const file = active();
  let page = file.page;
  if (form.per_sheet.value !== "1") {
    const { list, index } = sheets();
    page = list[index].find((item) => item.file === file)?.page ?? page;
  }
  editor = { file, page, edits: structuredClone(file.edits ?? {}) };
  $("edit-error").hidden = true;
  $("edit-save").disabled = false;
  $("edit-pager").hidden = $("edit-all").hidden = file.pages < 2;
  $("edit-dialog").showModal();
  loadEditorPage();
}

function loadEditorPage() {
  const { file, page } = editor;
  $("edit-page").textContent = `${page} z ${file.pages}`;
  $("edit-prev").disabled = page <= 1;
  $("edit-next").disabled = page >= file.pages;
  $("crop-page").hidden = true;
  $("crop-text").textContent = "Wczytuję stronę…";
  const image = new Image();
  editor.image = null;
  image.onload = () => {
    if (editor?.file !== file || editor.page !== page) return; // w międzyczasie zmieniono stronę
    editor.image = image;
    $("crop-text").textContent = "";
    drawEditor();
  };
  image.onerror = () => { if (editor?.page === page) $("crop-text").textContent = "Nie udało się wczytać strony."; };
  image.src = `/api/files/${file.id}/original/${page}?v=${file.version}`;
}

function drawEditor() {
  if (!editor?.image) return;
  const { image } = editor;
  const { rotate, crop } = pageEdit();
  const sideways = rotate % 180 !== 0;
  const [w, h] = sideways ? [image.height, image.width] : [image.width, image.height];
  const stage = $("crop-stage");
  const margin = 48; // miejsce na uchwyty przy krawędziach
  const fit = Math.min((stage.clientWidth - margin) / w, (stage.clientHeight - margin) / h);
  editor.width = w * fit;
  editor.height = h * fit;
  const canvas = $("crop-canvas");
  canvas.width = w;
  canvas.height = h;
  canvas.style.width = `${editor.width}px`;
  canvas.style.height = `${editor.height}px`;
  const context = canvas.getContext("2d");
  context.translate(w / 2, h / 2);
  context.rotate((rotate * Math.PI) / 180);
  context.drawImage(image, -image.width / 2, -image.height / 2);
  editor.view = turnRect(crop ?? FULL, rotate);
  $("crop-page").hidden = false;
  drawCrop();
}

function drawCrop() {
  const [x0, y0, x1, y1] = editor.view;
  Object.assign(cropBox.style, {
    left: `${x0 * 100}%`, top: `${y0 * 100}%`, width: `${(x1 - x0) * 100}%`, height: `${(y1 - y0) * 100}%`,
  });
  const { rotate, crop } = pageEdit();
  $("edit-reset").disabled = !rotate && !crop;
}

/** Zmienia kadr `start` o (dx, dy) w ułamkach strony: cały albo wskazane boki. */
function changeCrop(start, side, dx, dy) {
  let [x0, y0, x1, y1] = start;
  const minX = Math.min(x1 - x0, Math.max(0.03, 32 / editor.width));
  const minY = Math.min(y1 - y0, Math.max(0.03, 32 / editor.height));
  const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
  if (!side) {
    dx = clamp(dx, -x0, 1 - x1);
    dy = clamp(dy, -y0, 1 - y1);
    [x0, y0, x1, y1] = [x0 + dx, y0 + dy, x1 + dx, y1 + dy];
  }
  if (side.includes("w")) x0 = clamp(x0 + dx, 0, x1 - minX);
  if (side.includes("e")) x1 = clamp(x1 + dx, x0 + minX, 1);
  if (side.includes("n")) y0 = clamp(y0 + dy, 0, y1 - minY);
  if (side.includes("s")) y1 = clamp(y1 + dy, y0 + minY, 1);
  editor.view = [x0, y0, x1, y1];
  setPageEdit(pageEdit().rotate, editor.view);
  drawCrop();
}

function rotatePage(degrees) {
  if (!editor.image) return;
  const { rotate } = pageEdit();
  setPageEdit((rotate + degrees) % 360, turnRect(editor.view, degrees));
  drawEditor();
}

function turnEditor(step) {
  editor.page += step;
  loadEditorPage();
}

async function saveEdits() {
  const { file, edits } = editor;
  $("edit-save").disabled = true;
  try {
    const { file: saved } = await api(`/api/files/${file.id}/edits`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ edits, version: file.version }),
    });
    Object.assign(file, serverData(saved), { page: editor?.page ?? file.page });
    $("edit-dialog").close();
    renderFiles();
    refreshScans();
  } catch (error) {
    $("edit-error").textContent = error.message;
    $("edit-error").hidden = false;
    $("edit-save").disabled = false;
  }
}

let cropDrag = null;
cropBox.onpointerdown = (event) => {
  if (cropDrag || event.button !== 0) return;
  cropDrag = { id: event.pointerId, side: event.target.dataset.side ?? "", x: event.clientX, y: event.clientY, start: editor.view };
  cropBox.setPointerCapture(event.pointerId);
};
cropBox.onpointermove = (event) => {
  if (event.pointerId !== cropDrag?.id) return;
  changeCrop(cropDrag.start, cropDrag.side, (event.clientX - cropDrag.x) / editor.width, (event.clientY - cropDrag.y) / editor.height);
};
cropBox.onpointerup = cropBox.onpointercancel = (event) => { if (event.pointerId === cropDrag?.id) cropDrag = null; };
cropBox.onkeydown = (event) => {
  const move = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
  if (!move) return;
  event.preventDefault();
  // Shift zmienia rozmiar prawym dolnym rogiem.
  changeCrop(editor.view, event.shiftKey ? "se" : "", move[0] * 0.01, move[1] * 0.01);
};
$("edit").onclick = openEditor;
$("edit-prev").onclick = () => turnEditor(-1);
$("edit-next").onclick = () => turnEditor(1);
$("rotate-left").onclick = () => rotatePage(270);
$("rotate-right").onclick = () => rotatePage(90);
$("edit-reset").onclick = () => { delete editor.edits[editor.page]; drawEditor(); };
$("edit-all").onclick = () => {
  const edit = pageEdit();
  for (let page = 1; page <= editor.file.pages; page += 1) editor.edits[page] = structuredClone(edit);
  $("edit-all").textContent = "Ustawiono wszystkie";
  setTimeout(() => { $("edit-all").textContent = "Tak samo wszystkie strony"; }, 1500);
};
$("edit-cancel").onclick = () => $("edit-dialog").close();
$("edit-save").onclick = saveEdits;
$("edit-dialog").onclose = () => { editor = null; cropDrag = null; };
addEventListener("resize", drawEditor);

/* ---------- ustawienia i podgląd ---------- */

function layout() {
  const size = form.size.value;
  return {
    scale: size === "custom" ? $("scale").value : size,
    orientation: form.orientation.value,
    per_sheet: form.per_sheet.value,
  };
}

/** Numery stron z pola „1-3, 5”. Przy niepełnym wpisie pokazujemy cały dokument. */
function chosenPages(file) {
  const all = Array.from({ length: file.pages }, (_, i) => i + 1);
  const text = $("pages-field").hidden ? "" : form.pages.value.trim();
  if (!text) return all;
  const chosen = new Set();
  for (const part of text.split(",")) {
    const match = /^\s*(\d+)\s*(?:[-–]\s*(\d+)\s*)?$/.exec(part);
    const first = Number(match?.[1]);
    const last = Number(match?.[2] ?? first);
    if (!match || first < 1 || last < first || last > file.pages) return all;
    for (let page = first; page <= last; page += 1) chosen.add(page);
  }
  return all.filter((page) => chosen.has(page));
}

/** Kartki z kilkoma stronami. Pliki trafiają na nie jeden po drugim. */
function sheets() {
  const size = Number(form.per_sheet.value);
  const items = files.filter((f) => f.state === "ready").flatMap((file) => chosenPages(file).map((page) => ({ file, page })));
  const list = [];
  for (let i = 0; i < items.length; i += size) list.push(items.slice(i, i + size));
  const here = (item) => item.file.key === activeKey;
  const exact = list.findIndex((sheet) => sheet.some((item) => here(item) && item.page >= active().page));
  return { list, index: Math.max(0, exact < 0 ? list.findIndex((sheet) => sheet.some(here)) : exact) };
}

function renderPreview() {
  const file = active();
  const stage = $("stage");
  const sheet = $("sheet");
  const text = $("stage-text");
  stage.classList.toggle("gray", form.color.value === "gray");
  const shared = form.per_sheet.value !== "1";
  $("size-field").hidden = shared; // na wspólnej kartce strony zawsze wypełniają swoje miejsce
  $("scale-field").hidden = shared || form.size.value !== "custom";
  $("duplex-field").hidden = files.some((f) => f.state === "ready") && sheets().list.length < 2;
  $("duplex-hint").hidden = !form.duplex.value;
  $("pager").hidden = !(file?.pages > 1);
  $("file-actions").hidden = file?.state !== "ready";
  $("scan-more").hidden = $("rename").hidden = !file?.scan;
  $("arrange").hidden = !(file?.scan && file.pages > 1);
  if (file?.id) $("download").href = `/api/files/${file.id}/pdf`;
  if (!file) return;

  if (file.state !== "ready") {
    sheet.hidden = true;
    sheet.removeAttribute("src");
    stage.classList.remove("loading");
    text.textContent = file.state === "loading" ? "Przygotowuję plik…" : file.error;
    return;
  }
  let url;
  if (shared) {
    const { list, index } = sheets();
    const items = list[index];
    $("pager").hidden = list.length < 2;
    $("page-label").textContent = `Kartka ${index + 1} z ${list.length}`;
    $("prev").disabled = index === 0;
    $("next").disabled = index === list.length - 1;
    url = `/api/sheet?${new URLSearchParams({
      per_sheet: form.per_sheet.value, orientation: form.orientation.value,
      items: items.map((item) => `${item.file.id}:${item.page}`).join(), v: items.map((item) => item.file.version).join(),
    })}`;
  } else {
    $("page-label").textContent = `${file.page} z ${file.pages}`;
    $("prev").disabled = file.page <= 1;
    $("next").disabled = file.page >= file.pages;
    if (!$("scale").checkValidity()) return;
    url = `/api/files/${file.id}/preview/${file.page}?${new URLSearchParams({ ...layout(), v: file.version })}`;
  }
  if (sheet.getAttribute("src") === url) return;
  text.textContent = sheet.hidden ? "Wczytuję podgląd…" : "";
  stage.classList.add("loading");
  sheet.alt = `Podgląd: ${file.name}, strona ${file.page}`;
  sheet.src = url;
}

$("sheet").onload = () => {
  $("sheet").hidden = false;
  $("stage-text").textContent = "";
  $("stage").classList.remove("loading");
};
$("sheet").onerror = () => {
  if (!$("sheet").getAttribute("src")) return;
  $("sheet").hidden = true;
  $("stage").classList.remove("loading");
  $("stage-text").textContent = "Nie udało się wczytać podglądu.";
};

function turn(step) {
  const file = active();
  if (!file?.pages) return;
  if (form.per_sheet.value !== "1") {
    const { list, index } = sheets();
    const first = list[index + step]?.[0];
    if (!first) return;
    first.file.page = first.page;
    activeKey = first.file.key;
    renderFiles();
    return;
  }
  file.page = Math.min(file.pages, Math.max(1, file.page + step));
  renderPreview();
}

function renderPrintButton() {
  const ready = files.filter((f) => f.state === "ready").length;
  const loading = files.some((f) => f.state === "loading");
  const button = $("print");
  button.disabled = printing || loading || !ready;
  if (printing) button.textContent = "Wysyłam…";
  else if (loading) button.textContent = "Przygotowuję…";
  else button.textContent = ready > 1 ? `Drukuj ${ready} ${plural(ready, "plik", "pliki", "plików")}` : "Drukuj";
}

const SAVED = ["color", "quality"];
function restoreSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem("webprint") || "{}");
    for (const name of SAVED) {
      const known = [...form.querySelectorAll(`[name=${name}] option, input[name=${name}]`)].some((o) => o.value === saved[name]);
      if (known) form[name].value = saved[name]; // zapisana opcja mogła zniknąć z interfejsu
    }
  } catch { /* brak dostępu do pamięci przeglądarki: zostają domyślne */ }
}
function saveSettings() {
  try {
    localStorage.setItem("webprint", JSON.stringify(Object.fromEntries(SAVED.map((n) => [n, form[n].value]))));
  } catch { /* jw. */ }
}

/* ---------- drukowanie ---------- */

form.onsubmit = async (event) => {
  event.preventDefault();
  if (printing) return;
  const queue = files.filter((f) => f.state === "ready");
  if (!queue.length) return;
  const settings = { ...layout(), copies: form.copies.value, color: form.color.value, quality: form.quality.value };
  settings.duplex = !$("duplex-field").hidden && form.duplex.value === "1";
  if (!$("pages-field").hidden) settings.pages = form.pages.value;

  printing = true;
  notify("");
  renderFiles();
  const errors = [];
  let sent = 0;
  let backOf = null; // zadanie, które czeka na drugą stronę
  // Kilka stron na kartce albo druk dwustronny: wszystkie pliki idą razem, żeby mogły dzielić kartki.
  const batches = settings.per_sheet === "1" && !settings.duplex ? queue.map((file) => [file]) : [queue];
  for (const batch of batches) {
    try {
      const result = await api("/api/print", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...settings, ids: batch.map((file) => file.id) }),
      });
      if (result.back) backOf = result.job;
      sent += batch.length;
      files = files.filter((f) => !batch.includes(f)); // zostają tylko pliki, których nie wysłano
    } catch (error) {
      errors.push(batches.length > 1 ? `${batch[0].name}: ${error.message}` : error.message);
    }
  }
  printing = false;
  if (!active()) activeKey = files[0]?.key ?? null;
  if (!files.length) { form.copies.value = 1; form.pages.value = ""; form.per_sheet.value = "1"; form.duplex.value = ""; }
  renderFiles();
  if (errors.length) notify(errors.join("\n"));
  else notify(sent > 1 ? `Wysłano do drukarki: ${sent} ${plural(sent, "plik", "pliki", "plików")}.` : "Wysłano do drukarki.", true);
  if (backOf) openDuplex(backOf);
  refresh();
};

/* ---------- druga strona kartek ---------- */

let duplexJob = null;

function openDuplex(job) {
  duplexJob = job;
  $("duplex-error").hidden = true;
  renderDuplex("waiting");
  $("duplex-dialog").showModal();
  watchDuplex(job);
}

function renderDuplex(state) {
  $("duplex-print").disabled = state !== "ready";
  $("duplex-state").textContent = {
    waiting: "Drukuję pierwszą stronę…", ready: "Pierwsza strona gotowa. Gdy przełożysz kartki, drukuj dalej.",
  }[state] ?? "Drugiej strony nie da się już wydrukować. Wydrukuj dokument od nowa.";
}

/** Pilnuje, żeby druga strona nie ruszyła przed końcem pierwszej. */
async function watchDuplex(job) {
  while (duplexJob === job) {
    try {
      const entry = (await api("/api/history")).find((e) => e.job === job);
      if (duplexJob !== job) return;
      renderDuplex(entry?.back);
      if (entry?.back !== "waiting") return;
    } catch { /* chwilowy brak połączenia: próbujemy dalej */ }
    await new Promise((resolve) => setTimeout(resolve, 2000));
  }
}

$("duplex-print").onclick = async () => {
  $("duplex-print").disabled = true;
  $("duplex-error").hidden = true;
  try {
    await api(`/api/jobs/${encodeURIComponent(duplexJob)}/back`, { method: "POST" });
    $("duplex-dialog").close();
    notify("Druga strona wysłana do drukarki.", true);
  } catch (error) {
    $("duplex-error").textContent = error.message;
    $("duplex-error").hidden = false;
    if (duplexJob) watchDuplex(duplexJob);
  }
  refreshHistory();
};
$("duplex-later").onclick = () => $("duplex-dialog").close();
$("duplex-dialog").onclose = () => { duplexJob = null; };

/* ---------- drukarka i historia ---------- */

async function refreshStatus() {
  let printer;
  try {
    ({ printer } = await api("/api/status"));
  } catch (error) {
    printer = { level: "error", message: error.message, supplies: [] };
  }
  $("printer").dataset.level = printer.level;
  $("printer-text").textContent = printer.message;
  $("inks").replaceChildren(...printer.supplies.map((ink) => {
    const item = el("li", ink.level <= 10 ? "low" : "");
    item.title = `${ink.name}: ${ink.level}%`;
    const tank = el("span", "tank");
    const fill = el("i");
    fill.style.height = `${ink.level}%`;
    fill.style.background = ink.color;
    tank.append(fill);
    item.append(tank, el("span", "visually-hidden", ink.name), `${ink.level}%`);
    return item;
  }));
}

const timeFormat = new Intl.DateTimeFormat("pl", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
let historyJson = "";
let hasActiveJobs = false;

async function refreshHistory() {
  let entries;
  try {
    entries = await api("/api/history");
  } catch {
    return; // brak połączenia pokazuje już stan drukarki
  }
  hasActiveJobs = entries.some((e) => e.status === "active");
  const json = JSON.stringify(entries);
  if (json === historyJson) return; // bez zmian: nie gubimy fokusu na przyciskach
  historyJson = json;
  if (!entries.length) {
    $("history").replaceChildren(el("li", "empty", "Nic jeszcze nie wydrukowano."));
    return;
  }
  $("history").replaceChildren(...entries.map((entry) => {
    const item = el("li");
    const what = el("div", "what");
    const title = el("div", "title", entry.name);
    title.title = entry.name;
    const meta = el("div", "meta", timeFormat.format(new Date(entry.time)));
    const status = entry.back === "ready" && entry.status === "done" ? "Czeka na drugą stronę" : STATUS_TEXT[entry.status];
    if (status) meta.append(" · ", el("span", entry.status, status));
    what.append(title, meta);
    item.append(what);
    if (entry.status === "active") {
      const cancel = el("button", "", "Anuluj");
      cancel.type = "button";
      cancel.setAttribute("aria-label", `Anuluj ${entry.name}`);
      cancel.onclick = async () => {
        cancel.disabled = true;
        try {
          await api(`/api/jobs/${encodeURIComponent(entry.active_job)}/cancel`, { method: "POST" });
        } catch (error) {
          cancel.disabled = false;
          notify(error.message);
        }
        refreshHistory();
      };
      item.append(cancel);
    } else if (entry.back === "ready") {
      const next = el("button", "next", "Druga strona");
      next.type = "button";
      next.setAttribute("aria-label", `Drukuj drugą stronę ${entry.name}`);
      next.onclick = () => openDuplex(entry.job);
      item.append(next);
    } else if (entry.available) {
      const again = el("button", "", "Ponownie");
      again.type = "button";
      again.setAttribute("aria-label", `Drukuj ponownie ${entry.name}`);
      again.onclick = async () => { for (const id of entry.file_ids) await reopen(id); };
      item.append(again);
    }
    return item;
  }));
}

const refresh = () => Promise.all([refreshStatus(), refreshHistory(), refreshScans()]);

async function poll() {
  if (!document.hidden) await refresh();
  setTimeout(poll, hasActiveJobs ? 3000 : 15000);
}

/* ---------- zdarzenia ---------- */

$("home").onclick = (event) => {
  if (event.ctrlKey || event.metaKey || event.shiftKey) return; // nowa karta działa jak zwykle
  event.preventDefault();
  goHome();
};
$("resume").onclick = () => { home = false; renderFiles(); };
$("drop").onclick = () => $("picker").click();
$("picker").onchange = (event) => { addFiles(event.target.files); event.target.value = ""; };
$("scan-form").onsubmit = (event) => { event.preventDefault(); scan(); };
$("dialog-cancel").onclick = () => $("dialog").close();
$("dialog").onpointerdown = (event) => { if (event.target === $("dialog")) $("dialog").close(); };
$("rename").onclick = renameScan;
$("scan-more").onclick = () => scan(active());
$("prev").onclick = () => turn(-1);
$("next").onclick = () => turn(1);

let settingsTimer;
form.oninput = () => {
  clearTimeout(settingsTimer);
  settingsTimer = setTimeout(() => { saveSettings(); renderPreview(); }, 200);
};
for (const button of document.querySelectorAll("[data-step]")) {
  button.onclick = () => {
    const value = (parseInt(form.copies.value, 10) || 1) + Number(button.dataset.step);
    form.copies.value = Math.min(99, Math.max(1, value));
  };
}

let dragDepth = 0;
const hasFiles = (event) => event.dataTransfer?.types.includes("Files");
addEventListener("dragenter", (e) => { if (hasFiles(e)) { dragDepth += 1; document.body.classList.add("dragging"); } });
addEventListener("dragleave", (e) => { if (hasFiles(e) && --dragDepth <= 0) { dragDepth = 0; document.body.classList.remove("dragging"); } });
addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
addEventListener("drop", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  dragDepth = 0;
  document.body.classList.remove("dragging");
  if (!printing) addFiles(e.dataTransfer.files);
});
addEventListener("paste", (e) => { if (!printing && e.clipboardData?.files.length) addFiles(e.clipboardData.files); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });

restoreSettings();
poll();
