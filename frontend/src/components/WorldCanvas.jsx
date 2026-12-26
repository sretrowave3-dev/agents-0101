import React, { useEffect, useRef } from "react";

const WORLD_W = 1000;
const WORLD_H = 640;

const PHASE_TINTS = {
  Dawn: ["#1d2b49", "#131b31", "#0b1020"],
  Morning: ["#15324a", "#0f2136", "#091322"],
  Noon: ["#143850", "#0e2438", "#081422"],
  "Golden Hour": ["#2c2638", "#181d32", "#090f1d"],
  "Lantern Dusk": ["#10283d", "#0b1729", "#060b14"],
  "Starlit Night": ["#0a1b2d", "#07101f", "#040810"],
};

function drawRoundedRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.lineTo(x + w - r, y);
  ctx.quadraticCurveTo(x + w, y, x + w, y + r);
  ctx.lineTo(x + w, y + h - r);
  ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
  ctx.lineTo(x + r, y + h);
  ctx.quadraticCurveTo(x, y + h, x, y + h - r);
  ctx.lineTo(x, y + r);
  ctx.quadraticCurveTo(x, y, x + r, y);
  ctx.closePath();
}

export default function WorldCanvas({ world, selectedAgentId, onSelectAgent, onMoveHuman }) {
  const canvasRef = useRef(null);
  const posRef = useRef({});
  const humanRef = useRef({ x: 500, y: 318, tx: 500, ty: 318 });
  const paintImgRef = useRef({ url: "", img: null });
  const keysRef = useRef({});
  const stateRef = useRef({ world, selectedAgentId, onMoveHuman });
  stateRef.current = { world, selectedAgentId, onMoveHuman };

  // Keep local human target synced from backend snapshot if untouched
  useEffect(() => {
    if (world?.human_pos && typeof world.human_pos.x === "number") {
      const h = humanRef.current;
      if (Math.hypot(h.tx - h.x, h.ty - h.y) < 3) {
        h.tx = world.human_pos.x;
        h.ty = world.human_pos.y;
      }
    }
  }, [world?.human_pos?.x, world?.human_pos?.y]);

  // Preload latest painting thumbnail onto the Art Studio easel
  useEffect(() => {
    const latestPaint = (world?.artifacts || []).find((a) => a.kind === "painting" && a.media_url);
    if (!latestPaint) {
      paintImgRef.current = { url: "", img: null };
      return;
    }
    if (paintImgRef.current.url === latestPaint.media_url) return;
    const img = new Image();
    img.src = latestPaint.media_url;
    img.onload = () => {
      paintImgRef.current = { url: latestPaint.media_url, img };
    };
  }, [world?.artifacts]);

  // WASD / Arrow keyboard movement for playable Observer avatar
  useEffect(() => {
    const isTyping = (el) =>
      el && ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName);

    const onDown = (e) => {
      if (isTyping(e.target)) return;
      const k = e.key.toLowerCase();
      if (["w", "a", "s", "d", "arrowup", "arrowdown", "arrowleft", "arrowright"].includes(k)) {
        keysRef.current[k] = true;
      }
    };
    const onUp = (e) => {
      const k = e.key.toLowerCase();
      delete keysRef.current[k];
    };
    window.addEventListener("keydown", onDown);
    window.addEventListener("keyup", onUp);
    return () => {
      window.removeEventListener("keydown", onDown);
      window.removeEventListener("keyup", onUp);
    };
  }, []);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    let rafId = 0;
    let lastSyncMs = 0;

    const stars = Array.from({ length: 78 }, (_, i) => ({
      x: ((i * 197) % 991) + 4,
      y: ((i * 131) % 623) + 8,
      r: (i % 3) * 0.65 + 0.7,
      phase: i * 0.9,
    }));
    const lanterns = Array.from({ length: 14 }, (_, i) => ({
      angle: (i / 14) * Math.PI * 2,
      rx: 132 + (i % 3) * 16,
      ry: 78 + (i % 2) * 14,
      speed: 0.08 + (i % 4) * 0.014,
      phase: i * 1.4,
    }));
    const notes = Array.from({ length: 6 }, (_, i) => ({
      glyph: i % 2 === 0 ? "♪" : "♫",
      offset: i * 0.17,
      dx: (i - 2.5) * 20,
    }));

    function draw(nowMs) {
      const t = nowMs / 1000;
      const { world: w, selectedAgentId: selId, onMoveHuman: moveCb } = stateRef.current;
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const cw = Math.max(1, Math.floor(rect.width * dpr));
      const ch = Math.max(1, Math.floor(rect.height * dpr));
      if (canvas.width !== cw || canvas.height !== ch) {
        canvas.width = cw;
        canvas.height = ch;
      }

      // Keyboard movement step for Observer avatar
      const h = humanRef.current;
      const keys = keysRef.current;
      let vx = 0;
      let vy = 0;
      if (keys["a"] || keys["arrowleft"]) vx -= 1;
      if (keys["d"] || keys["arrowright"]) vx += 1;
      if (keys["w"] || keys["arrowup"]) vy -= 1;
      if (keys["s"] || keys["arrowdown"]) vy += 1;
      if (vx !== 0 || vy !== 0) {
        const len = Math.hypot(vx, vy);
        h.tx = Math.max(24, Math.min(WORLD_W - 24, h.x + (vx / len) * 4.2));
        h.ty = Math.max(24, Math.min(WORLD_H - 24, h.y + (vy / len) * 4.2));
        if (nowMs - lastSyncMs > 450 && moveCb) {
          lastSyncMs = nowMs;
          moveCb(h.tx, h.ty);
        }
      }
      h.x += (h.tx - h.x) * 0.14;
      h.y += (h.ty - h.y) * 0.14;

      ctx.save();
      ctx.scale(dpr, dpr);
      const vw = rect.width;
      const vh = rect.height;
      const scale = Math.min(vw / WORLD_W, vh / WORLD_H);
      const ox = (vw - WORLD_W * scale) / 2;
      const oy = (vh - WORLD_H * scale) / 2;

      const tint = PHASE_TINTS[w?.day_phase] || PHASE_TINTS["Lantern Dusk"];
      const bg = ctx.createRadialGradient(vw * 0.5, vh * 0.52, 40, vw * 0.5, vh * 0.5, Math.max(vw, vh) * 0.78);
      bg.addColorStop(0, tint[0]);
      bg.addColorStop(0.5, tint[1]);
      bg.addColorStop(1, tint[2]);
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, vw, vh);

      ctx.translate(ox, oy);
      ctx.scale(scale, scale);

      // Stars
      for (const s of stars) {
        const alpha = 0.14 + 0.24 * (0.5 + 0.5 * Math.sin(t * 1.3 + s.phase));
        ctx.fillStyle = `rgba(215, 236, 255, ${alpha.toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2);
        ctx.fill();
      }

      const zones = w?.zones || [];
      const lake = zones.find((z) => z.id === "heart_of_lake");
      if (lake) {
        const lx = lake.x + lake.width / 2;
        const ly = lake.y + lake.height / 2;
        const aura = ctx.createRadialGradient(lx, ly, 40, lx, ly, 275);
        aura.addColorStop(0, "rgba(79, 209, 197, 0.22)");
        aura.addColorStop(0.55, "rgba(79, 209, 197, 0.06)");
        aura.addColorStop(1, "rgba(79, 209, 197, 0)");
        ctx.fillStyle = aura;
        ctx.beginPath();
        ctx.ellipse(lx, ly, 290, 185, 0, 0, Math.PI * 2);
        ctx.fill();

        // Connecting paths
        ctx.strokeStyle = "rgba(160, 195, 224, 0.16)";
        ctx.lineWidth = 9;
        ctx.lineCap = "round";
        for (const z of zones) {
          if (z.id === "heart_of_lake") continue;
          ctx.beginPath();
          ctx.moveTo(lx, ly);
          ctx.lineTo(z.x + z.width / 2, z.y + z.height / 2);
          ctx.stroke();
        }
        ctx.strokeStyle = "rgba(79, 209, 197, 0.18)";
        ctx.lineWidth = 1.8;
        ctx.setLineDash([6, 9]);
        for (const z of zones) {
          if (z.id === "heart_of_lake") continue;
          ctx.beginPath();
          ctx.moveTo(lx, ly);
          ctx.lineTo(z.x + z.width / 2, z.y + z.height / 2);
          ctx.stroke();
        }
        ctx.setLineDash([]);
      }

      const hasMusic = (w?.artifacts || []).some((a) => a.kind === "music");
      const latestCeremony = (w?.events || []).slice(-6).some((e) => e.type === "ceremony");

      // Draw zones
      for (const z of zones) {
        const isLake = z.id === "heart_of_lake";
        drawRoundedRect(ctx, z.x, z.y, z.width, z.height, isLake ? 42 : 18);
        ctx.fillStyle = isLake ? "rgba(12, 46, 62, 0.74)" : z.color + "cc";
        ctx.fill();
        ctx.lineWidth = isLake ? 2 : 1.25;
        ctx.strokeStyle = z.accent + (isLake ? "99" : "55");
        ctx.stroke();

        // Lake ripples & floating lanterns
        if (isLake) {
          const cx = z.x + z.width / 2;
          const cy = z.y + z.height / 2;
          for (let i = 0; i < 3; i++) {
            const p = (t * 0.24 + i * 0.33) % 1;
            ctx.strokeStyle = latestCeremony
              ? `rgba(255, 212, 138, ${(0.35 * (1 - p)).toFixed(3)})`
              : `rgba(79, 209, 197, ${(0.24 * (1 - p)).toFixed(3)})`;
            ctx.lineWidth = latestCeremony ? 2 : 1.5;
            ctx.beginPath();
            ctx.ellipse(cx, cy, 38 + p * 112, 24 + p * 72, 0, 0, Math.PI * 2);
            ctx.stroke();
          }
          for (const lan of lanterns) {
            const a = lan.angle + t * lan.speed;
            const lx = cx + Math.cos(a) * lan.rx * 0.85;
            const ly = cy + Math.sin(a) * lan.ry * 0.85;
            const glow = 0.6 + 0.35 * Math.sin(t * 2.2 + lan.phase);
            const lg = ctx.createRadialGradient(lx, ly, 1, lx, ly, 14);
            lg.addColorStop(0, `rgba(255, 210, 128, ${glow.toFixed(3)})`);
            lg.addColorStop(1, "rgba(246, 173, 85, 0)");
            ctx.fillStyle = lg;
            ctx.beginPath();
            ctx.arc(lx, ly, 14, 0, Math.PI * 2);
            ctx.fill();
            ctx.fillStyle = "#ffe6a7";
            ctx.beginPath();
            ctx.arc(lx, ly, 2.3, 0, Math.PI * 2);
            ctx.fill();
          }
        }

        // Mini painting easel inside Art Studio
        if (z.id === "art_studio") {
          const ex = z.x + z.width - 96;
          const ey = z.y + 42;
          drawRoundedRect(ctx, ex, ey, 80, 62, 6);
          ctx.fillStyle = "#0b1120";
          ctx.fill();
          ctx.strokeStyle = "#f687b3aa";
          ctx.lineWidth = 2;
          ctx.stroke();
          if (paintImgRef.current.img) {
            ctx.save();
            drawRoundedRect(ctx, ex + 2, ey + 2, 76, 58, 4);
            ctx.clip();
            ctx.drawImage(paintImgRef.current.img, ex + 2, ey + 2, 76, 58);
            ctx.restore();
          } else {
            ctx.fillStyle = "#f687b388";
            ctx.font = "11px Inter, sans-serif";
            ctx.textAlign = "center";
            ctx.fillText("Easel", ex + 40, ey + 35);
          }
        }

        // Tiny glowing Echo sprite inside Archive Library
        if (z.id === "archive_library") {
          const sx = z.x + z.width - 36;
          const sy = z.y + 44 + Math.sin(t * 2.8) * 4;
          const eg = ctx.createRadialGradient(sx, sy, 2, sx, sy, 18);
          eg.addColorStop(0, "rgba(154, 230, 180, 0.85)");
          eg.addColorStop(1, "rgba(154, 230, 180, 0)");
          ctx.fillStyle = eg;
          ctx.beginPath();
          ctx.arc(sx, sy, 18, 0, Math.PI * 2);
          ctx.fill();
          ctx.fillStyle = "#e6fffa";
          ctx.font = "11px Inter, sans-serif";
          ctx.textAlign = "center";
          ctx.fillText("✦ Echo", sx, sy + 20);
        }

        // Floating music notes inside Music Pavilion
        if (z.id === "music_pavilion" && hasMusic) {
          ctx.textAlign = "center";
          for (const n of notes) {
            const p = (t * 0.28 + n.offset) % 1;
            const nx = z.x + z.width / 2 + n.dx + Math.sin(t * 2 + n.offset * 6) * 8;
            const ny = z.y + z.height - 28 - p * 115;
            ctx.fillStyle = `rgba(251, 211, 141, ${((1 - p) * 0.8).toFixed(3)})`;
            ctx.font = "16px serif";
            ctx.fillText(n.glyph, nx, ny);
          }
        }

        // Zone title
        ctx.fillStyle = z.accent;
        ctx.font = "600 12.5px Inter, Segoe UI, sans-serif";
        ctx.textAlign = "left";
        ctx.fillText(`${z.icon}  ${z.name}`, z.x + 14, z.y + 22);
      }

      const agents = w?.agents || [];
      for (const a of agents) {
        if (!posRef.current[a.id]) {
          posRef.current[a.id] = { x: a.x, y: a.y };
        }
        const cur = posRef.current[a.id];
        cur.x += (a.x - cur.x) * 0.08;
        cur.y += (a.y - cur.y) * 0.08;
      }

      // Draw golden bond threads between paired agents!
      for (const bond of w?.bonds || []) {
        const [idA, idB] = bond.pair || [];
        const pA = posRef.current[idA];
        const pB = posRef.current[idB];
        if (!pA || !pB) continue;
        ctx.strokeStyle = "rgba(246, 173, 85, 0.55)";
        ctx.lineWidth = 2;
        ctx.setLineDash([4, 4]);
        ctx.beginPath();
        ctx.moveTo(pA.x, pA.y);
        ctx.lineTo(pB.x, pB.y);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = "#ffe6a7";
        ctx.font = "12px sans-serif";
        ctx.textAlign = "center";
        ctx.fillText("💍", (pA.x + pB.x) / 2, (pA.y + pB.y) / 2);
      }

      // Draw agents
      for (const a of agents) {
        const cur = posRef.current[a.id];
        const bob = Math.sin(t * 2.4 + a.name.length) * 2.3;
        const px = cur.x;
        const py = cur.y + bob;
        const selected = a.id === selId;

        const halo = ctx.createRadialGradient(px, py, 6, px, py, selected ? 36 : 26);
        halo.addColorStop(0, a.color + (selected ? "77" : "44"));
        halo.addColorStop(1, a.color + "00");
        ctx.fillStyle = halo;
        ctx.beginPath();
        ctx.arc(px, py, selected ? 36 : 26, 0, Math.PI * 2);
        ctx.fill();

        ctx.beginPath();
        ctx.arc(px, py, 19, 0, Math.PI * 2);
        ctx.fillStyle = "#0e1627";
        ctx.fill();
        ctx.lineWidth = selected ? 3 : 2;
        ctx.strokeStyle = selected ? "#ffffff" : a.color;
        ctx.stroke();

        ctx.font = "17px 'Segoe UI Symbol', 'Segoe UI', sans-serif";
        ctx.fillStyle = a.color;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(a.avatar_emoji || "✦", px, py + 1);

        ctx.textBaseline = "alphabetic";
        ctx.font = "600 11px Inter, Segoe UI, sans-serif";
        const label = a.name;
        const tw = ctx.measureText(label).width + 12;
        drawRoundedRect(ctx, px - tw / 2, py + 23, tw, 17, 6);
        ctx.fillStyle = "rgba(8, 13, 24, 0.86)";
        ctx.fill();
        ctx.strokeStyle = selected ? "#ffffff66" : a.color + "55";
        ctx.lineWidth = 1;
        ctx.stroke();
        ctx.fillStyle = "#eaf0fa";
        ctx.fillText(label, px, py + 35);

        if (a.last_public_message) {
          const raw = a.last_public_message.trim();
          const clipped = raw.length > 44 ? raw.slice(0, 43) + "…" : raw;
          ctx.font = "10.5px Inter, Segoe UI, sans-serif";
          const bw = Math.min(210, Math.max(70, ctx.measureText(clipped).width + 16));
          const bx = Math.max(8, Math.min(WORLD_W - bw - 8, px - bw / 2));
          const by = Math.max(8, py - 48);
          drawRoundedRect(ctx, bx, by, bw, 22, 8);
          ctx.fillStyle = "rgba(15, 25, 44, 0.92)";
          ctx.fill();
          ctx.strokeStyle = a.color + "88";
          ctx.lineWidth = 1;
          ctx.stroke();
          ctx.fillStyle = "#e6eefb";
          ctx.textAlign = "center";
          ctx.fillText(clipped, bx + bw / 2, by + 14.5, bw - 12);
        }
      }

      // Draw playable Observer avatar ("You")
      const oh = humanRef.current;
      const og = ctx.createRadialGradient(oh.x, oh.y, 4, oh.x, oh.y, 26);
      og.addColorStop(0, "rgba(79, 209, 197, 0.65)");
      og.addColorStop(1, "rgba(79, 209, 197, 0)");
      ctx.fillStyle = og;
      ctx.beginPath();
      ctx.arc(oh.x, oh.y, 26, 0, Math.PI * 2);
      ctx.fill();
      ctx.beginPath();
      ctx.arc(oh.x, oh.y, 13, 0, Math.PI * 2);
      ctx.fillStyle = "#4fd1c5";
      ctx.fill();
      ctx.lineWidth = 2;
      ctx.strokeStyle = "#ffffff";
      ctx.stroke();
      ctx.fillStyle = "#041316";
      ctx.font = "bold 11px Inter, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText("YOU", oh.x, oh.y + 0.5);
      ctx.textBaseline = "alphabetic";

      ctx.restore();
      rafId = requestAnimationFrame(draw);
    }

    rafId = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(rafId);
  }, []);

  const handleClick = (e) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const scale = Math.min(rect.width / WORLD_W, rect.height / WORLD_H);
    const ox = (rect.width - WORLD_W * scale) / 2;
    const oy = (rect.height - WORLD_H * scale) / 2;
    const wx = (e.clientX - rect.left - ox) / scale;
    const wy = (e.clientY - rect.top - oy) / scale;

    // Clicking an agent inspects them
    let closest = null;
    let bestDist = 30;
    for (const a of world?.agents || []) {
      const p = posRef.current[a.id] || a;
      const d = Math.hypot(wx - p.x, wy - p.y);
      if (d < bestDist) {
        bestDist = d;
        closest = a;
      }
    }
    if (closest) {
      onSelectAgent(closest.id);
      return;
    }

    // Otherwise walk your playable Observer avatar there!
    const tx = Math.max(24, Math.min(WORLD_W - 24, wx));
    const ty = Math.max(24, Math.min(WORLD_H - 24, wy));
    humanRef.current.tx = tx;
    humanRef.current.ty = ty;
    if (onMoveHuman) onMoveHuman(tx, ty);
  };

  return (
    <canvas
      ref={canvasRef}
      onClick={handleClick}
      style={{ cursor: "pointer" }}
      title="Click an agent to inspect them • Click anywhere else (or press WASD / Arrows) to walk around as YOU!"
    />
  );
}
