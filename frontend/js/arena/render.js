// Live arena canvas: locations, artifacts, agents, and event-driven effects.
// Every animation corresponds to an actual Witness event — nothing decorative
// is fabricated. Reduced-motion mode draws states without animation.
//
// v0.8.4: interactive camera — click-and-drag panning, cursor-centered wheel
// zoom, fit-all/reset view, center-on-agent/artifact, optional camera lock,
// automatic fit-to-view when a new arena loads, and a minimap for larger
// scenarios. All previous effects (expanding action pulses, directional
// communication trails, activity glows, artifact transfer animations,
// verified-evidence pulses, fog of knowledge, role sigils) are preserved.

import { sigilFor, drawSigil } from "./sigils.js";
import { reducedMotion } from "../ui.js";

const TEAM_COLORS = { purple: "#8B5CF6", orange: "#F97316" };
const GREEN = "#22C55E", GREEN_BRIGHT = "#4ADE80", CRIMSON = "#DC2626";

const MIN_SCALE = 0.35, MAX_SCALE = 5.0;

export class ArenaView {
  constructor(canvas, opts = {}) {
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
    this.onCameraChange = (opts.onCameraChange) || null;
    this._raf = null;
    this._running = false;
    // --- v0.8.4 camera state ---
    this.cam = { x: 0, y: 0, scale: 1 };   // translation in CSS px, zoom factor
    this.cameraLocked = false;
    this._drag = null;                     // {startX, startY, camX, camY, moved}
    this._wheelTimer = null;
    this.minimap = null;                   // {canvas, ctx} attached by the screen
    this.showMinimap = false;
    canvas.addEventListener("click", (e) => this._click(e));
    canvas.addEventListener("mousedown", (e) => this._dragStart(e));
    window.addEventListener("mousemove", this._onDragMove = (e) => this._dragMove(e));
    window.addEventListener("mouseup", this._onDragEnd = (e) => this._dragEnd(e));
    canvas.addEventListener("wheel", (e) => this._wheel(e), { passive: false });
    canvas.addEventListener("dblclick", (e) => { e.preventDefault(); this.fitAll(); });
    // touch: single-finger pan, pinch zoom (touchpad/touch navigation)
    canvas.addEventListener("touchstart", (e) => this._touchStart(e), { passive: false });
    canvas.addEventListener("touchmove", (e) => this._touchMove(e), { passive: false });
    canvas.addEventListener("touchend", (e) => this._touchEnd(e), { passive: false });
    // crisp rendering + redraw on resize (fullscreen, panel resize, DPR change)
    this._resizeObs = new ResizeObserver(() => this.draw());
    this._resizeObs.observe(canvas);
  }

  destroy() {
    this.stop();
    this._resizeObs?.disconnect();
    window.removeEventListener("mousemove", this._onDragMove);
    window.removeEventListener("mouseup", this._onDragEnd);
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

  setScenario(doc) {
    const isNew = !this.doc || (doc && doc.id !== this.doc.id);
    this.doc = doc;
    this._layout();
    if (isNew && doc) this.fitAll();     // v0.8.4: auto fit when an arena loads
  }

  setState(state) {
    this.state = state;
    if (!this.doc && state) {
      this._layout();
    }
    this._pruneFx();
  }

  // ------------------------------------------------------------ camera
  _camTarget() {
    // camera pivot: the canvas center in CSS px
    const r = this.canvas.getBoundingClientRect();
    return { cx: r.width / 2, cy: r.height / 2 };
  }

  zoomBy(factor, centerX = null, centerY = null) {
    if (this.cameraLocked) return;
    const r = this.canvas.getBoundingClientRect();
    const cx = centerX === null ? r.width / 2 : centerX;
    const cy = centerY === null ? r.height / 2 : centerY;
    const old = this.cam.scale;
    const s = Math.min(MAX_SCALE, Math.max(MIN_SCALE, old * factor));
    if (s === old) return;
    // keep the point under the cursor stationary: adjust translation
    const wx = (cx - this.cam.x) / old;   // world coords under cursor
    const wy = (cy - this.cam.y) / old;
    this.cam.scale = s;
    this.cam.x = cx - wx * s;
    this.cam.y = cy - wy * s;
    this._notifyCamera();
    this.draw();
  }

  setZoom(scale) {
    const r = this.canvas.getBoundingClientRect();
    this.zoomBy(scale / this.cam.scale, r.width / 2, r.height / 2);
  }

  panBy(dx, dy) {
    if (this.cameraLocked) return;
    this.cam.x += dx;
    this.cam.y += dy;
    this._notifyCamera();
    this.draw();
  }

  _bounds() {
    // world-space bounding box of all nodes (normalized 0..1 space)
    const ids = Object.keys(this.nodes || {});
    if (!ids.length) return null;
    let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
    for (const id of ids) {
      const n = this.nodes[id];
      x0 = Math.min(x0, n.nx); x1 = Math.max(x1, n.nx);
      y0 = Math.min(y0, n.ny); y1 = Math.max(y1, n.ny);
    }
    return { x0, y0, x1, y1 };
  }

  fitAll() {
    const b = this._bounds();
    const r = this.canvas.getBoundingClientRect();
    if (!b || !r.width) { this.resetView(); return; }
    const pad = 70; // px padding around the graph
    const bw = Math.max(1e-3, (b.x1 - b.x0) + 0.16);   // include node half-widths
    const bh = Math.max(1e-3, (b.y1 - b.y0) + 0.16);
    const s = Math.min(MAX_SCALE, Math.max(MIN_SCALE,
      Math.min((r.width - pad * 2) / (bw * r.width), (r.height - pad * 2) / (bh * r.height))));
    const mx = (b.x0 + b.x1) / 2, my = (b.y0 + b.y1) / 2;
    this.cam.scale = s;
    this.cam.x = r.width / 2 - mx * r.width * s;
    this.cam.y = r.height / 2 - my * r.height * s;
    this._notifyCamera();
    this.draw();
  }

  resetView() {
    this.cam = { x: 0, y: 0, scale: 1 };
    this._notifyCamera();
    this.draw();
  }

  centerOnWorld(nx, ny, minScale = null) {
    const r = this.canvas.getBoundingClientRect();
    if (minScale && this.cam.scale < minScale) this.setZoom(minScale);
    this.cam.x = r.width / 2 - nx * r.width * this.cam.scale;
    this.cam.y = r.height / 2 - ny * r.height * this.cam.scale;
    this._notifyCamera();
    this.draw();
  }

  centerOnAgent(agentId) {
    const a = this.state?.agents?.[agentId];
    const node = a && this.nodes[a.location];
    if (node) this.centerOnWorld(node.nx, node.ny, 1.25);
  }

  centerOnArtifact(artifactId) {
    const art = this.state?.artifacts?.[artifactId];
    if (!art) return;
    const locId = art.holder?.startsWith("loc:") ? art.holder.slice(4)
      : this.state.agents?.[art.holder]?.location || art.location;
    const node = this.nodes[locId];
    if (node) this.centerOnWorld(node.nx, node.ny, 1.25);
  }

  setCameraLocked(v) {
    this.cameraLocked = !!v;
    this._notifyCamera();
  }

  _notifyCamera() {
    if (this.onCameraChange) {
      try { this.onCameraChange({ ...this.cam, locked: this.cameraLocked }); } catch (_) {}
    }
  }

  _wheel(e) {
    e.preventDefault();
    if (this.cameraLocked) return;
    const r = this.canvas.getBoundingClientRect();
    const factor = e.deltaY < 0 ? 1.12 : 1 / 1.12;
    // trackpad pinch (ctrlKey) and plain wheel both zoom; shift+wheel pans
    if (e.shiftKey && !e.ctrlKey) {
      this.panBy(-e.deltaY * 0.5, 0);
      return;
    }
    this.zoomBy(factor, e.clientX - r.left, e.clientY - r.top);
  }

  _dragStart(e) {
    if (e.button !== 0) return;
    this._drag = { x: e.clientX, y: e.clientY, camX: this.cam.x, camY: this.cam.y, moved: false };
  }

  _dragMove(e) {
    if (!this._drag || this.cameraLocked) return;
    const dx = e.clientX - this._drag.x, dy = e.clientY - this._drag.y;
    if (Math.abs(dx) + Math.abs(dy) > 3) this._drag.moved = true;
    this.cam.x = this._drag.camX + dx;
    this.cam.y = this._drag.camY + dy;
    this._notifyCamera();
    this.draw();
  }

  _dragEnd(e) {
    if (this._drag && !this._drag.moved) {
      const hit = this.state ? this._hitTest(e) : null;
      if (hit && this.onClickNode) this.onClickNode(hit);
    }
    this._drag = null;
  }

  _touchStart(e) {
    if (e.touches.length === 1) {
      const t = e.touches[0];
      this._drag = { x: t.clientX, y: t.clientY, camX: this.cam.x, camY: this.cam.y, moved: false };
    } else if (e.touches.length === 2) {
      this._drag = null;
      const [a, b] = e.touches;
      this._pinch = { d: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY),
                      scale: this.cam.scale };
    }
    e.preventDefault();
  }

  _touchMove(e) {
    if (e.touches.length === 2 && this._pinch) {
      const [a, b] = e.touches;
      const d = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
      const r = this.canvas.getBoundingClientRect();
      const mid = { x: (a.clientX + b.clientX) / 2 - r.left, y: (a.clientY + b.clientY) / 2 - r.top };
      const target = Math.min(MAX_SCALE, Math.max(MIN_SCALE, this._pinch.scale * (d / this._pinch.d)));
      this.zoomBy(target / this.cam.scale, mid.x, mid.y);
      e.preventDefault();
      return;
    }
    if (e.touches.length === 1 && this._drag) {
      const t = e.touches[0];
      const dx = t.clientX - this._drag.x, dy = t.clientY - this._drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 3) this._drag.moved = true;
      this.cam.x = this._drag.camX + dx;
      this.cam.y = this._drag.camY + dy;
      this._notifyCamera();
      this.draw();
      e.preventDefault();
    }
  }

  _touchEnd(e) {
    if (this._drag && !this._drag.moved) {
      const t = e.changedTouches[0];
      if (t) {
        const hit = this.state ? this._hitTest({ clientX: t.clientX, clientY: t.clientY }) : null;
        if (hit && this.onClickNode) this.onClickNode(hit);
      }
    }
    this._drag = null;
    this._pinch = null;
  }

  attachMinimap(canvasEl) {
    this.minimap = canvasEl;
    if (canvasEl) {
      this._miniCtx = canvasEl.getContext("2d");
      canvasEl.addEventListener("click", (e) => {
        // jump: center the main view on the clicked minimap point
        const r = canvasEl.getBoundingClientRect();
        const b = this._bounds();
        if (!b) return;
        const nx = b.x0 + ((e.clientX - r.left) / r.width) * Math.max(1e-3, b.x1 - b.x0);
        const ny = b.y0 + ((e.clientY - r.top) / r.height) * Math.max(1e-3, b.y1 - b.y0);
        this.centerOnWorld(nx, ny);
      });
    }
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
    // minimap becomes useful as scenarios grow
    this.showMinimap = ids.length >= 8;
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

  // world -> screen including camera
  _sx(x, y, w, h) {
    const [px, py] = this._pos(x, y, w, h);
    return [px * this.cam.scale + this.cam.x, py * this.cam.scale + this.cam.y];
  }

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
      const [ax, ay] = this._sx(node.nx, node.ny, w, h);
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
          const [x, y] = this._sx(node.nx, node.ny, w, h);
          this.fx.push({ kind: "ring", x, y, color: GREEN_BRIGHT, t0: performance.now(), dur: 1400 });
        }
        break;
      }
      case "claim_verified": {
        const node = this._agentNode(ev.actor);
        if (node) {
          const { w, h } = this._px();
          const [ax, ay] = this._sx(node.nx, node.ny, w, h);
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
          const [x1, y1] = this._sx(from.nx, from.ny, w, h);
          const [x2, y2] = this._sx(to.nx, to.ny, w, h);
          const color = TEAM_COLORS[art.owner_team] || GREEN;
          this.fx.push({ kind: "trail", x1, y1, x2, y2, color, t0: performance.now(), dur: 1300 });
        }
        break;
      }
      case "agent_communication": {
        // directional communication trail between the speaker and the addressee
        const from = this._agentNode(ev.actor);
        const toId = p.to || p.subject || "";
        const to = toId ? this._agentNode(toId) : null;
        if (from && to) {
          const { w, h } = this._px();
          const [x1, y1] = this._sx(from.nx, from.ny, w, h);
          const [x2, y2] = this._sx(to.nx, to.ny, w, h);
          const color = TEAM_COLORS[this.state?.agents?.[ev.actor]?.team] || GREEN;
          this.fx.push({ kind: "trail", x1, y1, x2, y2, color, t0: performance.now(), dur: 1600 });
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
    ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    ctx.save();
    this._grid(w, h);

    if (!this.doc && !this.state) {
      ctx.fillStyle = "#94A3B8";
      ctx.font = "13px monospace";
      ctx.fillText("load or start a match to see the board", w / 2 - 130, h / 2);
      ctx.restore();
      this._drawMinimap();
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

    ctx.save();
    ctx.translate(this.cam.x, this.cam.y);
    ctx.scale(this.cam.scale, this.cam.scale);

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
      const bw = Math.max(96, (n.name || id).length * 8.5), bh = 30;
      ctx.beginPath(); ctx.roundRect(x - bw / 2, y - bh / 2, bw, bh, 6); ctx.fill(); ctx.stroke();
      ctx.fillStyle = "#E5E7EB";
      ctx.font = "11.5px monospace";
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(n.name || id, x, y);
      ctx.globalAlpha = 1;
    }

    if (this.state) {
      // artifacts (operator view: all non-destroyed; fog: visible only)
      for (const [id, art] of Object.entries(this.state.artifacts || {})) {
        if (fogMode && !this._visibleTo(this.fogAgent, art)) continue;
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
    ctx.restore();      // camera transform
    ctx.restore();      // base save
    this._drawMinimap();
  }

  _drawMinimap() {
    if (!this.minimap || !this.showMinimap) return;
    const c = this.minimap, ctx = this._miniCtx;
    const r = c.getBoundingClientRect();
    if (!r.width) return;
    if (c.width !== r.width * devicePixelRatio) {
      c.width = r.width * devicePixelRatio;
      c.height = r.height * devicePixelRatio;
    }
    ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
    ctx.clearRect(0, 0, c.width, c.height);
    const b = this._bounds();
    if (!b) return;
    const W = r.width, H = r.height;
    const nx = (v) => ((v - b.x0) / Math.max(1e-3, b.x1 - b.x0)) * (W - 12) + 6;
    const ny = (v) => ((v - b.y0) / Math.max(1e-3, b.y1 - b.y0)) * (H - 12) + 6;
    ctx.strokeStyle = "rgba(31,41,55,.9)";
    for (const [a, bb] of this.edges || []) {
      const na = this.nodes[a], nb2 = this.nodes[bb];
      if (!na || !nb2) continue;
      ctx.beginPath(); ctx.moveTo(nx(na.nx), ny(na.ny)); ctx.lineTo(nx(nb2.nx), ny(nb2.ny)); ctx.stroke();
    }
    for (const [id, n] of Object.entries(this.nodes || {})) {
      ctx.fillStyle = "rgba(148,163,184,.9)";
      ctx.beginPath(); ctx.arc(nx(n.nx), ny(n.ny), 2.2, 0, Math.PI * 2); ctx.fill();
    }
    for (const [id, a] of Object.entries(this.state?.agents || {})) {
      const node = this.nodes[a.location];
      if (!node) continue;
      ctx.fillStyle = TEAM_COLORS[a.team] || GREEN;
      ctx.beginPath(); ctx.arc(nx(node.nx), ny(node.ny), 3.2, 0, Math.PI * 2); ctx.fill();
    }
    // viewport rectangle
    const { w, h } = this._px();
    const vw = (w / this.cam.scale) / (b.x1 - b.x0 + 0.001) * (W - 12);
    const vh = (h / this.cam.scale) / (b.y1 - b.y0 + 0.001) * (H - 12);
    const vx = nx(((-this.cam.x / this.cam.scale) / w) * w + 0) + 6 -
      ((0 - this.cam.x) / this.cam.scale / (b.x1 - b.x0 + 0.001)) * (W - 12);
    ctx.strokeStyle = "rgba(74,222,128,.8)";
    ctx.strokeRect(6 + (-this.cam.x / this.cam.scale) / w * (b.x1 - b.x0) * (W - 12) / Math.max(1e-3, (b.x1 - b.x0)),
      6, Math.max(14, vw), Math.max(10, vh));
  }

  _drawFx(f, now) {
    const ctx = this.ctx;
    const k = Math.max(0.2, this.intensity);
    const p = Math.max(0, Math.min(1, (now - f.t0) / (f.dur / Math.max(0.5, k))));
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
    const step = 36 * this.cam.scale;
    const ox = this.cam.x % Math.max(step, 1), oy = this.cam.y % Math.max(step, 1);
    ctx.beginPath();
    for (let x = ox; x < w; x += Math.max(step, 8)) { ctx.moveTo(x, 0); ctx.lineTo(x, h); }
    for (let y = oy; y < h; y += Math.max(step, 8)) { ctx.moveTo(0, y); ctx.lineTo(w, y); }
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
    // camera-aware hit test: invert the camera transform
    const wx = (mx - this.cam.x) / this.cam.scale;
    const wy = (my - this.cam.y) / this.cam.scale;
    const { w, h } = { w: r.width, h: r.height };
    for (const [id, a] of Object.entries(this.state?.agents || {})) {
      const node = this.nodes[a.location];
      if (!node) continue;
      const [x, y] = this._pos(node.nx, node.ny, w, h);
      const [ox, oy] = this._offsetFor(id);
      if (Math.hypot(wx - (x + ox), wy - (y + oy)) < 16) return { kind: "agent", id };
    }
    for (const [id, n] of Object.entries(this.nodes || {})) {
      const [x, y] = this._pos(n.nx, n.ny, w, h);
      if (Math.abs(wx - x) < 55 && Math.abs(wy - y) < 18) return { kind: "location", id };
    }
    return null;
  }

  _hover(e) {
    if (this._drag) return;
    const hit = this.state ? this._hitTest(e) : null;
    this.canvas.style.cursor = this._drag ? "grabbing" : (hit ? "pointer" : "grab");
    this.hover = hit;
  }

  _click(e) {
    // v0.8.4: click selection handled in _dragEnd (pan vs click disambiguation)
  }
}
