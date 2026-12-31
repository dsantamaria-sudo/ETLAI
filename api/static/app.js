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

function renderStep(skill, events, running) {
  const mine = events.filter((e) => e.skill === skill);
  const done = mine.find((e) => e.type === "step");
  const agent = mine.find((e) => e.type === "agent");
  const rejected = mine.filter((e) => e.type === "rejected");
  const state = done ? "ok" : running ? "now" : "wait";
  const badge = done
    ? `<span class="badge ${done.used_llm ? "llm" : "code"}">${done.used_llm ? "agente" : "código aprendido"} · ${seconds(done.seconds)}</span>`
    : agent ? `<span class="badge llm">agente trabajando…</span>` : "";
  let detail = done ? `<div class="detail">${escapeHtml(describe(skill, done.result))}</div>` : "";
  if (agent?.reason) detail += `<div class="note">El código aprendido no sirvió: ${escapeHtml(shorten(agent.reason, 160))}</div>`;
  for (const r of rejected) detail += `<div class="note">Respuesta rechazada: ${escapeHtml(shorten(r.reason, 160))}</div>`;
  return `<li class="${state}"><div class="row"><span>${SKILLS[skill] ?? escapeHtml(skill)}</span>${badge}</div>${detail}</li>`;
}

const traceLink = (url) =>
  url?.startsWith("https://") || url?.startsWith("http://localhost")
    ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener">Ver la traza en Langfuse</a>` : "";

function renderResult(done, id) {
  const head = done.headers.map((h) => `<th>${escapeHtml(h)}</th>`).join("");
  const body = done.preview.map((r) => `<tr>${r.map((v) => `<td>${escapeHtml(v)}</td>`).join("")}</tr>`).join("");
  const how = done.llm_steps
    ? `${plural(done.llm_steps, "paso necesitó", "pasos necesitaron")} al agente`
    : "todo con código aprendido, sin llamar al modelo";
  return `<p><b>${plural(done.row_count, "fila", "filas")} y ${plural(done.headers.length, "columna", "columnas")}</b> en ${seconds(done.seconds)}: ${how}.</p>
    <div class="table"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>
    <p class="actions"><a class="download" href="/api/jobs/${id}/file" download>Descargar ${escapeHtml(done.file_name)}</a>${traceLink(done.trace_url)}</p>`;
}

function render(name, id, events) {
  const started = events.find((e) => e.type === "started");
  const done = events.find((e) => e.type === "done");
  const error = events.find((e) => e.type === "error");
  let html = `<p><b>${escapeHtml(name)}</b>${started || error ? "" : ": en cola…"}</p>`;
  if (started) {
    const finished = events.filter((e) => e.type === "step").length;
    html += `<ol>${started.skills.map((s, i) => renderStep(s, events, i === finished && !error)).join("")}</ol>`;
  }
  if (error) html += `<p class="error">No se pudo terminar: ${escapeHtml(error.message)}</p>${traceLink(error.trace_url)}`;
  if (done) html += renderResult(done, id);
  return `<div class="job">${html}</div>`;
}

async function request(url, options = {}) {
  const response = await fetch(url, { ...options, headers: { "X-ETLAI": "1" } });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : `Error ${response.status}`);
  return data;
}

async function follow(id, name, index) {
  const events = [];
  let failures = 0;
  for (;;) {
    await new Promise((resolve) => setTimeout(resolve, POLL_MS));
    let update;
    try {
      update = await request(`/api/jobs/${id}?after=${events.length}`);
      failures = 0;
    } catch (error) {
      if (++failures < 10) continue;
      update = { events: [{ type: "error", message: `Se perdió la conexión (${error.message})` }], finished: true };
    }
    if (update.events.length) {
      events.push(...update.events);
      chat.updateMessage({ html: render(name, id, events) }, index);
      chat.scrollToBottom?.();
    }
    if (update.finished) return;
  }
}

async function handler(body, signals) {
  const files = body instanceof FormData ? body.getAll("files") : [];
  if (!files.length) {
    await signals.onResponse({ text: "Adjunta un fichero .xlsx con el botón del clip o arrástralo aquí, y lo limpio." });
    return;
  }
  const form = new FormData();
  form.append("file", files[0]);
  try {
    const { id } = await request("/api/jobs", { method: "POST", body: form });
    const name = files[0].name;
    await signals.onResponse({ html: render(name, id, []) });
    follow(id, name, chat.getMessages().length - 1);
  } catch (error) {
    await signals.onResponse({ error: error.message });
  }
}

chat.introMessage = { text: "Hola. Adjunta un Excel (.xlsx) y te devuelvo los datos limpios: sin títulos, totales, notas ni columnas vacías." };
chat.mixedFiles = { files: { acceptedFormats: ".xlsx", maxNumberOfFiles: 1 } };
chat.textInput = { placeholder: { text: "Adjunta un Excel…" } };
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
  .job .error { color: #a3261b; overflow-wrap: anywhere; }
`;
chat.connect = { handler };
