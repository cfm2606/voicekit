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
const hosted = () => environments().filter(env => suite.environments[env].provider !== "replay");
const runs = (id, env) => results.filter(r => r.scenario === id && r.environment === env);
const passed = items => items.filter(r => r.status === "passed").length;
const visibleIds = () => ids.filter(id => (!$("tag").value || suite.scenarios[id].tags.includes($("tag").value))
  && (!failedOnly || results.some(r => r.scenario === id && r.status !== "passed")));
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
  $("tag").disabled = busy;
  if (!busy) {
    if (live && !suite.live) notice("Restart with voicekit serve --live to enable network requests.", true);
    else if (live) notice("Use synthetic data and isolated test agents. Provider charges and tool effects are possible.");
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
  const heading = node("div", null, "bar");
  const edit = button("Edit scenario", () => editScenario(focusId));
  edit.id = "edit";
  heading.append(node("h2", scenario.name), edit);
  pane.replaceChildren(heading, node("p", scenario.description));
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
  const baseline = environments()[0];
  const comparison = runs(focusId, baseline);
  if (comparison.length && passed(items)/items.length < passed(comparison)/comparison.length)
    pane.append(node("p", `Regression compared with ${baseline}`, "regression"));
  if (!result.transcript?.length && !result.error) pane.append(node("p", "Summary only. Conversation data is not saved."));
  for (const [metric, value] of Object.entries(result.metrics || {}))
    pane.append(node("p", `${metric.replaceAll("_", " ")}: ${Number(value.toFixed(3))}`));
  if (result.error) pane.append(node("p", result.error, "failed"));
  pane.append(node("h3", `Checks · ${result.mode}`));
  for (const check of result.checks) {
    const row = node("div", null, "check");
    row.append(node("b", check.passed ? "✓" : "×", check.passed ? "passed" : "failed"), node("span", check.label));
    pane.append(row);
  }
  if (result.reason) pane.append(node("p", result.reason));
  if (result.transcript?.length) pane.append(node("h3", "Conversation"));
  for (const line of result.transcript || []) {
    const row = node("div", null, `line ${line.role}`);
    row.append(node("b", {agent:"Agent", caller:"Caller", tool:"Tool"}[line.role]));
    row.append(line.role === "tool" ? node("code", `${line.text}(${JSON.stringify(line.arguments)})`) : node("span", line.text));
    pane.append(row);
  }
}

function showBatch(index) {
  const batch = historyList[index];
  $("tag").value = "";
  selected = new Set(batch.selection.scenarios);
  for (const box of $("targets").querySelectorAll("input")) box.checked = batch.selection.environments.includes(box.value);
  $("repeat").value = batch.selection.repetitions;
  results = batch.results;
  failedOnly = false;
  $("history").value = index;
  const first = results.find(r => r.status !== "passed") || results[0];
  focus(first.scenario, first.environment);
}
function historyMenu() {
  $("history").replaceChildren(new Option("Recent runs", ""), ...historyList.map((b, i) =>
    new Option(`${new Date(b.time).toLocaleString()} · ${passed(b.results)}/${b.results.length} passed`, i)));
  $("history").hidden = !historyList.length;
}
$("history").onchange = event => { if (event.target.value !== "") showBatch(Number(event.target.value)); };
$("tag").onchange = () => {
  failedOnly = false;
  focus(visibleIds()[0], focusEnv);
};
$("controls").onsubmit = async event => {
  event.preventDefault();
  if (busy) return;
  const selection = {scenarios: activeIds(), environments: environments(), repetitions: Number($("repeat").value),
    live: hosted().length > 0};
  const count = selection.scenarios.length * hosted().length * selection.repetitions;
  const routes = hosted().flatMap(env => suite.environments[env].routes);
  const destinations = hosted().map(name => {
    const target = suite.config.environments[name];
    return target.provider === "elevenlabs" ? `${name} (ElevenLabs · ${target.environment})` : name;
  });
  if (count && !confirm(`Start ${count} live test(s) on ${destinations.join(", ")}? Prompts, inputs, recordings and tool results may be sent to the configured agents. Charges may apply. ElevenLabs simulations create temporary tests.${routes.length ? ` Local requests enabled for: ${routes.join(", ")}.` : ""}`)) return;
  busy = true;
  render();
  notice(`Running ${selection.scenarios.length * selection.environments.length * selection.repetitions} attempts. Keep this tab open.`);
  try {
    const batch = await (await post("/api/runs", selection)).json();
    historyList.unshift({selection, results: batch, time: new Date().toISOString()});
    historyList.length = Math.min(historyList.length, 50);
    historyMenu();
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
    $("tag").value = "";
    const first = results.find(r => r.status !== "passed");
    focus(first.scenario, first.environment);
  } else render();
};
$("download").onchange = async event => {
  const fmt = event.target.value;
  if (!fmt) return;
  event.target.value = "";
  try {
    const response = await post(`/api/report/${fmt}`, results);
    save(`voicekit-report.${fmt === "junit" ? "xml" : fmt}`, await response.blob());
  } catch (error) { notice(error.message, true); }
};
let editing;
function editScenario(id) {
  editing = id;
  const draft = id ? suite.scenarios[id] : {};
  $("editorTitle").textContent = id ? "Edit scenario" : "New scenario";
  $("name").value = draft.name || "";
  $("kind").value = draft.caller ? "messages" : "simulation";
  $("kind").onchange();
  $("tags").value = (draft.tags || []).join(", ");
  $("caller").value = draft.caller?.join("\n") || draft.behavior || "";
  $("expect").value = (draft.caller ? draft.expect.reply_contains : draft.expectations || []).join("\n");
  $("called").value = (draft.expect?.called || []).join(", ");
  $("forbidden").value = (draft.expect?.not_called || []).join(", ");
  $("mocks").value = JSON.stringify(Object.fromEntries(Object.entries(draft.tools || {}).map(([k,v])=>[k,v.response])),null,2);
  $("promptFile").value = draft.prompt || "";
  $("variables").value = JSON.stringify(draft.dynamic_variables || {}, null, 2);
  $("overrideGreeting").checked = draft.first_message != null;
  $("greeting").value = draft.first_message ?? "";
  $("overrideGreeting").onchange();
  $("context").open = !!draft.prompt || draft.first_message != null || !!Object.keys(draft.dynamic_variables || {}).length;
  $("draftError").textContent = "";
  $("editor").showModal();
}
$("new").onclick = () => editScenario(null);
$("close").onclick = () => $("editor").close();
$("overrideGreeting").onchange = () => { $("greeting").hidden = !$("overrideGreeting").checked; };
$("kind").onchange = () => {
  const scripted = $("kind").value === "messages";
  $("opening").hidden = scripted;
  $("callerLabel").textContent = scripted ? "Caller messages, one per line" : "Caller behavior";
  $("expectLabel").textContent = scripted ? "Required reply phrases, one per line" : "Success criteria, one per line";
};
$("draft").onsubmit = async event => {
  event.preventDefault();
  const list = (id, separator = "\n") => $(id).value.split(separator).map(s => s.trim()).filter(Boolean);
  const draft = editing ? structuredClone(suite.scenarios[editing]) : {expect:{}};
  draft.name = $("name").value;
  draft.tags = list("tags", ",");
  draft.expect.called = list("called", ",");
  draft.expect.not_called = list("forbidden", ",");
  delete draft.caller;
  delete draft.behavior;
  delete draft.expectations;
  if ($("kind").value === "messages") {
    draft.caller = list("caller");
    draft.expect.reply_contains = list("expect");
  } else {
    draft.behavior = $("caller").value;
    draft.expectations = list("expect");
  }
  try {
    draft.prompt = $("promptFile").value.trim() || null;
    draft.dynamic_variables = JSON.parse($("variables").value || "{}");
    draft.first_message = draft.behavior && $("overrideGreeting").checked ? $("greeting").value : null;
    draft.tools = Object.fromEntries(Object.entries(JSON.parse($("mocks").value || "{}")).map(([k,response])=>[k,{response}]));
    const response = await post("/api/export", draft);
    save(editing ? editing.split("/").pop()+".yaml" : "scenario.yaml", await response.blob());
    $("draftError").textContent = "";
    $("editor").close();
  } catch (error) { $("draftError").textContent = error.message; }
};
const templates = {
  replay:{file:"transcripts/local.yaml"}, elevenlabs:{environment:"development"},
  openai:{model:"gpt-4.1-mini"}, http:{endpoint:"http://127.0.0.1:5000/chat"}
};
$("provider").onchange = () => {
  $("environmentHint").hidden = $("provider").value !== "elevenlabs";
  $("options").value = JSON.stringify(templates[$("provider").value],null,2);
};
$("profile").onchange = () => {
  const name = $("profile").value;
  $("envName").value = name;
  const {provider,...settings} = suite.config.environments[name] || {provider:"replay",...templates.replay};
  $("provider").value = provider;
  $("environmentHint").hidden = provider !== "elevenlabs";
  $("options").value = JSON.stringify(settings,null,2);
};
$("manage").onclick = () => {
  $("profile").replaceChildren(...Object.keys(suite.environments).map(name=>new Option(name,name)),new Option("New environment",""));
  $("profile").onchange();
  $("profileError").textContent = "";
  $("settings").showModal();
};
$("dismiss").onclick = () => $("settings").close();
$("profiles").onsubmit = async event => {
  event.preventDefault();
  const draft = structuredClone(suite.config);
  const name = $("envName").value.trim();
  try {
    if ($("profile").value !== name) {
      if (Object.hasOwn(draft.environments,name)) throw new Error("That environment already exists.");
      delete draft.environments[$("profile").value];
    }
    draft.environments[name] = {...JSON.parse($("options").value),provider:$("provider").value};
    const response = await post("/api/config", draft);
    save("voicekit.yaml",await response.blob());
    $("settings").close();
  } catch (error) { $("profileError").textContent = error.message; }
};
async function init() {
  suite = await (await fetch("/api/suite")).json();
  $("suite").textContent = suite.name;
  $("repeat").value = suite.repetitions;
  ids = Object.keys(suite.scenarios);
  for (const tag of new Set(Object.values(suite.scenarios).flatMap(s=>s.tags))) $("tag").add(new Option(tag,tag));
  historyList.push(...suite.history.filter(batch => batch.selection.scenarios.every(id=>ids.includes(id))
    && batch.selection.environments.every(env=>Object.hasOwn(suite.environments,env))));
  historyMenu();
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
    label.append(box, name, node("small", {replay:"Replay",http:"Local HTTP",elevenlabs:"ElevenLabs",openai:"OpenAI"}[target.provider]));
    $("targets").append(label);
  }
  focus(ids[0], environments()[0]);
}
init().catch(() => notice("Could not load the suite. Check the VoiceKit server and refresh.", true));
