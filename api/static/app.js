const chat = document.getElementById("chat");
const POLL_MS = 500;

const SKILLS = {
  detect_headers: "Find the header",
  detect_bottom: "Find where the data ends",
  strip_totals: "Remove totals and notes",
  strip_empty_cols: "Remove empty columns",
  extract_clean: "Extract the data",
  export_clean: "Create the clean Excel",
};

// Steps the user can correct, with the label used in the review.
const FIXABLE = {
  detect_headers: "Header",
  detect_bottom: "End of data",
  strip_totals: "Removed rows",
  strip_empty_cols: "Columns",
};

const escapeHtml = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const seconds = (s) => {
  if (s < 0.1) return "<0.1 s";
  const digits = s < 10 ? 1 : 0;
  return `${s.toLocaleString("en", { minimumFractionDigits: digits, maximumFractionDigits: digits })} s`;
};
const plural = (n, one, many) => `${n.toLocaleString("en")} ${n === 1 ? one : many}`;
const shorten = (text, max) => (text.length > max ? `${text.slice(0, max)}…` : text);

// The pipeline counts rows from 0; Excel shows them from 1.
function describe(skill, r) {
  switch (skill) {
    case "detect_headers": return `Header in row ${r.header_row + 1}`;
    case "detect_bottom": return `Data ends in row ${r.data_end_row + 1}`;
    case "strip_totals": {
      const rows = r.excluded_rows.map((i) => i + 1);
      if (!rows.length) return "No rows to remove";
      const list = rows.slice(0, 8).join(", ") + (rows.length > 8 ? "…" : "");
      return `${plural(rows.length, "row removed", "rows removed")}: ${list}`;
    }
    case "strip_empty_cols": return plural(r.columns, "column with data", "columns with data");
    case "extract_clean": return plural(r.row_count, "row extracted", "rows extracted");
    default: return "Done";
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
    ? `<span class="badge ${done.used_llm ? "llm" : "code"}">${done.used_llm ? "agent" : "learned code"} · ${seconds(done.seconds)}</span>`
    : agent ? `<span class="badge llm">agent working…</span>` : "";
  let detail = done ? `<div class="detail">${escapeHtml(describe(skill, done.result))}</div>` : "";
  if (agent && view.fixed === skill) detail += `<div class="note">${done ? "Redone with your correction" : "Applying your correction"}</div>`;
  else if (agent?.reason) detail += `<div class="note">The learned code didn't work: ${escapeHtml(shorten(agent.reason, 160))}</div>`;
  for (const r of rejected) detail += `<div class="note">Answer rejected: ${escapeHtml(shorten(r.reason, 160))}</div>`;
  return `<li class="${done ? "ok" : running ? "now" : "wait"}"><div class="row"><span>${SKILLS[skill] ?? escapeHtml(skill)}</span>${badge}</div>${detail}</li>`;
}

const traceLink = (url) =>
  url?.startsWith("https://") || url?.startsWith("http://localhost")
    ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener">View trace in Langfuse</a>` : "";

function renderTable(headers, rows) {
  const head = headers.map((h) => `<th>${escapeHtml(h)}</th>`).join("");
  const body = rows.map((r) => `<tr>${r.map((v) => `<td>${escapeHtml(v)}</td>`).join("")}</tr>`).join("");
  return `<div class="table"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

const size = (rowCount, headers) => `${plural(rowCount, "row", "rows")} and ${plural(headers.length, "column", "columns")}`;

function renderReview(review, job) {
  let html = "";
  if (review.notice) html += `<p class="error">I couldn't apply your correction, so I kept the previous result: ${escapeHtml(shorten(review.notice, 200))}</p>`;
  html += `<p><b>I found ${size(review.row_count, review.headers)}.</b> This is how they start:</p>${renderTable(review.headers, review.preview)}`;
  if (review.removed_count) {
    const items = review.removed.map((r) => `<li><b>Row ${r.row + 1}</b>: ${r.cells.length ? r.cells.map(escapeHtml).join(" · ") : "empty"}</li>`).join("");
    const more = review.removed_count - review.removed.length;
    html += `<p>I removed ${plural(review.removed_count, "row", "rows")}:</p><ul class="removed">${items}${more > 0 ? `<li>and ${more} more</li>` : ""}</ul>`;
  }
  if (job.closed) return html;
  const used = job.events.filter((e) => e.type === "reply" && e.action === "fix").length;
  const left = config.fixes_per_file === null ? Infinity : config.fixes_per_file - used;
  const chips = Object.entries(FIXABLE)
    .map(([skill, label]) => `<button type="button" class="chip" data-skill="${skill}" aria-pressed="${skill === job.skill}">${label}</button>`)
    .join("");
  if (job.sample?.hint && !used) {
    html += `<div class="hint"><p><b>Look closely:</b> ${escapeHtml(job.sample.hint)} Ask the agent to fix it:</p>
      <button type="button" class="suggested">“${escapeHtml(job.sample.fix.text)}”</button></div>`;
  }
  html += `<p class="actions"><button type="button" class="export">Looks good, export</button>${traceLink(review.trace_url)}</p>`;
  if (left <= 0) return `${html}<p>You have used all the corrections for this file.</p>`;
  const limit = left === Infinity ? "" : ` (${left === 1 ? "1 correction left" : `${left} corrections left`})`;
  return `${html}<p>Something wrong? Pick what it is and tell me below how to fix it${limit}:</p><div class="chips">${chips}</div>`;
}

function renderResult(done, id) {
  const how = done.llm_steps
    ? `the agent stepped in ${done.llm_steps === 1 ? "once" : `${done.llm_steps} times`}`
    : "learned code only, no model calls";
  return `<p><b>${size(done.row_count, done.headers)}</b> in ${seconds(done.seconds)}: ${how}.</p>${renderTable(done.headers, done.preview)}
    <p class="actions"><a class="download" href="/api/jobs/${id}/file" download>Download ${escapeHtml(done.file_name)}</a>${traceLink(done.trace_url)}</p>`;
}

function render(job) {
  const view = fold(job.events);
  let html = `<p><b>${escapeHtml(job.name)}</b>${view.started || view.error ? "" : config.public ? ": starting… the first file of the day can take up to a minute" : ": queued…"}</p>`;
  if (view.started) {
    const next = view.skills.find((s) => !view.steps[s]?.step);
    const busy = !view.review && !view.error;
    html += `<ol>${view.skills.map((s) => renderStep(s, view, busy && s === next)).join("")}</ol>`;
  }
  if (view.review) html += renderReview(view.review, job);
  if (view.error) html += `<p class="error">Could not finish: ${escapeHtml(view.error.message)}</p>${traceLink(view.error.trace_url)}`;
  if (view.done) html += renderResult(view.done, job.id);
  return `<div class="job" data-job="${job.id}">${html}</div>`;
}

async function request(url, options = {}) {
  const response = await fetch(url, { ...options, headers: { "X-ETLAI": "1", ...options.headers } });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : `Error ${response.status}`);
  return data;
}

let config = { public: false, fixes_per_file: null, samples: [] };
let email = "";
const welcome = document.getElementById("welcome");

const jobs = new Map(); // id -> { id, name, sample, index, events, skill, closed }
let waiting = null; // the job whose review is open; what the user types goes to it

const redraw = (job) => chat.updateMessage({ html: render(job) }, job.index);
const newJob = (id, name, sample, events = []) => ({ id, name, sample, events, index: -1, skill: "strip_totals", closed: false });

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
      update = { events: [{ type: "error", message: `Connection lost (${error.message})` }], stopped: true };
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
  await show(newJob(job.id, job.name, job.sample, [...job.events]), signals);
}

// Samples and suggested corrections look like messages written by the user, and answer() replies to them.
let clicked = null;
function say(text, action) {
  clicked = action;
  chat.submitUserMessage({ text });
}

async function onClick(event) {
  const sampleButton = event.target.closest?.("button.sample");
  if (sampleButton) {
    const sample = config.samples.find((s) => s.file === sampleButton.dataset.file);
    say(`Try the sample: ${sample.label}`, async (signals) => {
      const { id } = await request(`/api/samples/${sample.file}`, { method: "POST" });
      await show(newJob(id, sample.file, sample), signals);
    });
    return;
  }
  const suggested = event.target.closest?.("button.suggested");
  if (suggested) {
    const job = jobs.get(suggested.closest(".job").dataset.job);
    if (job.closed) return;
    job.skill = job.sample.fix.skill;
    say(job.sample.fix.text, (signals) => correct(job, job.sample.fix.text, signals));
    return;
  }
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
  const action = clicked;
  clicked = null;
  try {
    if (action) {
      await action(signals);
      return;
    }
    const text = (upload ? "" : body.messages?.at(-1)?.text ?? "").trim();
    if (file && config.public && !email) {
      await signals.onResponse({ text: "I need your email first. Then attach the Excel file again." });
      welcome.showModal();
      return;
    }
    if (file) {
      const form = new FormData();
      form.append("email", email);
      form.append("file", file);
      const { id } = await request("/api/jobs", { method: "POST", body: form });
      await show(newJob(id, file.name), signals);
      return;
    }
    if (waiting && text) await correct(waiting, text, signals);
    else await signals.onResponse({ text: "Attach an .xlsx file with the paperclip button, or drop it here, and I'll clean it." });
  } catch (error) {
    await signals.onResponse({ error: error.message });
  }
}

const HELLO = "Hi! Attach an Excel file (.xlsx) and I'll give you back the clean data: no titles, totals, notes or empty columns.";
chat.mixedFiles = { files: { acceptedFormats: ".xlsx", maxNumberOfFiles: 1 } };
chat.textInput = { characterLimit: 500, placeholder: { text: "Attach an Excel file or type a correction…" } };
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
  .job ul.samples { margin: 8px 0 2px; padding: 0; } .job ul.samples li { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; padding: 5px 0; border: 0; }
  .job ul.samples li::before { content: none; } .job ul.samples span { font-size: 13px; color: #4c5851; }
  .job button.sample { min-width: 150px; background: #fff; color: #14523a; border: 1px solid #1f6f50; text-align: left; }
  .job .hint { margin: 10px 0; padding: 4px 12px 12px; border: 1px solid #e3b35c; border-radius: 6px; background: #fff8ea; }
  .job button.suggested { background: #7a4600; color: #fff; border: 1px solid #7a4600; text-align: left; }
  .job .error { color: #a3261b; overflow-wrap: anywhere; }
`;
// Ask for the email in a dialog. It can be closed to look around, and opens again when they try to upload.
function askEmail() {
  document.getElementById("files-per-email").textContent = config.files_per_email;
  document.getElementById("email-days").textContent = config.email_days;
  if (config.contact) document.getElementById("contact").textContent = `To delete it sooner, write to ${config.contact}.`;
  welcome.querySelector("form").addEventListener("submit", () => {
    email = document.getElementById("email").value.trim();
    setTimeout(() => chat.focusInput?.());
  });
  document.getElementById("skip-email").addEventListener("click", () => welcome.close());
  welcome.showModal();
}

function intro() {
  const items = config.samples
    .map((s) => `<li><button type="button" class="sample" data-file="${s.file}">${escapeHtml(s.label)}</button>
      <span>${escapeHtml(s.about)} · <a href="samples/${s.file}" download>see the original</a></span></li>`)
    .join("");
  return `<div class="job"><p>${escapeHtml(HELLO)}</p><p>No messy file at hand? Try a sample:</p><ul class="samples">${items}</ul></div>`;
}

// The chat starts once the page knows whether it is the public demo.
request("/api/config")
  .then((loaded) => {
    config = loaded;
    chat.introMessage = { html: intro() };
    chat.connect = { handler };
    if (config.public) askEmail();
  })
  .catch((error) => { chat.introMessage = { text: `The demo is not responding: ${error.message}` }; });
// Buttons live inside chat messages that are redrawn, so listen once on the whole chat.
const listen = () => (chat.shadowRoot ? chat.shadowRoot.addEventListener("click", onClick) : setTimeout(listen, 50));
customElements.whenDefined("deep-chat").then(listen);
