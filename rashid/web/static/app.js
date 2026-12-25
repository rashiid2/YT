/* Rashid Web-App – ohne Build-Schritt, läuft direkt im Browser (auch als App auf dem Homescreen). */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const view = $("#view");
const CHUNK = 8 * 1024 * 1024; // 8 MB pro Upload-Stück
let pollTimer = null;
let currentRoute = "";

// ---------------------------------------------------------------- Helfer
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function h(html) {
  const t = document.createElement("template");
  t.innerHTML = html.trim();
  return t.content;
}
function fmtDur(s) {
  s = Math.round(s || 0);
  const m = Math.floor(s / 60), r = s % 60;
  return m >= 60 ? `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")}:${String(r).padStart(2, "0")} h` : `${m}:${String(r).padStart(2, "0")}`;
}
function fmtSize(b) {
  return b > 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(b / 1e6))} MB`;
}
function fmtTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}
function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (err ? " err" : "");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.add("hidden"), err ? 6000 : 3000);
}
async function api(path, opts = {}) {
  const init = { method: opts.method || "GET", headers: {} };
  if (opts.body !== undefined) {
    init.body = JSON.stringify(opts.body);
    init.headers["Content-Type"] = "application/json";
  }
  const r = await fetch(path, init);
  if (r.status === 401 && path !== "/api/login") {
    showLogin();
    throw new Error("PIN nötig");
  }
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error((data && data.detail) || `Fehler ${r.status}`);
  return data;
}
function stopPolling() {
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = null;
}

// ---------------------------------------------------------------- Router
const routes = [
  [/^#?\/?$/, renderProjects, "projekte"],
  [/^#\/p\/(\w+)$/, renderProject, "projekte"],
  [/^#\/bibliothek$/, renderLibrary, "bibliothek"],
  [/^#\/gedaechtnis$/, renderBrain, "gedaechtnis"],
  [/^#\/system$/, renderSystem, "system"],
];
async function route() {
  stopPolling();
  const hash = location.hash || "#/";
  currentRoute = hash;
  for (const [re, fn, tab] of routes) {
    const m = hash.match(re);
    if (m) {
      document.querySelectorAll(".tabs a").forEach((a) => a.classList.toggle("on", a.dataset.tab === tab));
      try {
        await fn(...m.slice(1));
      } catch (e) {
        if (e.message !== "PIN nötig") view.replaceChildren(h(`<div class="card hl">${esc(e.message)}</div>`));
      }
      return;
    }
  }
  location.hash = "#/";
}
window.addEventListener("hashchange", route);

// ---------------------------------------------------------------- Login
function showLogin() {
  stopPolling();
  view.replaceChildren(h(`
    <h1>Willkommen zurück</h1>
    <div class="card"><label>PIN</label>
      <input id="pin" type="password" inputmode="numeric" autocomplete="current-password">
      <p></p><button class="primary" id="go">Entsperren</button></div>`));
  const go = async () => {
    try {
      await api("/api/login", { method: "POST", body: { pin: $("#pin").value } });
      route();
      refreshBadges();
    } catch (e) { toast(e.message, true); }
  };
  $("#go").onclick = go;
  $("#pin").onkeydown = (e) => { if (e.key === "Enter") go(); };
  $("#pin").focus();
}

// ---------------------------------------------------------------- Projekte
async function renderProjects() {
  const list = await api("/api/projects");
  const frag = h(`
    <div class="row spread"><h1>Deine Videos</h1><button class="primary" id="new">＋ Neues Video</button></div>
    <div id="newform" class="card hidden">
      <label>Wie heißt das Video?</label><input id="np-name" placeholder="z. B. EVO Land Trip Köln">
      <label>Wünsche für dieses Video (optional)</label>
      <textarea id="np-wishes" placeholder="z. B. Fokus auf das Training, Fahrt kurz halten, Master and Pupil am Ende"></textarea>
      <p></p><button class="primary" id="np-go">Anlegen</button>
    </div>
    <div id="list"></div>`);
  const box = $("#list", frag);
  if (!list.length) box.append(h(`<div class="card muted">Noch keine Videos. Leg oben ein neues an und lade deine Clips hoch.</div>`));
  for (const p of list) {
    const status = p.job_status === "running" ? `<span class="tag warn">wird geschnitten …</span>`
      : p.job_status === "queued" ? `<span class="tag warn">wartet</span>`
      : p.job_status === "failed" ? `<span class="tag bad">Fehler</span>`
      : p.last_version ? `<span class="tag ok">v${p.last_version} fertig</span>` : `<span class="tag">Entwurf</span>`;
    box.append(h(`<a class="card" href="#/p/${p.id}"><div class="row spread"><h3 class="grow">${esc(p.name)}</h3>${status}</div>
      <div class="muted">${p.clip_count} Clips · ${fmtDur(p.raw_duration)} Rohmaterial · ${fmtTime(p.updated)}</div></a>`));
  }
  view.replaceChildren(frag);
  $("#new").onclick = () => { $("#newform").classList.toggle("hidden"); $("#np-name").focus(); };
  $("#np-go").onclick = async () => {
    try {
      const p = await api("/api/projects", { method: "POST", body: { name: $("#np-name").value || "Neues Video", wishes: $("#np-wishes").value } });
      location.hash = `#/p/${p.id}`;
    } catch (e) { toast(e.message, true); }
  };
}

const STEP_ORDER = ["Transkribieren", "Regie planen", "Video rendern"];
const stepsOf = (job) => (job.kind === "shorts" ? ["Shorts bauen"] : STEP_ORDER);

async function renderProject(pid) {
  const p = await api(`/api/projects/${pid}`);
  const latest = p.versions[0];
  const job = p.active_job;
  const lastJob = p.jobs[0];
  const frag = h(`
    <a href="#/" class="muted">‹ Alle Videos</a>
    <div class="row spread"><h1 class="grow" id="pname">${esc(p.name)}</h1>
      <button class="small ghost" id="rename">Umbenennen</button></div>
    <div id="jobbox"></div>
    <div id="versionbox"></div>
    <div id="shortsbox"></div>
    <h2>Rohmaterial <span class="muted">(${p.clips.length} Clips · ${fmtDur(p.clips.reduce((a, c) => a + c.duration, 0))})</span></h2>
    <p class="muted">Reihenfolge nach Aufnahmezeit – egal in welcher Reihenfolge du hochlädst. Doppelte Clips werden erkannt.</p>
    <div class="drop" id="drop">📥 Clips hier ablegen oder <u>auswählen</u><input type="file" id="file" accept="video/*,.mp4,.mov" multiple hidden></div>
    <div id="uploads"></div>
    <div class="clips" id="clips"></div>
    <h2>Wünsche für dieses Video</h2>
    <textarea id="wishes" placeholder="Was soll der Agent bei diesem Video besonders beachten?">${esc(p.wishes)}</textarea>
    <div class="row"><button class="small" id="savewishes">Speichern</button></div>
    <div id="start"></div>
    <h2>Ältere Versionen</h2><div id="older"></div>
    <p></p><button class="small danger" id="delp">Projekt löschen</button>`);
  // Clips
  const clipsBox = $("#clips", frag);
  p.clips.forEach((c, i) => {
    clipsBox.append(h(`<div class="clip"><img loading="lazy" src="/media/projects/${pid}/thumbs/${c.id}.jpg" alt="">
      <span class="idx">${i + 1}</span><button class="del small danger" data-id="${c.id}" title="Clip entfernen">✕</button>
      <div class="meta">${esc(c.original_name)}<br><span class="muted">${fmtTime(c.recorded_at)} · ${fmtDur(c.duration)}</span></div></div>`));
  });
  // Start / neu planen
  const start = $("#start", frag);
  if (!job && p.clips.length) {
    start.append(h(`<p></p><button class="primary" id="go">${latest ? "🎬 Komplett neu schneiden" : "🎬 Video schneiden lassen"}</button>
      <p class="muted">${latest ? "Plant die Regie von Grund auf neu (mit allen Clips und deinen Regeln). Für kleine Änderungen lieber Feedback geben." : "Transkribieren → Regie (mit deinen Regeln) → Rendern. Dauert je nach Länge eine Weile, du kannst die App solange schließen."}</p>`));
  }
  // Versionen
  const vbox = $("#versionbox", frag);
  if (latest) vbox.append(versionCard(pid, latest, !job, true));
  if (p.clips.length) $("#shortsbox", frag).append(shortsSection(pid, p.shorts || [], !job));
  const older = $("#older", frag);
  p.versions.slice(1).forEach((v) => older.append(versionCard(pid, v, false, false)));
  if (p.versions.length < 2) older.append(h(`<p class="muted">Noch keine.</p>`));
  view.replaceChildren(frag);

  // Auftrag
  if (job) watchJob(job, pid);
  else if (lastJob && lastJob.status === "failed") {
    $("#jobbox").append(h(`<div class="card hl"><h3>Letzter Auftrag fehlgeschlagen</h3><p>${esc(lastJob.error)}</p>
      <details><summary class="muted">Protokoll</summary><pre class="log" id="faillog"></pre></details></div>`));
    api(`/api/jobs/${lastJob.id}/log?offset=0`).then((r) => { $("#faillog").textContent = r.text.slice(-6000); }).catch(() => {});
  }

  // Ereignisse
  $("#rename").onclick = async () => {
    const name = prompt("Neuer Name", p.name);
    if (name) { await api(`/api/projects/${pid}`, { method: "PATCH", body: { name } }); route(); }
  };
  $("#savewishes").onclick = async () => {
    await api(`/api/projects/${pid}`, { method: "PATCH", body: { wishes: $("#wishes").value } });
    toast("Wünsche gespeichert");
  };
  $("#delp").onclick = async () => {
    if (!confirm(`„${p.name}“ mit allen Clips und Versionen löschen?`)) return;
    try { await api(`/api/projects/${pid}`, { method: "DELETE" }); location.hash = "#/"; } catch (e) { toast(e.message, true); }
  };
  if ($("#go")) $("#go").onclick = async () => {
    try {
      await api(`/api/projects/${pid}`, { method: "PATCH", body: { wishes: $("#wishes").value } });
      await api(`/api/projects/${pid}/start`, { method: "POST" });
      route();
    } catch (e) { toast(e.message, true); }
  };
  clipsBox.querySelectorAll(".del").forEach((b) => (b.onclick = async () => {
    if (!confirm("Clip aus dem Projekt entfernen?")) return;
    await api(`/api/clips/${b.dataset.id}`, { method: "DELETE" });
    route();
  }));
  setupDrop($("#drop"), $("#file"), (files) => uploadFiles(files, { target: "clip", project_id: pid }, $("#uploads")).then(route));
}

// Shorts: kurze 9:16-Clips aus den Highlights
function shortsSection(pid, batches, canStart) {
  const frag = h(`<h2>📱 Shorts</h2>
    <p class="muted">Ganz kurze Clips nur aus den Highlights, mit Hook, Untertiteln und deinem YouTube-Namen.</p>
    <div class="batches"></div>
    ${canStart ? `<label>${batches.length ? "Was soll bei den nächsten anders sein?" : "Wünsche (optional)"}</label>
      <textarea class="sw" placeholder="z. B. einen über die Schlange, einen übers Bankdrücken, noch kürzer"></textarea>
      <div class="row"><select class="sc" style="max-width:130px">${[1, 2, 3, 4, 5].map((n) => `<option value="${n}" ${n === 3 ? "selected" : ""}>${n} ${n === 1 ? "Short" : "Shorts"}</option>`).join("")}</select>
      <button class="primary sgo">⚡ Shorts machen</button></div>` : ""}`);
  const box = $(".batches", frag);
  batches.forEach((b, i) => {
    const card = h(`<div class="card ${i ? "" : "hl"}"><div class="row spread"><h3>Runde ${b.batch}</h3><span class="muted">${fmtTime(b.created)}</span></div>
      ${b.antwort ? `<div class="card say"><b>Regisseur:</b> ${esc(b.antwort)}</div>` : ""}
      ${b.wishes ? `<p class="muted">Dein Wunsch: „${esc(b.wishes)}“</p>` : ""}<div class="shorts"></div></div>`).firstElementChild;
    for (const s of b.items) {
      const url = `/media/projects/${pid}/${s.video}`;
      const el = h(`<div class="short"><video controls playsinline preload="metadata" src="${url}"></video>
        <b>${esc(s.title)}</b><span class="muted">${fmtDur(s.duration)}</span>
        <div class="row"><a class="btn small" href="${url}" download>⬇︎</a>${s.post ? `<button class="small cp">Text kopieren</button>` : ""}</div></div>`).firstElementChild;
      const cp = $(".cp", el);
      if (cp) cp.onclick = async () => {
        // Zwischenablage gibt es nur über https/localhost; sonst Text zum Markieren zeigen
        try { await navigator.clipboard.writeText(s.post); toast("Post-Text kopiert"); }
        catch (e) { cp.replaceWith(h(`<textarea readonly>${esc(s.post)}</textarea>`)); }
      };
      $(".shorts", card).append(el);
    }
    box.append(card);
  });
  const go = $(".sgo", frag);
  if (go) {
    const wishes = $(".sw", frag), count = $(".sc", frag);
    go.onclick = async () => {
      try {
        await api(`/api/projects/${pid}/shorts`, { method: "POST", body: { count: +count.value, wishes: wishes.value } });
        route();
      } catch (e) { toast(e.message, true); }
    };
  }
  return frag;
}

function versionCard(pid, v, canFeedback, isLatest) {
  const video = `/media/projects/${pid}/${v.video}`;
  const frag = h(`<div class="card ${isLatest ? "hl" : ""}">
    <div class="row spread"><h3>Version ${v.number}</h3><span class="muted">${fmtDur(v.duration)} · ${fmtTime(v.created)}</span></div>
    ${isLatest ? `<video controls playsinline preload="metadata" src="${video}"></video>` : ""}
    ${v.antwort ? `<div class="card say"><b>Regisseur:</b> ${esc(v.antwort)}</div>` : ""}
    ${(v.fragen || []).map((f) => `<div class="card say">❓ ${esc(f)}</div>`).join("")}
    ${v.feedback ? `<p class="muted">Dein Feedback: „${esc(v.feedback)}“</p>` : ""}
    <div class="row"><a class="btn small" href="${video}" download>⬇︎ Download</a>
      ${isLatest ? "" : `<a class="btn small" href="${video}" target="_blank">▶︎ Ansehen</a>`}
      <button class="small" data-act="transcript">Transkript</button>
      <button class="small" data-act="regie">Regie bearbeiten</button></div>
    <div class="extra"></div>
    ${canFeedback ? `<label>Was soll besser werden? Schreib einfach wie im Chat.</label>
      <textarea class="fb" placeholder="z. B. Satz 40–45 raus, bei der Ankunft Selection Mode, mehr Grafiken in der ersten Minute …"></textarea>
      <div class="row"><button class="primary fbgo">✨ Neue Version bauen</button></div>` : ""}
  </div>`);
  const card = frag.firstElementChild;
  const extra = $(".extra", card);
  card.querySelector('[data-act="transcript"]').onclick = async () => {
    const t = await api(`/api/projects/${pid}/versions/${v.number}/transcript`);
    extra.replaceChildren(h(`<pre class="log">${esc(t || "Kein Transkript gespeichert.")}</pre>`));
  };
  card.querySelector('[data-act="regie"]').onclick = async () => {
    const r = await api(`/api/projects/${pid}/versions/${v.number}/regie`);
    extra.replaceChildren(h(`<p class="muted">Für Profis: die Regie-Datei direkt ändern und neu rendern lassen.</p>
      <textarea class="code">${esc(JSON.stringify(r, null, 1))}</textarea>
      <div class="row"><button class="small primary rr">Mit dieser Regie rendern</button></div>`));
    $(".rr", extra).onclick = async () => {
      let regie;
      try { regie = JSON.parse($("textarea", extra).value); } catch (e) { return toast("Kein gültiges JSON: " + e.message, true); }
      try { await api(`/api/projects/${pid}/rerender`, { method: "POST", body: { regie } }); route(); } catch (e) { toast(e.message, true); }
    };
  };
  const go = $(".fbgo", card);
  if (go) go.onclick = async () => {
    const text = $(".fb", card).value.trim();
    if (!text) return toast("Schreib kurz, was anders werden soll", true);
    try {
      await api(`/api/projects/${pid}/versions/${v.number}/feedback`, { method: "POST", body: { text } });
      toast("Regisseur arbeitet dein Feedback ein …");
      route();
    } catch (e) { toast(e.message, true); }
  };
  return frag;
}

function watchJob(job, pid) {
  const box = $("#jobbox");
  box.replaceChildren(h(`<div class="card hl"><div class="row spread"><h3>🎬 Agent arbeitet …</h3>
      <button class="small danger" id="cancel">Abbrechen</button></div>
    <div class="steps">${stepsOf(job).map((s) => `<span data-s="${s}">${s}</span>`).join("")}</div>
    <p class="muted" id="lastline">Warte auf freien Platz …</p>
    <details><summary class="muted">Protokoll</summary><pre class="log" id="log"></pre></details></div>`));
  $("#cancel").onclick = async () => {
    if (!confirm("Auftrag abbrechen?")) return;
    await api(`/api/jobs/${job.id}/cancel`, { method: "POST" });
  };
  let offset = 0;
  const route0 = currentRoute;
  const tick = async () => {
    if (currentRoute !== route0) return;
    try {
      const r = await api(`/api/jobs/${job.id}/log?offset=${offset}`);
      offset = r.offset;
      const log = $("#log");
      if (!log) return;
      if (r.text) {
        log.textContent = (log.textContent + r.text).slice(-20000);
        log.scrollTop = log.scrollHeight;
        const lines = r.text.trim().split("\n").filter((l) => l.trim() && !l.startsWith("==="));
        if (lines.length) $("#lastline").textContent = lines[lines.length - 1].replace(/^\d\d:\d\d:\d\d \w+\s+[\w.]+: /, "");
      }
      const idx = stepsOf(job).indexOf(r.job.step);
      document.querySelectorAll(".steps span").forEach((s, i) => {
        s.className = i < idx ? "done" : i === idx ? "now" : "";
      });
      if (["done", "failed", "cancelled"].includes(r.job.status)) {
        toast(r.job.status === "done" ? (job.kind === "shorts" ? "Shorts sind fertig 🎉" : "Neue Version ist fertig 🎉") : r.job.status === "failed" ? "Auftrag fehlgeschlagen" : "Abgebrochen", r.job.status !== "done");
        refreshBadges();
        return route();
      }
    } catch (e) { /* Netzwerk kurz weg: weiter versuchen */ }
    pollTimer = setTimeout(tick, 2000);
  };
  tick();
}

// ---------------------------------------------------------------- Uploads
function setupDrop(drop, input, onFiles) {
  drop.onclick = () => input.click();
  input.onchange = () => { if (input.files.length) onFiles([...input.files]); input.value = ""; };
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer.files.length) onFiles([...e.dataTransfer.files]); };
}

async function uploadFiles(files, target, box) {
  // Nacheinander hochladen: stabiler übers Handy-Netz, und die Reihenfolge ist eh egal
  let ok = 0;
  for (const file of files) {
    const row = h(`<div class="card"><div class="row spread"><span class="grow">${esc(file.name)}</span><span class="muted pct">0 %</span></div>
      <div class="progress"><i></i></div></div>`).firstElementChild;
    box.append(row);
    try {
      const res = await uploadOne(file, target, (f) => {
        $(".progress i", row).style.width = `${(f * 100).toFixed(1)}%`;
        $(".pct", row).textContent = `${Math.floor(f * 100)} % von ${fmtSize(file.size)}`;
      });
      if (res.duplicate) $(".pct", row).textContent = `Doppelt (schon da als ${res.of}) – übersprungen`;
      else { $(".pct", row).textContent = "✓ fertig"; ok++; }
      setTimeout(() => row.remove(), 2500);
    } catch (e) {
      $(".pct", row).textContent = "✕ " + e.message;
      row.classList.add("hl");
    }
  }
  if (ok) toast(`${ok} Datei${ok > 1 ? "en" : ""} hochgeladen`);
}

async function uploadOne(file, target, onProgress) {
  const init = await api("/api/uploads", { method: "POST", body: { ...target, filename: file.name, size: file.size, last_modified: file.lastModified } });
  let offset = 0, fails = 0;
  while (offset < file.size) {
    const end = Math.min(file.size, offset + CHUNK);
    try {
      const r = await fetch(`/api/uploads/${init.id}?offset=${offset}`, { method: "PUT", body: file.slice(offset, end) });
      const data = await r.json();
      if (r.status === 409) { offset = data.offset; continue; }
      if (!r.ok) throw new Error(data.detail || `Fehler ${r.status}`);
      offset = data.offset;
      fails = 0;
      onProgress(offset / file.size);
    } catch (e) {
      // Funkloch: kurz warten und an der richtigen Stelle weitermachen
      if (++fails > 6) throw e;
      await new Promise((res) => setTimeout(res, 1500 * fails));
      try { offset = (await api(`/api/uploads/${init.id}`)).offset; } catch (_) { /* nochmal */ }
    }
  }
  onProgress(1);
  return api(`/api/uploads/${init.id}/finish`, { method: "POST" });
}

// ---------------------------------------------------------------- Bibliothek
let libTab = "music";
async function renderLibrary() {
  const lib = await api("/api/library");
  const labels = { music: "🎵 Musik", sfx: "💥 Sounds", images: "🖼️ Bilder" };
  const hints = {
    music: "Stimmungen steuern, wann der Agent einen Track nimmt: „default“ = Standard, „hype“ = nur sehr spannende Stellen, „song“ = nur für Musik-Edits. Eigene Stimmungen gehen auch.",
    sfx: "Eigene Soundeffekte ersetzen die eingebauten. Dateiname = Art, z. B. whoosh.mp3, pop.wav, click.mp3, ding.mp3.",
    images: "Deine Fotos für Bildkarten. Dateiname = Stichworte, z. B. nhas_city_chicken_essen.jpg – danach sucht der Regisseur.",
  };
  const accept = { music: "audio/*", sfx: "audio/*", images: "image/*" };
  const frag = h(`<h1>Bibliothek</h1>
    <div class="seg">${Object.entries(labels).map(([k, l]) => `<button data-k="${k}" class="${k === libTab ? "on" : ""}">${l} (${lib[k].length})</button>`).join("")}</div>
    <p class="muted">${hints[libTab]}</p>
    <div class="drop" id="drop">＋ ${labels[libTab]} hinzufügen<input type="file" id="file" accept="${accept[libTab]}" multiple hidden></div>
    <div id="uploads"></div><div id="items"></div>`);
  const items = $("#items", frag);
  for (const it of lib[libTab]) {
    const url = `/media/library/${libTab}/${encodeURIComponent(it.file)}`;
    if (libTab === "music") {
      const card = h(`<div class="card"><div class="row spread"><input class="t grow" value="${esc(it.title)}" placeholder="${esc(it.file)}">
          <button class="small danger del">✕</button></div>
        <audio controls preload="none" src="${url}" style="width:100%;margin:8px 0"></audio>
        <div class="chips">${[...new Set([...lib.known_moods, ...it.moods])].map((m) => `<span class="chip ${it.moods.includes(m) ? "on" : ""}" data-m="${esc(m)}">${esc(m)}</span>`).join("")}
          <span class="chip" data-new>＋ eigene</span></div>
        <label>Notiz für den Regisseur</label><input class="n" value="${esc(it.notiz)}" placeholder="z. B. nur auf meine Ansage, passt zu Abendszenen">
        <div class="row"><label class="grow">Intro überspringen (s)<input class="o" type="number" step="0.5" value="${it.offset}"></label>
          <label class="grow">Lautstärke ± dB<input class="g" type="number" step="0.5" value="${it.gain_db}"></label></div>
        <p class="muted">${esc(it.file)} · ${fmtSize(it.size)}</p></div>`).firstElementChild;
      const save = async () => {
        const moods = [...card.querySelectorAll(".chip.on")].map((c) => c.dataset.m);
        await api(`/api/library/music/${encodeURIComponent(it.file)}`, { method: "PATCH", body: {
          title: $(".t", card).value, moods, notiz: $(".n", card).value,
          offset: parseFloat($(".o", card).value) || 0, gain_db: parseFloat($(".g", card).value) || 0 } });
        toast("Gespeichert");
      };
      card.querySelectorAll(".chip[data-m]").forEach((c) => (c.onclick = () => { c.classList.toggle("on"); save(); }));
      $(".chip[data-new]", card).onclick = () => {
        const m = prompt("Neue Stimmung (ein Wort, z. B. abend)");
        if (!m) return;
        const chip = h(`<span class="chip on" data-m="${esc(m.toLowerCase())}">${esc(m.toLowerCase())}</span>`).firstElementChild;
        chip.onclick = () => { chip.classList.toggle("on"); save(); };
        $(".chip[data-new]", card).before(chip);
        save();
      };
      card.querySelectorAll("input").forEach((i) => (i.onchange = save));
      $(".del", card).onclick = () => delItem(it.file);
      items.append(card);
    } else {
      items.append(h(`<div class="card row">
        ${libTab === "images" ? `<img src="${url}" loading="lazy" style="width:72px;height:72px;object-fit:cover;border-radius:10px">` : `<audio controls preload="none" src="${url}" style="max-width:200px"></audio>`}
        <span class="grow">${esc(it.file)}<br><span class="muted">${fmtSize(it.size)}</span></span>
        <button class="small danger" data-del="${esc(it.file)}">✕</button></div>`));
    }
  }
  if (!lib[libTab].length) items.append(h(`<div class="card muted">Noch leer.</div>`));
  view.replaceChildren(frag);
  view.querySelectorAll(".seg button").forEach((b) => (b.onclick = () => { libTab = b.dataset.k; renderLibrary(); }));
  view.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => delItem(b.dataset.del)));
  setupDrop($("#drop"), $("#file"), (files) => uploadFiles(files, { target: libTab }, $("#uploads")).then(renderLibrary));
  async function delItem(file) {
    if (!confirm(`${file} löschen?`)) return;
    await api(`/api/library/${libTab}/${encodeURIComponent(file)}`, { method: "DELETE" });
    renderLibrary();
  }
}

// ---------------------------------------------------------------- Gedächtnis
const AREA_LABEL = { schnitt: "✂️ Schnitt", musik: "🎵 Musik", untertitel: "💬 Untertitel", grafik: "✨ Grafik", sound: "💥 Sound", stil: "🎨 Stil", sonstiges: "📌 Sonstiges" };
async function renderBrain() {
  const { rules, areas } = await api("/api/brain");
  const proposals = rules.filter((r) => r.status === "vorschlag");
  const frag = h(`<h1>Gedächtnis</h1>
    <p class="muted">Alles, was der Agent über deinen Stil weiß. Aktive Regeln gelten bei jedem Schnitt. Aus deinem Feedback schlägt er neue Regeln vor – du entscheidest, was er sich merkt.</p>
    <div id="props"></div>
    <div class="card"><label>Neue Regel beibringen</label>
      <textarea id="nr" placeholder="z. B. Bei Essen immer eine Bildkarte mit meinem Foto zeigen"></textarea>
      <div class="row"><select id="na" style="max-width:200px">${areas.map((a) => `<option value="${a}">${AREA_LABEL[a] || a}</option>`).join("")}</select>
      <button class="primary" id="add">Merken</button></div></div>
    <div id="rules"></div>`);
  const props = $("#props", frag);
  if (proposals.length) {
    props.append(h(`<h2>🆕 Neu gelernt – stimmt das? (${proposals.length})</h2>`));
    proposals.forEach((r) => props.append(ruleRow(r, true)));
  }
  const box = $("#rules", frag);
  for (const a of areas) {
    const list = rules.filter((r) => r.bereich === a && r.status !== "vorschlag");
    if (!list.length) continue;
    box.append(h(`<h2>${AREA_LABEL[a] || a}</h2>`));
    list.forEach((r) => box.append(ruleRow(r, false)));
  }
  view.replaceChildren(frag);
  $("#add").onclick = async () => {
    try {
      await api("/api/brain", { method: "POST", body: { text: $("#nr").value, bereich: $("#na").value } });
      toast("Gemerkt 🧠");
      renderBrain();
    } catch (e) { toast(e.message, true); }
  };
}
function ruleRow(r, proposal) {
  const row = h(`<div class="card rule ${r.status === "aus" ? "off" : ""} ${proposal ? "hl" : ""}">
    <div class="txt"><div class="t">${esc(r.text)}</div><div class="muted">${esc(r.quelle || "")}${proposal ? ` · ${AREA_LABEL[r.bereich] || r.bereich}` : ""}</div></div>
    ${proposal ? `<button class="small primary" data-a="aktiv">✓ Merken</button><button class="small danger" data-a="del">✕</button>`
      : `<button class="small ghost" data-a="edit">✎</button><button class="small ghost" data-a="${r.status === "aus" ? "aktiv" : "aus"}">${r.status === "aus" ? "An" : "Aus"}</button><button class="small danger" data-a="del">✕</button>`}
  </div>`).firstElementChild;
  row.querySelectorAll("button").forEach((b) => (b.onclick = async () => {
    const a = b.dataset.a;
    if (a === "del") {
      if (!proposal && !confirm("Regel wirklich vergessen?")) return;
      await api(`/api/brain/${r.id}`, { method: "DELETE" });
    } else if (a === "edit") {
      const text = prompt("Regel bearbeiten", r.text);
      if (!text) return;
      await api(`/api/brain/${r.id}`, { method: "PATCH", body: { text } });
    } else {
      await api(`/api/brain/${r.id}`, { method: "PATCH", body: { status: a } });
    }
    refreshBadges();
    renderBrain();
  }));
  return row;
}

// ---------------------------------------------------------------- System
async function renderSystem() {
  const s = await api("/api/system");
  const frag = h(`<h1>System</h1>
    <h2>So erreichst du Rashid</h2><div id="addr"></div>
    <p class="muted">Als App aufs Handy: Adresse in Safari öffnen → Teilen → „Zum Home-Bildschirm“.</p>
    <h2>Bereitschaft</h2><div id="checks"></div>
    <h2>Gedächtnis</h2><div class="card">${s.brain.aktiv} aktive Regeln${s.brain.vorschlag ? ` · <a href="#/gedaechtnis">${s.brain.vorschlag} Vorschläge warten auf dich</a>` : ""}</div>
    <p class="muted">Version ${esc(s.version || "?")} · Regisseur: ${esc(s.llm_backend)}</p>`);
  s.addresses.forEach((a) => $("#addr", frag).append(h(`<div class="card row spread"><span>${esc(a.label)}</span><a href="${esc(a.url)}">${esc(a.url)}</a></div>`)));
  s.checks.forEach((c) => $("#checks", frag).append(h(`<div class="card"><div class="row spread"><b>${c.ok ? "✅" : "⚠️"} ${esc(c.name)}</b><span class="muted">${esc(c.detail)}</span></div>
    ${c.fix ? `<p class="muted">So behebst du es: <code>${esc(c.fix)}</code></p>` : ""}</div>`)));
  view.replaceChildren(frag);
}

// ---------------------------------------------------------------- Kopfzeile / Badges
async function refreshBadges() {
  try {
    const [brain, jobs] = await Promise.all([api("/api/brain"), api("/api/jobs")]);
    const n = brain.rules.filter((r) => r.status === "vorschlag").length;
    const b = $("#brain-badge");
    b.textContent = n;
    b.classList.toggle("hidden", !n);
    const running = jobs.find((j) => j.status === "running" || j.status === "queued");
    const pill = $("#job-pill");
    pill.classList.toggle("hidden", !running);
    if (running) {
      pill.textContent = `⏳ ${running.step || "wartet"}`;
      pill.onclick = () => (location.hash = `#/p/${running.project_id}`);
    }
  } catch (e) { /* still */ }
}

// ---------------------------------------------------------------- Start
(async function boot() {
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  const s = await fetch("/api/session").then((r) => r.json()).catch(() => ({ ok: true }));
  if (!s.ok) return showLogin();
  route();
  refreshBadges();
  setInterval(refreshBadges, 15000);
})();
