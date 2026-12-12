const $ = (id) => document.getElementById(id);
const messagesEl = $("messages");
let sessionId = null;

function formatTime(iso) {
  if (!iso) return "";
  return iso.replace("T", " · ");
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

async function loadState() {
  const res = await fetch("/api/state");
  const state = await res.json();
  $("world-time").textContent = formatTime(state.world_time);
  $("llm-url").textContent = `LLM : ${state.llm_url}`;
  const list = $("characters");
  const select = $("character-select");
  list.innerHTML = "";
  select.innerHTML = "";
  for (const c of state.characters) {
    const li = document.createElement("li");
    li.textContent = c.name;
    const loc = document.createElement("span");
    loc.className = "loc";
    loc.textContent = c.location_name || "lieu inconnu";
    li.appendChild(loc);
    list.appendChild(li);
    const opt = document.createElement("option");
    opt.value = c.id;
    opt.textContent = c.name;
    select.appendChild(opt);
  }
}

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
  $("session-status").textContent = `Session #${sessionId} ouverte`;
  messagesEl.innerHTML = "";
}

$("new-session-btn").addEventListener("click", startSession);

$("char-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  await fetch("/api/characters", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: $("char-name").value,
      description: $("char-desc").value,
      personality: $("char-personality").value,
    }),
  });
  $("char-name").value = "";
  $("char-desc").value = "";
  $("char-personality").value = "";
  await loadState();
});

function sseChunk(buffer) {
  const events = [];
  for (const part of buffer.split("\n\n")) {
    const line = part.trim();
    if (line.startsWith("data:")) events.push(JSON.parse(line.slice(5).trim()));
  }
  return events;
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
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, role, content }),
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
      for (const evt of sseChunk(ready)) {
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
      }
    }
  } catch (err) {
    addMessage("narrator", `⚠️ Erreur réseau : ${err}`, null);
  } finally {
    $("send-btn").disabled = false;
  }
});

$("content").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    $("chat-form").requestSubmit();
  }
});

loadState();
