const $ = (id) => document.getElementById(id);
const FR_DAYS = ["dimanche", "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi"];
const FR_MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"];
let openRulesName = null;

function formatTime(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (isNaN(date)) return iso.replace("T", " · ");
  return `${FR_DAYS[date.getDay()]} ${date.getDate()} ${FR_MONTHS[date.getMonth()]} ${date.getFullYear()} · ${iso.slice(11, 16)}`;
}

function clearSession() {
  localStorage.removeItem("townengine_session");
  localStorage.removeItem("townengine_world");
}

async function post(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return { ok: res.ok, status: res.status, data: await res.json().catch(() => ({})) };
}

async function loadWorlds() {
  const res = await fetch("/api/worlds");
  const data = await res.json();
  openRulesName = null;
  const list = $("world-list");
  list.innerHTML = "";
  for (const w of data.worlds) {
    const li = document.createElement("li");
    const name = document.createElement("span");
    name.textContent = w.name;
    if (w.name === data.current) {
      name.classList.add("current");
      const badge = document.createElement("em");
      badge.textContent = " (ouvert)";
      badge.className = "muted";
      name.appendChild(badge);
    }
    const time = document.createElement("span");
    time.className = "loc";
    time.textContent = w.world_time ? formatTime(w.world_time) : "vierge";
    li.append(name, time);

    if (w.name !== data.current) {
      const openBtn = document.createElement("button");
      openBtn.textContent = "Ouvrir";
      openBtn.addEventListener("click", async () => {
        const result = await post("/api/worlds/open", { name: w.name });
        if (result.ok) {
          clearSession();
          window.location.href = "/";
        } else {
          alert(`Erreur : ${result.data.detail || result.status}`);
        }
      });
      li.appendChild(openBtn);
    }

    const rulesBtn = document.createElement("button");
    rulesBtn.textContent = "Règles";
    rulesBtn.addEventListener("click", () => toggleRules(w.name, li));
    li.appendChild(rulesBtn);

    const dupBtn = document.createElement("button");
    dupBtn.textContent = "Dupliquer";
    dupBtn.title = "Copie avec personnages, lieux, schedules et relations — sans les sessions ni le journal";
    dupBtn.addEventListener("click", async () => {
      const name = prompt(`Nom de la copie de « ${w.name} » :`, `${w.name} — copie`);
      if (!name) return;
      const result = await post("/api/worlds/duplicate", { name: name.trim() });
      if (result.ok) {
        loadWorlds();
      } else {
        alert(`Erreur : ${result.data.detail || result.status}`);
      }
    });
    li.appendChild(dupBtn);

    list.appendChild(li);
  }
}

async function toggleRules(name, li) {
  const existing = document.getElementById("rules-editor-row");
  if (existing) existing.remove();
  if (openRulesName === name) {
    openRulesName = null;
    return;
  }
  openRulesName = name;
  const res = await fetch(`/api/worlds/rules?name=${encodeURIComponent(name)}`);
  const data = await res.json();
  const row = document.createElement("li");
  row.id = "rules-editor-row";
  const box = document.createElement("div");
  box.className = "rules-editor";
  const status = document.createElement("p");
  status.className = "muted";
  const textarea = document.createElement("textarea");
  textarea.rows = 6;
  textarea.value = data.content || "";
  const save = document.createElement("button");
  save.textContent = `Enregistrer les règles de « ${name} »`;
  save.className = "secondary";
  save.addEventListener("click", async () => {
    const result = await post("/api/worlds/rules", { name, content: textarea.value });
    status.textContent = result.ok
      ? "Règles enregistrées."
      : `⚠️ ${result.data.detail || result.status}`;
  });
  box.append(textarea, save, status);
  row.appendChild(box);
  li.after(row);
}

$("world-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const name = $("world-name-input").value.trim();
  if (!name) return;
  const result = await post("/api/worlds", { name });
  if (result.ok) {
    clearSession();
    window.location.href = "/";
  } else {
    alert(`Erreur : ${result.data.detail || result.status}`);
  }
});

loadWorlds();
