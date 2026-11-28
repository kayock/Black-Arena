// Black Arena — hash router + boot. No build step.

import { api, connectSSE, setConn } from "./api.js";
import { el, toast } from "./ui.js";
import { renderCommand } from "./screens/command.js";
import { renderEndpoints } from "./screens/endpoints.js";
import { renderAgents } from "./screens/agents.js";
import { renderTeams } from "./screens/teams.js";
import { renderScenarios } from "./screens/scenarios.js";
import { renderIntelligence } from "./screens/intelligence.js";
import { renderWitness } from "./screens/witness.js";
import { renderReplay } from "./screens/replay.js";
import { renderTournaments } from "./screens/tournaments.js";
import { renderResearch } from "./screens/research.js";
import { renderSettings } from "./screens/settings.js";
import { renderWorkbench } from "./screens/workbench.js";
import { renderExperiments } from "./screens/experiments.js";
import { renderCampaigns } from "./screens/campaigns.js";
import { renderForge } from "./screens/forge.js";
import { renderFederation } from "./screens/federation.js";
import { renderPlayer } from "./screens/player.js";
import { renderEnergy } from "./screens/energy.js";
import { renderHardware } from "./screens/hardware.js";
import { renderParticipants } from "./screens/participants.js";
import { renderSwarm } from "./screens/swarm.js";
import { renderCompare } from "./screens/compare.js";
import { renderArchitecture } from "./screens/architecture.js";
import { renderSpectator } from "./screens/spectator.js";
import { renderSetup } from "./screens/setup.js";
import { renderQuickMatch } from "./screens/quickmatch.js";
import { renderTrophy } from "./screens/trophy.js";

const SCREENS = {
  quickmatch: { title: "Quick Match", sub: "one screen from launch to a running competition", fn: renderQuickMatch },
  trophy: { title: "Trophy Room", sub: "careers, championships, achievements — from the verified record", fn: renderTrophy },
  command: { title: "Command Center", sub: "live arena, team panels, witness feed", fn: renderCommand },
  endpoints: { title: "Model & Endpoint Manager", sub: "configure inference providers — nothing is hardcoded", fn: renderEndpoints },
  agents: { title: "Agent Workshop", sub: "create, duplicate, import, export agent templates", fn: renderAgents },
  workbench: { title: "Intelligence Workbench", sub: "plans, beliefs, scratchsheets — explicit game artifacts", fn: renderWorkbench },
  player: { title: "Player Console", sub: "human participation under the same rules", fn: renderPlayer },
  experiments: { title: "Research Experiments", sub: "controlled comparisons with honest statistics", fn: renderExperiments },
  campaigns: { title: "Campaigns", sub: "persistent rounds with carry-over and checkpoints", fn: renderCampaigns },
  forge: { title: "Visual Arena Forge", sub: "drag-and-drop scenario construction", fn: renderForge },
  federation: { title: "Federation", sub: "independent laboratories, signed game-event exchange", fn: renderFederation },
  teams: { title: "Team Builder", sub: "compose rosters and bind models per agent", fn: renderTeams },
  scenarios: { title: "Scenario Editor", sub: "boards, artifacts, objectives — data, not code", fn: renderScenarios },
  intelligence: { title: "Intelligence Viewer", sub: "operator-only full information state", fn: renderIntelligence },
  witness: { title: "Witness / Forensics", sub: "independent event log with hash-chain integrity", fn: renderWitness },
  replay: { title: "Replay Theater", sub: "replays read the log and never call models again", fn: renderReplay },
  tournaments: { title: "Tournament Manager", sub: "sequential competitive rounds", fn: renderTournaments },
  research: { title: "Research & Benchmark History", sub: "scores across matches and models", fn: renderResearch },
  settings: { title: "Settings", sub: "motion, server behavior, identity", fn: renderSettings },
  energy: { title: "Energy Observatory", sub: "electrical efficiency of competing intelligence", fn: renderEnergy },
  hardware: { title: "Hardware Observatory", sub: "read-only host + inference telemetry", fn: renderHardware },
  participants: { title: "Participant Registry", sub: "native swarms and external architectures", fn: renderParticipants },
  swarm: { title: "Swarm Command", sub: "build agent organizations as factions", fn: renderSwarm },
  compare: { title: "Match Comparison", sub: "side-by-side research comparisons", fn: renderCompare },
  architecture: { title: "Architecture Arena", sub: "live organizational topologies", fn: renderArchitecture },
  spectator: { title: "Spectator Command Center", sub: "fullscreen competition viewing", fn: renderSpectator },
  setup: { title: "First-Competition Setup", sub: "guided preflight for a genuine match", fn: renderSetup },
};

const main = document.getElementById("main");
let currentCleanup = null;

function setActive(route) {
  document.querySelectorAll("#nav-links a").forEach((a) => {
    a.classList.toggle("active", a.dataset.screen === route);
  });
}

async function navigate() {
  const route = (location.hash || "#/command").replace(/^#\//, "").split("?")[0] || "command";
  const screen = SCREENS[route] || SCREENS.command;
  setActive(screen === SCREENS[route] ? route : "command");
  if (currentCleanup) { try { currentCleanup(); } catch (e) { /* noop */ } currentCleanup = null; }
  main.innerHTML = "";
  const container = el("div", { class: "screen" });
  main.append(container);
  try {
    currentCleanup = await screen.fn(container) || null;
  } catch (e) {
    container.append(el("div", { class: "panel crimson-panel" },
      el("div", { class: "panel-title" }, "screen error"),
      el("div", { class: "panel-body" }, String(e.message || e))));
    console.error(e);
  }
}

// brand ring animation
function drawBrand() {
  const c = document.getElementById("brand-ring");
  const ctx = c.getContext("2d");
  let t = 0;
  setInterval(() => {
    t += 0.05;
    ctx.clearRect(0, 0, 34, 34);
    ctx.strokeStyle = "#22C55E";
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.arc(17, 17, 10, t, t + Math.PI * 1.35);
    ctx.stroke();
    ctx.strokeStyle = "rgba(34,197,94,.3)";
    ctx.beginPath(); ctx.arc(17, 17, 10, 0, Math.PI * 2); ctx.stroke();
    ctx.fillStyle = "#22C55E";
    ctx.beginPath(); ctx.arc(17, 17, 2.4, 0, Math.PI * 2); ctx.fill();
  }, 80);
}

// health heartbeat
async function healthLoop() {
  try {
    await api.get("/api/health");
    setConn(true);
  } catch (e) {
    setConn(false);
  }
  setTimeout(healthLoop, 6000);
}

// v0.8.4: version reporting reads the RUNNING application version from the
// server (/api/meta) — never a hardcoded label that browser caching can stale.
async function versionLoop() {
  try {
    const meta = await api.get("/api/meta");
    const node = document.getElementById("nav-version");
    if (node && meta.version) {
      node.textContent = `v${meta.version} · ${meta.app_name || "Black Arena"}`;
      document.title = `Black Arena v${meta.version}`;
    }
  } catch (e) { /* transient — retry on next heartbeat */ }
  setTimeout(versionLoop, 15000);
}

drawBrand();
healthLoop();
versionLoop();
window.addEventListener("hashchange", navigate);
navigate();
