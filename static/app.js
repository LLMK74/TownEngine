const $ = (id) => document.getElementById(id);
const messagesEl = $("messages");
let sessionId = null;
let locations = [];
let selectedCharacterId = null;
const DAY_LABELS = ["L", "M", "M", "J", "V", "S", "D"];

const FR_DAYS = ["dimanche", "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi"];
const FR_MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"];

function formatTime(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (isNaN(date)) return iso.replace("T", " · ");
  return `${FR_DAYS[date.getDay()]} ${date.getDate()} ${FR_MONTHS[date.getMonth()]} ${date.getFullYear()} · ${iso.slice(11, 16)}`;
}

function addMessage(role, content, timestamp) {
  const div = document.createElement("div");
  div.className = `message ${role}`;
  const meta = document.createElement("span");
  meta.className = "meta";
  const author = role === "user" ? "Vous" : role === "narrator" ? "Narrateur" : "Personnage";
  meta.textContent = `${author} — ${formatTime(timestamp)}`;
  const body = document.createElement("span");
  body.textContent = content;
  div.append(meta, body);
  messagesEl.appendChild(div);
  div.scrollIntoView({ block: "end" });
  return body;
}

async function refresh() {
  await Promise.all([loadState(), loadLocations(), loadEvents()]);
}

async function loadState() {
  const res = await fetch("/api/state");
  const state = await res.json();
  $("world-time").textContent = formatTime(state.world_time);
  $("llm-url").textContent = `LLM : ${state.llm_url}`;
  const list = $("characters");
  const select = $("character-select");
  const homeSelect = $("char-home");
  list.innerHTML = "";
  select.innerHTML = "";
  homeSelect.innerHTML = '<option value="">Domicile (recommandé)</option>';
  for (const l of locations) {
    const opt = document.createElement("option");
    opt.value = l.id;
    opt.textContent = l.name;
    homeSelect.appendChild(opt);
  }
  for (const c of state.characters) {
    const li = document.createElement("li");
    li.className = "character-item";
    const name = document.createElement("span");
    name.textContent = c.name;
    const loc = document.createElement("span");
    loc.className = "loc";
    loc.textContent = c.location_name || "lieu inconnu";
    li.append(name, loc);
    li.addEventListener("click", () => selectCharacter(c.id, c.name));
    if (c.id === selectedCharacterId) li.classList.add("selected");
    list.appendChild(li);
    const opt = document.createElement("option");
    opt.value = c.id;
    opt.textContent = c.name;
    select.appendChild(opt);
  }
}

function selectCharacter(id, name) {
  selectedCharacterId = id;
  $("schedule-editor").classList.remove("hidden");
  $("schedule-title").textContent = `Emploi du temps — ${name}`;
  loadState().then(loadSchedules);
}

async function loadLocations() {
  const res = await fetch("/api/locations");
  locations = await res.json();
  renderLocationTree();
  fillParentSelects();
}

function fillParentSelects() {
  for (const [selectId, withRoot] of [["loc-parent", true], ["sched-location", false], ["ov-location", false]]) {
    const select = $(selectId);
    const previous = select.value;
    select.innerHTML = withRoot ? '<option value="">Racine</option>' : '<option value="">—</option>';
    for (const l of locations) {
      const opt = document.createElement("option");
      opt.value = l.id;
      opt.textContent = l.name;
      select.appendChild(opt);
    }
    if (previous) select.value = previous;
  }
}

function renderLocationTree() {
  const container = $("location-tree");
  container.innerHTML = "";
  const children = {};
  for (const l of locations) {
    const key = l.parent_id ?? 0;
    (children[key] ||= []).push(l);
  }
  function walk(parentId, depth) {
    for (const l of children[parentId] || []) {
      const row = document.createElement("div");
      row.className = "loc-row";
      row.style.paddingLeft = `${depth * 14}px`;
      const name = document.createElement("span");
      name.textContent = l.name;
      name.title = l.description || "";
      row.appendChild(name);
      const actions = document.createElement("span");
      actions.className = "loc-actions";
      const addBtn = document.createElement("button");
      addBtn.textContent = "+";
      addBtn.title = "Définir plus précisément (sous-lieu)";
      addBtn.addEventListener("click", () => {
        $("loc-name").value = "";
        $("loc-desc").value = "";
        $("loc-parent").value = l.id;
        $("loc-name").focus();
      });
      actions.appendChild(addBtn);
      row.appendChild(actions);
      container.appendChild(row);
      walk(l.id, depth + 1);
    }
  }
  walk(0, 0);
}

async function loadSchedules() {
  if (!selectedCharacterId) return;
  const res = await fetch(`/api/characters/${selectedCharacterId}/schedules`);
  const data = await res.json();
  const list = $("schedule-list");
  list.innerHTML = "";
  for (const rule of data.schedules) {
    const li = document.createElement("li");
    const loc = locations.find((l) => l.id === rule.location_id);
    li.textContent = `${formatDays(rule.days)} ${rule.start_time}–${rule.end_time} : ${loc ? loc.name : "—"}${rule.activity ? ` (${rule.activity})` : ""}`;
    const del = document.createElement("button");
    del.textContent = "✕";
    del.addEventListener("click", async () => {
      await fetch(`/api/schedules/${rule.id}`, { method: "DELETE" });
      loadSchedules();
    });
    li.appendChild(del);
    list.appendChild(li);
  }
  for (const ov of data.overrides) {
    const li = document.createElement("li");
    li.className = "override";
    const loc = locations.find((l) => l.id === ov.location_id);
    li.textContent = `⚠ ${ov.date_start} → ${ov.date_end} : ${ov.reason || loc?.name || "absence"}`;
    const del = document.createElement("button");
    del.textContent = "✕";
    del.addEventListener("click", async () => {
      await fetch(`/api/overrides/${ov.id}`, { method: "DELETE" });
      loadSchedules();
    });
    li.appendChild(del);
    list.appendChild(li);
  }
}

function formatDays(days) {
  const nums = days.split(",").map(Number).sort();
  const names = ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"];
  if (nums.join() === "1,2,3,4,5") return "lun–ven";
  if (nums.join() === "1,2,3,4,5,6,7") return "tous les jours";
  if (nums.join() === "6,7") return "week-end";
  return nums.map((n) => names[n - 1]).join(", ");
}

const daysRow = $("days-row");
DAY_LABELS.forEach((label, index) => {
  const check = document.createElement("label");
  const input = document.createElement("input");
  input.type = "checkbox";
  input.value = index + 1;
  input.checked = index < 5;
  check.appendChild(input);
  check.appendChild(document.createTextNode(label));
  daysRow.appendChild(check);
});

$("schedule-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedCharacterId) return;
  const days = [...daysRow.querySelectorAll("input:checked")].map((i) => i.value).join(",");
  if (!days) return;
  await fetch(`/api/characters/${selectedCharacterId}/schedules`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      days,
      start_time: $("sched-start").value,
      end_time: $("sched-end").value,
      location_id: $("sched-location").value || null,
      activity: $("sched-activity").value,
    }),
  });
  $("sched-activity").value = "";
  loadSchedules();
});

$("override-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedCharacterId) return;
  await fetch(`/api/characters/${selectedCharacterId}/overrides`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      date_start: $("ov-start").value,
      date_end: $("ov-end").value,
      location_id: $("ov-location").value || null,
      reason: $("ov-reason").value,
    }),
  });
  $("ov-reason").value = "";
  loadSchedules();
});

$("char-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  await fetch("/api/characters", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: $("char-name").value,
      description: $("char-desc").value,
      personality: $("char-personality").value,
      home_location_id: $("char-home").value || null,
    }),
  });
  $("char-name").value = "";
  $("char-desc").value = "";
  $("char-personality").value = "";
  await refresh();
});

$("location-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  await fetch("/api/locations", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: $("loc-name").value,
      parent_id: $("loc-parent").value || null,
      description: $("loc-desc").value,
    }),
  });
  $("loc-name").value = "";
  $("loc-desc").value = "";
  await refresh();
});

async function loadEvents() {
  const [eventsRes, interactionsRes] = await Promise.all([
    fetch("/api/events?limit=20"),
    fetch("/api/interactions?limit=20"),
  ]);
  const events = (await eventsRes.json()).map((e) => ({ ...e, tag: e.kind === "skip" ? "⏩" : "📌" }));
  const interactions = (await interactionsRes.json()).map((i) => ({ ...i, tag: "💬" }));
  const merged = [...events, ...interactions].sort(
    (a, b) => (b.timestamp_world + "" + (b.id ?? 0)).localeCompare(a.timestamp_world + "" + (a.id ?? 0))
  );
  const list = $("events");
  list.innerHTML = "";
  for (const e of merged) {
    const li = document.createElement("li");
    const period = e.time_end
      ? `${formatTime(e.timestamp_world)} → ${formatTime(e.time_end)}`
      : formatTime(e.timestamp_world);
    li.textContent = `${e.tag} ${period} — ${e.summary}`;
    list.appendChild(li);
  }
}

$("extract-btn").addEventListener("click", async () => {
  if (!sessionId) {
    $("session-status").textContent = "Ouvrez une session d'abord.";
    return;
  }
  $("extract-btn").disabled = true;
  $("session-status").textContent = "Extraction en cours…";
  try {
    const res = await fetch(`/api/sessions/${sessionId}/extract`, { method: "POST" });
    if (!res.ok) {
      const detail = (await res.json()).detail || res.statusText;
      $("session-status").textContent = `⚠️ Extraction : ${detail}`;
      return;
    }
    const data = await res.json();
    $("session-status").textContent = `Extraction : ${data.interactions} échange(s), ${data.events} fait(s) (${data.processed} message(s) analysés).`;
    await loadEvents();
  } catch (err) {
    $("session-status").textContent = `⚠️ Erreur réseau : ${err}`;
  } finally {
    $("extract-btn").disabled = false;
  }
});

async function advance(minutes) {
  await fetch("/api/time/advance", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ minutes }),
  });
  await refresh();
}

document.querySelectorAll(".time-controls button").forEach((btn) => {
  btn.addEventListener("click", () => advance(Number(btn.dataset.minutes)));
});

async function loadMessages() {
  if (!sessionId) return;
  const res = await fetch(`/api/sessions/${sessionId}/messages`);
  const rows = await res.json();
  messagesEl.innerHTML = "";
  for (const m of rows) addMessage(m.role, m.content, m.timestamp_world);
}

async function startSession() {
  const characterId = Number($("character-select").value);
  if (!characterId) {
    $("session-status").textContent = "Créez d'abord un personnage.";
    return;
  }
  const res = await fetch("/api/sessions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ character_id: characterId }),
  });
  const data = await res.json();
  sessionId = data.id;
  localStorage.setItem("townengine_session", String(sessionId));
  $("session-status").textContent = `Session #${sessionId} ouverte`;
  messagesEl.innerHTML = "";
}

$("new-session-btn").addEventListener("click", startSession);

function sseChunk(buffer) {
  const events = [];
  for (const part of buffer.split("\n\n")) {
    const line = part.trim();
    if (line.startsWith("data:")) events.push(JSON.parse(line.slice(5).trim()));
  }
  return events;
}

async function streamSSE(url, body, onEvent) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const idx = buffer.lastIndexOf("\n\n");
    if (idx === -1) continue;
    const ready = buffer.slice(0, idx + 2);
    buffer = buffer.slice(idx + 2);
    for (const evt of sseChunk(ready)) onEvent(evt);
  }
}

$("chat-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!sessionId) {
    $("session-status").textContent = "Ouvrez une session d'abord.";
    return;
  }
  const content = $("content").value.trim();
  if (!content) return;
  const role = document.querySelector('input[name="role"]:checked').value;
  $("content").value = "";
  $("send-btn").disabled = true;
  addMessage(role, content, null);
  let pendingBody = null;

  try {
    await streamSSE("/api/chat", { session_id: sessionId, role, content }, (evt) => {
      if (evt.type === "delta") {
        if (!pendingBody) pendingBody = addMessage("assistant", "", null);
        pendingBody.textContent += evt.text;
        pendingBody.scrollIntoView({ block: "end" });
      } else if (evt.type === "done") {
        if (pendingBody) pendingBody.parentElement.remove();
        addMessage("assistant", evt.message.content, evt.message.timestamp_world);
        $("world-time").textContent = formatTime(evt.world_time);
      } else if (evt.type === "error") {
        if (pendingBody) pendingBody.parentElement.remove();
        addMessage("narrator", `⚠️ ${evt.message}`, null);
      }
    });
  } catch (err) {
    addMessage("narrator", `⚠️ Erreur réseau : ${err}`, null);
  } finally {
    $("send-btn").disabled = false;
  }
});

$("skip-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!sessionId) {
    $("session-status").textContent = "Ouvrez une session d'abord.";
    return;
  }
  const minutes = Number($("skip-minutes").value);
  if (!minutes) return;
  const global = $("skip-global").checked;
  if (!sessionId && !global) {
    $("session-status").textContent = "Ouvrez une session d'abord (ou cochez « Monde entier »).";
    return;
  }
  $("skip-btn").disabled = true;
  $("session-status").textContent = "Simulation en cours…";
  let pendingBody = null;
  try {
    await streamSSE(
      global ? "/api/skip/global" : "/api/skip/local",
      { session_id: sessionId, minutes },
      (evt) => {
        if (evt.type === "delta") {
          if (!pendingBody) pendingBody = addMessage("narrator", "", null);
          pendingBody.textContent += evt.text;
          pendingBody.scrollIntoView({ block: "end" });
        } else if (evt.type === "status") {
          if (!pendingBody) pendingBody = addMessage("narrator", "", null);
          pendingBody.textContent = evt.text;
          pendingBody.scrollIntoView({ block: "end" });
        } else if (evt.type === "done") {
          if (pendingBody) pendingBody.parentElement.remove();
          addMessage("narrator", evt.message.content, evt.message.timestamp_world);
          $("world-time").textContent = formatTime(evt.world_time);
        } else if (evt.type === "error") {
          if (pendingBody) pendingBody.parentElement.remove();
          addMessage("narrator", `⚠️ ${evt.message}`, null);
        }
      }
    );
    await refresh();
  } catch (err) {
    addMessage("narrator", `⚠️ Erreur réseau : ${err}`, null);
  } finally {
    $("skip-btn").disabled = false;
    $("session-status").textContent = "";
  }
});

$("content").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    $("chat-form").requestSubmit();
  }
});

refresh().then(async () => {
  const saved = Number(localStorage.getItem("townengine_session"));
  if (!saved) return;
  const res = await fetch(`/api/sessions/${saved}/messages`);
  if (!res.ok) {
    localStorage.removeItem("townengine_session");
    return;
  }
  sessionId = saved;
  const rows = await res.json();
  messagesEl.innerHTML = "";
  for (const m of rows) addMessage(m.role, m.content, m.timestamp_world);
  $("session-status").textContent = `Session #${sessionId} restaurée`;
});
