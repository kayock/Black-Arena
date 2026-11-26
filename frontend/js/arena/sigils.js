// Role sigils drawn on canvas. Every sigil is a small vector identity used on
// the arena map and agent blocks. Team color is passed in, so the same sigil
// serves both sides.

export function sigilFor(role) {
  const map = {
    hunter: drawReticle, ghost: drawPhaseRing, guardian: drawShieldSeal,
    architect: drawNetwork, strategist: drawNetwork, infiltrator: drawSplitDiamond,
    sentinel: drawWatchtower, detective: drawMagnifier, decoy: drawMirage,
    engineer: drawGearHex, commander: drawBanner, archivist: drawStackedDocs,
    wildcard: drawPrism,
  };
  return map[role] || drawPrism;
}

export function drawSigil(ctx, role, x, y, size, color, opts = {}) {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = Math.max(1.4, size * 0.09);
  ctx.lineCap = "round";
  if (opts.glow && !reduced()) {
    ctx.shadowColor = color;
    ctx.shadowBlur = size * 0.7;
  }
  (sigilFor(role))(ctx, x, y, size, opts.phase || 0);
  ctx.restore();
}

function reduced() {
  return document.body.classList.contains("reduced-motion");
}

function drawReticle(ctx, x, y, s) {
  ctx.beginPath(); ctx.arc(x, y, s * 0.5, 0, Math.PI * 2); ctx.stroke();
  const g = s * 0.72;
  ctx.beginPath();
  ctx.moveTo(x - g, y); ctx.lineTo(x - s * 0.28, y);
  ctx.moveTo(x + s * 0.28, y); ctx.lineTo(x + g, y);
  ctx.moveTo(x, y - g); ctx.lineTo(x, y - s * 0.28);
  ctx.moveTo(x, y + s * 0.28); ctx.lineTo(x, y + g);
  ctx.stroke();
  ctx.beginPath(); ctx.arc(x, y, s * 0.12, 0, Math.PI * 2); ctx.fill();
}

function drawPhaseRing(ctx, x, y, s, phase) {
  ctx.setLineDash([s * 0.28, s * 0.2]);
  ctx.lineDashOffset = phase * 6;
  ctx.beginPath(); ctx.arc(x, y, s * 0.55, 0, Math.PI * 2); ctx.stroke();
  ctx.setLineDash([]);
  ctx.beginPath(); ctx.arc(x, y, s * 0.2, Math.PI * 0.25, Math.PI * 1.5); ctx.stroke();
}

function drawShieldSeal(ctx, x, y, s) {
  const w = s * 0.6, h = s * 0.72;
  ctx.beginPath();
  ctx.moveTo(x, y - h);
  ctx.lineTo(x + w, y - h * 0.45);
  ctx.lineTo(x + w * 0.9, y + h * 0.55);
  ctx.lineTo(x, y + h);
  ctx.lineTo(x - w * 0.9, y + h * 0.55);
  ctx.lineTo(x - w, y - h * 0.45);
  ctx.closePath(); ctx.stroke();
  ctx.beginPath(); ctx.arc(x, y - h * 0.05, s * 0.16, 0, Math.PI * 2); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(x, y - h * 0.25); ctx.lineTo(x, y + h * 0.15); ctx.stroke();
}

function drawNetwork(ctx, x, y, s) {
  const r = s * 0.6;
  const pts = [[0, -r], [r * 0.7, 0], [0, r], [-r * 0.7, 0], [0, 0]];
  ctx.beginPath();
  for (const [dx, dy] of pts.slice(0, 4)) { ctx.moveTo(x, y); ctx.lineTo(x + dx, y + dy); }
  ctx.stroke();
  for (const [dx, dy] of pts) {
    ctx.beginPath(); ctx.arc(x + dx, y + dy, s * 0.13, 0, Math.PI * 2);
    ctx.fill();
  }
}

function drawSplitDiamond(ctx, x, y, s) {
  const r = s * 0.62;
  ctx.beginPath();
  ctx.moveTo(x, y - r); ctx.lineTo(x + r, y); ctx.lineTo(x, y + r); ctx.lineTo(x - r, y);
  ctx.closePath(); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(x - r * 0.35, y - r * 0.5); ctx.lineTo(x + r * 0.1, y + r * 0.45); ctx.stroke();
}

function drawWatchtower(ctx, x, y, s) {
  const w = s * 0.5, h = s * 0.7;
  ctx.beginPath();
  ctx.moveTo(x - w * 0.5, y + h); ctx.lineTo(x, y - h); ctx.lineTo(x + w * 0.5, y + h);
  ctx.closePath(); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(x - w * 0.75, y + h * 0.15); ctx.lineTo(x + w * 0.75, y + h * 0.15); ctx.stroke();
  ctx.beginPath(); ctx.arc(x, y - h * 0.95, s * 0.12, 0, Math.PI * 2); ctx.stroke();
}

function drawMagnifier(ctx, x, y, s) {
  ctx.beginPath(); ctx.arc(x - s * 0.1, y - s * 0.1, s * 0.4, 0, Math.PI * 2); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(x + s * 0.18, y + s * 0.18); ctx.lineTo(x + s * 0.55, y + s * 0.55); ctx.stroke();
}

function drawMirage(ctx, x, y, s) {
  for (let i = -1; i <= 1; i++) {
    ctx.beginPath();
    ctx.arc(x, y + i * s * 0.3, s * 0.45, Math.PI * 1.15, Math.PI * 1.85);
    ctx.stroke();
  }
}

function drawGearHex(ctx, x, y, s) {
  ctx.beginPath();
  for (let i = 0; i < 6; i++) {
    const a = (Math.PI / 3) * i;
    const px = x + Math.cos(a) * s * 0.55, py = y + Math.sin(a) * s * 0.55;
    i === 0 ? ctx.moveTo(px, py) : ctx.lineTo(px, py);
  }
  ctx.closePath(); ctx.stroke();
  ctx.beginPath(); ctx.arc(x, y, s * 0.2, 0, Math.PI * 2); ctx.stroke();
}

function drawBanner(ctx, x, y, s) {
  ctx.beginPath(); ctx.moveTo(x - s * 0.45, y - s * 0.6); ctx.lineTo(x - s * 0.45, y + s * 0.65); ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(x - s * 0.45, y - s * 0.6);
  ctx.lineTo(x + s * 0.5, y - s * 0.42);
  ctx.lineTo(x - s * 0.45, y - s * 0.15);
  ctx.closePath(); ctx.stroke();
}

function drawStackedDocs(ctx, x, y, s) {
  for (let i = 0; i < 3; i++) {
    const off = i * s * 0.16;
    ctx.strokeRect(x - s * 0.4 + off, y - s * 0.35 + off, s * 0.62, s * 0.72);
  }
}

function drawPrism(ctx, x, y, s) {
  const r = s * 0.62;
  ctx.beginPath();
  ctx.moveTo(x, y - r); ctx.lineTo(x + r * 0.85, y + r * 0.6); ctx.lineTo(x - r * 0.85, y + r * 0.6);
  ctx.closePath(); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(x, y - r); ctx.lineTo(x, y + r * 0.6); ctx.stroke();
}
