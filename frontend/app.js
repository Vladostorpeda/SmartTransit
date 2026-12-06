/* SmartTransit — клиентская часть (без сборки, чистый JavaScript). */
"use strict";

const REFRESH_MS = 15000;          // обновление положения транспорта (требование: не реже 30 с)
const ALMATY = [43.245, 76.925];
const state = { token: null, role: null, user: null, timers: [], maps: {}, layers: {}, chart: null,
                routes: [], stops: [], selectedStop: null, adminTab: "buses", adminData: [], editId: null };

// ---------- утилиты ----------
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const loadColor = (l) => (l >= 0.85 ? "#dc2626" : l >= 0.6 ? "#f59e0b" : "#16a34a");
const DAY = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"];
const STATUS_RU = { on_line: "На линии", reserve: "Резерв", maintenance: "Тех. обслуживание" };

const fmtMin = (x) => (x == null ? "–" : Number(x).toFixed(1));

function toast(msg, isError = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isError ? " error" : "");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.add("hidden"), 3500);
}

function modal(html) {
  $("#modal-body").innerHTML = html;
  $("#modal").classList.remove("hidden");
}
$("#modal-ok").onclick = () => $("#modal").classList.add("hidden");

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json" };
  if (state.token) headers.Authorization = "Bearer " + state.token;
  let res;
  try {
    res = await fetch(path, { ...opts, headers, body: opts.body ? JSON.stringify(opts.body) : undefined });
  } catch (e) {
    throw new Error("Сервер недоступен. Проверьте, что SmartTransit запущен.");
  }
  if (res.status === 401 && state.token) { logout(); throw new Error("Сессия истекла, войдите снова"); }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const extra = data.errors ? ": " + data.errors.map((e) => `${e.field} — ${e.message}`).join("; ") : "";
    throw new Error((data.detail || "Ошибка запроса") + extra);
  }
  return data;
}

function every(fn, ms = REFRESH_MS) {
  const run = () => Promise.resolve().then(fn).catch((e) => console.warn(e));
  run();
  state.timers.push(setInterval(run, ms));
}

function makeMap(id) {
  if (state.maps[id]) { setTimeout(() => state.maps[id].invalidateSize(), 50); return state.maps[id]; }
  if (typeof L === "undefined") {
    $("#" + id).innerHTML = '<p class="muted" style="padding:20px">Карта недоступна без интернета (Leaflet не загрузился). Остальные функции работают.</p>';
    return null;
  }
  const m = L.map(id, { zoomControl: true }).setView(ALMATY, 12);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 18, attribution: "© OpenStreetMap",
  }).addTo(m);
  state.maps[id] = m;
  state.layers[id] = { routes: L.layerGroup().addTo(m), stops: L.layerGroup().addTo(m), buses: L.layerGroup().addTo(m) };
  return m;
}

function drawNetwork(id, onStopClick) {
  const m = makeMap(id);
  if (!m) return;
  const lay = state.layers[id];
  lay.routes.clearLayers();
  lay.stops.clearLayers();
  state.routes.forEach((r) => {
    // линия по улицам (path); если её нет — прямые между остановками
    const line = r.path && r.path.length > 1 ? r.path : r.stops.map((s) => [s.lat, s.lon]);
    L.polyline(line, { color: r.color, weight: 4, opacity: 0.55 })
      .bindTooltip(`№${esc(r.number)} ${esc(r.name)}`).addTo(lay.routes);
  });
  state.stops.forEach((s) => {
    const mk = L.circleMarker([s.lat, s.lon], { radius: 5, color: "#0f172a", weight: 1, fillColor: "#fff", fillOpacity: 1 })
      .bindTooltip(esc(s.name)).addTo(lay.stops);
    if (onStopClick) mk.on("click", () => onStopClick(s));
  });
}

async function drawBuses(id) {
  const m = state.maps[id];
  if (!m) return [];
  const buses = await api("/api/vehicles");
  const lay = state.layers[id].buses;
  lay.clearLayers();
  buses.forEach((b) => {
    const color = id === "d-map" ? loadColor(b.load) : b.color;
    L.marker([b.lat, b.lon], {
      icon: L.divIcon({ className: "", html: `<div class="bus-marker" style="background:${color}"></div>`, iconSize: [14, 14] }),
    }).bindTooltip(`№${esc(b.number)} · ${esc(b.plate)}<br>загрузка ${Math.round(b.load * 100)}% · задержка ${b.delay_min} мин`).addTo(lay);
  });
  return buses;
}

// ---------- вход ----------
let pickedRole = "passenger";
$$("#role-picker button").forEach((b) => (b.onclick = () => {
  $$("#role-picker button").forEach((x) => x.classList.remove("active"));
  b.classList.add("active");
  pickedRole = b.dataset.role;
  $("#login-user").value = pickedRole;
  $("#login-pass").value = pickedRole;
}));

$("#login-form").onsubmit = async (e) => {
  e.preventDefault();
  $("#login-error").textContent = "";
  try {
    const r = await api("/api/auth/login", { method: "POST", body: {
      username: $("#login-user").value.trim(), password: $("#login-pass").value, role: pickedRole } });
    Object.assign(state, { token: r.token, role: r.role, user: r.full_name || r.username });
    try { sessionStorage.setItem("st_session", JSON.stringify({ token: r.token, role: r.role, user: state.user })); } catch (_) {}
    enter();
  } catch (err) {
    $("#login-error").textContent = err.message;
  }
};

function logout() {
  state.timers.forEach(clearInterval);
  state.timers = [];
  state.token = null;
  try { sessionStorage.removeItem("st_session"); } catch (_) {}
  $$(".view").forEach((v) => v.classList.add("hidden"));
  $("#login-view").classList.remove("hidden");
}
$$("[data-logout]").forEach((b) => (b.onclick = logout));

async function enter() {
  $$(".view").forEach((v) => v.classList.add("hidden"));
  $$("[data-user]").forEach((el) => (el.textContent = state.user));
  try {
    [state.routes, state.stops] = await Promise.all([api("/api/routes"), api("/api/stops")]);
  } catch (e) { toast(e.message, true); }
  if (state.role === "passenger") return initPassenger();
  if (state.role === "dispatcher") return initDispatcher();
  return initAdmin();
}

// ---------- пассажир ----------
function initPassenger() {
  $("#passenger-view").classList.remove("hidden");
  $("#stop-list").innerHTML = state.stops.map((s) => `<option value="${esc(s.name)}">`).join("");
  drawNetwork("p-map", selectStop);
  every(() => drawBuses("p-map"));
  every(loadPassengerNotifications);
  every(async () => { if (state.selectedStop) await loadArrivals(); });
  $("#p-routes").innerHTML = state.routes.map((r) => `<li><span class="badge" style="background:${esc(r.color)}">${esc(r.number)}</span>
    <div><b>${esc(r.name)}</b><br><small class="muted">${r.stops.map((s) => esc(s.name)).join(" → ")}</small></div></li>`).join("");
}

$("#stop-search").onchange = (e) => {
  const s = state.stops.find((x) => x.name.toLowerCase() === e.target.value.toLowerCase())
    || state.stops.find((x) => x.name.toLowerCase().includes(e.target.value.toLowerCase()));
  if (s) selectStop(s); else toast("Остановка не найдена", true);
};

function selectStop(s) {
  state.selectedStop = s;
  $("#p-stop-title").textContent = "Ближайшие автобусы — " + s.name;
  $("#arrivals-hint").hidden = false;
  state.maps["p-map"]?.setView([s.lat, s.lon], 14);
  loadArrivals().catch((e) => toast(e.message, true));
}

async function loadArrivals() {
  const list = await api(`/api/stops/${state.selectedStop.id}/arrivals`);
  $("#arrivals").innerHTML = list.length ? list.map((a) => `<li>
      <span class="badge" style="background:${esc(a.color)}">${esc(a.number)}</span>
      <div class="info"><b>→ ${esc(a.towards)}</b><br><small class="muted">${a.stops_away} ост. · ${esc(a.plate)}</small></div>
      <div style="text-align:right"><div class="eta">${Math.round(a.eta_min)} мин</div>
      <span class="status ${a.status}">${a.status === "on_time" ? "По расписанию" : "Задержка " + Math.round(a.delay_min) + " мин"}</span></div>
    </li>`).join("") : '<li class="muted">Сейчас нет автобусов, идущих к этой остановке</li>';
}

async function loadPassengerNotifications() {
  const items = await api("/api/notifications");
  const warn = items.find((n) => n.level === "warning");
  const a = $("#p-alert");
  if (warn) { a.textContent = "⚠️ " + warn.text; a.classList.remove("hidden"); } else a.classList.add("hidden");
  $("#p-notifs").innerHTML = items.map(notifLi).join("") || '<li class="muted">Уведомлений нет</li>';
}

$$("[data-ptab]").forEach((b) => (b.onclick = () => {
  $$("[data-ptab]").forEach((x) => x.classList.remove("active"));
  b.classList.add("active");
  $$(".p-tab").forEach((t) => t.classList.add("hidden"));
  $("#" + b.dataset.ptab).classList.remove("hidden");
  if (b.dataset.ptab === "p-map-tab") state.maps["p-map"]?.invalidateSize();
}));

const notifLi = (n) => `<li class="${esc(n.level)}">${esc(n.text)}<small>${esc(n.created_at)}</small></li>`;

// ---------- диспетчер ----------
function initDispatcher() {
  $("#dispatcher-view").classList.remove("hidden");
  drawNetwork("d-map");
  every(refreshDispatcher);
  $("#ai-route").innerHTML = state.routes.map((r) => `<option value="${r.id}">№${esc(r.number)} ${esc(r.name)}</option>`).join("");
  const now = new Date().getHours();
  $("#ai-hour").innerHTML = Array.from({ length: 18 }, (_, i) => i + 6)
    .map((h) => `<option value="${h}" ${h === Math.min(Math.max(now, 6), 23) ? "selected" : ""}>${String(h).padStart(2, "0")}:00</option>`).join("");
  api("/api/recommendations/generate", { method: "POST" }).then(loadRecs).catch(() => {});
}

async function refreshDispatcher() {
  try {
    const [s] = await Promise.all([api("/api/dispatcher/summary"), drawBuses("d-map")]);
    $("#s-online").textContent = s.buses_on_line;
    $("#s-ontime").textContent = s.on_time;
    $("#s-delayed").textContent = s.delayed;
    $("#s-weather").textContent = `${s.weather.temp > 0 ? "+" : ""}${s.weather.temp}° ${["☀️", "🌧️", "❄️"][s.weather.precip]}`;
    $("#d-clock").textContent = "Алматы, " + s.time.replace("T", " ").slice(0, 16);
    $("#routes-table tbody").innerHTML = s.routes.map((r) => `<tr>
      <td><span class="badge" style="background:${esc(r.color)}">${esc(r.number)}</span></td><td>${esc(r.name)}</td>
      <td>${r.buses}</td><td>${fmtMin(r.interval_min)}</td><td>${fmtMin(r.avg_delay_min)}</td>
      <td><div class="load-bar"><i style="width:${Math.min(100, r.load * 100)}%;background:${loadColor(r.load)}"></i></div>${Math.round(r.load * 100)}%</td></tr>`).join("");
    const n = await api("/api/notifications");
    $("#d-notifs-short").innerHTML = n.slice(0, 5).map(notifLi).join("");
    $("#d-notifs").innerHTML = n.map(notifLi).join("") || '<li class="muted">Уведомлений нет</li>';
    await loadRecs();
  } catch (e) { toast(e.message, true); }
}

function recLi(r, wide = false) {
  return `<li class="${esc(r.priority)}" data-id="${r.id}"><div>
      <div class="title">${{ high: "🔴", medium: "🟡", low: "🟢" }[r.priority] || ""} ${esc(r.title)}</div>
      <div class="expl">${esc(r.explanation)}</div></div>
      <div class="actions"><button class="btn small primary" data-accept="${r.id}">Принять</button>
      <button class="btn small" data-reject="${r.id}">Отклонить</button></div></li>`;
}

async function loadRecs() {
  const recs = await api("/api/recommendations?status=pending");
  const empty = '<li class="muted">Активных рекомендаций нет — сеть работает штатно</li>';
  $("#d-recs-short").innerHTML = recs.slice(0, 4).map((r) => recLi(r)).join("") || empty;
  $("#d-recs").innerHTML = recs.map((r) => recLi(r, true)).join("") || empty;
}

document.addEventListener("click", async (e) => {
  const acc = e.target.closest("[data-accept]"), rej = e.target.closest("[data-reject]");
  if (!acc && !rej) return;
  const id = (acc || rej).dataset.accept || (acc || rej).dataset.reject;
  try {
    const r = await api(`/api/recommendations/${id}/${acc ? "accept" : "reject"}`, { method: "POST" });
    if (acc) modal(`<div class="ok-icon">✅</div><h3 style="justify-content:center">Рекомендация отправлена в выполнение</h3><p>${esc(r.message)}</p><p class="muted">Статус можно отслеживать в уведомлениях.</p>`);
    else toast(r.message);
    refreshDispatcher();
    if (!$("#d-ai-tab").classList.contains("hidden")) runForecast();
  } catch (err) { toast(err.message, true); }
});

$("#gen-now").onclick = async () => {
  try { const r = await api("/api/recommendations/generate", { method: "POST" }); toast(`Новых рекомендаций: ${r.created}`); loadRecs(); }
  catch (e) { toast(e.message, true); }
};

$("#ai-gen").onclick = async () => {
  const q = new URLSearchParams({ start_hour: $("#ai-hour").value });
  if ($("#ai-day").value !== "") q.set("weekday", $("#ai-day").value);
  try { const r = await api("/api/recommendations/generate?" + q, { method: "POST" }); toast(`Новых рекомендаций: ${r.created}`); loadRecs(); }
  catch (e) { toast(e.message, true); }
};

async function runForecast() {
  const q = new URLSearchParams({ start_hour: $("#ai-hour").value, hours: 8 });
  if ($("#ai-day").value !== "") q.set("weekday", $("#ai-day").value);
  try {
    const f = await api(`/api/routes/${$("#ai-route").value}/forecast?` + q);
    const labels = f.points.map((p) => String(p.hour).padStart(2, "0") + ":00");
    const cap = f.points.map(() => f.capacity_per_hour);
    if (typeof Chart !== "undefined") {
      state.chart?.destroy();
      state.chart = new Chart($("#ai-chart"), {
        type: "line",
        data: { labels, datasets: [
          { label: "Неделю назад (факт)", data: f.points.map((p) => p.week_ago), borderColor: "#64748b", tension: 0.3 },
          { label: "Прогноз ИИ", data: f.points.map((p) => p.forecast), borderColor: "#2563eb", borderDash: [6, 4], tension: 0.3 },
          { label: "Провозная способность", data: cap, borderColor: "#dc2626", pointRadius: 0, borderWidth: 1 },
        ] },
        options: { plugins: { title: { display: true, text: `Пассажиропоток маршрута №${f.number}, пасс./час` } },
                   scales: { y: { beginAtZero: true } } },
      });
    }
    const peak = f.points.reduce((a, b) => (b.forecast > a.forecast ? b : a));
    $("#ai-info").innerHTML = `<div class="muted">Пик за период</div><div class="big">${peak.forecast} пасс./ч</div>
      <div class="muted">в ${String(peak.hour).padStart(2, "0")}:00 · загрузка</div>
      <div class="load-bar"><i style="width:${Math.min(100, peak.load * 100)}%;background:${loadColor(peak.load)}"></i></div>
      <b>${Math.round(peak.load * 100)}%</b>
      <p class="muted">Автобусов на линии: ${f.buses_on_line}<br>Интервал: ${fmtMin(f.interval_min)} мин<br>Провозная способность: ${f.capacity_per_hour} пасс./ч</p>
      <p>${peak.load > 1 ? "🔴 Рекомендуется выпустить дополнительный автобус" : peak.load > 0.85 ? "🟡 Рекомендуется сократить интервал" : "🟢 Резерв провозной способности достаточен"}</p>`;
  } catch (e) { toast(e.message, true); }
}
$("#ai-run").onclick = runForecast;

async function loadMetrics() {
  try {
    const m = await api("/api/model/metrics");
    const block = (b) => `<h4>${esc(b.task)} — выбрана модель <b>${esc(b.selected)}</b></h4><table class="table"><tr><th>Модель</th><th>MAE</th><th>RMSE</th><th>MAPE, %</th><th>CV MAE (±σ)</th></tr>
      ${Object.entries(b.models).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${v.MAE}</td><td>${v.RMSE}</td><td>${v.MAPE}</td><td>${v.cv_MAE_mean ?? "–"} ${v.cv_MAE_std != null ? "± " + v.cv_MAE_std : ""}</td></tr>`).join("")}</table>`;
    $("#metrics").innerHTML = block(m.eta) + block(m.flow) + `<p class="muted">Обучено: ${esc(m.trained_at)}</p>`;
  } catch (e) { $("#metrics").textContent = e.message; }
}

$$("[data-dtab]").forEach((b) => (b.onclick = () => {
  $$("[data-dtab]").forEach((x) => x.classList.remove("active"));
  b.classList.add("active");
  $$(".d-tab").forEach((t) => t.classList.add("hidden"));
  $("#" + b.dataset.dtab).classList.remove("hidden");
  if (b.dataset.dtab === "d-map-tab") state.maps["d-map"]?.invalidateSize();
  if (b.dataset.dtab === "d-ai-tab") { runForecast(); loadMetrics(); }
}));

// ---------- администратор ----------
const ADMIN = {
  buses: {
    title: "Автобус", list: () => api("/api/admin/buses"), url: "/api/admin/buses",
    cols: ["Госномер", "Вместимость", "Статус", "Маршрут", "Обновлён"],
    row: (b) => [esc(b.plate), b.capacity, `<span class="pill ${b.status}">${STATUS_RU[b.status]}</span>`, b.route_number ? "№" + esc(b.route_number) : "–", esc(b.updated_at || "")],
    form: (b = {}) => `<label>Госномер<input name="plate" required value="${esc(b.plate || "")}"></label>
      <label>Вместимость<input name="capacity" type="number" min="10" max="300" value="${b.capacity || 85}"></label>
      <label>Статус<select name="status">${Object.entries(STATUS_RU).map(([k, v]) => `<option value="${k}" ${(b.status || "reserve") === k ? "selected" : ""}>${v}</option>`).join("")}</select></label>
      <label>Маршрут<select name="route_id" aria-describedby="bus-route-hint"><option value="">— не назначен —</option>${state.routes.map((r) => `<option value="${esc(r.id)}" ${b.route_id === r.id ? "selected" : ""}>№${esc(r.number)} ${esc(r.name)}</option>`).join("")}</select><small id="bus-route-hint" class="form-hint" hidden>Для автобуса на линии нужно указать маршрут</small></label>`,
    read: (f) => ({ plate: f.plate.value.trim(), capacity: +f.capacity.value, status: f.status.value, route_id: f.route_id.value ? +f.route_id.value : null }),
  },
  routes: {
    title: "Маршрут", list: () => api("/api/routes"), url: "/api/admin/routes",
    cols: ["№", "Название", "Остановок", "Автобусов", "Спрос в пик"],
    row: (r) => [`<span class="badge" style="background:${esc(r.color)}">${esc(r.number)}</span>`, esc(r.name), r.stops.length, r.buses_on_line, r.base_demand],
    form: (r = {}) => `<label>Номер<input name="number" required value="${esc(r.number || "")}"></label>
      <label>Название<input name="name" required value="${esc(r.name || "")}"></label>
      <label>Спрос в пик, пасс./ч<input name="base_demand" type="number" min="0" value="${r.base_demand ?? 400}"></label>
      <label>Цвет<input name="color" type="color" value="${esc(r.color || "#2563eb")}"></label>
      <label>Остановки по порядку (Ctrl — выбрать несколько)<select name="stop_ids" multiple size="8">${state.stops.map((s) => `<option value="${s.id}" ${(r.stops || []).some((x) => x.id === s.id) ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select></label>
      ${r.stops ? `<p class="hint">Текущий порядок: ${r.stops.map((s) => esc(s.name)).join(" → ")}</p>` : ""}`,
    read: (f, r = {}) => {
      const chosen = [...f.stop_ids.selectedOptions].map((o) => +o.value);
      const keep = (r.stops || []).map((s) => s.id).filter((id) => chosen.includes(id));
      return { number: f.number.value.trim(), name: f.name.value.trim(), base_demand: +f.base_demand.value, color: f.color.value,
               stop_ids: [...keep, ...chosen.filter((id) => !keep.includes(id))] };
    },
  },
  stops: {
    title: "Остановка", list: () => api("/api/stops"), url: "/api/admin/stops",
    cols: ["ID", "Название", "Широта", "Долгота"],
    row: (s) => [s.id, esc(s.name), s.lat, s.lon],
    form: (s = {}) => `<label>Название<input name="name" required value="${esc(s.name || "")}"></label>
      <div class="row"><label>Широта<input name="lat" type="number" step="0.0001" value="${s.lat ?? 43.24}"></label>
      <label>Долгота<input name="lon" type="number" step="0.0001" value="${s.lon ?? 76.92}"></label></div>`,
    read: (f) => ({ name: f.name.value.trim(), lat: +f.lat.value, lon: +f.lon.value }),
  },
  schedules: {
    title: "Расписание", list: () => api("/api/admin/schedules"), url: "/api/admin/schedules",
    cols: ["Маршрут", "Дни", "Первый рейс", "Последний рейс", "Интервал, мин"],
    row: (s) => ["№" + esc(s.route_number), s.day_type === "weekday" ? "будни" : "выходные", esc(s.first_departure), esc(s.last_departure), s.interval_min],
    form: (s = {}) => `<label>Маршрут<select name="route_id">${state.routes.map((r) => `<option value="${r.id}" ${s.route_id === r.id ? "selected" : ""}>№${esc(r.number)} ${esc(r.name)}</option>`).join("")}</select></label>
      <label>Дни<select name="day_type"><option value="weekday">будни</option><option value="weekend" ${s.day_type === "weekend" ? "selected" : ""}>выходные</option></select></label>
      <div class="row"><label>Первый рейс<input name="first" type="time" value="${esc(s.first_departure || "06:00")}"></label>
      <label>Последний рейс<input name="last" type="time" value="${esc(s.last_departure || "23:00")}"></label></div>
      <label>Интервал, мин<input name="interval" type="number" step="0.5" min="1" value="${s.interval_min ?? 10}"></label>`,
    read: (f) => ({ route_id: +f.route_id.value, day_type: f.day_type.value, first_departure: f.first.value, last_departure: f.last.value, interval_min: +f.interval.value }),
  },
};

function initAdmin() {
  $("#admin-view").classList.remove("hidden");
  loadAdmin();
}

async function loadAdmin() {
  const cfg = ADMIN[state.adminTab];
  try {
    if (state.adminTab === "routes" || state.adminTab === "buses") state.routes = await api("/api/routes");
    if (state.adminTab === "stops" || state.adminTab === "routes") state.stops = await api("/api/stops");
    const data = await cfg.list();
    if (cfg !== ADMIN[state.adminTab]) return;
    state.adminData = data;
    renderAdminTable();
    return true;
  } catch (e) { toast(e.message, true); }
}

function renderAdminTable() {
  const cfg = ADMIN[state.adminTab];
  const q = $("#admin-search").value.toLowerCase();
  const rows = state.adminData.filter((x) => !q || JSON.stringify(x).toLowerCase().includes(q));
  $("#admin-table").innerHTML = `<thead><tr>${cfg.cols.map((c) => `<th>${c}</th>`).join("")}<th></th></tr></thead><tbody>
    ${rows.map((x) => `<tr data-id="${esc(x.id)}">${cfg.row(x).map((c) => `<td>${c}</td>`).join("")}<td style="white-space:nowrap">
      <button class="btn small" data-edit="${x.id}">Редактировать</button>
      <button class="btn small danger" data-del="${x.id}">Удалить</button></td></tr>`).join("")}</tbody>`;
}

function openForm(item) {
  const cfg = ADMIN[state.adminTab];
  state.editId = item ? item.id : null;
  const f = $("#admin-form");
  f.innerHTML = `<h3>${item ? "Редактирование" : "Добавление"}: ${cfg.title.toLowerCase()}</h3>${cfg.form(item || {})}
    <p class="form-error" role="alert" hidden></p>
    <div class="row"><button class="btn primary" type="submit">Сохранить</button><button class="btn" type="button" id="form-cancel">Отмена</button></div>`;
  f.classList.remove("hidden");
  $("#form-cancel").onclick = () => f.classList.add("hidden");
  if (state.adminTab === "buses") {
    const status = $('select[name="status"]', f);
    const route = $('select[name="route_id"]', f);
    const hint = $("#bus-route-hint", f);
    const updateRouteHint = () => {
      const missing = status.value === "on_line" && !route.value;
      route.classList.toggle("invalid", missing);
      route.setAttribute("aria-invalid", String(missing));
      hint.hidden = !missing;
    };
    status.onchange = route.onchange = updateRouteHint;
    updateRouteHint();
  }
  $("input, select, textarea", f)?.focus({ preventScroll: true });
  f.scrollIntoView({ behavior: "smooth", block: "start" });
}

$("#admin-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.currentTarget;
  const cfg = ADMIN[state.adminTab];
  const editId = state.editId;
  const item = state.adminData.find((x) => x.id === editId);
  const error = $(".form-error", f);
  error.textContent = "";
  error.hidden = true;
  const body = cfg.read(f, item);
  const submit = $('button[type="submit"]', f);
  submit.disabled = true;
  try {
    const saved = await api(editId ? `${cfg.url}/${editId}` : cfg.url, { method: editId ? "PUT" : "POST", body });
    toast(editId ? "Изменения сохранены" : `${cfg.title} добавлен(а)`);
    if (error.isConnected) f.classList.add("hidden");
    if (cfg !== ADMIN[state.adminTab] || !await loadAdmin()) return;
    const scroll = $(".table-scroll", $("#admin-view"));
    const selector = `tr[data-id="${CSS.escape(String(editId ?? saved.id))}"]`;
    if (!$(selector, scroll) && $("#admin-search").value) {
      $("#admin-search").value = "";
      renderAdminTable();
    }
    const row = $(selector, scroll);
    if (row) {
      row.scrollIntoView({ behavior: "smooth", block: "nearest", inline: "nearest" });
      row.classList.add("saved-row");
    }
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
    toast(err.message, true);
  } finally {
    submit.disabled = false;
  }
};

$("#admin-add").onclick = () => openForm(null);
$("#admin-search").oninput = renderAdminTable;
$("#admin-table").onclick = async (e) => {
  const ed = e.target.closest("[data-edit]"), del = e.target.closest("[data-del]");
  if (ed) openForm(state.adminData.find((x) => x.id === +ed.dataset.edit));
  if (del) {
    if (del.dataset.confirm !== "1") { del.dataset.confirm = "1"; del.textContent = "Точно удалить?"; return; }
    try { await api(`${ADMIN[state.adminTab].url}/${del.dataset.del}`, { method: "DELETE" }); toast("Удалено"); loadAdmin(); }
    catch (err) { toast(err.message, true); }
  }
};
$$("[data-atab]").forEach((b) => (b.onclick = () => {
  $$("[data-atab]").forEach((x) => x.classList.remove("active"));
  b.classList.add("active");
  state.adminTab = b.dataset.atab;
  $("#admin-form").classList.add("hidden");
  $("#admin-search").value = "";
  loadAdmin();
}));

// ---------- восстановление сессии ----------
try {
  const saved = JSON.parse(sessionStorage.getItem("st_session") || "null");
  if (saved?.token) { Object.assign(state, saved); enter(); }
} catch (_) {}
