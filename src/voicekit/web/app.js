"use strict";

const $ = id => document.getElementById(id);
const node = (tag, text, className) => {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (className) el.className = className;
  return el;
};
function button(text, action, className) {
  const el = node("button", text, className);
  el.type = "button";
  el.onclick = action;
  return el;
}
function checkbox(label, checked, action) {
  const box = node("input");
  box.type = "checkbox";
  box.checked = checked;
  box.setAttribute("aria-label", label);
  box.onchange = () => action(box.checked);
  return box;
}
function save(filename, data) {
  const link = node("a");
  link.href = URL.createObjectURL(data);
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
async function post(path, body) {
  const response = await fetch(path, {
    method: "POST", headers: {"Content-Type": "application/json", "X-VoiceKit": "workspace"},
    body: JSON.stringify(body)
  });
  if (!response.ok) {
    const {detail} = await response.json();
    throw new Error(typeof detail === "string" ? detail : "Check the fields, tool names and attempt count.");
  }
  return response;
}

let suite, ids, selected, focusId, focusEnv, attempt = 1, busy = false, failedOnly = false;
const historyList = [];
let results = [];
const environments = () => [...$("targets").querySelectorAll(":checked")].map(el => el.value);
const hosted = () => environments().filter(env => suite.environments[env].provider === "elevenlabs");
const runs = (id, env) => results.filter(r => r.scenario === id && r.environment === env);
const passed = items => items.filter(r => r.status === "passed").length;
const visibleIds = () => ids.filter(id => !failedOnly || results.some(r => r.scenario === id && r.status !== "passed"));
const activeIds = () => visibleIds().filter(id => selected.has(id));
function notice(message, error = false) {
  $("notice").className = error ? "error" : "";
  $("notice").textContent = message;
}
function updateControls() {
  const live = hosted().length > 0;
  const count = activeIds().length;
  $("run").disabled = busy || !count || !environments().length || (live && !suite.live);
  $("run").textContent = busy ? "Running…" : `▶  Run ${count} scenario${count === 1 ? "" : "s"}`;
  $("count").textContent = `${count} of ${visibleIds().length} selected`;
  $("repeat").disabled = busy;
  $("targets").disabled = busy;
  $("history").disabled = busy;
  $("failures").disabled = busy;
  if (!busy) {
    if (live && !suite.live) notice("Restart with voicekit serve --live to enable ElevenLabs runs.", true);
    else if (live) notice("ElevenLabs is enabled. Use synthetic data and an isolated test agent. Charges may apply.");
    else notice("Offline replay. Checks run against saved transcripts, not a live agent or application.");
  }
}
function focus(id, env) {
  focusId = id;
  focusEnv = env;
  const items = runs(id, env);
  attempt = items.find(r => r.status !== "passed")?.attempt || 1;
  render();
}
function render() {
  const envs = environments();
  const visible = visibleIds();
  const all = checkbox("Select visible scenarios", visible.every(id => selected.has(id)), checked => {
    for (const id of visible) checked ? selected.add(id) : selected.delete(id);
    render();
  });
  all.indeterminate = !all.checked && visible.some(id => selected.has(id));
  all.disabled = busy;
  const headings = node("tr");
  headings.append(node("th"), node("th", "Scenario"), ...envs.map(env => node("th", env)));
  headings.firstChild.append(all);
  $("columns").replaceChildren(headings);
  $("cases").replaceChildren();
  for (const id of visible) {
    const row = node("tr", null, id === focusId ? "selected" : "");
    const toggle = checkbox(`Select ${suite.scenarios[id].name}`, selected.has(id), checked => {
      checked ? selected.add(id) : selected.delete(id);
      render();
    });
    toggle.disabled = busy;
    row.insertCell().append(toggle);
    const title = button(suite.scenarios[id].name, () => focus(id, focusEnv));
    title.append(node("small", `${id}.yaml`));
    row.insertCell().append(title);
    for (const env of envs) {
      const items = runs(id, env);
      const errors = items.some(r => r.status === "error");
      const status = !items.length ? "" : errors ? "error" : passed(items) === items.length ? "passed" : "failed";
      const label = {passed: "✓ Pass", failed: "× Fail", error: "! Error", "": "Not run"}[status];
      const cell = button(items.length > 1 ? `${label} ${passed(items)}/${items.length}` : label,
        () => focus(id, env), `status ${status}`);
      cell.setAttribute("aria-pressed", id === focusId && env === focusEnv && !!items.length);
      cell.setAttribute("aria-label", `${id} ${env}: ${cell.textContent}`);
      row.insertCell().append(cell);
    }
    $("cases").append(row);
  }
  $("totals").replaceChildren();
  if (results.length) {
    const total = node("tr");
    total.insertCell().colSpan = 2;
    total.firstChild.textContent = "Attempts passed";
    for (const env of envs) {
      const items = results.filter(r => r.environment === env);
      total.insertCell().textContent = `${passed(items)} / ${items.length}`;
    }
    $("totals").append(total);
  }
  $("download").hidden = !results.length;
  $("failures").hidden = !results.some(r => r.status !== "passed");
  $("failures").textContent = failedOnly ? "Show all" : "Failures only";
  updateControls();
  inspect();
}

function inspect() {
  const pane = $("inspector");
  const scenario = suite.scenarios[focusId];
  const items = runs(focusId, focusEnv);
  const result = items.find(r => r.attempt === attempt);
  pane.replaceChildren(node("h2", scenario.name), node("p", scenario.description));
  if (!result) {
    pane.append(node("h3", scenario.caller ? "Caller messages" : "Caller behavior"));
    for (const text of scenario.caller || [scenario.behavior]) pane.append(node("p", text));
    pane.append(node("h3", "Expectations"));
    const expect = scenario.expect;
    const labels = [
      ...scenario.expectations,
      ...expect.called.map(name => `Calls ${name}`),
      ...expect.not_called.map(name => `Does not call ${name}`),
      ...Object.entries(expect.arguments).map(([name, args]) => `${name} with ${JSON.stringify(args)}`),
      ...expect.reply_contains.map(text => `Mentions “${text}”`),
      ...expect.reply_excludes.map(text => `Never says “${text}”`)
    ];
    for (const text of labels) pane.append(node("div", `•  ${text}`, "check"));
    return;
  }
  const tabs = node("div", null, "tabs");
  for (const env of environments()) {
    const tab = button(env, () => focus(focusId, env));
    tab.setAttribute("aria-pressed", env === focusEnv);
    tabs.append(tab);
  }
  if (items.length > 1) {
    const choices = node("select");
    choices.setAttribute("aria-label", "Attempt");
    for (const item of items) choices.add(new Option(`#${item.attempt} ${item.status}`, item.attempt));
    choices.value = attempt;
    choices.onchange = () => { attempt = Number(choices.value); inspect(); };
    tabs.append(choices);
  }
  pane.append(tabs);
  if (result.error) pane.append(node("p", result.error, "failed"));
  pane.append(node("h3", `Checks · ${result.mode}`));
  for (const check of result.checks) {
    const row = node("div", null, "check");
    row.append(node("b", check.passed ? "✓" : "×", check.passed ? "passed" : "failed"), node("span", check.label));
    pane.append(row);
  }
  if (result.reason) pane.append(node("p", result.reason));
  if (result.transcript.length) pane.append(node("h3", "Conversation"));
  for (const line of result.transcript) {
    const row = node("div", null, `line ${line.role}`);
    row.append(node("b", {agent:"Agent", caller:"Caller", tool:"Tool"}[line.role]));
    row.append(line.role === "tool" ? node("code", `${line.text}(${JSON.stringify(line.arguments)})`) : node("span", line.text));
    pane.append(row);
  }
}

function showBatch(index) {
  const batch = historyList[index];
  selected = new Set(batch.selection.scenarios);
  for (const box of $("targets").querySelectorAll("input")) box.checked = batch.selection.environments.includes(box.value);
  $("repeat").value = batch.selection.repetitions;
  results = batch.results;
  failedOnly = false;
  $("history").value = index;
  const first = results.find(r => r.status !== "passed") || results[0];
  focus(first.scenario, first.environment);
}
$("history").onchange = event => showBatch(Number(event.target.value));
$("controls").onsubmit = async event => {
  event.preventDefault();
  if (busy) return;
  const selection = {scenarios: activeIds(), environments: environments(), repetitions: Number($("repeat").value),
    live: hosted().length > 0};
  const count = selection.scenarios.length * hosted().length * selection.repetitions;
  const routes = hosted().flatMap(env => suite.environments[env].routes);
  if (count && !confirm(`Start ${count} billable ElevenLabs test(s)? Synthetic inputs and configured prompts will be sent to ElevenLabs. Simulations create temporary tests.${routes.length ? ` Local requests enabled for: ${routes.join(", ")}.` : ""}`)) return;
  busy = true;
  render();
  notice(`Running ${selection.scenarios.length * selection.environments.length * selection.repetitions} attempts. Keep this tab open.`);
  try {
    const batch = await (await post("/api/runs", selection)).json();
    historyList.unshift({selection, results: batch, time: new Date().toLocaleTimeString()});
    historyList.length = Math.min(historyList.length, 10);
    $("history").replaceChildren(...historyList.map((b, i) =>
      new Option(`${b.time} · ${passed(b.results)}/${b.results.length} passed`, i)));
    $("history").hidden = false;
    busy = false;
    showBatch(0);
  } catch (error) {
    busy = false;
    render();
    notice(error.message, true);
  }
};
$("failures").onclick = () => {
  failedOnly = !failedOnly;
  if (failedOnly) {
    const first = results.find(r => r.status !== "passed");
    focus(first.scenario, first.environment);
  } else render();
};
$("download").onclick = () => {
  const runs = results.map(({transcript, reason, ...rest}) => rest);
  save("voicekit-report.json", new Blob([JSON.stringify({version: 2, runs}, null, 2)], {type: "application/json"}));
};
$("new").onclick = () => $("editor").showModal();
$("close").onclick = () => $("editor").close();
$("kind").onchange = () => {
  const scripted = $("kind").value === "messages";
  $("callerLabel").textContent = scripted ? "Caller messages, one per line" : "Caller behavior";
  $("expectLabel").textContent = scripted ? "Required reply phrases, one per line" : "Success criteria, one per line";
};
$("draft").onsubmit = async event => {
  event.preventDefault();
  const list = (id, separator = "\n") => $(id).value.split(separator).map(s => s.trim()).filter(Boolean);
  const draft = {name: $("name").value, expect: {called: list("called", ","), not_called: list("forbidden", ",")}};
  if ($("kind").value === "messages") {
    draft.caller = list("caller");
    draft.expect.reply_contains = list("expect");
  } else {
    draft.behavior = $("caller").value;
    draft.expectations = list("expect");
  }
  try {
    const response = await post("/api/export", draft);
    save("scenario.yaml", await response.blob());
    $("draftError").textContent = "";
    $("editor").close();
  } catch (error) { $("draftError").textContent = error.message; }
};
async function init() {
  suite = await (await fetch("/api/suite")).json();
  $("suite").textContent = suite.name;
  $("repeat").value = suite.repetitions;
  ids = Object.keys(suite.scenarios);
  selected = new Set(ids);
  for (const [name, target] of Object.entries(suite.environments)) {
    const box = checkbox(name, target.provider === "replay", () => {
      results = [];
      failedOnly = false;
      $("history").selectedIndex = -1;
      focus(focusId, environments()[0]);
    });
    box.value = name;
    const label = node("label");
    label.append(box, name, node("small", target.provider === "replay" ? "Replay" : "ElevenLabs"));
    $("targets").append(label);
  }
  focus(ids[0], environments()[0]);
}
init().catch(() => notice("Could not load the suite. Check the VoiceKit server and refresh.", true));
