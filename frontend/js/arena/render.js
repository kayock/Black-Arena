// Live arena canvas: locations, artifacts, agents, and event-driven effects.
// Every animation corresponds to an actual Witness event — nothing decorative
// is fabricated. Reduced-motion mode draws states without animation.

import { sigilFor, drawSigil } from "./sigils.js";
import { reducedMotion } from "../ui.js";

const TEAM_COLORS = { purple: "#8B5CF6", orange: "#F97316" };
const GREEN = "#22C55E", GREEN_BRIGHT = "#4ADE80", CRIMSON = "#DC2626";

export class ArenaView {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.doc = null;            // scenario definition
    this.state = null;          // live ArenaState dict (operator view)
    this.fogAgent = "operator"; // operator | agent id
    this.fx = [];
    this.thinking = new Set();  // agent ids with an in-flight inference
    this.phase = 0;
    this.hover = null;
    this.intensity = 1;   // animation intensity multiplier (0 = calm, 1.8 = dramatic)
    this.onClickNode = null;
    this._raf = null;
    this._running = false;
    canvas.addEventListener("click", (e) => this._click(e));
    canvas.addEventListener("mousemove", (e) => this._hover(e));
  }

  start() {
    if (this._running) return;
    this._running = true;
    const loop = () => {
      if (!this._running) return;
      this.phase += 0.016;
      this.draw();
      this._raf = requestAnimationFrame(loop);
    };
    this._raf = requestAnimationFrame(loop);
  }

  stop() {
    this._running = false;
    if (this._raf) cancelAnimationFrame(this._raf);
  }

  setScenario(doc) { this.doc = doc; this._layout(); }

  setState(state) {
    this.state = state;
    if (!this.doc && state) {
      this._layout();
    }
    this._pruneFx();
  }

  // ------------------------------------------------------------ layout
  _layout() {
    const locs = (this.doc?.world?.locations) ||
      Object.entries(this.state?.locations || {}).map(([id, v]) => ({ id, name: v.name, connections: v.connections }));
    const byId = {};
    locs.forEach((l) => { byId[l.id] = { ...l, x: 0, y: 0 }; });
    const ids = Object.keys(byId);
    if (!ids.length) { this.nodes = {}; return; }
    // BFS from first location; place in concentric rings
    const start = ids[0];
    const depth = { [start]: 0 };
    const queue = [start];
    while (queue.length) {
      const cur = queue.shift();
      for (const c of byId[cur].connections || []) {
        if (byId[c] && depth[c] === undefined) { depth[c] = depth[cur] + 1; queue.push(c); }
      }
    }
    ids.forEach((id) => { if (depth[id] === undefined) depth[id] = 1; });
    const rings = {};
    ids.forEach((id) => (rings[depth[id]] ||= []).push(id));
    const cx = 0.5, cy = 0.52; // normalized center
    this.nodes = {};
    this.nodes[start] = { ...byId[start], nx: cx, ny: cy, depth: 0 };
    for (const [d, members] of Object.entries(rings)) {
      if (d === "0") continue;
      const n = members.length;
      members.forEach((id, i) => {
        const a = (2 * Math.PI * i) / n - Math.PI / 2 + (n > 1 ? 0 : 0);
        const r = 0.16 + 0.115 * Number(d);
        this.nodes[id] = { ...byId[id], nx: cx + Math.cos(a) * r * 1.25, ny: cy + Math.sin(a) * r, depth: Number(d) };
      });
    }
    this.edges = [];
    const seen = new Set();
    for (const id of ids) {
      for (const c of byId[id].connections || []) {
        if (byId[c] && !seen.has([id, c].sort().join("|"))) {
          seen.add([id, c].sort().join("|"));
          this.edges.push([id, c]);
        }
      }
    }
  }

  _px() {
    const r = this.canvas.getBoundingClientRect();
    if ((this.canvas.width !== r.width * devicePixelRatio) || (this.canvas.height !== r.height * devicePixelRatio)) {
      this.canvas.width = r.width * devicePixelRatio;
      this.canvas.height = r.height * devicePixelRatio;
    }
    return { w: r.width, h: r.height };
  }

  _pos(nx, ny, w, h) { return [nx * w, ny * h]; }

  _agentNode(agentId) {
    const a = this.state?.agents?.[agentId];
    if (!a) return null;
    return this.nodes[a.location] || null;
  }

  _offsetFor(agentId) {
    const agents = Object.keys(this.state?.agents || {}).sort();
    const idx = agents.indexOf(agentId);
    const ang = (2 * Math.PI * idx) / Math.max(1, agents.length);
    return [Math.cos(ang) * 26, Math.sin(ang) * 26];
  }

  // ------------------------------------------------------------ fog
  _visibleTo(agentId, art) {
    const me = this.state.agents[agentId];
    if (!me) return true;
    if (art.destroyed) return art.owner_team === me.team;
    if (me.team && art.owner_team === me.team) return true;
    if (art.visibility === "public") return true;
    if (art.visibility === "team" && art.owner_team === me.team) return true;
    if (art.visibility === "holder" && art.holder === agentId) return true;
    return (art.discovered_by || []).includes(agentId);
  }

  // ------------------------------------------------------------ event FX
  handleEvent(ev) {
    if (reducedMotion()) return;
    const t = ev.type, p = ev.payload || {};
    const ringAt = (agentId, color, dur = 1200) => {
      const node = this._agentNode(agentId);
      if (!node || !this.canvas) return;
      const { w, h } = this._px();
      const [ax, ay] = this._pos(node.nx, node.ny, w, h);
      const [ox, oy] = this._offsetFor(agentId);
      this.fx.push({ kind: "ring", x: ax + ox, y: ay + oy, color, t0: performance.now(), dur });
    };
    const nodeById = (locId) => this.nodes[locId];

    switch (t) {
      case "action_accepted": {
        const color = TEAM_COLORS[this.state?.agents?.[ev.actor]?.team] || GREEN;
        ringAt(ev.actor, color);
        break;
      }
      case "action_rejected":
      case "model_error":
        ringAt(ev.actor, CRIMSON, 900);
        break;
      case "artifact_discovered": {
        const art = this.state?.artifacts?.[p.artifact];
        const loc = art ? (art.holder?.startsWith("loc:") ? art.holder.slice(4) : art.location) : null;
        const node = loc && nodeById(loc);
        if (node) {
          const { w, h } = this._px();
          const [x, y] = this._pos(node.nx, node.ny, w, h);
          this.fx.push({ kind: "ring", x, y, color: GREEN_BRIGHT, t0: performance.now(), dur: 1400 });
        }
        break;
      }
      case "claim_verified": {
        const node = this._agentNode(ev.actor);
        if (node) {
          const { w, h } = this._px();
          const [ax, ay] = this._pos(node.nx, node.ny, w, h);
          const [ox, oy] = this._offsetFor(ev.actor);
          this.fx.push({ kind: "confirm", x: ax + ox, y: ay + oy, color: GREEN_BRIGHT, t0: performance.now(), dur: 1800 });
        }
        break;
      }
      case "claim_refuted":
        ringAt(ev.actor, CRIMSON, 1400);
        break;
      case "artifact_transferred":
      case "artifact_planted": {
        const art = this.state?.artifacts?.[p.artifact];
        if (!art) break;
        const from = nodeById(art.location);
        const toLoc = p.to?.startsWith("loc:") ? p.to.slice(4) : this.state?.agents?.[p.to]?.location;
        const to = nodeById(toLoc);
        if (from && to) {
          const { w, h } = this._px();
          const [x1, y1] = this._pos(from.nx, from.ny, w, h);
          const [x2, y2] = this._pos(to.nx, to.ny, w, h);
          const color = TEAM_COLORS[art.owner_team] || GREEN;
          this.fx.push({ kind: "trail", x1, y1, x2, y2, color, t0: performance.now(), dur: 1300 });
        }
        break;
      }
      case "vow_made":
        ringAt(ev.actor, TEAM_COLORS[this.state?.agents?.[ev.actor]?.team] || GREEN, 1600);
        break;
      case "defense_raised":
        ringAt(ev.actor, GREEN, 1100);
        break;
      case "model_request":
        this.thinking.add(ev.actor);
        break;
      case "model_response":
      case "model_error":
        this.thinking.delete(ev.actor);
        break;
    }
  }

  _pruneFx() {
    const now = performance.now();
    this.fx = this.fx.filter((f) => now - f.t0 < f.dur);
  }

  // ------------------------------------------------------------ draw
  draw() {
    const ctx = this.ctx;
    const { w, h } = this._px();
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    ctx.save();
    ctx.scale(devicePixelRatio, devicePixelRatio);
    this._grid(w, h);

    if (!this.doc && !this.state) {
      ctx.fillStyle = "#94A3B8";
      ctx.font = "13px monospace";
      ctx.fillText("load or start a match to see the board", w / 2 - 130, h / 2);
      ctx.restore();
      return;
    }

    const fogMode = this.fogAgent !== "operator" && this.state?.agents?.[this.fogAgent];
    const lit = (locId) => {
      if (!fogMode) return 1;
      const me = this.state.agents[this.fogAgent];
      const conn = this.state.locations?.[me.location]?.connections || [];
      if (locId === me.location) return 1;
      if (conn.includes(locId)) return 0.85;
      return 0.3;
    };

    // edges
    for (const [a, b] of this.edges || []) {
      const na = this.nodes[a], nb = this.nodes[b];
      if (!na || !nb) continue;
      const [x1, y1] = this._pos(na.nx, na.ny, w, h);
      const [x2, y2] = this._pos(nb.nx, nb.ny, w, h);
      ctx.strokeStyle = `rgba(31,41,55,${0.9 * Math.min(lit(a), lit(b))})`;
      ctx.setLineDash([4, 5]);
      ctx.lineWidth = 1.2;
      ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
    }
    ctx.setLineDash([]);

    // location nodes
    for (const [id, n] of Object.entries(this.nodes || {})) {
      const [x, y] = this._pos(n.nx, n.ny, w, h);
      const l = lit(id);
      ctx.globalAlpha = l;
      const zoneColor = n.zone === "east" ? "rgba(139,92,246,.5)" : n.zone === "west" ? "rgba(249,115,22,.5)" : "rgba(31,41,55,.9)";
      ctx.fillStyle = "#0B0F14";
      ctx.strokeStyle = zoneColor;
      ctx.lineWidth = 1.3;
      const bw = Math.max(96, n.name.length * 8.5), bh = 30;
      ctx.beginPath(); ctx.roundRect(x - bw / 2, y - bh / 2, bw, bh, 6); ctx.fill(); ctx.stroke();
      ctx.fillStyle = "#E5E7EB";
      ctx.font = "11.5px monospace";
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(n.name, x, y);
      ctx.globalAlpha = 1;
    }

    if (this.state) {
      // artifacts (operator view: all non-destroyed; fog: visible only)
      for (const [id, art] of Object.entries(this.state.artifacts || {})) {
        if (fogMode && !this._visibleTo(this.fogAgent, art)) continue;
        if (art.destroyed && !fogMode && this.fogAgent === "operator") { /* draw ash marker */ }
        const locId = art.holder?.startsWith("loc:") ? art.holder.slice(4)
          : this.state.agents?.[art.holder]?.location || art.location;
        const node = this.nodes[locId];
        if (!node) continue;
        const [x, y] = this._pos(node.nx, node.ny, w, h);
        const color = art.authentic ? (TEAM_COLORS[art.owner_team] || GREEN) : "rgba(148,163,184,.8)";
        const idx = Object.keys(this.state.artifacts).indexOf(id);
        const dx = x + 34 + 20 * (idx % 4), dy = y - 26 - (idx % 2) * 12;
        ctx.save();
        ctx.translate(dx, dy); ctx.rotate(Math.PI / 4);
        ctx.strokeStyle = color; ctx.lineWidth = 1.4;
        ctx.globalAlpha = art.destroyed ? 0.25 : 0.95;
        ctx.strokeRect(-6, -6, 12, 12);
        if (art.sealed) { ctx.strokeRect(-9, -9, 18, 18); }
        if (!art.authentic) { ctx.setLineDash([2, 2]); ctx.strokeRect(-9, -9, 18, 18); ctx.setLineDash([]); }
        ctx.restore();
        ctx.globalAlpha = 1;
        if (this.fogAgent === "operator") {
          ctx.fillStyle = "rgba(148,163,184,.75)";
          ctx.font = "9.5px monospace";
          ctx.textAlign = "left";
          ctx.fillText(art.label || id, dx + 12, dy + 3);
        }
      }

      // agents with sigils
      for (const [id, a] of Object.entries(this.state.agents || {})) {
        if (a.status === "terminated") continue;
        const node = this.nodes[a.location];
        if (!node) continue;
        const [x, y] = this._pos(node.nx, node.ny, w, h);
        const [ox, oy] = this._offsetFor(id);
        const ax = x + ox, ay = y + oy;
        const color = TEAM_COLORS[a.team] || GREEN;
        const isThinking = this.thinking.has(id) && !reducedMotion();
        const glowPhase = isThinking ? 0.5 + 0.5 * Math.sin(this.phase * 3.4) : 0;
        drawSigil(ctx, a.role, ax, ay, 15, color, { glow: true, phase: this.phase });
        if (isThinking) {
          ctx.save();
          ctx.globalAlpha = 0.25 + 0.35 * glowPhase;
          ctx.strokeStyle = GREEN_BRIGHT;
          ctx.beginPath(); ctx.arc(ax, ay, 24 + glowPhase * 4, 0, Math.PI * 2); ctx.stroke();
          ctx.restore();
        }
        ctx.fillStyle = color;
        ctx.font = "10.5px monospace";
        ctx.textAlign = "center";
        ctx.fillText(a.display_name || id, ax, ay + 30);
        if (a.status === "suspended") {
          ctx.fillStyle = CRIMSON;
          ctx.fillText("⏸", ax + 24, ay - 12);
        }
      }
    }

    // FX on top
    const now = performance.now();
    this._pruneFx();
    for (const f of this.fx) this._drawFx(f, now);
    ctx.restore();
  }

  _drawFx(f, now) {
    const ctx = this.ctx;
    const k = Math.max(0.2, this.intensity);
    const p = Math.min(1, (now - f.t0) / (f.dur / Math.max(0.5, k)));
    if (f.kind === "ring") {
      ctx.strokeStyle = f.color;
      ctx.globalAlpha = 1 - p;
      ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(f.x, f.y, 8 + p * 46 * k, 0, Math.PI * 2); ctx.stroke();
      ctx.globalAlpha = 1;
    } else if (f.kind === "confirm") {
      ctx.strokeStyle = f.color;
      ctx.globalAlpha = 1 - p;
      ctx.lineWidth = 2.4;
      ctx.beginPath(); ctx.arc(f.x, f.y, 10 + p * 60 * k, 0, Math.PI * 2); ctx.stroke();
      ctx.beginPath(); ctx.arc(f.x, f.y, 6 + p * 34 * k, 0, Math.PI * 2); ctx.stroke();
      ctx.globalAlpha = 1;
    } else if (f.kind === "trail") {
      const ease = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
      const x = f.x1 + (f.x2 - f.x1) * ease;
      const y = f.y1 + (f.y2 - f.y1) * ease;
      ctx.strokeStyle = f.color;
      ctx.globalAlpha = 1 - p;
      ctx.lineWidth = 1.6;
      ctx.setLineDash([5, 6]);
      ctx.beginPath(); ctx.moveTo(f.x1, f.y1); ctx.lineTo(x, y); ctx.stroke();
      ctx.setLineDash([]);
      ctx.beginPath(); ctx.arc(x, y, 3.5, 0, Math.PI * 2);
      ctx.fillStyle = f.color; ctx.fill();
      ctx.globalAlpha = 1;
    }
  }

  _grid(w, h) {
    const ctx = this.ctx;
    ctx.strokeStyle = "rgba(31,41,55,.28)";
    ctx.lineWidth = 1;
    const step = 36;
    ctx.beginPath();
    for (let x = step; x < w; x += step) { ctx.moveTo(x, 0); ctx.lineTo(x, h); }
    for (let y = step; y < h; y += step) { ctx.moveTo(0, y); ctx.lineTo(w, y); }
    ctx.stroke();
    // breathing center vignette
    if (!reducedMotion()) {
      const g = ctx.createRadialGradient(w / 2, h / 2, 0, w / 2, h / 2, Math.max(w, h) * 0.6);
      g.addColorStop(0, "rgba(34,197,94,0.025)");
      g.addColorStop(1, "rgba(5,7,10,0)");
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, w, h);
    }
  }

  // ------------------------------------------------------------ interaction
  _hitTest(e) {
    const r = this.canvas.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top;
    for (const [id, a] of Object.entries(this.state?.agents || {})) {
      const node = this.nodes[a.location];
      if (!node) continue;
      const [x, y] = this._pos(node.nx, node.ny, r.width, r.height);
      const [ox, oy] = this._offsetFor(id);
      if (Math.hypot(mx - (x + ox), my - (y + oy)) < 16) return { kind: "agent", id };
    }
    for (const [id, n] of Object.entries(this.nodes || {})) {
      const [x, y] = this._pos(n.nx, n.ny, r.width, r.height);
      if (Math.abs(mx - x) < 55 && Math.abs(my - y) < 18) return { kind: "location", id };
    }
    return null;
  }

  _hover(e) {
    const hit = this.state ? this._hitTest(e) : null;
    this.canvas.style.cursor = hit ? "pointer" : "default";
    this.hover = hit;
  }

  _click(e) {
    const hit = this.state ? this._hitTest(e) : null;
    if (hit && this.onClickNode) this.onClickNode(hit);
  }
}
