const $ = (id) => document.getElementById(id);

function showErrorBanner(text) {
  $("error-banner-text").textContent = text;
  $("error-banner").classList.remove("hidden");
}

window.addEventListener("error", (e) => showErrorBanner(`Erreur JS : ${e.message}`));
window.addEventListener("unhandledrejection", (e) => showErrorBanner(`Erreur : ${e.reason}`));
$("error-banner-close").addEventListener("click", () => $("error-banner").classList.add("hidden"));

const messagesEl = $("messages");
let sessionId = null;
let sceneClockStart = null;
let worldName = null;
let locations = [];
let selectedCharacterId = null;
const avatarState = new Map();
const DAY_LABELS = ["L", "M", "M", "J", "V", "S", "D"];

const FR_DAYS = ["dimanche", "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi"];
const FR_MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"];

function formatTime(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (isNaN(date)) return iso.replace("T", " · ");
  return `${FR_DAYS[date.getDay()]} ${date.getDate()} ${FR_MONTHS[date.getMonth()]} ${date.getFullYear()} · ${iso.slice(11, 16)}`;
}

function scrollChatToBottom() {
  const panel = messagesEl.closest(".chat-panel");
  if (panel) panel.scrollTop = panel.scrollHeight;
}

function addMessage(role, content, timestamp, charName, charId, msgId = null) {
  const div = document.createElement("div");
  div.className = `message ${role}`;
  if (charId != null && avatarState.get(charId)) {
    const img = document.createElement("img");
    img.className = "msg-avatar";
    img.src = `/api/characters/${charId}/avatar`;
    img.alt = charName || "";
    div.appendChild(img);
  }
  const meta = document.createElement("span");
  meta.className = "meta";
  const author =
    charName || (role === "user" ? "Vous" : role === "narrator" ? "Narrateur" : "Personnage");
  meta.textContent = `${author} — ${formatTime(timestamp)}`;
  const body = document.createElement("span");
  body.className = "msg-body";
  body.textContent = content;
  div.append(meta, body);
  if (msgId != null) div.append(buildMsgActions(div, body, msgId, role));
  messagesEl.appendChild(div);
  scrollChatToBottom();
  return body;
}

function buildMsgActions(div, body, msgId, role) {
  const actions = document.createElement("span");
  actions.className = "msg-actions";
  const kev = document.createElement("button");
  kev.type = "button";
  kev.className = "msg-btn";
  kev.textContent = "🧭";
  kev.title = "Analyse Kev";
  kev.addEventListener("click", () => openKevPopup(msgId));
  actions.append(kev);
  const edit = document.createElement("button");
  edit.type = "button";
  edit.className = "msg-btn";
  edit.textContent = "✎";
  edit.title = "Modifier";
  edit.addEventListener("click", () => startMessageEdit(body, msgId));
  const del = document.createElement("button");
  del.type = "button";
  del.className = "msg-btn";
  del.textContent = "🗑";
  del.title = "Supprimer";
  del.addEventListener("click", async () => {
    if (!confirm("Supprimer ce message ?")) return;
    const res = await fetch(`/api/messages/${msgId}`, { method: "DELETE" });
    if (res.ok) div.remove();
  });
  actions.append(edit, del);
  return actions;
}

async function openKevPopup(msgId) {
  $("kev-modal").classList.remove("hidden");
  const rerun = $("kev-rerun");
  rerun.dataset.msgId = msgId;
  const body = $("kev-body");
  body.textContent = "Chargement…";
  const res = await fetch(`/api/messages/${msgId}/kev`);
  if (res.status === 404) {
    body.textContent = "Ce message n'a pas encore été analysé.";
    return;
  }
  if (!res.ok) {
    body.textContent = "Erreur lors de la récupération de l'analyse.";
    return;
  }
  const data = await res.json();
  body.innerHTML = "";
  body.append(renderKev(data));
}

function renderKev(data) {
  const container = document.createElement("div");
  const guidance = data.normalized;
  const labels = {
    short: "Réplique courte possible",
    changed: "Changement récent",
    act: "Place à l'action",
  };
  const lines = [];
  for (const [key, label] of Object.entries(labels)) {
    lines.push(`${label} : ${guidance[key] ?? "?"}`);
  }
  lines.push(`Latence : ${guidance.latency_ms ?? "?"} ms`);
  for (const line of lines) {
    const p = document.createElement("p");
    p.textContent = line;
    container.append(p);
  }
  const details = document.createElement("details");
  const summary = document.createElement("summary");
  summary.textContent = "Réponse brute";
  const pre = document.createElement("pre");
  pre.textContent = JSON.stringify(data.result, null, 2);
  details.append(summary, pre);
  container.append(details);
  return container;
}

$("kev-cancel").addEventListener("click", () => {
  $("kev-modal").classList.add("hidden");
});

$("kev-modal").addEventListener("click", (event) => {
  if (event.target === $("kev-modal")) {
    $("kev-modal").classList.add("hidden");
  }
});

$("kev-rerun").addEventListener("click", async () => {
  const msgId = $("kev-rerun").dataset.msgId;
  if (!msgId) return;
  const body = $("kev-body");
  body.textContent = "Analyse en cours…";
  const res = await fetch(`/api/messages/${msgId}/kev`, { method: "POST" });
  if (!res.ok) {
    body.textContent = "Analyse impossible (Kev injoignable ?)";
    return;
  }
  const data = await res.json();
  body.innerHTML = "";
  body.append(renderKev(data));
});

function startMessageEdit(body, msgId) {
  const original = body.textContent;
  const editor = document.createElement("span");
  editor.className = "msg-edit";
  const textarea = document.createElement("textarea");
  textarea.rows = Math.min(8, original.split("\n").length + 1);
  textarea.value = original;
  const save = document.createElement("button");
  save.type = "button";
  save.textContent = "Enregistrer";
  save.addEventListener("click", async () => {
    const content = textarea.value.trim();
    if (!content) return;
    const res = await fetch(`/api/messages/${msgId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content }),
    });
    if (res.ok) {
      body.textContent = content;
      editor.replaceWith(body);
    }
  });
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = "secondary";
  cancel.textContent = "Annuler";
  cancel.addEventListener("click", () => editor.replaceWith(body));
  const row = document.createElement("div");
  row.append(save, cancel);
  editor.append(textarea, row);
  body.replaceWith(editor);
  textarea.focus();
}

async function refresh() {
  await Promise.all([loadState(), loadLocations(), loadEvents()]);
}

async function loadState() {
  const res = await fetch("/api/state");
  const state = await res.json();
  worldTime = state.world_time;
  $("world-time").textContent = formatTime(state.world_time);
  const skipTarget = $("skip-target");
  skipTarget.min = state.world_time;
  if (!skipTarget.value) skipTarget.value = state.world_time;
  worldName = state.world;
  $("world-name").textContent = state.world ? `Monde : ${state.world}` : "";
  $("llm-url").textContent = `LLM : ${state.llm_url}`;
  const list = $("characters");
  const homeSelect = $("char-home");
  list.innerHTML = "";
  homeSelect.innerHTML = '<option value="">Domicile (recommandé)</option>';
  for (const l of locations) {
    const opt = document.createElement("option");
    opt.value = l.id;
    opt.textContent = l.name;
    homeSelect.appendChild(opt);
  }
  avatarState.clear();
  worldCharacters = state.characters;
  for (const c of state.characters) avatarState.set(c.id, Boolean(c.has_avatar));
  for (const c of state.characters) {
    const li = document.createElement("li");
    li.className = "character-item";
    const left = document.createElement("span");
    left.className = "character-main";
    left.append(makeAvatar(c));
    const name = document.createElement("span");
    const tone = locationTone(c.current_location_id);
    if (tone) name.classList.add(tone);
    name.textContent = c.is_user ? `${c.name} (toi)` : c.name;
    left.appendChild(name);
    const loc = document.createElement("span");
    loc.className = "loc";
    loc.textContent = c.location_name || "lieu inconnu";
    li.append(left, loc);
    li.addEventListener("click", () => selectCharacter(c.id, c.name));
    enableAvatarDrop(li, () => c.id);
    if (c.id === selectedCharacterId) li.classList.add("selected");
    list.appendChild(li);
  }
  renderSessionPicker();
  updateParticipantSelect(state.characters);
}

let worldCharacters = [];
const pickerSelection = new Set();
let pickerTouched = false;

function renderSessionPicker() {
  const picker = $("session-picker");
  picker.innerHTML = "";
  if (!pickerTouched) {
    pickerSelection.clear();
    for (const c of worldCharacters) {
      if (c.is_user) pickerSelection.add(c.id);
    }
  }
  for (const c of worldCharacters) {
    const li = document.createElement("li");
    li.className = "character-item";
    if (pickerSelection.has(c.id)) li.classList.add("selected");
    const left = document.createElement("span");
    left.className = "character-main";
    left.append(makeAvatar(c));
    const name = document.createElement("span");
    const tone = locationTone(c.current_location_id);
    if (tone) name.classList.add(tone);
    name.textContent = c.is_user ? `${c.name} (toi)` : c.name;
    left.appendChild(name);
    const loc = document.createElement("span");
    loc.className = "loc";
    loc.textContent = c.location_name || "lieu inconnu";
    li.append(left, loc);
    li.addEventListener("click", () => {
      pickerTouched = true;
      if (pickerSelection.has(c.id)) pickerSelection.delete(c.id);
      else pickerSelection.add(c.id);
      li.classList.toggle("selected");
    });
    picker.appendChild(li);
  }
}

let sceneMembers = [];
let sceneLocationId = null;

function makeAvatar(char) {
  if (char?.has_avatar) {
    const img = document.createElement("img");
    img.className = "avatar";
    img.src = `/api/characters/${char.id}/avatar`;
    img.alt = char.name || "";
    return img;
  }
  const span = document.createElement("span");
  span.className = "avatar empty";
  span.textContent = (char?.name || "?").charAt(0).toUpperCase();
  return span;
}

function enableAvatarDrop(el, getCharacterId, onAssigned) {
  el.addEventListener("dragover", (event) => {
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    el.classList.add("drop-target");
  });
  el.addEventListener("dragleave", () => el.classList.remove("drop-target"));
  el.addEventListener("drop", async (event) => {
    event.preventDefault();
    el.classList.remove("drop-target");
    const file = [...(event.dataTransfer?.files || [])].find((f) => f.type.startsWith("image/"));
    if (!file) return;
    const id = getCharacterId();
    if (!id) return;
    const res = await fetch(`/api/characters/${id}/avatar`, {
      method: "POST",
      headers: { "Content-Type": file.type },
      body: file,
    });
    if (!res.ok) {
      const detail = (await res.json()).detail || res.statusText;
      $("session-status").textContent = `⚠️ Image : ${detail}`;
      return;
    }
    $("session-status").textContent = "Image du personnage mise à jour.";
    await refresh();
    if (sessionId) await loadParticipants();
    if (selectedCharacterId === id) loadCharacterDetail();
    onAssigned?.();
  });
}

function locationTone(locId, refOverride) {
  const refId = refOverride !== undefined
    ? refOverride
    : sessionId ? sceneLocationId : Number($("session-location")?.value) || null;
  if (refId == null || locId == null) return "";
  if (locId === refId) return "here";
  const ref = locations.find((l) => l.id === refId);
  if (ref && ref.parent_id === locId) return "near";
  return "";
}

function switchView(name) {
  document.querySelectorAll(".panel-tabs button").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === name);
  });
  document.querySelectorAll(".panel-view").forEach((view) => {
    view.classList.toggle("hidden", view.id !== `view-${name}`);
  });
}

document.querySelectorAll(".panel-tabs button").forEach((btn) => {
  btn.addEventListener("click", () => switchView(btn.dataset.view));
});

$("session-location").addEventListener("change", renderSessionPicker);

function updateParticipantSelect(characters) {
  const addSelect = $("add-participant-select");
  addSelect.innerHTML = "";
  const others = characters.filter((c) => !sceneMembers.some((m) => m.id === c.id));
  if (!sessionId || others.length === 0) {
    addSelect.disabled = true;
    $("add-participant-btn").disabled = true;
    return;
  }
  addSelect.disabled = false;
  $("add-participant-btn").disabled = false;
  for (const c of others) {
    const opt = document.createElement("option");
    opt.value = c.id;
    opt.textContent = c.is_user ? `${c.name} (toi)` : c.name;
    addSelect.appendChild(opt);
  }
}

async function loadParticipants() {
  if (!sessionId) {
    sceneMembers = [];
    sceneLocationId = null;
    $("scene-location").textContent = "";
    $("session-new").classList.remove("hidden");
    $("session-active").classList.add("hidden");
    updateParticipantSelect([]);
    return;
  }
  const res = await fetch(`/api/sessions/${sessionId}/characters`);
  if (!res.ok) return;
  sceneMembers = await res.json();
  const session = await (await fetch(`/api/sessions/${sessionId}`)).json();
  sceneLocationId = session.location_id;
  $("scene-location").textContent = session.location_name
    ? `Lieu : ${session.location_name}`
    : "";
  $("session-new").classList.add("hidden");
  $("session-active").classList.remove("hidden");
  const state = await (await fetch("/api/state")).json();
  const byId = Object.fromEntries(state.characters.map((c) => [c.id, c]));
  const list = $("scene-members");
  list.innerHTML = "";
  for (const m of sceneMembers) {
    const li = document.createElement("li");
    li.className = "character-item";
    const left = document.createElement("span");
    left.className = "character-main";
    left.append(makeAvatar(byId[m.id]));
    const name = document.createElement("span");
    const tone = locationTone(byId[m.id]?.current_location_id);
    if (tone) name.classList.add(tone);
    name.textContent = m.is_user ? `${m.name} (toi)` : m.name;
    left.appendChild(name);
    const loc = document.createElement("span");
    loc.className = "loc";
    loc.textContent = byId[m.id]?.location_name || "lieu inconnu";
    const del = document.createElement("button");
    del.className = "member-remove";
    del.textContent = "✕";
    del.title = "Retirer de la scène";
    del.addEventListener("click", async (event) => {
      event.stopPropagation();
      await fetch(`/api/sessions/${sessionId}/characters/${m.id}`, { method: "DELETE" });
      await loadParticipants();
    });
    li.append(left, loc, del);
    li.addEventListener("click", () => selectCharacter(m.id, m.name));
    enableAvatarDrop(li, () => m.id);
    list.appendChild(li);
  }
  updateParticipantSelect(state.characters);
}

function selectCharacter(id, name) {
  selectedCharacterId = id;
  $("chat-view").classList.add("hidden");
  $("char-detail").classList.remove("hidden");
  $("schedule-title").textContent = `Emploi du temps — ${name}`;
  loadCharacterDetail();
  loadSchedules();
}

function showChat() {
  $("char-detail").classList.add("hidden");
  $("chat-view").classList.remove("hidden");
}

$("detail-back").addEventListener("click", showChat);

async function loadCharacterDetail() {
  const res = await fetch("/api/state");
  const state = await res.json();
  const c = state.characters.find((x) => x.id === selectedCharacterId);
  if (!c) return;
  $("detail-name").textContent = c.is_user ? `${c.name} (toi)` : c.name;
  const avatarSlot = $("detail-avatar");
  avatarSlot.innerHTML = "";
  avatarSlot.appendChild(makeAvatar(c));
  $("detail-avatar-remove").classList.toggle("hidden", !c.has_avatar);
  const home = locations.find((l) => l.id === c.home_location_id);
  const here = c.location_name || "lieu inconnu";
  $("detail-location").textContent =
    home && home.name !== here
      ? `Actuellement : ${here} · Domicile : ${home.name}`
      : `Actuellement : ${here}`;
  $("detail-description").textContent = c.description || "—";
  $("detail-personality").textContent = c.personality || "—";
  $("detail-edit-name").value = c.name || "";
  $("detail-edit-description").value = c.description || "";
  $("detail-edit-personality").value = c.personality || "";
  $("detail-persona").textContent = c.is_user
    ? "✓ C'est mon personnage"
    : "C'est mon personnage";
  const editHome = $("detail-edit-home");
  editHome.innerHTML = '<option value="">—</option>';
  for (const l of locations) {
    const opt = document.createElement("option");
    opt.value = l.id;
    opt.textContent = l.name;
    editHome.appendChild(opt);
  }
  editHome.value = c.home_location_id ?? "";
  const moveLocation = $("move-location");
  moveLocation.innerHTML = "";
  for (const l of locations) {
    const opt = document.createElement("option");
    opt.value = l.id;
    opt.textContent = l.name;
    moveLocation.appendChild(opt);
  }
  moveLocation.value = c.current_location_id ?? "";
  $("move-reason").value = "";
  $("move-status").textContent = "";
  const relRes = await fetch(`/api/characters/${selectedCharacterId}/relations`);
  const relations = relRes.ok ? await relRes.json() : [];
  const relList = $("detail-relations");
  relList.innerHTML = "";
  if (relations.length === 0) {
    const li = document.createElement("li");
    li.className = "muted";
    li.textContent = "Aucune relation";
    relList.appendChild(li);
  }
  for (const rel of relations) {
    const li = document.createElement("li");
    li.className = "character-item";
    const name = document.createElement("span");
    name.textContent = rel.name;
    const status = document.createElement("span");
    status.className = "loc";
    status.textContent = rel.status || "";
    status.title = rel.note || "";
    li.append(name, status);
    li.addEventListener("click", () => selectCharacter(rel.character_id, rel.name));
    relList.appendChild(li);
  }
  loadNotes();
  loadHistory();
}

const NOTE_GROUPS = [
  ["state", "États"],
  ["belief", "Ce qu'il sait et croit"],
  ["goal", "Ses buts"],
];

async function loadNotes() {
  if (!selectedCharacterId) return;
  const res = await fetch(`/api/characters/${selectedCharacterId}/traits`);
  const notes = res.ok ? await res.json() : [];
  const container = $("detail-notes");
  container.innerHTML = "";
  const grouped = {};
  for (const note of notes) {
    (grouped[note.kind || "state"] ||= []).push(note);
  }
  const kinds = [
    ...NOTE_GROUPS.map(([kind]) => kind).filter((kind) => grouped[kind]?.length),
    ...Object.keys(grouped).filter((kind) => !NOTE_GROUPS.some(([k]) => k === kind) && grouped[kind]?.length),
  ];
  if (kinds.length === 0) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Aucune note.";
    container.appendChild(p);
  }
  for (const kind of kinds) {
    const label = NOTE_GROUPS.find(([k]) => k === kind)?.[1] || kind;
    const title = document.createElement("p");
    title.className = "note-kind";
    title.textContent = label;
    container.appendChild(title);
    for (const note of grouped[kind]) {
      const row = document.createElement("div");
      row.className = "note-row";
      const text = document.createElement("span");
      text.textContent = note.trait;
      text.title = formatTime(note.start_time);
      const actions = document.createElement("span");
      actions.className = "note-actions";
      const edit = document.createElement("button");
      edit.textContent = "✎";
      edit.title = "Modifier la note";
      edit.addEventListener("click", () => startNoteEdit(note));
      const del = document.createElement("button");
      del.textContent = "✕";
      del.title = "Retirer la note";
      del.addEventListener("click", async () => {
        await fetch(`/api/traits/${note.id}`, { method: "DELETE" });
        if (editingNoteId === note.id) resetNoteEdit();
        loadNotes();
      });
      actions.append(edit, del);
      row.append(text, actions);
      container.appendChild(row);
    }
  }
}

let editingNoteId = null;

function startNoteEdit(note) {
  editingNoteId = note.id;
  $("note-kind").value = note.kind || "state";
  $("note-text").value = note.trait;
  $("note-edit-note").textContent = `Modification de la note #${note.id}`;
  $("note-edit-note").classList.remove("hidden");
  $("note-edit-cancel").classList.remove("hidden");
  $("note-submit").textContent = "Enregistrer";
  $("note-text").focus();
}

function resetNoteEdit() {
  editingNoteId = null;
  $("note-edit-note").classList.add("hidden");
  $("note-edit-cancel").classList.add("hidden");
  $("note-submit").textContent = "Ajouter la note";
}

$("note-edit-cancel").addEventListener("click", () => {
  resetNoteEdit();
  $("note-text").value = "";
});

$("note-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedCharacterId) return;
  const text = $("note-text").value.trim();
  if (!text) return;
  const body = JSON.stringify({ trait: text, kind: $("note-kind").value });
  if (editingNoteId) {
    await fetch(`/api/traits/${editingNoteId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body,
    });
    resetNoteEdit();
  } else {
    await fetch(`/api/characters/${selectedCharacterId}/traits`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
    });
  }
  $("note-text").value = "";
  loadNotes();
});

async function loadHistory() {
  if (!selectedCharacterId) return;
  const res = await fetch(`/api/characters/${selectedCharacterId}/history`);
  const entries = res.ok ? await res.json() : [];
  const list = $("detail-history");
  list.innerHTML = "";
  if (entries.length === 0) {
    const li = document.createElement("li");
    li.className = "muted";
    li.textContent = "Rien encore.";
    list.appendChild(li);
    return;
  }
  const tags = { move: "🚶", interaction: "💬", mutation: "🔧" };
  const showMoves = $("history-show-moves").checked;
  for (const entry of entries.filter((e) => showMoves || e.type !== "move").slice(0, 40)) {
    const li = document.createElement("li");
    const period = entry.time_end
      ? `${formatTime(entry.timestamp_world)} → ${formatTime(entry.time_end)}`
      : formatTime(entry.timestamp_world);
    li.textContent = `${tags[entry.type] || "📌"} ${period} — ${entry.summary}`;
    list.appendChild(li);
  }
}

$("detail-mutate").addEventListener("click", () => {
  if (!selectedCharacterId) return;
  const name = $("detail-name").textContent.replace(" (toi)", "");
  askMutation(`${name} : `);
});

async function loadLocations() {
  const res = await fetch("/api/locations");
  locations = await res.json();
  renderLocationTree();
  fillParentSelects();
  renderSessionPicker();
}

function fillParentSelects() {
  const sessionLoc = $("session-location");
  const current = sessionLoc.value;
  sessionLoc.innerHTML = '<option value="">Aucun (scène floue)</option>';
  for (const l of locations) {
    const opt = document.createElement("option");
    opt.value = l.id;
    opt.textContent = l.name;
    sessionLoc.appendChild(opt);
  }
  sessionLoc.value = current;
  for (const [selectId, withRoot] of [["loc-parent", true], ["loc-edit-parent", true], ["sched-location", false], ["ov-location", false]]) {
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

$("detail-persona").addEventListener("click", async () => {
  if (!selectedCharacterId) return;
  const state = await (await fetch("/api/state")).json();
  const c = state.characters.find((x) => x.id === selectedCharacterId);
  if (!c) return;
  const res = await fetch(`/api/characters/${selectedCharacterId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ is_user: !c.is_user }),
  });
  if (!res.ok) {
    const detail = (await res.json()).detail || res.statusText;
    alert(`Modification impossible : ${detail}`);
    return;
  }
  await refresh();
  loadCharacterDetail();
});

$("detail-adapt").addEventListener("click", () => {
  $("detail-adapt-form").classList.toggle("hidden");
});

$("detail-adapt-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedCharacterId) return;
  const instruction = $("detail-adapt-instruction").value.trim();
  if (!instruction) {
    $("detail-adapt-status").textContent = "Décris d'abord l'adaptation souhaitée.";
    return;
  }
  $("detail-adapt-status").textContent =
    "Adaptation en cours : deux appels au LLM (recherche du monde, puis mise à jour). Ça peut prendre une minute…";
  try {
    const res = await fetch(`/api/characters/${selectedCharacterId}/adapt`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instruction }),
    });
    if (!res.ok) {
      const data = await res.json();
      $("detail-adapt-status").textContent = `⚠️ Adaptation : ${data.detail || res.statusText}`;
      return;
    }
    const data = await res.json();
    const rejected = data.rejected?.length ? ` (${data.rejected.length} élément(s) rejeté(s))` : "";
    $("detail-adapt-status").textContent = `Personnage adapté${rejected}.`;
    $("detail-adapt-instruction").value = "";
    await refresh();
    loadCharacterDetail();
  } catch (err) {
    $("detail-adapt-status").textContent = `⚠️ Erreur réseau : ${err}`;
  }
});

$("detail-edit").addEventListener("click", () => {
  $("detail-edit-form").classList.toggle("hidden");
});

$("move-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedCharacterId) return;
  const locationId = Number($("move-location").value);
  if (!locationId) {
    $("move-status").textContent = "Choisis un lieu d'abord.";
    return;
  }
  try {
    const res = await fetch(`/api/characters/${selectedCharacterId}/move`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        location_id: locationId,
        reason: $("move-reason").value.trim(),
      }),
    });
    if (!res.ok) {
      const data = await res.json();
      $("move-status").textContent = `⚠️ ${data.detail || res.statusText}`;
      return;
    }
    const data = await res.json();
    $("move-status").textContent = data.summary || "Personnage déplacé.";
    await refresh();
    loadCharacterDetail();
  } catch (err) {
    $("move-status").textContent = `⚠️ Erreur réseau : ${err}`;
  }
});

$("detail-edit-cancel").addEventListener("click", () => {
  $("detail-edit-form").classList.add("hidden");
});

$("detail-edit-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedCharacterId) return;
  const res = await fetch(`/api/characters/${selectedCharacterId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: $("detail-edit-name").value.trim(),
      description: $("detail-edit-description").value,
      personality: $("detail-edit-personality").value,
      home_location_id: $("detail-edit-home").value ? Number($("detail-edit-home").value) : null,
    }),
  });
  if (!res.ok) {
    const detail = (await res.json()).detail || res.statusText;
    alert(`Modification impossible : ${detail}`);
    return;
  }
  $("detail-edit-form").classList.add("hidden");
  await refresh();
  loadCharacterDetail();
});

$("detail-delete").addEventListener("click", async () => {
  if (!selectedCharacterId) return;
  if (!confirm(`Supprimer ${$("detail-name").textContent} ?`)) return;
  const res = await fetch(`/api/characters/${selectedCharacterId}`, { method: "DELETE" });
  if (!res.ok) {
    const detail = (await res.json()).detail || res.statusText;
    alert(`Suppression impossible : ${detail}`);
    return;
  }
  selectedCharacterId = null;
  showChat();
  await refresh();
});

$("history-show-moves").addEventListener("change", loadHistory);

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
      const editBtn = document.createElement("button");
      editBtn.textContent = "✎";
      editBtn.title = "Modifier";
      editBtn.addEventListener("click", () => {
        editingLocationId = l.id;
        $("loc-edit-name").value = l.name;
        $("loc-edit-desc").value = l.description || "";
        $("loc-edit-parent").value = l.parent_id ?? "";
        $("location-edit-form").classList.remove("hidden");
        $("loc-edit-name").focus();
      });
      const delBtn = document.createElement("button");
      delBtn.textContent = "✕";
      delBtn.title = "Supprimer";
      delBtn.addEventListener("click", async () => {
        if (!confirm(`Supprimer le lieu « ${l.name} » ?`)) return;
        const res = await fetch(`/api/locations/${l.id}`, { method: "DELETE" });
        if (!res.ok) {
          const detail = (await res.json()).detail || res.statusText;
          alert(`Suppression impossible : ${detail}`);
          return;
        }
        await loadLocations();
      });
      actions.append(editBtn, delBtn, addBtn);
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
    const edit = document.createElement("button");
    edit.textContent = "✎";
    edit.title = "Modifier la règle";
    edit.addEventListener("click", () => startScheduleEdit(rule));
    const del = document.createElement("button");
    del.textContent = "✕";
    del.addEventListener("click", async () => {
      await fetch(`/api/schedules/${rule.id}`, { method: "DELETE" });
      if (editingScheduleId === rule.id) resetScheduleEdit();
      loadSchedules();
    });
    li.append(edit, del);
    list.appendChild(li);
  }
  for (const ov of data.overrides) {
    const li = document.createElement("li");
    li.className = "override";
    const loc = locations.find((l) => l.id === ov.location_id);
    const slot = ov.start_time && ov.end_time ? ` ${ov.start_time}–${ov.end_time}` : "";
    li.textContent = `⚠ ${ov.date_start} → ${ov.date_end}${slot} : ${ov.reason || loc?.name || ov.activity || "absence"}`;
    const edit = document.createElement("button");
    edit.textContent = "✎";
    edit.title = "Modifier l'exception";
    edit.addEventListener("click", () => startOverrideEdit(ov));
    const del = document.createElement("button");
    del.textContent = "✕";
    del.addEventListener("click", async () => {
      await fetch(`/api/overrides/${ov.id}`, { method: "DELETE" });
      if (editingOverrideId === ov.id) resetOverrideEdit();
      loadSchedules();
    });
    li.append(edit, del);
    list.appendChild(li);
  }
  renderCalendar(data.schedules, data.overrides);
}

function locationHue(locId) {
  return ((locId ?? 0) * 137 + 25) % 360;
}

function renderCalendar(schedules, overrides) {
  const cal = $("calendar-view");
  cal.innerHTML = "";
  const base = worldTime ? new Date(worldTime) : new Date();
  const monday = new Date(base.getFullYear(), base.getMonth(), base.getDate() - ((base.getDay() + 6) % 7));
  const weekDays = [];
  for (let i = 0; i < 7; i++) {
    const d = new Date(monday);
    d.setDate(monday.getDate() + i);
    weekDays.push(d);
  }
  const days = ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"];
  const corner = document.createElement("span");
  corner.className = "cal-head";
  cal.appendChild(corner);
  for (let i = 0; i < 7; i++) {
    const head = document.createElement("span");
    head.className = "cal-head";
    head.textContent = `${days[i]} ${weekDays[i].getDate()}`;
    cal.appendChild(head);
  }
  for (let hour = 0; hour < 24; hour++) {
    const label = document.createElement("span");
    label.className = "cal-hour";
    label.style.gridRow = hour + 2;
    label.textContent = hour % 2 === 0 ? `${String(hour).padStart(2, "0")}h` : "";
    cal.appendChild(label);
    for (let day = 1; day <= 7; day++) {
      const cell = document.createElement("span");
      cell.className = "cal-cell";
      cell.style.gridRow = hour + 2;
      cell.style.gridColumn = day + 1;
      cal.appendChild(cell);
    }
  }
  for (const rule of schedules) {
    const startHour = timeToHours(rule.start_time);
    const endHour = timeToHours(rule.end_time);
    if (endHour <= startHour) continue;
    const loc = locations.find((l) => l.id === rule.location_id);
    const hue = locationHue(rule.location_id);
    for (const day of rule.days.split(",")) {
      const block = document.createElement("div");
      block.className = "cal-block";
      block.style.gridColumn = String(Number(day) + 1);
      block.style.gridRow = `${Math.floor(startHour) + 2} / ${Math.floor(endHour) + 2}`;
      block.style.background = `hsla(${hue}, 55%, 45%, .35)`;
      block.style.borderColor = `hsla(${hue}, 55%, 60%, .8)`;
      block.textContent = rule.activity || loc?.name || "";
      block.title = `${formatDays(rule.days)} ${rule.start_time}–${rule.end_time} : ${loc?.name || "—"}${rule.activity ? ` (${rule.activity})` : ""}`;
      cal.appendChild(block);
    }
  }
  for (const ov of overrides || []) {
    const from = new Date(`${ov.date_start}T00:00`);
    const to = new Date(`${ov.date_end}T00:00`);
    if (isNaN(from) || isNaN(to)) continue;
    const loc = locations.find((l) => l.id === ov.location_id);
    const hue = locationHue(ov.location_id);
    const hasHours = Boolean(ov.start_time && ov.end_time);
    const startHour = hasHours ? timeToHours(ov.start_time) : 0;
    const endHour = hasHours ? timeToHours(ov.end_time) : 24;
    if (endHour <= startHour) continue;
    for (let i = 0; i < 7; i++) {
      if (weekDays[i] < from || weekDays[i] > to) continue;
      const block = document.createElement("div");
      block.className = "cal-block cal-override";
      block.style.gridColumn = String(i + 2);
      block.style.gridRow = `${Math.floor(startHour) + 2} / ${Math.floor(endHour) + 2}`;
      block.style.background = `hsla(${hue}, 55%, 45%, .45)`;
      block.style.borderColor = `hsla(${hue}, 55%, 60%, .9)`;
      block.textContent = ov.reason || ov.activity || loc?.name || "exception";
      block.title = `Exception du ${ov.date_start} au ${ov.date_end}${hasHours ? ` ${ov.start_time}–${ov.end_time}` : ""} : ${loc?.name || "—"}${ov.activity ? ` (${ov.activity})` : ""}${ov.reason ? ` — ${ov.reason}` : ""}`;
      cal.appendChild(block);
    }
  }
  const sunday = weekDays[6];
  const sameMonth = monday.getMonth() === sunday.getMonth() && monday.getFullYear() === sunday.getFullYear();
  const startLabel = sameMonth ? `${monday.getDate()}` : `${monday.getDate()} ${FR_MONTHS[monday.getMonth()]}`;
  $("schedule-title").textContent =
    `Emploi du temps — semaine du ${startLabel} au ${sunday.getDate()} ${FR_MONTHS[sunday.getMonth()]} ${sunday.getFullYear()}`;
}

function timeToHours(value) {
  const [h, m] = value.split(":").map(Number);
  return h + m / 60;
}

let editingOverrideId = null;

function startOverrideEdit(ov) {
  editingOverrideId = ov.id;
  $("ov-start").value = ov.date_start;
  $("ov-end").value = ov.date_end;
  $("ov-location").value = ov.location_id ?? "";
  $("ov-reason").value = ov.reason || "";
  $("ov-time-start").value = ov.start_time || "";
  $("ov-time-end").value = ov.end_time || "";
  $("ov-edit-note").textContent = `Modification de l'exception #${ov.id}`;
  $("ov-edit-note").classList.remove("hidden");
  $("ov-edit-cancel").classList.remove("hidden");
  $("ov-submit").textContent = "Enregistrer";
}

function resetOverrideEdit() {
  editingOverrideId = null;
  $("ov-edit-note").classList.add("hidden");
  $("ov-edit-cancel").classList.add("hidden");
  $("ov-submit").textContent = "Ajouter l'exception";
}

$("ov-edit-cancel").addEventListener("click", () => {
  resetOverrideEdit();
  $("ov-reason").value = "";
  $("ov-time-start").value = "";
  $("ov-time-end").value = "";
});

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

let editingScheduleId = null;

function startScheduleEdit(rule) {
  editingScheduleId = rule.id;
  daysRow.querySelectorAll("input").forEach((input) => {
    input.checked = rule.days.split(",").includes(input.value);
  });
  $("sched-start").value = rule.start_time;
  $("sched-end").value = rule.end_time;
  $("sched-location").value = rule.location_id ?? "";
  $("sched-activity").value = rule.activity || "";
  $("sched-edit-note").textContent = `Modification de la règle #${rule.id}`;
  $("sched-edit-note").classList.remove("hidden");
  $("sched-edit-cancel").classList.remove("hidden");
  $("sched-submit").textContent = "Enregistrer";
}

function resetScheduleEdit() {
  editingScheduleId = null;
  daysRow.querySelectorAll("input").forEach((input, index) => {
    input.checked = index < 5;
  });
  $("sched-edit-note").classList.add("hidden");
  $("sched-edit-cancel").classList.add("hidden");
  $("sched-submit").textContent = "Ajouter la règle";
}

$("sched-edit-cancel").addEventListener("click", () => {
  resetScheduleEdit();
  $("sched-activity").value = "";
});

$("schedule-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedCharacterId) return;
  const days = [...daysRow.querySelectorAll("input:checked")].map((i) => i.value).join(",");
  if (!days) return;
  const body = JSON.stringify({
    days,
    start_time: $("sched-start").value,
    end_time: $("sched-end").value,
    location_id: $("sched-location").value || null,
    activity: $("sched-activity").value,
  });
  if (editingScheduleId) {
    await fetch(`/api/schedules/${editingScheduleId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body,
    });
    resetScheduleEdit();
  } else {
    await fetch(`/api/characters/${selectedCharacterId}/schedules`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
    });
  }
  $("sched-activity").value = "";
  loadSchedules();
});

$("override-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedCharacterId) return;
  const body = JSON.stringify({
    date_start: $("ov-start").value,
    date_end: $("ov-end").value,
    location_id: $("ov-location").value || null,
    reason: $("ov-reason").value,
    start_time: $("ov-time-start").value || null,
    end_time: $("ov-time-end").value || null,
  });
  if (editingOverrideId) {
    await fetch(`/api/overrides/${editingOverrideId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body,
    });
    resetOverrideEdit();
  } else {
    await fetch(`/api/characters/${selectedCharacterId}/overrides`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
    });
  }
  $("ov-reason").value = "";
  $("ov-time-start").value = "";
  $("ov-time-end").value = "";
  loadSchedules();
});

$("char-gen-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const traits = $("char-gen-traits").value.trim();
  const status = $("chargen-status");
  if (!traits) {
    status.textContent = "Décris d'abord les gros traits du personnage.";
    $("char-gen-traits").focus();
    return;
  }
  const genBtn = $("char-gen-form").querySelector("button");
  genBtn.disabled = true;
  genBtn.textContent = "Création…";
  status.textContent = "Création en cours : deux appels au LLM (recherche du monde, puis fiche). Ça peut prendre une minute…";
  try {
    const res = await fetch("/api/characters/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instruction: traits }),
    });
    const data = await res.json();
    if (!res.ok) {
      status.textContent = `⚠️ Création : ${data.detail || res.statusText}`;
      return;
    }
    $("char-gen-traits").value = "";
    const parts = [`Personnage créé : ${data.name}`];
    if (data.home) parts.push(`domicile : ${data.home}`);
    if (data.details?.length) parts.push(data.details.join(" ; "));
    if (data.rejected?.length) parts.push(`rejetée(s) : ${data.rejected.join(" ; ")}`);
    status.textContent = parts.join(" | ");
    await refresh();
    selectCharacter(data.id, data.name);
  } catch (err) {
    status.textContent = `⚠️ Erreur réseau : ${err}`;
  } finally {
    genBtn.disabled = false;
    genBtn.textContent = "Compléter avec l'IA";
  }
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
      is_user: $("char-is-user").checked,
    }),
  });
  $("char-name").value = "";
  $("char-desc").value = "";
  $("char-personality").value = "";
  $("char-is-user").checked = false;
  await refresh();
});

let editingLocationId = null;

$("location-edit-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!editingLocationId) return;
  const res = await fetch(`/api/locations/${editingLocationId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: $("loc-edit-name").value.trim(),
      description: $("loc-edit-desc").value,
      parent_id: $("loc-edit-parent").value ? Number($("loc-edit-parent").value) : null,
    }),
  });
  if (!res.ok) {
    const detail = (await res.json()).detail || res.statusText;
    alert(`Modification impossible : ${detail}`);
    return;
  }
  $("location-edit-form").classList.add("hidden");
  editingLocationId = null;
  await refresh();
});

$("loc-edit-cancel").addEventListener("click", () => {
  $("location-edit-form").classList.add("hidden");
  editingLocationId = null;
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
  const events = (await eventsRes.json()).map((e) => ({
    ...e,
    tag: e.kind === "skip" || e.kind === "skip_global" ? "⏩" : e.kind === "mutation" ? "🔧" : "📌",
  }));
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
    li.title = "Cliquer pour demander une mutation au LLM";
    li.addEventListener("click", () => askMutation(e.summary));
    list.appendChild(li);
  }
}

async function askMutation(prefill = "") {
  $("mutate-instruction").value = prefill || "";
  $("mutate-status").textContent = "";
  $("mutate-modal").classList.remove("hidden");
  $("mutate-instruction").focus();
}

$("mutate-cancel").addEventListener("click", () => {
  $("mutate-modal").classList.add("hidden");
});

$("mutate-modal").addEventListener("click", (event) => {
  if (event.target === $("mutate-modal")) {
    $("mutate-modal").classList.add("hidden");
  }
});

$("mutate-confirm").addEventListener("click", async () => {
  const instruction = $("mutate-instruction").value.trim();
  if (!instruction) {
    $("mutate-status").textContent = "Décris la modification souhaitée.";
    return;
  }
  $("mutate-confirm").disabled = true;
  $("mutate-status").textContent = "Mutation en cours…";
  try {
    const res = await fetch("/api/mutate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instruction, session_id: sessionId }),
    });
    const data = await res.json();
    if (!res.ok) {
      $("mutate-status").textContent = `⚠️ Mutation : ${data.detail || res.statusText}`;
      return;
    }
    const parts = [];
    if (data.applied.length) parts.push(`appliquée(s) : ${data.applied.join(" ; ")}`);
    if (data.rejected.length) parts.push(`rejetée(s) : ${data.rejected.join(" ; ")}`);
    $("session-status").textContent = parts.length
      ? `Mutation — ${parts.join(" | ")} |`
      : "Mutation : rien à appliquer.";
    $("mutate-modal").classList.add("hidden");
    await refresh();
    if (selectedCharacterId) {
      loadCharacterDetail();
      loadSchedules();
    }
  } catch (err) {
    $("mutate-status").textContent = `⚠️ Erreur réseau : ${err}`;
  } finally {
    $("mutate-confirm").disabled = false;
  }
});

$("mutate-btn").addEventListener("click", () => askMutation());

async function runExtraction() {
  if (!sessionId) {
    $("session-status").textContent = "Ouvrez une session d'abord.";
    return false;
  }
  $("extract-btn").disabled = true;
  $("end-scene-btn").disabled = true;
  $("session-status").textContent = "Extraction en cours…";
  try {
    const res = await fetch(`/api/sessions/${sessionId}/extract/propose`, { method: "POST" });
    if (!res.ok) {
      const detail = (await res.json()).detail || res.statusText;
      $("session-status").textContent = `⚠️ Extraction : ${detail}`;
      return false;
    }
    const proposals = await res.json();
    if (!proposals.processed) {
      $("session-status").textContent = "Rien de nouveau à extraire.";
      return true;
    }
    return await openReviewModal([proposals]);
  } catch (err) {
    $("session-status").textContent = `⚠️ Erreur réseau : ${err}`;
    return false;
  } finally {
    $("extract-btn").disabled = false;
    $("end-scene-btn").disabled = false;
  }
}

$("extract-btn").addEventListener("click", runExtraction);

let reviewEnvelopes = [];
let reviewResolve = null;

function reviewInput(value, placeholder, onInput) {
  const input = document.createElement("input");
  input.type = "text";
  input.value = value == null ? "" : value;
  if (placeholder) input.placeholder = placeholder;
  if (onInput) input.addEventListener("input", (e) => onInput(e.target.value));
  return input;
}

function reviewArea(value, placeholder, onInput, rows = 2) {
  const ta = document.createElement("textarea");
  ta.rows = rows;
  ta.value = value == null ? "" : value;
  if (placeholder) ta.placeholder = placeholder;
  if (onInput) ta.addEventListener("input", (e) => onInput(e.target.value));
  return ta;
}

function reviewField(label, input, wide = false) {
  const wrap = document.createElement("label");
  wrap.className = wide ? "review-field wide" : "review-field";
  const span = document.createElement("span");
  span.textContent = label;
  wrap.append(span, input);
  return wrap;
}

function reviewRow(onDelete) {
  const card = document.createElement("div");
  card.className = "review-item";
  const fields = document.createElement("div");
  fields.className = "review-fields";
  const del = document.createElement("button");
  del.type = "button";
  del.className = "msg-btn";
  del.textContent = "🗑";
  del.title = "Retirer";
  del.addEventListener("click", onDelete);
  card.append(fields, del);
  return { card, fields };
}

function statusSection(env) {
  const current = env.current || [];
  const norm = (s) => String(s || "").trim().toLowerCase();
  const relKey = (a, b) => [norm(a), norm(b)].sort().join("|");
  const touched = new Set();
  const labels = new Map();
  const additions = new Map();
  const addAddition = (label, kind, text) => {
    if (!label || !text) return;
    const key = norm(label);
    touched.add(key);
    labels.set(key, label);
    if (!additions.has(key)) additions.set(key, []);
    additions.get(key).push({ kind, text });
  };
  const removedTexts = new Set();
  const removedRels = new Set();
  const updatedRels = new Map();
  for (const item of env.notes || []) addAddition(item.character, item.kind || "state", (item.content || "").trim());
  for (const item of env.closes || []) {
    if ((item.text || "").trim()) {
      const key = norm(item.character);
      touched.add(key);
      labels.set(key, item.character);
      removedTexts.add(`${key}|${norm(item.text)}`);
      if ((item.trace || "").trim()) addAddition(item.character, "state", item.trace.trim());
    } else if (item.a && item.b) {
      const key = relKey(item.a, item.b);
      touched.add(norm(item.a));
      touched.add(norm(item.b));
      labels.set(norm(item.a), item.a);
      labels.set(norm(item.b), item.b);
      removedRels.add(key);
    }
  }
  for (const item of env.mutations || []) {
    if (item.kind !== "relation_update") continue;
    const [a, b] = item.characters || [];
    if (!a || !b) continue;
    const key = relKey(a, b);
    touched.add(norm(a));
    touched.add(norm(b));
    labels.set(norm(a), a);
    labels.set(norm(b), b);
    updatedRels.set(key, item.status || "");
  }
  if (!touched.size) return null;
  const groups = new Map();
  for (const item of current) {
    const key = norm(item.character);
    if (!touched.has(key)) continue;
    if (!groups.has(key)) groups.set(key, item.character);
  }
  for (const key of touched) {
    if (!groups.has(key)) groups.set(key, labels.get(key) || key);
  }
  const rows = [];
  for (const [key, label] of groups) {
    const row = document.createElement("div");
    row.className = "review-status";
    const name = document.createElement("span");
    name.className = "review-status-name";
    name.textContent = label;
    const lines = document.createElement("span");
    for (const item of current.filter((c) => norm(c.character) === key)) {
      const line = document.createElement("span");
      const since = item.since ? ` (depuis ${item.since})` : "";
      if (item.kind === "relation") {
        const rkey = relKey(...item.character.split(" — "));
        if (removedRels.has(rkey)) {
          line.className = "review-removed";
          line.textContent = `supprimé · relation : ${item.text}${since}`;
        } else if (updatedRels.has(rkey)) {
          line.className = "review-modified";
          line.textContent = `modifié · relation : ${item.text}${since} → ${updatedRels.get(rkey)}`;
        } else {
          line.textContent = `relation : ${item.text}${since}`;
        }
      } else if (removedTexts.has(`${key}|${norm(item.text)}`)) {
        line.className = "review-removed";
        line.textContent = `supprimé · ${item.kind} : ${item.text}${since}`;
      } else {
        line.textContent = `${item.kind} : ${item.text}${since}`;
      }
      lines.append(line);
    }
    for (const add of additions.get(key) || []) {
      const line = document.createElement("span");
      line.className = "review-added";
      line.textContent = `ajouté · ${add.kind} : ${add.text}`;
      lines.append(line);
    }
    row.append(name, lines);
    rows.push(row);
  }
  return reviewSection("Statuts modifiés", rows);
}

function reviewSection(title, rows) {
  const box = document.createElement("div");
  box.className = "review-section";
  const h = document.createElement("h4");
  h.textContent = title;
  box.append(h, ...rows);
  return box;
}

function openReviewModal(envelopes) {
  reviewEnvelopes = JSON.parse(JSON.stringify(envelopes));
  const body = $("review-body");
  body.innerHTML = "";
  for (const env of reviewEnvelopes) {
    env._mutationInputs = [];
    const box = document.createElement("div");
    box.className = "review-session";
    if (reviewEnvelopes.length > 1) {
      const h = document.createElement("h4");
      h.textContent = `Session #${env.session_id}`;
      box.append(h);
    }
    const status = statusSection(env);
    if (status) box.append(status);

    const hasProposals = env.interactions.length || env.events.length || env.notes.length
      || (env.closes || []).length || (env.mutations || []).length;
    if (!status && !hasProposals) {
      const notice = document.createElement("p");
      notice.className = "review-empty";
      notice.textContent = "Aucune proposition exploitable : la réponse du LLM était vide, illisible ou tronquée. « Ignorer » marquera les messages comme traités sans rien appliquer.";
      box.append(notice);
      if (env.raw_reply) {
        const details = document.createElement("details");
        const summary = document.createElement("summary");
        summary.textContent = "Réponse brute reçue du LLM (debug)";
        const pre = document.createElement("pre");
        pre.className = "review-raw";
        pre.textContent = env.raw_reply;
        details.append(summary, pre);
        box.append(details);
      }
    }
    env._box = box;

    const interactionRows = env.interactions.map((item) => {
      const { card, fields } = reviewRow(() => { item._deleted = true; card.remove(); });
      fields.append(
        reviewField("Qui", reviewInput((item.characters || []).join(", "), "Nom1, Nom2", (v) => { item.characters = v.split(",").map((s) => s.trim()).filter(Boolean); })),
        reviewField("Lieu", reviewInput(item.location, "lieu", (v) => { item.location = v; })),
        reviewField("Début", reviewInput(item.start, "AAAA-MM-JJTHH:MM", (v) => { item.start = v; })),
        reviewField("Fin", reviewInput(item.end, null, (v) => { item.end = v; })),
        reviewField("Importance", reviewInput(item.importance, "1-3", (v) => { item.importance = Number(v) || 1; })),
        reviewField("Résumé", reviewArea(item.summary, "résumé", (v) => { item.summary = v; }), true)
      );
      return card;
    });
    if (interactionRows.length) box.append(reviewSection("Interactions", interactionRows));

    const eventRows = env.events.map((item) => {
      const { card, fields } = reviewRow(() => { item._deleted = true; card.remove(); });
      fields.append(
        reviewField("Qui", reviewInput((item.characters || []).join(", "), "Nom", (v) => { item.characters = v.split(",").map((s) => s.trim()).filter(Boolean); })),
        reviewField("Début", reviewInput(item.start, null, (v) => { item.start = v; })),
        reviewField("Fin", reviewInput(item.end, null, (v) => { item.end = v; })),
        reviewField("Importance", reviewInput(item.importance, "1-3", (v) => { item.importance = Number(v) || 1; })),
        reviewField("Fait", reviewArea(item.summary, "résumé", (v) => { item.summary = v; }), true)
      );
      return card;
    });
    if (eventRows.length) box.append(reviewSection("Faits", eventRows));

    const noteRows = env.notes.map((item) => {
      const { card, fields } = reviewRow(() => { item._deleted = true; card.remove(); });
      const kind = document.createElement("select");
      for (const k of ["state", "belief", "goal"]) {
        const opt = document.createElement("option");
        opt.value = k;
        opt.textContent = k;
        kind.append(opt);
      }
      kind.value = item.kind || "state";
      kind.addEventListener("change", () => { item.kind = kind.value; });
      fields.append(
        reviewField("Pers.", reviewInput(item.character, "Nom", (v) => { item.character = v; })),
        reviewField("Type", kind),
        reviewField("Contenu", reviewArea(item.content, "texte", (v) => { item.content = v; }), true)
      );
      return card;
    });
    env._noteRows = noteRows;
    env._noteBox = reviewSection("Notes", noteRows);
    if (noteRows.length) box.append(env._noteBox);

    const closeRows = (env.closes || []).map((item) => {
      const { card, fields } = reviewRow(() => { item._deleted = true; card.remove(); });
      if (item.a || item.b) {
        fields.append(
          reviewField("Entre", reviewInput(item.a, "NomA", (v) => { item.a = v.trim(); })),
          reviewField("Et", reviewInput(item.b, "NomB", (v) => { item.b = v.trim(); })),
          reviewField("Note", reviewArea(item.note || "", "optionnel", (v) => { item.note = v; }), true)
        );
      } else {
        fields.append(
          reviewField("Pers.", reviewInput(item.character, "Nom", (v) => { item.character = v; })),
          reviewField("Libellé", reviewArea(item.text, "libellé exact", (v) => { item.text = v; }), true),
          reviewField("Trace", reviewArea(item.trace || "", "ce qui reste vrai", (v) => { item.trace = v; }), true)
        );
      }
      return card;
    });
    if (closeRows.length) box.append(reviewSection("Fermetures", closeRows));

    body.append(box);
  }
  $("review-modal").classList.remove("hidden");
  return new Promise((resolve) => { reviewResolve = resolve; });
}

function closeReviewModal(result) {
  $("review-modal").classList.add("hidden");
  if (reviewResolve) {
    reviewResolve(result);
    reviewResolve = null;
  }
  reviewEnvelopes = [];
}

async function submitReview(discard) {
  const envelopes = reviewEnvelopes;
  closeReviewModal(!discard);
  for (const env of envelopes) {
    if (discard) {
      env.interactions = [];
      env.events = [];
      env.notes = [];
      env.closes = [];
      env.mutations = [];
    } else {
      env.interactions = (env.interactions || []).filter((i) => !i._deleted && (i.summary || "").trim());
      env.events = (env.events || []).filter((i) => !i._deleted && (i.summary || "").trim());
      env.notes = (env.notes || []).filter((i) => !i._deleted && (i.content || "").trim());
      env.closes = (env.closes || []).filter(
        (i) => !i._deleted && ((i.text || "").trim() || ((i.a || "").trim() && (i.b || "").trim()))
      );
    }
    try {
      const res = await fetch(`/api/sessions/${env.session_id}/extract/apply`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(env),
      });
      if (res.ok) {
        const data = await res.json();
        if (!discard) {
          const rejected = data.mutations_rejected ? `, ${data.mutations_rejected} rejetée(s)` : "";
          const closed = data.closes ? `, ${data.closes} fermeture(s)` : "";
          $("session-status").textContent = `Extraction appliquée : ${data.interactions} échange(s), ${data.events} fait(s), ${data.notes} note(s)${closed}, ${data.mutations} mutation(s)${rejected}.`;
        }
      } else {
        $("session-status").textContent = `⚠️ Application : ${(await res.json()).detail || res.statusText}`;
      }
    } catch (err) {
      $("session-status").textContent = `⚠️ Erreur réseau : ${err}`;
    }
  }
  await loadEvents();
}

$("review-apply").addEventListener("click", () => submitReview(false));
$("review-discard").addEventListener("click", () => submitReview(true));

$("review-add-note").addEventListener("click", () => {
  const env = reviewEnvelopes[0];
  if (!env) return;
  const item = { character: "", kind: "state", content: "" };
  env.notes.push(item);
  if (!env._noteBox.isConnected) env._box.append(env._noteBox);
  const { card, fields } = reviewRow(() => { item._deleted = true; card.remove(); });
  fields.append(
    reviewField("Pers.", reviewInput(item.character, "Nom", (v) => { item.character = v; })),
    reviewField("Type", (() => {
      const kind = document.createElement("select");
      for (const k of ["state", "belief", "goal"]) {
        const opt = document.createElement("option");
        opt.value = k;
        opt.textContent = k;
        kind.append(opt);
      }
      kind.addEventListener("change", () => { item.kind = kind.value; });
      return kind;
    })()),
    reviewField("Contenu", reviewArea(item.content, "texte", (v) => { item.content = v; }), true)
  );
  env._noteBox.append(card);
});

$("debug-prompt-btn").addEventListener("click", async () => {
  if (!sessionId) {
    $("session-status").textContent = "Ouvrez une session d'abord.";
    return;
  }
  $("prompt-modal").classList.remove("hidden");
  const body = $("prompt-body");
  body.textContent = "Chargement…";
  const res = await fetch(`/api/sessions/${sessionId}/debug/prompt`);
  if (!res.ok) {
    body.textContent = "Erreur lors de la récupération du prompt.";
    return;
  }
  const data = await res.json();
  body.innerHTML = "";
  const info = document.createElement("p");
  info.textContent = `Temps in-world : ${formatTime(data.world_time)}`;
  body.append(info);
  for (const p of data.prompts) {
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = p.character;
    const pre = document.createElement("pre");
    pre.textContent = p.system_prompt;
    details.append(summary, pre);
    body.append(details);
  }
});

$("prompt-cancel").addEventListener("click", () => {
  $("prompt-modal").classList.add("hidden");
});

$("prompt-modal").addEventListener("click", (event) => {
  if (event.target === $("prompt-modal")) {
    $("prompt-modal").classList.add("hidden");
  }
});

async function closeSession() {
  sessionId = null;
  sceneClockStart = null;
  localStorage.removeItem("townengine_session");
  messagesEl.innerHTML = "";
  $("session-status").textContent = "";
  await loadParticipants();
  pickerTouched = false;
  renderSessionPicker();
}

const moveSceneSelection = new Set();

$("end-scene-btn").addEventListener("click", async () => {
  const state = await (await fetch("/api/state")).json();
  worldCharacters = state.characters;
  moveSceneSelection.clear();
  for (const m of sceneMembers) moveSceneSelection.add(m.id);
  const select = $("move-scene-location");
  select.innerHTML = "";
  const empty = document.createElement("option");
  empty.value = "";
  empty.textContent = "— Terminer ici —";
  select.appendChild(empty);
  for (const l of locations) {
    const opt = document.createElement("option");
    opt.value = l.id;
    opt.textContent = l.name;
    select.appendChild(opt);
  }
  select.value = "";
  addCharactersAt(null);
  renderMoveScenePicker();
  let span = 0;
  sceneClockStart = null;
  if (sessionId) {
    const rows = await (await fetch(`/api/sessions/${sessionId}/messages`)).json();
    if (rows.length) {
      sceneClockStart = rows[0].timestamp_world;
      span = Math.max(
        0,
        Math.round(
          (new Date(rows[rows.length - 1].timestamp_world) - new Date(rows[0].timestamp_world)) / 60000
        ),
      );
    }
  }
  $("move-scene-duration").value = String(span);
  $("move-scene-note").value = "";
  $("move-scene-extract").checked = true;
  $("move-scene-status").textContent = "";
  $("move-scene-modal").classList.remove("hidden");
});

$("move-scene-location").addEventListener("change", (event) => {
  addCharactersAt(event.target.value ? Number(event.target.value) : null);
  renderMoveScenePicker();
});

function addCharactersAt(locationId) {
  if (!locationId) return;
  for (const c of worldCharacters) {
    if (c.current_location_id === locationId) moveSceneSelection.add(c.id);
  }
}

function renderMoveScenePicker() {
  const list = $("move-scene-characters");
  list.innerHTML = "";
  const destination = $("move-scene-location").value
    ? Number($("move-scene-location").value)
    : null;
  for (const c of worldCharacters) {
    const li = document.createElement("li");
    li.className = "character-item";
    if (moveSceneSelection.has(c.id)) li.classList.add("selected");
    const left = document.createElement("span");
    left.className = "character-main";
    left.append(makeAvatar(c));
    const name = document.createElement("span");
    const tone = locationTone(c.current_location_id, destination);
    if (tone) name.classList.add(tone);
    name.textContent = c.is_user ? `${c.name} (toi)` : c.name;
    left.appendChild(name);
    const loc = document.createElement("span");
    loc.className = "loc";
    loc.textContent = c.location_name || "lieu inconnu";
    li.append(left, loc);
    li.addEventListener("click", () => {
      if (moveSceneSelection.has(c.id)) moveSceneSelection.delete(c.id);
      else moveSceneSelection.add(c.id);
      li.classList.toggle("selected");
    });
    list.appendChild(li);
  }
}

$("move-scene-cancel").addEventListener("click", () => {
  $("move-scene-modal").classList.add("hidden");
});

$("move-scene-modal").addEventListener("click", (event) => {
  if (event.target === $("move-scene-modal")) {
    $("move-scene-modal").classList.add("hidden");
  }
});

$("move-scene-confirm").addEventListener("click", async () => {
  if (!sessionId) return;
  const locationId = Number($("move-scene-location").value);
  const characterIds = [...moveSceneSelection];
  if (locationId && characterIds.length === 0) {
    $("move-scene-status").textContent = "Choisis au moins un personnage pour la nouvelle scène.";
    return;
  }
  $("move-scene-confirm").disabled = true;
  try {
    const duration = Number($("move-scene-duration").value);
    if (Number.isFinite(duration) && duration > 0 && sceneClockStart) {
      const target = new Date(sceneClockStart).getTime() + duration * 60000;
      const extra = Math.round((target - new Date(worldTime).getTime()) / 60000);
      if (extra > 0) {
        const res = await fetch("/api/time/advance", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ minutes: extra }),
        });
        if (res.ok) {
          worldTime = (await res.json()).world_time;
          $("world-time").textContent = formatTime(worldTime);
        }
      }
    }
    if (!locationId) {
      if ($("move-scene-extract").checked) {
        const extracted = await runExtraction();
        if (!extracted) return;
      }
      $("move-scene-modal").classList.add("hidden");
      await closeSession();
      await refresh();
      return;
    }
    $("move-scene-status").textContent = $("move-scene-extract").checked
      ? "Extraction des faits puis déplacement…"
      : "Déplacement…";
    if ($("move-scene-extract").checked) {
      const extracted = await runExtraction();
      if (!extracted) return;
    }
    const res = await fetch(`/api/sessions/${sessionId}/transition`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        location_id: locationId,
        character_ids: characterIds,
        note: $("move-scene-note").value.trim(),
        extract: false,
      }),
    });
    if (!res.ok) {
      const detail = (await res.json()).detail || res.statusText;
      $("move-scene-status").textContent = `⚠️ Transition : ${detail}`;
      return;
    }
    const data = await res.json();
    sessionId = data.id;
    sceneClockStart = null;
    localStorage.setItem("townengine_session", String(sessionId));
    messagesEl.innerHTML = "";
    $("move-scene-modal").classList.add("hidden");
    const rejected = data.rejected?.length ? ` (${data.rejected.length} déplacement(s) refusé(s))` : "";
    $("session-status").textContent = `Nouvelle scène #${sessionId} ouverte${rejected}.`;
    await loadParticipants();
    await refresh();
  } catch (err) {
    $("move-scene-status").textContent = `⚠️ Erreur réseau : ${err}`;
  } finally {
    $("move-scene-confirm").disabled = false;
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
  for (const m of rows) addMessage(m.role, m.content, m.timestamp_world, m.char_name, m.char_id, m.id);
}

async function startSession() {
  const ids = [...pickerSelection];
  if (ids.length === 0) {
    $("session-status").textContent = "Sélectionne au moins un personnage.";
    return;
  }
  const res = await fetch("/api/sessions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      character_ids: ids,
      location_id: $("session-location").value ? Number($("session-location").value) : null,
    }),
  });
  if (!res.ok) {
    const detail = (await res.json()).detail || res.statusText;
    $("session-status").textContent = `⚠️ Session : ${detail}`;
    return;
  }
  const data = await res.json();
  sessionId = data.id;
  localStorage.setItem("townengine_session", String(sessionId));
  localStorage.setItem("townengine_world", worldName || "");
  pickerSelection.clear();
  pickerTouched = false;
  renderSessionPicker();
  $("session-status").textContent = `Session #${sessionId} ouverte`;
  messagesEl.innerHTML = "";
  await loadParticipants();
}

$("add-participant-btn").addEventListener("click", async () => {
  const characterId = Number($("add-participant-select").value);
  if (!sessionId || !characterId) return;
  await fetch(`/api/sessions/${sessionId}/characters`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ character_id: characterId }),
  });
  await loadParticipants();
});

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
  const advanceMinutes = $("advance-minutes").value ? Number($("advance-minutes").value) : null;
  $("content").value = "";
  $("advance-minutes").value = "";
  $("send-btn").disabled = true;
  const persona = sceneMembers.find((m) => m.is_user);
  const echoBody = addMessage(role, content, null, role === "user" ? persona?.name : null, role === "user" ? persona?.id : null);
  let pendingBody = null;

  const dropPending = () => {
    if (pendingBody) {
      pendingBody.parentElement.remove();
      pendingBody = null;
    }
  };

  try {
    await streamSSE(
      "/api/chat",
      { session_id: sessionId, role, content, advance_minutes: advanceMinutes },
      (evt) => {
        if (evt.type === "start") {
          if (evt.message_id != null && echoBody) {
            const echoDiv = echoBody.parentElement;
            if (!echoDiv.querySelector(".msg-actions")) {
              echoDiv.append(buildMsgActions(echoDiv, echoBody, evt.message_id, role));
            }
            const meta = echoDiv.querySelector(".meta");
            if (meta) {
              const author = role === "user" ? persona?.name || "Vous" : "Narrateur";
              meta.textContent = `${author} — ${formatTime(evt.world_time)}`;
            }
          }
        } else if (evt.type === "char_start") {
          dropPending();
        } else if (evt.type === "delta") {
          if (!pendingBody) pendingBody = addMessage("assistant", "", null, evt.character, evt.character_id);
          pendingBody.textContent += evt.text;
          scrollChatToBottom();
        } else if (evt.type === "done") {
          dropPending();
          for (const m of evt.messages || []) {
            addMessage("assistant", m.content, m.timestamp_world, m.char_name, m.char_id, m.id);
          }
          worldTime = evt.world_time;
          $("world-time").textContent = formatTime(evt.world_time);
        } else if (evt.type === "error") {
          dropPending();
          addMessage("narrator", `⚠️ ${evt.character ? `${evt.character} : ` : ""}${evt.message}`, null);
        }
      }
    );
  } catch (err) {
    addMessage("narrator", `⚠️ Erreur réseau : ${err}`, null);
  } finally {
    $("send-btn").disabled = false;
  }
});

function removeTrailingAssistantBubbles() {
  const bubbles = [...messagesEl.children];
  for (let i = bubbles.length - 1; i >= 0; i--) {
    if (!bubbles[i].classList.contains("assistant")) break;
    bubbles[i].remove();
  }
}

$("replay-btn").addEventListener("click", async () => {
  if (!sessionId) {
    $("session-status").textContent = "Ouvrez une session d'abord.";
    return;
  }
  $("replay-btn").disabled = true;
  removeTrailingAssistantBubbles();
  let pendingBody = null;
  const dropPending = () => {
    if (pendingBody) {
      pendingBody.parentElement.remove();
      pendingBody = null;
    }
  };
  try {
    await streamSSE(
      `/api/sessions/${sessionId}/replay`,
      {},
      (evt) => {
        if (evt.type === "char_start") {
          dropPending();
        } else if (evt.type === "delta") {
          if (!pendingBody) pendingBody = addMessage("assistant", "", null, evt.character, evt.character_id);
          pendingBody.textContent += evt.text;
          scrollChatToBottom();
        } else if (evt.type === "done") {
          dropPending();
          for (const m of evt.messages || []) {
            addMessage("assistant", m.content, m.timestamp_world, m.char_name, m.char_id, m.id);
          }
          worldTime = evt.world_time;
          $("world-time").textContent = formatTime(evt.world_time);
        } else if (evt.type === "error") {
          dropPending();
          addMessage("narrator", `⚠️ ${evt.character ? `${evt.character} : ` : ""}${evt.message}`, null);
        }
      }
    );
  } catch (err) {
    addMessage("narrator", `⚠️ Erreur réseau : ${err}`, null);
  } finally {
    $("replay-btn").disabled = false;
  }
});

$("skip-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const global = $("skip-global").checked;
  if (!sessionId && !global) {
    $("session-status").textContent = "Ouvrez une session d'abord (ou cochez « Monde entier »).";
    return;
  }
  const target = $("skip-target").value;
  if (!target || !worldTime) return;
  const minutes = Math.round((new Date(target) - new Date(worldTime)) / 60000);
  if (minutes <= 0) {
    $("session-status").textContent = "Choisis une date après l'heure actuelle du monde.";
    return;
  }
  if (minutes > 30 * 24 * 60) {
    $("session-status").textContent = "Maximum 30 jours d'avance d'un coup.";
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
          scrollChatToBottom();
        } else if (evt.type === "status") {
          if (!pendingBody) pendingBody = addMessage("narrator", "", null);
          pendingBody.textContent = evt.text;
          scrollChatToBottom();
        } else if (evt.type === "done") {
          if (pendingBody) pendingBody.parentElement.remove();
          addMessage("narrator", evt.message.content, evt.message.timestamp_world);
          worldTime = evt.world_time;
          $("world-time").textContent = formatTime(evt.world_time);
          if ((evt.proposals || []).length) openReviewModal(evt.proposals);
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

enableAvatarDrop($("char-detail"), () => selectedCharacterId);

$("detail-avatar-remove").addEventListener("click", async () => {
  if (!selectedCharacterId) return;
  await fetch(`/api/characters/${selectedCharacterId}/avatar`, { method: "DELETE" });
  await refresh();
  if (sessionId) await loadParticipants();
  loadCharacterDetail();
});

refresh().then(async () => {
  const saved = Number(localStorage.getItem("townengine_session"));
  const savedWorld = localStorage.getItem("townengine_world");
  if (!saved || (savedWorld && worldName && savedWorld !== worldName)) {
    localStorage.removeItem("townengine_session");
    return;
  }
  const res = await fetch(`/api/sessions/${saved}/messages`);
  if (!res.ok) {
    localStorage.removeItem("townengine_session");
    return;
  }
  sessionId = saved;
  const rows = await res.json();
  messagesEl.innerHTML = "";
  for (const m of rows) addMessage(m.role, m.content, m.timestamp_world, m.char_name, m.char_id, m.id);
  $("session-status").textContent = `Session #${sessionId} restaurée`;
  await loadParticipants();
});
