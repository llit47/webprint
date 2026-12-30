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
      Object.assign(file, { state: "ready", id: saved.id, pages: saved.pages, scan: saved.scan, version: saved.version });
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
    const entry = { key: nextKey++, name: file.name, state: "ready", id, pages: file.pages, scan: file.scan, version: file.version, page: 1 };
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
  $("scan").disabled = $("scan-more").disabled = $("arrange").disabled = scanning || printing;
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
      entry = { key: nextKey++, name: saved.name, state: "ready", id: saved.id, scan: true };
      files.push(entry);
    }
    entry.version = saved.version;
    entry.pages = entry.page = saved.pages; // od razu pokazujemy nową stronę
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
    Object.assign(orderFile, { pages: saved.pages, version: saved.version, page: 1 });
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

/* ---------- ustawienia i podgląd ---------- */

function layout() {
  const size = form.size.value;
  return {
    scale: size === "custom" ? $("scale").value : size,
    orientation: form.orientation.value,
  };
}

function renderPreview() {
  const file = active();
  const stage = $("stage");
  const sheet = $("sheet");
  const text = $("stage-text");
  stage.classList.toggle("gray", form.color.value === "gray");
  $("scale-field").hidden = form.size.value !== "custom";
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
  $("page-label").textContent = `${file.page} z ${file.pages}`;
  $("prev").disabled = file.page <= 1;
  $("next").disabled = file.page >= file.pages;
  if (!$("scale").checkValidity()) return;

  const url = `/api/files/${file.id}/preview/${file.page}?${new URLSearchParams({ ...layout(), v: file.version })}`;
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
  if (!$("pages-field").hidden) settings.pages = form.pages.value;

  printing = true;
  notify("");
  renderFiles();
  const errors = [];
  let sent = 0;
  for (const file of queue) {
    try {
      await api("/api/print", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...settings, id: file.id }),
      });
      sent += 1;
      files = files.filter((f) => f !== file); // zostają tylko pliki, których nie wysłano
    } catch (error) {
      errors.push(queue.length > 1 ? `${file.name}: ${error.message}` : error.message);
    }
  }
  printing = false;
  if (!active()) activeKey = files[0]?.key ?? null;
  if (!files.length) { form.copies.value = 1; form.pages.value = ""; }
  renderFiles();
  if (errors.length) notify(errors.join("\n"));
  else notify(sent > 1 ? `Wysłano do drukarki: ${sent} ${plural(sent, "plik", "pliki", "plików")}.` : "Wysłano do drukarki.", true);
  refresh();
};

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
    if (STATUS_TEXT[entry.status]) meta.append(" · ", el("span", entry.status, STATUS_TEXT[entry.status]));
    what.append(title, meta);
    item.append(what);
    if (entry.status === "active") {
      const cancel = el("button", "", "Anuluj");
      cancel.type = "button";
      cancel.setAttribute("aria-label", `Anuluj ${entry.name}`);
      cancel.onclick = async () => {
        cancel.disabled = true;
        try {
          await api(`/api/jobs/${encodeURIComponent(entry.job)}/cancel`, { method: "POST" });
        } catch (error) {
          cancel.disabled = false;
          notify(error.message);
        }
        refreshHistory();
      };
      item.append(cancel);
    } else if (entry.available) {
      const again = el("button", "", "Ponownie");
      again.type = "button";
      again.setAttribute("aria-label", `Drukuj ponownie ${entry.name}`);
      again.onclick = () => reopen(entry.file_id);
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
