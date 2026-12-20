"use strict";

const providerNames = {elevenlabs: "ElevenLabs", replay: "Offline replay", openai: "OpenAI", http: "Local HTTP"};
const links = (project, agent) => "?" + new URLSearchParams(agent ? {project, agent} : {project});
let creatingFor;
const fieldSpecs = {
  elevenlabs: [
    ["environment", "ElevenLabs environment", "stage"],
    ["branch_id", "Branch ID (optional)", ""],
    ["agent_id_env", "Agent ID variable", "AGENT_ID"],
    ["api_key_env", "API key variable", "API_KEY"]
  ],
  openai: [["model", "Model", "gpt-4.1-mini"], ["api_key_env", "API key variable", "API_KEY"]],
  http: [["endpoint", "Loopback endpoint", "http://127.0.0.1:5000/chat"]],
  replay: []
};

function suggestVariables() {
  const prefix = [creatingFor?.id, $("createName").value.trim() || "agent"].join("_")
    .toUpperCase().replace(/[^A-Z0-9]+/g, "_");
  for (const input of $("agentOptions").querySelectorAll("[data-suffix]")) {
    if (!input.dataset.edited) input.value = "VOICEKIT_" + prefix + "_" + input.dataset.suffix;
  }
}

function providerFields() {
  const provider = $("agentProvider").value;
  $("agentOptions").replaceChildren();
  $("profileLabel").hidden = provider === "replay";
  $("agentProfile").value = {elevenlabs:"stage", openai:"test", http:"local", replay:"local"}[provider];
  for (const [key, title, value] of fieldSpecs[provider]) {
    const label = node("label", title);
    const input = node("input");
    input.name = key;
    input.required = key !== "branch_id";
    input.value = value;
    if (key.endsWith("_env")) {
      input.dataset.suffix = value;
      input.pattern = "[A-Z_][A-Z0-9_]*";
      input.oninput = () => { input.dataset.edited = "yes"; };
    }
    label.append(input);
    $("agentOptions").append(label);
  }
  suggestVariables();
  $("agentNote").textContent = {
    replay: "Start with six example scenarios and two sets of saved conversations. Runs work offline.",
    elevenlabs: "Enter environment variable names only. Keep credentials in your shell. Verify the exact environment and branch before enabling live tests.",
    openai: "Keep the API key in your shell. Enter only the variable name here.",
    http: "Use a local test service. Requests require live approval."
  }[provider];
}

function createItem(project) {
  creatingFor = project;
  $("createForm").reset();
  $("createNameLabel").textContent = project ? "Agent name" : "Project name";
  $("createName").placeholder = project ? "Inbound support" : "Customer experience";
  $("createTitle").textContent = project ? "New agent in " + project.name : "New project";
  $("agentFields").hidden = !project;
  $("agentOptions").replaceChildren();
  if (project) providerFields();
  $("createError").textContent = "";
  $("createSubmit").textContent = project ? "Create agent" : "Create project";
  $("creator").showModal();
  $("createName").focus();
}
$("agentProvider").onchange = providerFields;
$("createName").oninput = suggestVariables;
$("addProject").onclick = () => createItem(null);
$("cancelCreate").onclick = () => $("creator").close();
$("createForm").onsubmit = async event => {
  event.preventDefault();
  $("createSubmit").disabled = true;
  const data = {name: $("createName").value.trim()};
  try {
    let url = "/api/projects";
    if (creatingFor) {
      url = "/api/agents" + links(creatingFor.id);
      data.profile = $("agentProfile").value.trim();
      data.target = {provider: $("agentProvider").value};
      if (data.target.provider === "replay") data.target.file = "transcripts/local.yaml";
      for (const item of $("agentOptions").querySelectorAll("input")) {
        if (item.value.trim()) data.target[item.name] = item.value.trim();
      }
    }
    const saved = await (await post(url, data)).json();
    location.search = links(saved.project, saved.agent);
  } catch (error) {
    $("createError").textContent = error.message;
    $("createSubmit").disabled = false;
  }
};

function welcome(title, message, label, action) {
  $("runner").hidden = true;
  $("workspace").querySelector("header").hidden = true;
  $("welcome").hidden = false;
  $("welcomeTitle").textContent = title;
  $("welcomeText").textContent = message;
  $("getStarted").textContent = label;
  $("getStarted").onclick = action;
}

function showTree(projects, current, active) {
  $("library").hidden = false;
  document.body.classList.add("projects");
  $("brand").prepend($("logo"));
  const switcher = $("switcher");
  switcher.replaceChildren(node("span", current?.name || "Projects"), icon("arrow"));
  const toggle = open => {
    switcher.setAttribute("aria-expanded", String(open));
    $("library").classList.toggle("expanded", open);
  };
  switcher.onclick = () => toggle(!$("library").classList.contains("expanded"));
  $("library").onkeydown = event => {
    if (event.key === "Escape" && $("library").classList.contains("expanded")) {
      toggle(false);
      switcher.focus();
    }
  };
  document.addEventListener("click", event => {
    if (!$("library").contains(event.target)) toggle(false);
  });
  for (const project of projects) {
    const group = node("details");
    group.open = project === current || projects.length < 4;
    const title = node("summary");
    title.append(icon("arrow"), node("span", project.name), node("small", project.agents.length));
    group.append(title);
    for (const agent of project.agents) {
      const link = node("a");
      link.href = links(project.id, agent.id);
      if (project === current && agent === active) link.setAttribute("aria-current", "page");
      const provider = agent.error ? "Check configuration" : agent.providers.map(p => providerNames[p]).join(", ");
      link.append(icon(agent.error ? "alert" : agent.providers.every(p => p === "replay") ? "replay" : "agent"),
        node("strong", agent.name), node("small", provider));
      if (!agent.error) {
        const count = node("span", agent.count, "agentCount");
        count.title = agent.count + (agent.count === 1 ? " scenario" : " scenarios");
        link.setAttribute("aria-label", agent.name + ", " + provider + ", " + count.title);
        link.append(count);
      }
      group.append(link);
    }
    const add = button("Add agent", () => createItem(project));
    add.prepend(icon("plus"));
    add.setAttribute("aria-label", "Add agent to " + project.name);
    group.append(add);
    $("tree").append(group);
  }
}

async function openWorkspace() {
  const response = await fetch("/api/projects");
  if (!response.ok) throw new Error("Could not read the project library.");
  const projects = await response.json();
  if (projects === null) return init();
  const params = new URLSearchParams(location.search);
  const current = params.has("project") ? projects.find(p => p.id === params.get("project")) : projects[0];
  const active = params.has("agent") ? current?.agents.find(a => a.id === params.get("agent")) : current?.agents[0];
  showTree(projects, current, active);
  if (!current && params.has("project")) throw new Error("This project could not be found.");
  if (!current) return welcome("Your first project", "Group related agents together. Each agent gets its own scenarios, environments and run history.", "Create project", () => createItem(null));
  if (!active && params.has("agent")) throw new Error("This agent could not be found.");
  if (!active) return welcome(current.name, "Add the first agent to this project. Choose a provider or start with offline replay.", "Add agent", () => createItem(current));
  agentQuery = links(current.id, active.id);
  if (!params.has("agent")) window.history.replaceState(null, "", agentQuery);
  await init(current.name);
}
openWorkspace().catch(error => welcome("Unable to open workspace", error.message, "Reload", () => location.reload()));
