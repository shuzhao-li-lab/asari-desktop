// Asari Desktop UI. Talks to the local server at /api (same origin, session cookie).
// Forms are generated from /api/schema, which the server builds from the installed asari.

const $ = (sel) => document.querySelector(sel);
const state = {
  info: null, schema: null, idx: {}, jobs: [], current: null, events: null,
  form: null, scan: null, tab: "overview", planTimer: null,
};

// ------------------------------------------------------------------ helpers
function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v === true) e.setAttribute(k, "");
    else e.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined) e.append(kid);
  return e;
}

async function api(path, opts = {}) {
  const r = await fetch("/api" + path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (r.status === 401) {
    document.body.innerHTML = "<p style='margin:3em'>Session expired. Reopen Asari Desktop from its menu-bar / tray icon.</p>";
    throw new Error("401");
  }
  const body = r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text();
  if (!r.ok) {
    const d = body?.detail;
    throw new Error(typeof d === "string" ? d : d ? d.map?.((x) => x.msg).join("; ") || JSON.stringify(d) : r.statusText);
  }
  return body;
}
const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body ?? {}) });

const fmtTime = (iso) => (iso ? new Date(iso).toLocaleString() : "");
function duration(a, b) {
  if (!a) return "";
  const s = Math.round(((b ? new Date(b) : new Date()) - new Date(a)) / 1000);
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const fmtSize = (n) => (n < 1024 ? `${n} B` : n < 2 ** 20 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 2 ** 20).toFixed(1)} MB`);
const basename = (p) => (p || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop();
const dirname = (p) => (p || "").replace(/[\\/]+$/, "").replace(/[\\/][^\\/]*$/, "");
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const subLabel = (s) => state.schema.subcommands[s]?.label || s;
const wfLabel = (w) => (w ? state.schema.workflows[w]?.label || w : "");

function show(view) {
  for (const id of ["new-view", "job-view", "welcome"]) $("#" + id).hidden = id !== view;
  $("main").scrollTop = 0;
}

// ------------------------------------------------------------------ schema logic
function appliesTo(p, sub, wf) {
  const a = p.applies[sub];
  if (!a) return false;
  return a === "*" || (!!wf && a.includes(wf));
}
const choicesFor = (p, wf) => (p.choices_by_workflow || {})[wf] || p.choices || [];
function defaultFor(p, wf) {
  if (p.default_by_workflow && wf in p.default_by_workflow) return p.default_by_workflow[wf];
  if ("app_default" in p) return p.app_default;
  return p.default;
}
function effective(key) {
  const p = state.idx[key], f = state.form;
  if (!p) return undefined;
  return key in f.values ? f.values[key] : defaultFor(p, f.workflow);
}
function visible(p) {
  const f = state.form;
  const cond = (p.show_if_sub || {})[f.subcommand] ?? p.show_if ?? {};
  return Object.entries(cond).every(([k, want]) => {
    const have = effective(k);
    return (Array.isArray(want) ? want : [want]).some((w) => String(w) === String(have));
  });
}
const isChanged = (key) => key in state.form.values && !same(state.form.values[key], defaultFor(state.idx[key], state.form.workflow));
const applicable = () => state.schema.params.filter((p) => appliesTo(p, state.form.subcommand, state.form.workflow));

function setValue(key, v) {
  const p = state.idx[key];
  if (v === "" || v === null || v === undefined || same(v, defaultFor(p, state.form.workflow))) delete state.form.values[key];
  else state.form.values[key] = v;
}

// ------------------------------------------------------------------ run list
async function refreshJobs() {
  state.jobs = await api("/jobs");
  const ul = $("#job-list");
  ul.replaceChildren();
  for (const j of state.jobs) {
    const badge = j.status === "COMPLETED" && j.warnings ? "WARN" : j.status;
    ul.append(h("li", { class: j.id === state.current ? "active" : "", onclick: () => openJob(j.id) },
      h("span", { class: "jname", text: j.name }),
      h("span", { class: `badge ${badge}`, text: badge === "WARN" ? "WARNING" : j.status }),
      h("span", { class: "jkind", text: [subLabel(j.subcommand), wfLabel(j.workflow)].filter(Boolean).join(" · ") }),
      h("span", { class: "jtime", text: `${fmtTime(j.created)} · ${plural(j.n_files, j.subcommand === "process" ? "file" : "input")}` })));
  }
  $("#no-jobs").hidden = state.jobs.length > 0;
  const cur = state.jobs.find((j) => j.id === state.current);
  if (cur && !$("#job-view").hidden) renderJobHead(cur);
}

// ------------------------------------------------------------------ new-run form
function newForm(sub = "process", init = {}) {
  const wfs = state.schema.subcommands[sub].workflows;
  return {
    subcommand: sub, workflow: init.workflow && wfs.includes(init.workflow) ? init.workflow : wfs[0] || null,
    inputs: init.inputs || [], files: init.files || null,
    output_dir: init.output_dir || state.info.default_output_dir, name: init.name || "",
    values: { ...(init.values || {}) },
  };
}

function openForm(form) {
  state.current = null;
  closeEvents();
  state.form = form || newForm();
  state.scan = null;
  $("#param-filter").value = "";
  $("#form-error").textContent = "";
  renderForm();
  refreshJobs();
  show("new-view");
}

function renderForm() {
  const f = state.form, sc = state.schema, sub = sc.subcommands[f.subcommand];
  // subcommand tabs
  $("#sub-tabs").replaceChildren(...Object.entries(sc.subcommands).map(([k, s]) =>
    h("button", { role: "tab", "aria-selected": String(k === f.subcommand), text: s.label,
      onclick: () => { if (k !== f.subcommand) { state.form = newForm(k, { output_dir: f.output_dir, values: f.values, workflow: f.workflow }); state.scan = null; renderForm(); } } })));
  $("#sub-summary").textContent = sub.summary;
  // workflows
  $("#wf-card").hidden = !sub.workflows.length;
  $("#wf-tabs").replaceChildren(...sub.workflows.map((w) =>
    h("button", { role: "radio", "aria-checked": String(w === f.workflow), text: wfLabel(w),
      onclick: () => { f.workflow = w; renderForm(); } })));
  $("#wf-about").textContent = f.workflow ? sc.workflows[f.workflow]?.description || "" : "";
  $("#output_dir").value = f.output_dir;
  $("#run-name").value = f.name;
  renderInput();
  renderParams();
  schedulePlan();
}

// ---- input area, by subcommand
function compatibleRuns(purpose) {
  const f = state.form;
  return state.jobs.filter((j) => j.status === "COMPLETED" && j.project_dir).filter((j) => {
    const o = j.outputs || [];
    if (purpose === "preannotation") return o.includes("khipus");
    if (f.subcommand === "deconvolute") return o.includes("feature_table");
    if (f.subcommand === "annotate") {
      const algo = effective("search_algorithm");
      if (f.workflow === "LC" || (f.workflow === "LCMSMS" && ["mz", "rtmz"].includes(algo))) return o.includes("feature_table");
      if (f.workflow === "GC") return o.includes("feature_table") || o.includes("pseudospectra");
      return o.includes("ms2_spectra");
    }
    if (f.subcommand === "join") {
      return effective("join_algorithm") === "annotation_combine" ? o.length > 0 : o.includes("feature_table");
    }
    return false;
  });
}
const runOption = (j) => h("option", { value: j.project_dir, text: `${j.name} — ${subLabel(j.subcommand)} ${wfLabel(j.workflow)} (${fmtTime(j.finished)})` });

async function browse(kind, prompt, types = []) {
  try {
    const { paths } = await post("/pick", { kind, prompt, types });
    return paths || [];
  } catch (e) { $("#form-error").textContent = e.message; return []; }
}

function renderInput() {
  const f = state.form, kind = state.schema.subcommands[f.subcommand].input;
  const area = $("#input-area");
  area.replaceChildren();
  const pathInput = (placeholder) => h("input", { id: "in-path", value: f.inputs[0] || "", placeholder, spellcheck: "false",
    oninput: (e) => { f.inputs = [e.target.value.trim()]; if (kind === "mzml_dir") debounceScan(); schedulePlan(); } });
  const setPath = (p) => { f.inputs = [p]; $("#in-path").value = p; if (kind === "mzml_dir") scanInput(); schedulePlan(); };

  if (kind === "mzml_dir") {
    area.append(
      h("label", {}, "Folder of mzML files (centroided)",
        h("div", { class: "row" }, pathInput("/path/to/mzML folder"),
          h("button", { type: "button", text: "Browse…", onclick: async () => { const [p] = await browse("dir", "Select the folder of mzML files"); if (p) setPath(p); } }))),
      h("small", { id: "scan-info" }),
      h("div", { id: "file-select" }));
    scanInput();
  } else if (kind === "mzml_file") {
    area.append(h("label", {}, "mzML file",
      h("div", { class: "row" }, pathInput("/path/to/file.mzML"),
        h("button", { type: "button", text: "Browse…", onclick: async () => { const [p] = await browse("file", "Select an mzML file", ["mzML"]); if (p) setPath(p); } }))));
  } else if (kind === "result") {
    const runs = compatibleRuns();
    area.append(
      h("label", {}, `From ${state.schema.subcommands[f.subcommand].input_hint}`,
        h("div", { class: "row" }, pathInput("result folder or file"),
          h("button", { type: "button", text: "Folder…", onclick: async () => { const [p] = await browse("dir", "Select a result folder"); if (p) setPath(p); } }),
          h("button", { type: "button", text: "File…", onclick: async () => { const [p] = await browse("file", "Select a result file", ["tsv", "json", "msp"]); if (p) setPath(p); } }))),
      runs.length ? h("label", {}, h("span", { class: "hint", text: "or a previous run" }),
        h("select", { onchange: (e) => e.target.value && setPath(e.target.value) },
          h("option", { value: "", text: `— ${runs.length} suitable ${runs.length === 1 ? "run" : "runs"} —` }), ...runs.map(runOption))) : null);
  } else if (kind === "result_list") {
    const runs = compatibleRuns();
    const add = (paths) => { for (const p of paths) if (p && !f.inputs.includes(p)) f.inputs.push(p); renderInput(); schedulePlan(); };
    area.append(
      h("div", { class: "hint", text: `Inputs: ${state.schema.subcommands[f.subcommand].input_hint}, in order (the first is the reference)` }),
      h("ul", { class: "input-list" }, ...f.inputs.map((p, i) => h("li", {},
        h("span", { text: p, title: p }),
        h("button", { class: "small", text: "↑", disabled: i === 0, onclick: () => { [f.inputs[i - 1], f.inputs[i]] = [f.inputs[i], f.inputs[i - 1]]; renderInput(); schedulePlan(); } }),
        h("button", { class: "small", text: "Remove", onclick: () => { f.inputs.splice(i, 1); renderInput(); schedulePlan(); } })))),
      h("div", { class: "row" },
        h("button", { type: "button", text: "Add folder…", onclick: async () => add(await browse("dir", "Add a result folder")) }),
        h("button", { type: "button", text: "Add files…", onclick: async () => add(await browse("files", "Add result files", ["tsv", "json"])) }),
        runs.length ? h("select", { onchange: (e) => { add([e.target.value]); } },
          h("option", { value: "", text: `Add a previous run (${runs.length})…` }), ...runs.map(runOption)) : null));
  }
}

let scanTimer;
function debounceScan() { clearTimeout(scanTimer); scanTimer = setTimeout(scanInput, 400); }
async function scanInput() {
  const f = state.form, path = f.inputs[0];
  const info = $("#scan-info"), box = $("#file-select");
  if (!info) return;
  if (!path) { info.textContent = ""; box.replaceChildren(); state.scan = null; renderParams(); return; }
  const s = await api("/scan?path=" + encodeURIComponent(path));
  state.scan = s.exists && s.n_mzml ? s : null;
  if (!s.exists) info.textContent = "Folder not found.";
  else if (!s.n_mzml) info.textContent = "No .mzML files in this folder.";
  else info.textContent = `${s.n_mzml} mzML files, ${s.size_mb.toLocaleString()} MB`;
  if (f.files) f.files = f.files.filter((x) => s.files.includes(x));
  renderFileSelect();
  renderParams();          // reference sample list depends on the files
  schedulePlan();
}

function renderFileSelect() {
  const f = state.form, s = state.scan, box = $("#file-select");
  box.replaceChildren();
  if (!s) return;
  const chosen = new Set(f.files || s.files);
  const count = h("span", { class: "hint", text: `${chosen.size} of ${s.files.length} files used` });
  const list = h("div", { class: "file-pick", hidden: !f.files });
  const sync = () => {
    f.files = chosen.size === s.files.length ? null : [...chosen].sort();
    count.textContent = `${chosen.size} of ${s.files.length} files used`;
    schedulePlan();
  };
  for (const name of s.files) {
    list.append(h("label", {}, h("input", { type: "checkbox", checked: chosen.has(name),
      onchange: (e) => { e.target.checked ? chosen.add(name) : chosen.delete(name); sync(); } }), name));
  }
  box.append(h("div", { class: "row", style: "margin-top:6px" }, count,
    h("button", { class: "small", type: "button", text: "Choose files…", onclick: () => { list.hidden = !list.hidden; } }),
    h("button", { class: "small", type: "button", text: "All", onclick: () => { s.files.forEach((x) => chosen.add(x)); list.querySelectorAll("input").forEach((c) => (c.checked = true)); sync(); } }),
    h("button", { class: "small", type: "button", text: "None", onclick: () => { chosen.clear(); list.querySelectorAll("input").forEach((c) => (c.checked = false)); sync(); } })),
    list);
}

// ---- parameters
function renderParams() {
  const f = state.form, filter = $("#param-filter").value.trim().toLowerCase();
  const groupsEl = $("#param-groups");
  const openBefore = new Set([...groupsEl.querySelectorAll("details.group[open]")].map((d) => d.dataset.group));
  groupsEl.replaceChildren();
  const params = applicable();
  let totalChanged = 0;
  for (const g of state.schema.groups) {
    const ps = params.filter((p) => p.group === g.key);
    if (!ps.length) continue;
    const rows = [];
    let nChanged = 0, nShown = 0;
    for (const p of ps) {
      const vis = visible(p);
      const match = !filter || [p.label, p.key, p.help, p.cli_flag].join(" ").toLowerCase().includes(filter);
      if (isChanged(p.key) && vis) nChanged++;
      if (!vis || !match) continue;
      nShown++;
      rows.push(paramRow(p));
    }
    totalChanged += nChanged;
    if (!nShown) continue;
    const open = g.key === "essentials" || (g.key === "anno" && f.subcommand === "annotate") || openBefore.has(g.key) || !!filter || (nChanged > 0 && !openBefore.size);
    const det = h("details", { class: "group", "data-group": g.key, open },
      h("summary", {}, g.label, h("span", { class: "gcount", text: `${nShown}` }),
        nChanged ? h("span", { class: "gchanged", text: `${nChanged} changed` }) : null));
    if (g.key === "peak" && f.subcommand === "process" && ["LC", "GC", "LCMSMS"].includes(f.workflow)) det.append(presetRow());
    det.append(...rows);
    groupsEl.append(det);
  }
  $("#changed-count").textContent = totalChanged ? `${totalChanged} changed from defaults` : "";
}

function presetRow() {
  const tof = { min_peak_height: 1000, cal_min_peak_height: 30000, min_intensity_threshold: 500 };
  const apply = (vals) => {
    for (const k of Object.keys(tof)) setValue(k, vals ? vals[k] : undefined);
    renderParams(); schedulePlan();
  };
  return h("div", { class: "presets" }, h("span", { class: "hint", text: "Presets:" }),
    h("button", { class: "small", type: "button", text: "Orbitrap (asari defaults)", onclick: () => apply(null) }),
    h("button", { class: "small", type: "button", text: "TOF (as in asari.app)", onclick: () => apply(tof) }));
}

function paramRow(p) {
  const f = state.form, wf = f.workflow, def = defaultFor(p, wf);
  const row = h("div", { class: "param" + (isChanged(p.key) ? " changed" : ""), "data-key": p.key });
  const onValue = (v, rerender) => {
    setValue(p.key, v);
    if (rerender) renderParams();
    else {
      row.classList.toggle("changed", isChanged(p.key));
      updateCounts();
    }
    schedulePlan();
  };
  const note = (p.default_note_by_workflow || {})[wf] || p.default_note;
  const defText = note ? `Default: ${note}` : def === null || def === undefined ? "" : `Default: ${fmtValue(p, def)}`;

  let ctl;
  const cur = effective(p.key);
  switch (p.type) {
    case "int": case "float":
      ctl = h("input", { type: "number", step: p.type === "int" ? "1" : "any", min: p.min, max: p.max,
        value: p.key in f.values ? f.values[p.key] : "", placeholder: def ?? (note || "optional"),
        oninput: (e) => onValue(e.target.value === "" ? undefined : Number(e.target.value), false) });
      break;
    case "bool":
      ctl = h("label", { class: "switch" }, h("input", { type: "checkbox", checked: !!cur,
        onchange: (e) => onValue(e.target.checked, true) }), cur ? "On" : "Off");
      break;
    case "choice": {
      const choices = choicesFor(p, wf);
      const labels = { ...(p.choice_labels || {}), ...((p.choice_labels_by_workflow || {})[wf] || {}) };
      const lab = (c) => labels[c] ?? String(c);
      if (choices.length <= 3 && choices.every((c) => lab(c).length <= 14)) {
        ctl = h("div", { class: "segmented small", role: "radiogroup" }, ...choices.map((c) =>
          h("button", { type: "button", role: "radio", "aria-checked": String(String(c) === String(cur)), text: lab(c),
            onclick: () => onValue(c, true) })));
      } else {
        ctl = h("select", { onchange: (e) => onValue(choices.find((c) => String(c) === e.target.value), true) },
          ...choices.map((c) => h("option", { value: String(c), selected: String(c) === String(cur), text: lab(c) })));
      }
      break;
    }
    case "range": {
      const v = p.key in f.values ? f.values[p.key] : null;
      const lo = h("input", { type: "number", step: "any", value: v ? v[0] : "", placeholder: def?.[0] });
      const hi = h("input", { type: "number", step: "any", value: v ? v[1] : "", placeholder: def?.[1] });
      const upd = () => onValue(lo.value === "" && hi.value === "" ? undefined :
        [lo.value === "" ? def[0] : Number(lo.value), hi.value === "" ? def[1] : Number(hi.value)], false);
      lo.oninput = hi.oninput = upd;
      ctl = h("div", { class: "range2" }, lo, h("span", { text: "–" }), hi);
      break;
    }
    case "sample": {
      const files = state.scan?.files || [];
      const folder = state.form.inputs[0] || "";
      const sep = folder.includes("\\") ? "\\" : "/";
      ctl = h("select", { disabled: !files.length, onchange: (e) => onValue(e.target.value || undefined, false) },
        h("option", { value: "", text: files.length ? "Automatic" : "Choose the input folder first" }),
        ...files.map((n) => { const full = folder.replace(/[\\/]+$/, "") + sep + n;
          return h("option", { value: full, selected: f.values[p.key] === full, text: n }); }));
      break;
    }
    case "file": case "dir": {
      const input = h("input", { value: f.values[p.key] || "", placeholder: note || "optional", spellcheck: "false",
        oninput: (e) => onValue(e.target.value.trim() || undefined, false) });
      const pick = async () => {
        const [path] = await browse(p.type === "dir" ? "dir" : "file", p.label, p.file_types || []);
        if (path) { input.value = path; onValue(path, false); }
      };
      let fromRuns = null;
      if (p.from_runs) {
        const runs = compatibleRuns("preannotation");
        if (runs.length) fromRuns = h("select", { onchange: (e) => { if (e.target.value) { input.value = e.target.value; onValue(e.target.value, false); } } },
          h("option", { value: "", text: `From a previous run (${runs.length})…` }), ...runs.map(runOption));
      }
      ctl = h("div", {}, h("div", { class: "row" }, input, h("button", { type: "button", class: "small", text: "Browse…", onclick: pick })), fromRuns);
      break;
    }
    default:
      ctl = h("input", { value: f.values[p.key] ?? "", placeholder: def ?? "", spellcheck: "false",
        oninput: (e) => onValue(e.target.value === "" ? undefined : e.target.value, false) });
  }

  const help = h("div", { class: "phelp", text: p.help || "", title: p.help || "",
    onclick: (e) => e.currentTarget.classList.toggle("open") });
  row.append(
    h("div", { class: "plabel" }, p.label, h("span", { class: "pkey", text: p.cli_flag || p.key, title: "asari parameter" })),
    h("div", { class: "pctl" }, ctl, defText && p.type !== "bool" ? h("div", { class: "pnote", text: defText }) : null),
    h("button", { class: "reset-btn preset", type: "button", title: "Reset to default", text: "↺",
      onclick: () => { delete state.form.values[p.key]; renderParams(); schedulePlan(); } }),
    help);
  return row;
}

function fmtValue(p, v) {
  if (p.type === "range" && Array.isArray(v)) return `${v[0]} – ${v[1]}`;
  if (p.type === "bool") return v ? "on" : "off";
  const labels = p.choice_labels || {};
  return labels[v] ?? String(v);
}

function updateCounts() {
  const n = applicable().filter((p) => visible(p) && isChanged(p.key)).length;
  $("#changed-count").textContent = n ? `${n} changed from defaults` : "";
}

// ---- request and command preview
function payload() {
  const f = state.form, values = {};
  for (const p of applicable()) {
    if (!visible(p)) continue;
    if (p.key in f.values) values[p.key] = f.values[p.key];
    else if ("app_default" in p || (p.default_by_workflow && f.workflow in p.default_by_workflow)) values[p.key] = defaultFor(p, f.workflow);
  }
  return {
    subcommand: f.subcommand, workflow: f.workflow, inputs: f.inputs.filter(Boolean),
    files: f.files, output_dir: f.output_dir || null, name: f.name || null, values,
  };
}

function schedulePlan() {
  clearTimeout(state.planTimer);
  state.planTimer = setTimeout(updatePlan, 350);
}
async function updatePlan() {
  const body = payload();
  if (!body.inputs.length) {
    $("#cmd-status").textContent = "— choose an input";
    $("#cmd-preview").textContent = ""; $("#yaml-preview").textContent = "";
    return;
  }
  try {
    const r = await post("/plan", body);
    $("#cmd-status").textContent = r.ok ? "" : `— ${r.error}`;
    $("#cmd-status").className = r.ok ? "hint" : "error";
    $("#cmd-preview").textContent = r.ok ? r.command : "";
    $("#yaml-preview").textContent = r.ok && r.yaml ? r.yaml : "";
  } catch (e) { $("#cmd-status").textContent = `— ${e.message}`; }
}

async function startRun() {
  $("#form-error").textContent = "";
  const btn = $("#start-btn");
  btn.disabled = true;
  try {
    const job = await post("/jobs", payload());
    await refreshJobs();
    await openJob(job.id);
  } catch (e) {
    $("#form-error").textContent = e.message;
  } finally { btn.disabled = false; }
}

// ------------------------------------------------------------------ run view
function closeEvents() { if (state.events) { state.events.close(); state.events = null; } }

function renderJobHead(j) {
  $("#job-title").textContent = j.name;
  const n = plural(j.n_files, j.subcommand === "process" ? "file" : "input");
  $("#job-sub").textContent = [subLabel(j.subcommand), wfLabel(j.workflow), n, `submitted ${fmtTime(j.created)}`,
    j.started ? `${j.finished ? "took" : "running"} ${duration(j.started, j.finished)}` : ""].filter(Boolean).join(" · ");
  const badge = $("#job-status");
  const warn = j.status === "COMPLETED" && j.warnings;
  badge.className = "badge " + (warn ? "WARN" : j.status);
  badge.textContent = warn ? "COMPLETED WITH WARNINGS" : j.status;
  const msg = $("#job-message");
  msg.textContent = j.message || "";
  msg.className = "message" + (warn || j.status === "ERROR" ? " warn" : "");
  const active = j.status === "QUEUED" || j.status === "PROCESSING";
  $("#cancel-btn").hidden = !active;
  $("#reveal-btn").disabled = !j.project_dir;
  renderNextSteps(j);
}

function nextSteps(j) {
  if (j.status !== "COMPLETED") return [];
  const o = j.outputs || [], wf = j.workflow, dir = j.project_dir, steps = [];
  const go = (sub, workflow, inputs, values = {}) => () =>
    openForm(newForm(sub, { workflow, inputs, values, output_dir: j.output_dir, name: j.name }));
  if (j.subcommand === "peek") steps.push(["Process this folder", go("process", "LC", [dirname(j.inputs[0])])]);
  if (o.includes("feature_table") && j.subcommand !== "annotate") {
    if (wf === "GC") {
      steps.push(["Deconvolute (pseudospectra)", go("deconvolute", "GC", [dir])]);
      steps.push(["Annotate feature table", go("annotate", "GC", [dir])]);
    } else if (wf !== "DIMS") {
      steps.push(["Deconvolute (khipu)", go("deconvolute", wf === "LCMSMS" ? "LCMSMS" : "LC", [dir])]);
      steps.push(["Annotate (MS1)", go("annotate", "LC", [dir], { search_algorithm: "mz" })]);
    }
    if (["LC", "GC"].includes(wf)) steps.push(["Join with other runs", go("join", wf, [dir])]);
  }
  if (o.includes("ms2_spectra")) steps.push(["Annotate MS/MS", go("annotate", wf === "MSMS" ? "MSMS" : "LCMSMS", [dir])]);
  if (o.includes("khipus")) steps.push(["Annotate with this pre-annotation",
    go("annotate", "LC", [j.inputs[0]], { search_algorithm: "mz", preannotation: dir })]);
  if (o.includes("pseudospectra")) steps.push(["Annotate pseudospectra", go("annotate", "GC", [dir], { search_algorithm: "forward" })]);
  if (o.includes("annotation")) steps.push(["Combine annotations (Join)",
    go("join", wf === "GC" ? "GC" : wf === "MSMS" ? "LCMSMS" : wf, [dir], { join_algorithm: "annotation_combine" })]);
  return steps;
}

function renderNextSteps(j) {
  const steps = nextSteps(j);
  $("#next-steps").hidden = !steps.length;
  $("#next-buttons").replaceChildren(...steps.map(([label, fn]) => h("button", { text: label, onclick: fn })));
}

function selectTab(tab) {
  state.tab = tab;
  document.querySelectorAll("#job-tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === tab)));
  for (const t of ["overview", "results", "log", "params"]) $("#tab-" + t).hidden = t !== tab;
  if (tab === "log") { const pre = $("#log"); pre.scrollTop = pre.scrollHeight; }
  if (tab === "results") loadFiles();
  if (tab === "params") loadParams();
}

async function openJob(id) {
  closeEvents();
  state.current = id;
  const j = await api("/jobs/" + id);
  renderJobHead(j);
  $("#log").textContent = "";
  $("#dashboard").hidden = true;
  $("#readme-box").hidden = true;
  $("#overview-empty").textContent = "";
  $("#file-list").replaceChildren();
  $("#file-view").replaceChildren(h("p", { class: "hint", text: "Select a file." }));
  show("job-view");
  refreshJobs();
  selectTab(j.status === "COMPLETED" ? "overview" : "log");
  if (j.status === "COMPLETED") loadOverview(j);

  // Live log + status via server-sent events.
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
    if (job.status === "COMPLETED" && j.status !== "COMPLETED") { selectTab("overview"); loadOverview(job); }
  });
  es.onerror = () => es.close();
}

async function loadOverview(j) {
  let shown = false;
  try {
    const p = await api(`/jobs/${j.id}/preview`);
    if (state.current !== j.id) return;
    renderDashboard(p);
    shown = true;
  } catch { /* no feature table preview */ }
  if (j.project_dir) {
    try {
      const r = await api(`/jobs/${j.id}/file?path=README.txt`);
      if (state.current !== j.id) return;
      $("#readme").textContent = r.text;
      $("#readme-box").hidden = false;
      $("#readme-box").open = !shown;   // open when there is no dashboard
      shown = true;
    } catch { /* no README */ }
  }
  $("#overview-empty").textContent = shown ? "" :
    j.subcommand === "peek" ? "Peek prints its statistics in the Log." : "No overview for this run; see Result files and Log.";
}

async function loadFiles() {
  const j = state.jobs.find((x) => x.id === state.current);
  const ul = $("#file-list");
  if (!j?.project_dir) { ul.replaceChildren(h("li", { text: "No result folder." })); return; }
  if (ul.childElementCount) return;
  try {
    const r = await api(`/jobs/${j.id}/files`);
    ul.replaceChildren(...r.files.map((f) => h("li", { title: f.path, onclick: (e) => {
        ul.querySelectorAll("li").forEach((li) => li.classList.remove("active"));
        e.currentTarget.classList.add("active");
        viewFile(j.id, f.path);
      } }, h("span", { class: "fname", text: f.path }), h("span", { class: "fsize", text: fmtSize(f.size) }))));
    if (r.truncated) ul.append(h("li", { class: "hint", text: "… more files in the folder" }));
  } catch (e) { ul.replaceChildren(h("li", { text: e.message })); }
}

async function viewFile(jobId, path) {
  const view = $("#file-view");
  view.replaceChildren(h("p", { class: "hint", text: "Loading…" }));
  const r = await api(`/jobs/${jobId}/file?path=${encodeURIComponent(path)}`);
  const open = h("button", { class: "small", text: "Show in folder", onclick: () => post(`/jobs/${jobId}/reveal?path=${encodeURIComponent(path)}`) });
  if (r.type === "table") {
    const table = h("table", { class: "data" },
      h("thead", {}, h("tr", {}, ...r.columns.map((c) => h("th", { text: c })))),
      h("tbody", {}, ...r.rows.map((row) => h("tr", {}, ...row.map((c) => h("td", { text: c }))))));
    view.replaceChildren(h("div", { class: "row", style: "margin-bottom:6px" },
      h("strong", { text: path }), h("span", { class: "hint", text: `${r.total_rows.toLocaleString()} rows${r.total_rows > r.rows.length ? `, first ${r.rows.length} shown` : ""}` }), open),
      h("div", { class: "table-wrap" }, table));
  } else if (r.type === "text") {
    view.replaceChildren(h("div", { class: "row", style: "margin-bottom:6px" }, h("strong", { text: path }),
      r.truncated ? h("span", { class: "hint", text: "(first 200 KB)" }) : null, open), h("pre", { text: r.text }));
  } else {
    view.replaceChildren(h("p", {}, `${path}: ${fmtSize(r.size)}, not previewed. `), open);
  }
}

async function loadParams() {
  const j = state.jobs.find((x) => x.id === state.current);
  if (!j) return;
  const args = j.command ? JSON.parse(j.command) : null;
  const quote = (a) => (/^[\w./:=@,+-]+$/.test(a) ? a : `'${a.replace(/'/g, "'\\''")}'`);
  $("#job-cmd").textContent = args ? "asari " + args.map(quote).join(" ") : "(run from Asari Desktop 0.1)";
  $("#job-yaml").textContent = (await api(`/jobs/${j.id}/parameters`)) || "(none: asari defaults)";
  const rows = Object.entries(j.params || {}).map(([k, v]) =>
    h("tr", {}, h("td", { text: k }), h("td", { text: state.idx[k] ? fmtValue(state.idx[k], v) : JSON.stringify(v) })));
  $("#job-params").replaceChildren(...(rows.length ? rows : [h("tr", {}, h("td", { text: "asari defaults" }))]));
}

// ------------------------------------------------------------------ dashboard
const plotCfg = { displaylogo: false, responsive: true };
const baseLayout = (title, x, y) => ({
  title: { text: title, font: { size: 14 } }, margin: { l: 55, r: 15, t: 40, b: 45 },
  xaxis: { title: x }, yaxis: { title: y }, font: { family: "system-ui", size: 11 },
  paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
});
function hist(el, values, title, x) {
  const node = $(el);
  node.hidden = !values;
  if (!values) return;
  Plotly.newPlot(node, [{ type: "histogram", x: values, marker: { color: "#1e5eb4" }, nbinsx: 60 }],
    { ...baseLayout(title, x, "features"), bargap: 0.05 }, plotCfg);
}

function renderDashboard(p) {
  $("#dashboard").hidden = false;
  $("#dash-desc").innerHTML = p.description;   // generated by our own server
  const scatter = $("#plot-scatter");
  const xs = p.rtime || p.ri;
  scatter.hidden = !(xs && p.mz);
  if (!scatter.hidden) {
    const color = p.log10_snr || p.peak_area_sqrt;
    Plotly.newPlot(scatter, [{
      // SVG works everywhere; WebGL only when needed for speed (not available in some VMs/remote desktops).
      type: p.mz.length > 15000 ? "scattergl" : "scatter", mode: "markers", x: xs, y: p.mz,
      text: p.id.map((f, i) => `${f}` + (p.log10_snr ? `<br>snr(log10) ${p.log10_snr[i]}` : "") +
        (p.peak_shape ? `<br>shape ${p.peak_shape[i]}` : "") + (p.detection_counts ? `<br>detected in ${p.detection_counts[i]}` : "")),
      hovertemplate: `%{text}<br>m/z %{y}<br>${p.rtime ? "RT %{x} s" : "RI %{x}"}<extra></extra>`,
      marker: { size: 4, color, colorscale: "Viridis", opacity: 0.7,
        colorbar: color ? { title: p.log10_snr ? "log10 SNR" : "√area", thickness: 12 } : undefined },
    }], baseLayout(`Features: m/z vs ${p.rtime ? "retention time" : "retention index"}`, p.rtime ? "retention time (s)" : "RI", "m/z"), plotCfg);
  }
  hist("#plot-area", p.peak_area_sqrt, "Peak area (sqrt)", "sqrt(peak area)");
  hist("#plot-snr", p.log10_snr, "Signal-to-noise ratio", "log10(SNR + 1)");
  hist("#plot-shape", p.peak_shape, "Peak shape (goodness of fitting)", "goodness of fitting");
  hist("#plot-csel", p.c_selectivity, "Chromatographic selectivity", "cSelectivity");
  const rt = $("#plot-rt");
  rt.hidden = !(p.rt_align && p.rt_align.length);
  if (!rt.hidden) {
    Plotly.newPlot(rt, p.rt_align.map((s) => ({ type: "scatter", mode: "lines", name: s.name, x: s.rtime, y: s.shift, line: { width: 1 } })),
      { ...baseLayout("Retention time alignment", "retention time (s)", "RT shift (s)"), showlegend: p.rt_align.length <= 30 }, plotCfg);
  }
}

// ------------------------------------------------------------------ init
async function init() {
  [state.info, state.schema] = await Promise.all([api("/info"), api("/schema")]);
  state.idx = Object.fromEntries(state.schema.params.map((p) => [p.key, p]));
  $("#versions").textContent = `app ${state.info.version} · asari ${state.info.asari_version}`;

  $("#new-btn").onclick = () => openForm();
  $("#start-btn").onclick = startRun;
  $("#output_dir").oninput = (e) => { state.form.output_dir = e.target.value.trim(); schedulePlan(); };
  $("#run-name").oninput = (e) => { state.form.name = e.target.value.trim(); schedulePlan(); };
  $("#pick-output").onclick = async () => { const [p] = await browse("dir", "Select where to save results"); if (p) { state.form.output_dir = p; $("#output_dir").value = p; schedulePlan(); } };
  $("#param-filter").oninput = () => renderParams();
  $("#reset-all").onclick = () => { state.form.values = {}; renderParams(); schedulePlan(); };
  $("#copy-cmd").onclick = () => navigator.clipboard.writeText($("#cmd-preview").textContent);
  document.querySelectorAll("#job-tabs button").forEach((b) => (b.onclick = () => selectTab(b.dataset.tab)));

  $("#reveal-btn").onclick = () => post(`/jobs/${state.current}/reveal`).catch((e) => alert(e.message));
  $("#cancel-btn").onclick = async () => { if (confirm("Cancel this run?")) await post(`/jobs/${state.current}/cancel`); };
  $("#clone-btn").onclick = () => {
    const j = state.jobs.find((x) => x.id === state.current);
    const values = Object.fromEntries(Object.entries(j.params || {}).filter(([k]) => state.idx[k]));
    openForm(newForm(j.subcommand, { workflow: j.workflow, inputs: j.inputs || [], files: j.files, output_dir: j.output_dir, name: j.name, values }));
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
    await post("/quit").catch(() => {});
    document.body.innerHTML = "<p style='margin:3em'>Asari Desktop has quit. You can close this tab.</p>";
  };

  await refreshJobs();
  setInterval(refreshJobs, 3000);
  if (state.jobs.length) openJob(state.jobs[0].id); else show("welcome");
}

init();
