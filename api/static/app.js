const chat = document.getElementById("chat");
const POLL_MS = 500;

const SKILLS = {
  detect_headers: "Buscar la cabecera",
  detect_bottom: "Buscar el final de los datos",
  strip_totals: "Quitar totales y notas",
  strip_empty_cols: "Quitar columnas vacías",
  extract_clean: "Extraer los datos",
  export_clean: "Crear el Excel limpio",
};

// Steps the user can correct, with the label used in the review.
const FIXABLE = {
  detect_headers: "Cabecera",
  detect_bottom: "Final de los datos",
  strip_totals: "Filas quitadas",
  strip_empty_cols: "Columnas",
};

const escapeHtml = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const seconds = (s) => {
  if (s < 0.1) return "<0,1 s";
  const digits = s < 10 ? 1 : 0;
  return `${s.toLocaleString("es", { minimumFractionDigits: digits, maximumFractionDigits: digits })} s`;
};
const plural = (n, one, many) => `${n.toLocaleString("es")} ${n === 1 ? one : many}`;
const shorten = (text, max) => (text.length > max ? `${text.slice(0, max)}…` : text);

// The pipeline counts rows from 0; Excel shows them from 1.
function describe(skill, r) {
  switch (skill) {
    case "detect_headers": return `Cabecera en la fila ${r.header_row + 1}`;
    case "detect_bottom": return `Los datos acaban en la fila ${r.data_end_row + 1}`;
    case "strip_totals": {
      const rows = r.excluded_rows.map((i) => i + 1);
      if (!rows.length) return "No hay filas que quitar";
      const list = rows.slice(0, 8).join(", ") + (rows.length > 8 ? "…" : "");
      return `${plural(rows.length, "fila quitada", "filas quitadas")}: ${list}`;
    }
    case "strip_empty_cols": return plural(r.columns, "columna con datos", "columnas con datos");
    case "extract_clean": return plural(r.row_count, "fila extraída", "filas extraídas");
    default: return "Listo";
  }
}

// Events -> current state of each skill. A correction clears that skill and the ones after it.
function fold(events) {
  const view = { skills: [], steps: {}, started: false };
  for (const e of events) {
    if (e.type === "started") Object.assign(view, { started: true, skills: e.skills });
    else if (e.type === "reply") {
      view.review = null;
      view.working = true;
      if (e.action === "fix") {
        view.fixed = e.skill;
        for (const s of view.skills.slice(view.skills.indexOf(e.skill))) delete view.steps[s];
      }
    } else if (e.type === "review") Object.assign(view, { review: e, working: false });
    else if (e.type === "done" || e.type === "error") Object.assign(view, { [e.type]: e, working: false });
    else if (e.skill) {
      const step = (view.steps[e.skill] ??= { rejected: [] });
      if (e.type === "rejected") step.rejected.push(e);
      else step[e.type] = e;
    }
  }
  return view;
}

function renderStep(skill, view, running) {
  const { step: done, agent, rejected } = view.steps[skill] ?? { rejected: [] };
  const badge = done
    ? `<span class="badge ${done.used_llm ? "llm" : "code"}">${done.used_llm ? "agente" : "código aprendido"} · ${seconds(done.seconds)}</span>`
    : agent ? `<span class="badge llm">agente trabajando…</span>` : "";
  let detail = done ? `<div class="detail">${escapeHtml(describe(skill, done.result))}</div>` : "";
  if (agent && view.fixed === skill) detail += `<div class="note">${done ? "Rehecho con tu corrección" : "Aplicando tu corrección"}</div>`;
  else if (agent?.reason) detail += `<div class="note">El código aprendido no sirvió: ${escapeHtml(shorten(agent.reason, 160))}</div>`;
  for (const r of rejected) detail += `<div class="note">Respuesta rechazada: ${escapeHtml(shorten(r.reason, 160))}</div>`;
  return `<li class="${done ? "ok" : running ? "now" : "wait"}"><div class="row"><span>${SKILLS[skill] ?? escapeHtml(skill)}</span>${badge}</div>${detail}</li>`;
}

const traceLink = (url) =>
  url?.startsWith("https://") || url?.startsWith("http://localhost")
    ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener">Ver la traza en Langfuse</a>` : "";

function renderTable(headers, rows) {
  const head = headers.map((h) => `<th>${escapeHtml(h)}</th>`).join("");
  const body = rows.map((r) => `<tr>${r.map((v) => `<td>${escapeHtml(v)}</td>`).join("")}</tr>`).join("");
  return `<div class="table"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

const size = (rowCount, headers) => `${plural(rowCount, "fila", "filas")} y ${plural(headers.length, "columna", "columnas")}`;

function renderReview(review, job) {
  let html = "";
  if (review.notice) html += `<p class="error">No he podido aplicar tu corrección, así que mantengo el resultado anterior: ${escapeHtml(shorten(review.notice, 200))}</p>`;
  html += `<p><b>He encontrado ${size(review.row_count, review.headers)}.</b> Así empiezan:</p>${renderTable(review.headers, review.preview)}`;
  if (review.removed_count) {
    const items = review.removed.map((r) => `<li><b>Fila ${r.row + 1}</b>: ${r.cells.length ? r.cells.map(escapeHtml).join(" · ") : "vacía"}</li>`).join("");
    const more = review.removed_count - review.removed.length;
    html += `<p>He quitado ${plural(review.removed_count, "fila", "filas")}:</p><ul class="removed">${items}${more > 0 ? `<li>y ${more} más</li>` : ""}</ul>`;
  }
  if (job.closed) return html;
  const chips = Object.entries(FIXABLE)
    .map(([skill, label]) => `<button type="button" class="chip" data-skill="${skill}" aria-pressed="${skill === job.skill}">${label}</button>`)
    .join("");
  return `${html}<p class="actions"><button type="button" class="export">Está bien, exportar</button>${traceLink(review.trace_url)}</p>
    <p>¿Algo está mal? Elige qué y escríbeme abajo cómo corregirlo:</p><div class="chips">${chips}</div>`;
}

function renderResult(done, id) {
  const how = done.llm_steps
    ? `el agente intervino ${done.llm_steps === 1 ? "una vez" : `${done.llm_steps} veces`}`
    : "todo con código aprendido, sin llamar al modelo";
  return `<p><b>${size(done.row_count, done.headers)}</b> en ${seconds(done.seconds)}: ${how}.</p>${renderTable(done.headers, done.preview)}
    <p class="actions"><a class="download" href="/api/jobs/${id}/file" download>Descargar ${escapeHtml(done.file_name)}</a>${traceLink(done.trace_url)}</p>`;
}

function render(job) {
  const view = fold(job.events);
  let html = `<p><b>${escapeHtml(job.name)}</b>${view.started || view.error ? "" : ": en cola…"}</p>`;
  if (view.started) {
    const next = view.skills.find((s) => !view.steps[s]?.step);
    const busy = !view.review && !view.error;
    html += `<ol>${view.skills.map((s) => renderStep(s, view, busy && s === next)).join("")}</ol>`;
  }
  if (view.review) html += renderReview(view.review, job);
  if (view.error) html += `<p class="error">No se pudo terminar: ${escapeHtml(view.error.message)}</p>${traceLink(view.error.trace_url)}`;
  if (view.done) html += renderResult(view.done, job.id);
  return `<div class="job" data-job="${job.id}">${html}</div>`;
}

async function request(url, options = {}) {
  const response = await fetch(url, { ...options, headers: { "X-ETLAI": "1", ...options.headers } });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : `Error ${response.status}`);
  return data;
}

const jobs = new Map(); // id -> { id, name, index, events, skill, closed }
let waiting = null; // the job whose review is open; what the user types goes to it

const redraw = (job) => chat.updateMessage({ html: render(job) }, job.index);
const newJob = (id, name, events = []) => ({ id, name, events, index: -1, skill: "strip_totals", closed: false });

// Show the job in a new chat message and keep it updated until it finishes or needs the user.
async function show(job, signals) {
  jobs.set(job.id, job);
  await signals.onResponse({ html: render(job) });
  job.index = chat.getMessages().length - 1;
  follow(job);
}

async function follow(job) {
  let failures = 0;
  for (;;) {
    await new Promise((resolve) => setTimeout(resolve, POLL_MS));
    let update;
    try {
      update = await request(`/api/jobs/${job.id}?after=${job.events.length}`);
      failures = 0;
    } catch (error) {
      if (++failures < 10) continue;
      update = { events: [{ type: "error", message: `Se perdió la conexión (${error.message})` }], stopped: true };
    }
    if (update.events.length) {
      job.events.push(...update.events);
      if (update.stopped && job.events.at(-1).type === "review") waiting = job;
      redraw(job);
      chat.scrollToBottom?.();
    }
    if (update.stopped) return;
  }
}

const sendReply = (job, answer) =>
  request(`/api/jobs/${job.id}/reply`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(answer) });

// A correction continues in a new message; the old one stays as it was, without buttons.
async function correct(job, text, signals) {
  await sendReply(job, { action: "fix", skill: job.skill, text });
  waiting = null;
  job.closed = true;
  redraw(job);
  await show(newJob(job.id, job.name, [...job.events]), signals);
}

async function onClick(event) {
  const button = event.target.closest?.("button.chip, button.export");
  const job = button && jobs.get(button.closest(".job").dataset.job);
  if (!job || job.closed) return;
  waiting = job;
  if (button.matches(".chip")) {
    job.skill = button.dataset.skill;
    redraw(job);
    chat.focusInput?.();
    return;
  }
  button.disabled = true;
  try {
    await sendReply(job, { action: "export" });
    waiting = null;
    follow(job);
  } catch (error) {
    button.disabled = false;
    chat.addMessage({ error: error.message });
  }
}

async function handler(body, signals) {
  const upload = body instanceof FormData;
  const file = upload ? body.getAll("files")[0] : null;
  try {
    if (file) {
      const form = new FormData();
      form.append("file", file);
      const { id } = await request("/api/jobs", { method: "POST", body: form });
      await show(newJob(id, file.name), signals);
      return;
    }
    const text = body.messages?.at(-1)?.text?.trim();
    if (waiting && text) await correct(waiting, text, signals);
    else await signals.onResponse({ text: "Adjunta un fichero .xlsx con el botón del clip o arrástralo aquí, y lo limpio." });
  } catch (error) {
    await signals.onResponse({ error: error.message });
  }
}

chat.introMessage = { text: "Hola. Adjunta un Excel (.xlsx) y te devuelvo los datos limpios: sin títulos, totales, notas ni columnas vacías." };
chat.mixedFiles = { files: { acceptedFormats: ".xlsx", maxNumberOfFiles: 1 } };
chat.textInput = { characterLimit: 500, placeholder: { text: "Adjunta un Excel o escribe una corrección…" } };
chat.errorMessages = { displayServiceErrorMessages: true };
chat.messageStyles = {
  default: {
    shared: { bubble: { fontSize: "14px" } },
    ai: { bubble: { maxWidth: "95%", backgroundColor: "#eef1ed", color: "#1d2621" } },
    user: { bubble: { backgroundColor: "#1f6f50" } },
  },
};
chat.auxiliaryStyle = `
  .job { min-width: min(560px, 74vw); } .job p { margin: 6px 0; }
  .job ol { list-style: none; margin: 8px 0; padding: 0; }
  .job li { padding: 7px 0 7px 22px; border-top: 1px solid #d5dbd4; position: relative; }
  .job li::before { position: absolute; left: 2px; content: "○"; color: #8a958e; }
  .job li.ok::before { content: "✓"; color: #1f6f50; font-weight: 700; } .job li.now::before { content: "●"; color: #b26a00; }
  .job li.wait { color: #6d7871; }
  .job .row { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
  .job .badge { font-size: 12px; padding: 1px 8px; border-radius: 10px; white-space: nowrap; }
  .job .code { background: #d3e8dc; color: #14523a; } .job .llm { background: #fde7c4; color: #7a4600; }
  .job .detail, .job .note { font-size: 13px; color: #4c5851; overflow-wrap: anywhere; } .job .note { color: #7a4600; }
  .job .table { overflow-x: auto; max-width: 100%; border: 1px solid #d5dbd4; border-radius: 6px; background: #fff; }
  .job table { border-collapse: collapse; font-size: 12px; } .job th, .job td { padding: 4px 8px; text-align: left; white-space: nowrap; border-bottom: 1px solid #e6eae5; }
  .job .actions { display: flex; gap: 16px; align-items: center; flex-wrap: wrap; margin-top: 10px; } .job a { color: #14523a; }
  .job a.download { background: #1f6f50; color: #fff; padding: 7px 12px; border-radius: 6px; text-decoration: none; }
  .job button { font: inherit; cursor: pointer; border-radius: 6px; padding: 7px 12px; }
  .job button:focus-visible, .job a:focus-visible { outline: 2px solid #1d2621; outline-offset: 2px; }
  .job button.export { background: #1f6f50; color: #fff; border: 1px solid #1f6f50; } .job button:disabled { opacity: 0.6; cursor: default; }
  .job .chips { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 4px; }
  .job button.chip { background: #fff; color: #1d2621; border: 1px solid #aab5ac; padding: 4px 10px; font-size: 13px; }
  .job button.chip[aria-pressed="true"] { background: #1d2621; color: #fff; border-color: #1d2621; }
  .job ul.removed { margin: 4px 0; padding-left: 20px; font-size: 13px; } .job ul.removed li { padding: 1px 0; border: 0; overflow-wrap: anywhere; }
  .job ul.removed li::before { content: none; }
  .job .error { color: #a3261b; overflow-wrap: anywhere; }
`;
chat.connect = { handler };
// Buttons live inside chat messages that are redrawn, so listen once on the whole chat.
const listen = () => (chat.shadowRoot ? chat.shadowRoot.addEventListener("click", onClick) : setTimeout(listen, 50));
customElements.whenDefined("deep-chat").then(listen);
