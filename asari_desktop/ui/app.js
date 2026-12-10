// Asari Desktop UI. Talks to the local server at /api (same origin, session cookie).

const $ = (sel) => document.querySelector(sel);
const state = { jobs: [], current: null, events: null, info: null };

async function api(path, opts = {}) {
  const r = await fetch("/api" + path, {
    headers: { "Content-Type": "application/json" }, ...opts,
  });
  if (r.status === 401) { document.body.innerHTML = "<p style='margin:3em'>Session expired. Reopen Asari Desktop from its menu-bar / tray icon.</p>"; throw new Error("401"); }
  const body = r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error(body?.detail ? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : r.statusText);
  return body;
}

function show(view) {
  for (const id of ["new-view", "job-view", "welcome"]) $("#" + id).hidden = id !== view;
}

const fmtTime = (iso) => iso ? new Date(iso).toLocaleString() : "";
function duration(a, b) {
  if (!a) return "";
  const s = Math.round(((b ? new Date(b) : new Date()) - new Date(a)) / 1000);
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}

// ------------------------------------------------------------------ job list
async function refreshJobs() {
  state.jobs = await api("/jobs");
  const ul = $("#job-list");
  ul.innerHTML = "";
  for (const j of state.jobs) {
    const li = document.createElement("li");
    li.className = j.id === state.current ? "active" : "";
    li.innerHTML = `<span class="jname"></span><span class="badge ${j.status}">${j.status}</span>
                    <span class="jtime">${fmtTime(j.created)} · ${j.n_files} files</span>`;
    li.querySelector(".jname").textContent = j.name;
    li.onclick = () => openJob(j.id);
    ul.appendChild(li);
  }
  $("#no-jobs").hidden = state.jobs.length > 0;
  const cur = state.jobs.find((j) => j.id === state.current);
  if (cur) renderJobHead(cur);
}

// ------------------------------------------------------------------ new run
function openForm() {
  state.current = null;
  closeEvents();
  refreshJobs();
  $("#form-error").textContent = "";
  show("new-view");
}

let scanTimer;
async function scanInput() {
  const path = $("#input_dir").value.trim();
  const info = $("#scan-info");
  if (!path) { info.textContent = ""; return; }
  const s = await api("/scan?path=" + encodeURIComponent(path));
  if (!s.exists) info.textContent = "Folder not found.";
  else if (!s.n_mzml) info.textContent = "No .mzML files in this folder.";
  else info.textContent = `${s.n_mzml} mzML files, ${s.size_mb.toLocaleString()} MB`;
  if (s.exists && !$("#name").value) $("#name").placeholder = path.split(/[\\/]/).filter(Boolean).pop();
}

async function pick(purpose) {
  const { path } = await api("/pick-folder?purpose=" + purpose, { method: "POST" });
  if (!path) return;
  $(purpose === "input" ? "#input_dir" : "#output_dir").value = path;
  if (purpose === "input") scanInput();
}

async function submitForm(ev) {
  ev.preventDefault();
  const f = new FormData(ev.target);
  const body = {
    input_dir: f.get("input_dir").trim(),
    output_dir: f.get("output_dir").trim() || null,
    name: f.get("name").trim() || null,
    ion_mode: f.get("ion_mode"),
    instrument_type: f.get("instrument_type"),
    ppm: Number(f.get("ppm")),
    cores: f.get("cores") ? Number(f.get("cores")) : null,
    diagnosis: f.get("diagnosis") === "on",
  };
  try {
    const job = await api("/jobs", { method: "POST", body: JSON.stringify(body) });
    await openJob(job.id);
  } catch (e) {
    $("#form-error").textContent = e.message;
  }
}

// ------------------------------------------------------------------ job view
function closeEvents() {
  if (state.events) { state.events.close(); state.events = null; }
}

function renderJobHead(j) {
  $("#job-title").textContent = j.name;
  const p = j.params;
  $("#job-sub").textContent =
    `${j.n_files} files · ${p.ion_mode} · ${p.instrument_type} · ${p.ppm} ppm · ` +
    `submitted ${fmtTime(j.created)}` +
    (j.started ? ` · ${j.finished ? "took" : "running"} ${duration(j.started, j.finished)}` : "");
  const badge = $("#job-status");
  badge.className = "badge " + j.status;
  badge.textContent = j.status;
  $("#job-message").textContent = j.message || "";
  const active = j.status === "QUEUED" || j.status === "PROCESSING";
  $("#cancel-btn").hidden = !active;
  $("#reveal-btn").disabled = !j.project_dir && !active;
}

async function openJob(id) {
  closeEvents();
  state.current = id;
  const j = await api("/jobs/" + id);
  renderJobHead(j);
  $("#log").textContent = "";
  $("#dashboard").hidden = true;
  show("job-view");
  refreshJobs();

  // Live log + status via server-sent events (replaces polling /result/<token>).
  const es = new EventSource(`/api/jobs/${id}/events`);
  state.events = es;
  es.addEventListener("log", (e) => {
    const pre = $("#log");
    const atBottom = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 20;
    pre.textContent += JSON.parse(e.data);
    if (atBottom) pre.scrollTop = pre.scrollHeight;
  });
  es.addEventListener("status", (e) => {
    const job = JSON.parse(e.data);
    if (job.id !== state.current) return;
    renderJobHead(job);
    refreshJobs();
    if (job.status === "COMPLETED") loadDashboard(job.id);
  });
  es.onerror = () => es.close();   // stream ends when the job is finished
}

// ------------------------------------------------------------------ dashboard
const plotCfg = { displaylogo: false, responsive: true };
const baseLayout = (title, x, y) => ({
  title: { text: title, font: { size: 14 } }, margin: { l: 55, r: 15, t: 40, b: 45 },
  xaxis: { title: x }, yaxis: { title: y }, font: { family: "system-ui", size: 11 },
  paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
});

function hist(el, values, title, x) {
  Plotly.newPlot(el, [{ type: "histogram", x: values, marker: { color: "#1e5eb4" }, nbinsx: 60 }],
    { ...baseLayout(title, x, "features"), bargap: 0.05 }, plotCfg);
}

async function loadDashboard(id) {
  let p;
  try { p = await api(`/jobs/${id}/preview`); } catch { return; }
  if (state.current !== id) return;
  $("#dashboard").hidden = false;
  $("#log-box").open = false;
  $("#dash-desc").innerHTML = p.description;   // generated by our own server

  Plotly.newPlot("plot-scatter", [{
    // SVG works everywhere; WebGL only when needed for speed (not available in some VMs/remote desktops).
    type: p.mz.length > 15000 ? "scattergl" : "scatter", mode: "markers", x: p.rtime, y: p.mz,
    text: p.id.map((f, i) => `${f}<br>snr(log10) ${p.log10_snr[i]}<br>shape ${p.peak_shape[i]}<br>detected in ${p.detection_counts[i]}`),
    hovertemplate: "%{text}<br>m/z %{y}<br>RT %{x} s<extra></extra>",
    marker: { size: 4, color: p.log10_snr, colorscale: "Viridis", opacity: 0.7,
              colorbar: { title: "log10 SNR", thickness: 12 } },
  }], baseLayout("Features: m/z vs retention time", "retention time (s)", "m/z"), plotCfg);

  hist("plot-area", p.peak_area_sqrt, "Peak area (sqrt)", "sqrt(peak area)");
  hist("plot-snr", p.log10_snr, "Signal-to-noise ratio", "log10(SNR + 1)");
  hist("plot-shape", p.peak_shape, "Peak shape (goodness of fitting)", "goodness of fitting");
  hist("plot-csel", p.c_selectivity, "Chromatographic selectivity", "cSelectivity");

  const rt = $("#plot-rt");
  if (p.rt_align && p.rt_align.length) {
    rt.hidden = false;
    Plotly.newPlot(rt, p.rt_align.map((s) => ({
      type: "scatter", mode: "lines", name: s.name, x: s.rtime, y: s.shift, line: { width: 1 },
    })), { ...baseLayout("Retention time alignment", "retention time (s)", "RT shift (s)"),
           showlegend: p.rt_align.length <= 30 }, plotCfg);
  } else {
    rt.hidden = true;
  }
}

// ------------------------------------------------------------------ actions
async function init() {
  state.info = await api("/info");
  $("#versions").textContent = `app ${state.info.version} · asari ${state.info.asari_version}`;
  $("#output_dir").value = state.info.default_output_dir;
  $("#cores").placeholder = `all (${state.info.cpu_count})`;

  $("#new-btn").onclick = openForm;
  $("#job-form").onsubmit = submitForm;
  document.querySelectorAll("[data-pick]").forEach((b) => (b.onclick = () => pick(b.dataset.pick)));
  $("#input_dir").addEventListener("input", () => { clearTimeout(scanTimer); scanTimer = setTimeout(scanInput, 400); });

  $("#reveal-btn").onclick = () => api(`/jobs/${state.current}/reveal`, { method: "POST" }).catch((e) => alert(e.message));
  $("#cancel-btn").onclick = async () => {
    if (confirm("Cancel this run?")) await api(`/jobs/${state.current}/cancel`, { method: "POST" });
  };
  $("#delete-btn").onclick = async () => {
    const j = state.jobs.find((x) => x.id === state.current);
    if (!confirm(`Delete run "${j.name}" from the list?`)) return;
    const files = j.project_dir && confirm(`Also delete its result folder?\n${j.project_dir}`);
    closeEvents();
    await api(`/jobs/${state.current}?delete_results=${!!files}`, { method: "DELETE" });
    state.current = null;
    show("welcome");
    refreshJobs();
  };
  $("#quit-btn").onclick = async () => {
    if (!confirm("Quit Asari Desktop? Any running job will be stopped.")) return;
    await api("/quit", { method: "POST" }).catch(() => {});
    document.body.innerHTML = "<p style='margin:3em'>Asari Desktop has quit. You can close this tab.</p>";
  };

  await refreshJobs();
  setInterval(refreshJobs, 3000);
  if (state.jobs.length) openJob(state.jobs[0].id); else show("welcome");
}

init();
