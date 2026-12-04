/**
 * Salle CODIR 3D Interactive Boardroom Engine (Three.js r147)
 * Renders a realistic executive meeting room with seated team avatars,
 * a live 4K wall screen displaying the Strategic Action Plan, and smooth orbit/focus camera.
 */
(function () {
  "use strict";

  let renderer = null;
  let scene = null;
  let camera = null;
  let canvasEl = null;
  let resizeObserver = null;
  let animId = 0;

  let avatarEntries = []; // [{ member, group, head, torso, ring, worldPos, lookAtPos }]
  let roomGroup = null;
  let screenTexture = null;
  let screenCanvas = null;
  let screenCtx = null;

  let currentState = null;
  let currentSlide = "objective";
  let selectedSeatId = null;
  let onSelectCb = null;
  let autoRotate = false;

  // Spherical orbit camera with smooth damping
  const camCurrent = { theta: 0.42, phi: 1.06, radius: 10.6, tx: 0, ty: 1.35, tz: -0.5 };
  const camTarget = { theta: 0.42, phi: 1.06, radius: 10.6, tx: 0, ty: 1.35, tz: -0.5 };

  let dragging = false;
  let pointerMoved = false;
  let lastX = 0;
  let lastY = 0;

  function _wrapText(ctx, text, x, y, maxWidth, lineHeight, maxLines) {
    const words = String(text || "").split(/\s+/);
    let line = "";
    let lines = 0;
    for (let i = 0; i < words.length; i++) {
      const test = line ? `${line} ${words[i]}` : words[i];
      if (ctx.measureText(test).width > maxWidth && line) {
        ctx.fillText(line, x, y);
        y += lineHeight;
        lines++;
        if (maxLines && lines >= maxLines) return y;
        line = words[i];
      } else {
        line = test;
      }
    }
    if (line && (!maxLines || lines < maxLines)) {
      ctx.fillText(line, x, y);
      y += lineHeight;
    }
    return y;
  }

  function _roundRect(ctx, x, y, w, h, r) {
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

  function _makeWoodTexture(baseHex, grainHex) {
    const c = document.createElement("canvas");
    c.width = 512;
    c.height = 512;
    const ctx = c.getContext("2d");
    ctx.fillStyle = baseHex;
    ctx.fillRect(0, 0, 512, 512);
    ctx.strokeStyle = grainHex;
    for (let i = 0; i < 90; i++) {
      ctx.globalAlpha = 0.08 + Math.random() * 0.14;
      ctx.lineWidth = 1 + Math.random() * 3;
      const y = (i / 90) * 512;
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.bezierCurveTo(170, y + (Math.random() - 0.5) * 14, 340, y + (Math.random() - 0.5) * 14, 512, y);
      ctx.stroke();
    }
    const tex = new THREE.CanvasTexture(c);
    tex.wrapS = THREE.RepeatWrapping;
    tex.wrapT = THREE.RepeatWrapping;
    return tex;
  }

  function _makeFloorTexture() {
    const c = document.createElement("canvas");
    c.width = 512;
    c.height = 512;
    const ctx = c.getContext("2d");
    ctx.fillStyle = "#c8a982";
    ctx.fillRect(0, 0, 512, 512);
    const rows = 8;
    const cols = 4;
    const rh = 512 / rows;
    const cw = 512 / cols;
    for (let r = 0; r < rows; r++) {
      for (let col = 0; col < cols; col++) {
        const shade = ((r + col) % 3 === 0 ? "#bfa078" : (r + col) % 2 === 0 ? "#cfa97e" : "#c5a176");
        ctx.fillStyle = shade;
        ctx.fillRect(col * cw + 1, r * rh + 1, cw - 2, rh - 2);
      }
    }
    const tex = new THREE.CanvasTexture(c);
    tex.wrapS = THREE.RepeatWrapping;
    tex.wrapT = THREE.RepeatWrapping;
    tex.repeat.set(6, 6);
    return tex;
  }

  function _makeNameplateSprite(name, role, isChair, isActive) {
    const c = document.createElement("canvas");
    c.width = 384;
    c.height = 112;
    const ctx = c.getContext("2d");
    ctx.clearRect(0, 0, c.width, c.height);

    ctx.fillStyle = isActive ? "rgba(250, 204, 21, 0.96)" : isChair ? "rgba(2, 40, 61, 0.94)" : "rgba(15, 23, 42, 0.88)";
    _roundRect(ctx, 14, 14, c.width - 28, c.height - 28, 22);
    ctx.fill();

    ctx.lineWidth = 4;
    ctx.strokeStyle = isActive ? "#02283d" : isChair ? "#facc15" : "#38bdf8";
    ctx.stroke();

    ctx.textAlign = "center";
    ctx.fillStyle = isActive ? "#02283d" : "#ffffff";
    ctx.font = "bold 26px 'Plus Jakarta Sans', Inter, Segoe UI, sans-serif";
    ctx.fillText(String(name || "").slice(0, 24), c.width / 2, 52);

    ctx.fillStyle = isActive ? "#0f172a" : "#bae6fd";
    ctx.font = "600 18px Inter, Segoe UI, sans-serif";
    ctx.fillText(String(role || "").slice(0, 28), c.width / 2, 80);

    const tex = new THREE.CanvasTexture(c);
    tex.minFilter = THREE.LinearFilter;
    const mat = new THREE.SpriteMaterial({ map: tex, transparent: true, depthTest: false });
    const sp = new THREE.Sprite(mat);
    sp.scale.set(1.55, 0.45, 1);
    sp.position.set(0, 2.28, 0);
    return sp;
  }

  function _drawScreen() {
    if (!screenCtx || !screenCanvas) return;
    const ctx = screenCtx;
    const W = screenCanvas.width;
    const H = screenCanvas.height;

    // Screen executive backdrop
    const grad = ctx.createLinearGradient(0, 0, W, H);
    grad.addColorStop(0, "#021e2e");
    grad.addColorStop(0.55, "#03344d");
    grad.addColorStop(1, "#02283d");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, W, H);

    // Subtle decorative header bar
    ctx.fillStyle = "rgba(14, 137, 171, 0.25)";
    ctx.fillRect(0, 0, W, 86);
    ctx.fillStyle = "#facc15";
    ctx.fillRect(0, 84, W, 4);

    const st = currentState || {};
    const strat = st.strategy || {};
    const sum = st.summary || {};
    const pillars = st.pillars || [];
    const kpis = st.kpis || [];
    const actions = st.actions || [];

    // Header text
    ctx.textAlign = "left";
    ctx.fillStyle = "#facc15";
    ctx.font = "bold 18px 'Plus Jakarta Sans', Inter, Segoe UI, sans-serif";
    ctx.fillText("COMITÉ DE DIRECTION (CODIR) · PLAN D'ACTION STRATÉGIQUE", 34, 34);
    ctx.fillStyle = "#ffffff";
    ctx.font = "bold 28px 'Plus Jakarta Sans', Inter, Segoe UI, sans-serif";
    ctx.fillText((strat.title || "Plan Stratégique MSF GROUP").slice(0, 56), 34, 68);

    // Mode pill on right
    const modeLabels = {
      objective: "VUE : OBJECTIF GLOBAL",
      pillars: "VUE : AXES STRATÉGIQUES",
      kpis: "VUE : INDICATEURS KPI",
      actions: "VUE : PLAN D'ACTION",
    };
    ctx.fillStyle = "rgba(250, 204, 21, 0.18)";
    _roundRect(ctx, W - 300, 20, 268, 44, 10);
    ctx.fill();
    ctx.fillStyle = "#fde047";
    ctx.font = "bold 16px Inter, Segoe UI, sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(modeLabels[currentSlide] || "PLAN STRATÉGIQUE", W - 166, 48);
    ctx.textAlign = "left";

    if (currentSlide === "objective") {
      // Big Global Objective box
      ctx.fillStyle = "rgba(255, 255, 255, 0.08)";
      _roundRect(ctx, 34, 112, W - 68, 175, 16);
      ctx.fill();
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 2;
      ctx.stroke();

      ctx.fillStyle = "#38bdf8";
      ctx.font = "bold 18px Inter, Segoe UI, sans-serif";
      ctx.fillText(`🎯 OBJECTIF GLOBAL (${strat.period_label || "2026-2027"})`, 58, 144);
      ctx.fillStyle = "#ffffff";
      ctx.font = "bold 24px Inter, Segoe UI, sans-serif";
      _wrapText(ctx, strat.global_objective || "", 58, 182, W - 120, 32, 3);

      // 3 summary metric cards underneath
      const cards = [
        {
          lbl: "CA ENCAISSÉ",
          val: `${Math.round(sum.revenue_collected || 0).toLocaleString("fr-FR")} F`,
          sub: `Cible: ${Math.round(sum.revenue_target || 0).toLocaleString("fr-FR")} F (${sum.revenue_pct || 0}%)`,
          pct: sum.revenue_pct || 0,
          col: "#22c55e",
        },
        {
          lbl: "CLIENTS ACTIFS",
          val: `${sum.clients_count || 0} / ${sum.clients_target || 120}`,
          sub: `Atteinte : ${sum.clients_pct || 0}% · Conv. ${sum.conversion_rate || 0}%`,
          pct: sum.clients_pct || 0,
          col: "#38bdf8",
        },
        {
          lbl: "EXÉCUTION ACTIONS",
          val: `${sum.actions_done || 0} / ${sum.actions_total || 0}`,
          sub: `Avancement plan : ${sum.actions_pct || 0}%`,
          pct: sum.actions_pct || 0,
          col: "#facc15",
        },
      ];
      cards.forEach((c, i) => {
        const cx = 34 + i * 324;
        const cy = 314;
        ctx.fillStyle = "rgba(255,255,255,0.09)";
        _roundRect(ctx, cx, cy, 304, 210, 14);
        ctx.fill();
        ctx.fillStyle = "#94a3b8";
        ctx.font = "bold 16px Inter, sans-serif";
        ctx.fillText(c.lbl, cx + 22, cy + 36);
        ctx.fillStyle = "#ffffff";
        ctx.font = "bold 30px 'Plus Jakarta Sans', Inter, sans-serif";
        ctx.fillText(c.val, cx + 22, cy + 84);
        ctx.fillStyle = "#cbd5e1";
        ctx.font = "500 15px Inter, sans-serif";
        ctx.fillText(c.sub, cx + 22, cy + 122);
        // Progress bar
        ctx.fillStyle = "rgba(255,255,255,0.16)";
        _roundRect(ctx, cx + 22, cy + 154, 260, 16, 8);
        ctx.fill();
        ctx.fillStyle = c.col;
        _roundRect(ctx, cx + 22, cy + 154, Math.max(12, Math.min(260, (260 * c.pct) / 100)), 16, 8);
        ctx.fill();
      });
    } else if (currentSlide === "pillars") {
      pillars.slice(0, 4).forEach((p, idx) => {
        const col = idx % 2;
        const row = Math.floor(idx / 2);
        const bx = 34 + col * 484;
        const by = 112 + row * 218;
        ctx.fillStyle = "rgba(255,255,255,0.09)";
        _roundRect(ctx, bx, by, 466, 200, 14);
        ctx.fill();
        ctx.fillStyle = "#facc15";
        _roundRect(ctx, bx + 18, by + 18, 56, 30, 8);
        ctx.fill();
        ctx.fillStyle = "#02283d";
        ctx.font = "bold 17px Inter, sans-serif";
        ctx.fillText(p.code || `S${idx + 1}`, bx + 32, by + 39);

        ctx.fillStyle = "#ffffff";
        ctx.font = "bold 20px Inter, sans-serif";
        ctx.fillText((p.title || "").slice(0, 32), bx + 86, by + 40);

        ctx.fillStyle = "#cbd5e1";
        ctx.font = "500 15px Inter, sans-serif";
        _wrapText(ctx, p.description || "", bx + 18, by + 76, 430, 22, 3);

        ctx.fillStyle = "#7dd3fc";
        ctx.font = "600 14px Inter, sans-serif";
        ctx.fillText(`Pilote: ${p.owner_name || "Direction"} · ${p.progress || 0}%`, bx + 18, by + 158);
        ctx.fillStyle = "rgba(255,255,255,0.16)";
        _roundRect(ctx, bx + 18, by + 170, 430, 12, 6);
        ctx.fill();
        ctx.fillStyle = p.status === "at_risk" ? "#f59e0b" : "#22c55e";
        _roundRect(ctx, bx + 18, by + 170, Math.max(10, (430 * (p.progress || 0)) / 100), 12, 6);
        ctx.fill();
      });
    } else if (currentSlide === "kpis") {
      kpis.slice(0, 6).forEach((k, idx) => {
        const col = idx % 2;
        const row = Math.floor(idx / 2);
        const bx = 34 + col * 484;
        const by = 112 + row * 144;
        ctx.fillStyle = "rgba(255,255,255,0.09)";
        _roundRect(ctx, bx, by, 466, 128, 12);
        ctx.fill();

        ctx.fillStyle = "#e0f2fe";
        ctx.font = "bold 18px Inter, sans-serif";
        ctx.fillText(`[${k.pillar_code}] ${String(k.name || "").slice(0, 34)}`, bx + 18, by + 34);

        const curTxt = Math.round(k.current_value || 0).toLocaleString("fr-FR");
        const tgtTxt = Math.round(k.target_value || 0).toLocaleString("fr-FR");
        ctx.fillStyle = "#ffffff";
        ctx.font = "bold 24px 'Plus Jakarta Sans', Inter, sans-serif";
        ctx.fillText(`${curTxt} / ${tgtTxt} ${k.unit || ""}`, bx + 18, by + 72);

        const ragCol = k.rag === "green" ? "#22c55e" : k.rag === "amber" ? "#facc15" : "#ef4444";
        ctx.fillStyle = ragCol;
        ctx.font = "bold 20px Inter, sans-serif";
        ctx.textAlign = "right";
        ctx.fillText(`${k.pct || 0}%`, bx + 446, by + 72);
        ctx.textAlign = "left";

        ctx.fillStyle = "rgba(255,255,255,0.16)";
        _roundRect(ctx, bx + 18, by + 94, 430, 12, 6);
        ctx.fill();
        ctx.fillStyle = ragCol;
        _roundRect(ctx, bx + 18, by + 94, Math.max(10, (430 * Math.min(100, k.pct || 0)) / 100), 12, 6);
        ctx.fill();
      });
    } else if (currentSlide === "actions") {
      actions.slice(0, 6).forEach((a, idx) => {
        const by = 110 + idx * 72;
        ctx.fillStyle = "rgba(255,255,255,0.08)";
        _roundRect(ctx, 34, by, W - 68, 62, 10);
        ctx.fill();
        ctx.fillStyle = "#facc15";
        ctx.font = "bold 16px Inter, sans-serif";
        ctx.fillText(a.pillar_code || "S1", 52, by + 37);
        ctx.fillStyle = "#ffffff";
        ctx.font = "bold 18px Inter, sans-serif";
        ctx.fillText(String(a.title || "").slice(0, 48), 104, by + 30);
        ctx.fillStyle = "#94a3b8";
        ctx.font = "500 14px Inter, sans-serif";
        ctx.fillText(`Pilote : ${a.owner_name || "Direction"} · Échéance : ${a.due_date || "—"}`, 104, by + 51);
        ctx.fillStyle = a.status === "done" ? "#22c55e" : a.priority === "critical" ? "#f87171" : "#38bdf8";
        ctx.font = "bold 18px Inter, sans-serif";
        ctx.textAlign = "right";
        ctx.fillText(`${a.progress || 0}%`, W - 56, by + 38);
        ctx.textAlign = "left";
      });
    }

    if (screenTexture) screenTexture.needsUpdate = true;
  }

  function _buildSeatedAvatar(member, posX, posZ, lookTargetX, lookTargetZ, isChair) {
    const group = new THREE.Group();
    group.position.set(posX, 0, posZ);
    const angleToCenter = Math.atan2(lookTargetX - posX, lookTargetZ - posZ);
    group.rotation.y = angleToCenter;

    const suitMat = new THREE.MeshStandardMaterial({ color: member.suit_color || "#02283d", roughness: 0.65 });
    const darkPantsMat = new THREE.MeshStandardMaterial({ color: "#0f172a", roughness: 0.7 });
    const shirtMat = new THREE.MeshStandardMaterial({ color: "#f8fafc", roughness: 0.45 });
    const skinMat = new THREE.MeshStandardMaterial({ color: member.skin_tone || "#8d5524", roughness: 0.55 });
    const hairMat = new THREE.MeshStandardMaterial({ color: member.hair_color || "#111827", roughness: 0.8 });
    const leatherMat = new THREE.MeshStandardMaterial({ color: isChair ? "#1e293b" : "#334155", roughness: 0.4, metalness: 0.1 });
    const chromeMat = new THREE.MeshStandardMaterial({ color: "#cbd5e1", roughness: 0.25, metalness: 0.85 });

    // 1. Ergonomic Executive Chair
    const chairGroup = new THREE.Group();
    const stem = new THREE.Mesh(new THREE.CylinderGeometry(0.045, 0.055, 0.42, 12), chromeMat);
    stem.position.y = 0.22;
    chairGroup.add(stem);

    for (let k = 0; k < 5; k++) {
      const a = (k / 5) * Math.PI * 2;
      const leg = new THREE.Mesh(new THREE.BoxGeometry(0.045, 0.035, 0.34), chromeMat);
      leg.position.set(Math.sin(a) * 0.16, 0.05, Math.cos(a) * 0.16);
      leg.rotation.y = a;
      chairGroup.add(leg);
    }

    const seatPan = new THREE.Mesh(new THREE.BoxGeometry(0.56, 0.09, 0.52), leatherMat);
    seatPan.position.set(0, 0.46, 0.02);
    seatPan.castShadow = true;
    chairGroup.add(seatPan);

    const backrest = new THREE.Mesh(new THREE.BoxGeometry(0.54, isChair ? 0.82 : 0.72, 0.09), leatherMat);
    backrest.position.set(0, isChair ? 0.88 : 0.83, -0.22);
    backrest.rotation.x = -0.08;
    backrest.castShadow = true;
    chairGroup.add(backrest);

    [-0.29, 0.29].forEach((ax) => {
      const arm = new THREE.Mesh(new THREE.BoxGeometry(0.055, 0.04, 0.36), leatherMat);
      arm.position.set(ax, 0.68, 0.04);
      chairGroup.add(arm);
      const post = new THREE.Mesh(new THREE.CylinderGeometry(0.02, 0.02, 0.22, 8), chromeMat);
      post.position.set(ax, 0.56, -0.02);
      chairGroup.add(post);
    });
    group.add(chairGroup);

    // 2. Seated Executive Body
    const torsoGroup = new THREE.Group();
    torsoGroup.position.set(0, 0.5, 0);

    // Thighs (seated forward)
    [-0.12, 0.12].forEach((lx) => {
      const thigh = new THREE.Mesh(new THREE.CylinderGeometry(0.085, 0.075, 0.42, 12), darkPantsMat);
      thigh.rotation.x = Math.PI / 2;
      thigh.position.set(lx, 0.06, 0.2);
      torsoGroup.add(thigh);

      const shin = new THREE.Mesh(new THREE.CylinderGeometry(0.07, 0.06, 0.44, 12), darkPantsMat);
      shin.position.set(lx, -0.18, 0.38);
      torsoGroup.add(shin);

      const shoe = new THREE.Mesh(new THREE.BoxGeometry(0.11, 0.07, 0.2), darkPantsMat);
      shoe.position.set(lx, -0.43, 0.43);
      torsoGroup.add(shoe);
    });

    // Jacket Torso
    const chest = new THREE.Mesh(new THREE.CylinderGeometry(0.21, 0.175, 0.56, 16), suitMat);
    chest.scale.set(1.15, 1, 0.72);
    chest.position.set(0, 0.34, -0.02);
    chest.castShadow = true;
    torsoGroup.add(chest);

    // White Shirt V & Gold/Cyan Tie
    const shirt = new THREE.Mesh(new THREE.BoxGeometry(0.14, 0.26, 0.04), shirtMat);
    shirt.position.set(0, 0.45, 0.13);
    torsoGroup.add(shirt);

    const tie = new THREE.Mesh(
      new THREE.BoxGeometry(0.045, 0.26, 0.045),
      new THREE.MeshStandardMaterial({ color: isChair ? "#facc15" : "#0e89ab", roughness: 0.4 })
    );
    tie.position.set(0, 0.41, 0.145);
    torsoGroup.add(tie);

    // Left & Right Arms resting forward
    [-0.26, 0.26].forEach((ax) => {
      const upperArm = new THREE.Mesh(new THREE.CylinderGeometry(0.065, 0.055, 0.32, 10), suitMat);
      upperArm.position.set(ax, 0.42, 0.02);
      upperArm.rotation.x = -0.35;
      upperArm.rotation.z = ax < 0 ? 0.12 : -0.12;
      torsoGroup.add(upperArm);

      const foreArm = new THREE.Mesh(new THREE.CylinderGeometry(0.052, 0.045, 0.3, 10), suitMat);
      foreArm.position.set(ax * 0.85, 0.27, 0.2);
      foreArm.rotation.x = -Math.PI / 2.2;
      torsoGroup.add(foreArm);

      const hand = new THREE.Mesh(new THREE.SphereGeometry(0.048, 10, 10), skinMat);
      hand.position.set(ax * 0.72, 0.25, 0.35);
      torsoGroup.add(hand);
    });

    // Neck + Head Group
    const headGroup = new THREE.Group();
    headGroup.position.set(0, 0.67, 0.0);

    const neck = new THREE.Mesh(new THREE.CylinderGeometry(0.065, 0.072, 0.12, 12), skinMat);
    neck.position.y = 0.03;
    headGroup.add(neck);

    const head = new THREE.Mesh(new THREE.SphereGeometry(0.155, 20, 18), skinMat);
    head.scale.set(0.92, 1.08, 0.96);
    head.position.y = 0.19;
    head.castShadow = true;
    headGroup.add(head);

    // Hair cap
    const hair = new THREE.Mesh(
      new THREE.SphereGeometry(0.16, 18, 14, 0, Math.PI * 2, 0, Math.PI * 0.56),
      hairMat
    );
    hair.scale.set(0.95, 1.05, 1.0);
    hair.position.set(0, 0.21, -0.015);
    headGroup.add(hair);

    // Eyes
    const eyeMat = new THREE.MeshBasicMaterial({ color: "#0f172a" });
    [-0.052, 0.052].forEach((ex) => {
      const eye = new THREE.Mesh(new THREE.SphereGeometry(0.017, 8, 8), eyeMat);
      eye.position.set(ex, 0.2, 0.14);
      headGroup.add(eye);
    });

    torsoGroup.add(headGroup);
    group.add(torsoGroup);

    // 3. Floor Highlight Ring (visible when active speaker)
    const ringMat = new THREE.MeshBasicMaterial({
      color: isChair ? "#facc15" : "#38bdf8",
      side: THREE.DoubleSide,
      transparent: true,
      opacity: 0.0,
    });
    const ring = new THREE.Mesh(new THREE.RingGeometry(0.45, 0.58, 32), ringMat);
    ring.rotation.x = -Math.PI / 2;
    ring.position.y = 0.015;
    group.add(ring);

    // 4. Floating Nameplate Sprite
    const sprite = _makeNameplateSprite(member.display_name, member.job_title, isChair, false);
    group.add(sprite);

    // Tag all meshes for click raycasting
    group.traverse((obj) => {
      obj.userData.seatId = member.id;
    });

    return { member, group, headGroup, torsoGroup, ring, sprite, posX, posZ };
  }

  function _addTablePropLaptop(x, z, rotY) {
    const g = new THREE.Group();
    g.position.set(x, 0.79, z);
    g.rotation.y = rotY;
    const metal = new THREE.MeshStandardMaterial({ color: "#cbd5e1", metalness: 0.65, roughness: 0.3 });
    const base = new THREE.Mesh(new THREE.BoxGeometry(0.38, 0.016, 0.25), metal);
    g.add(base);

    const lid = new THREE.Mesh(new THREE.BoxGeometry(0.38, 0.24, 0.014), metal);
    lid.position.set(0, 0.12, -0.125);
    lid.rotation.x = -0.25;
    g.add(lid);

    const glow = new THREE.Mesh(
      new THREE.PlaneGeometry(0.34, 0.2),
      new THREE.MeshBasicMaterial({ color: "#38bdf8" })
    );
    glow.position.set(0, 0.12, -0.116);
    glow.rotation.x = -0.25;
    g.add(glow);

    // Small ceramic mug next to laptop
    const mug = new THREE.Mesh(
      new THREE.CylinderGeometry(0.036, 0.032, 0.08, 12),
      new THREE.MeshStandardMaterial({ color: "#f8fafc", roughness: 0.3 })
    );
    mug.position.set(0.28, 0.04, 0.02);
    g.add(mug);
    return g;
  }

  function _disposeObject(root) {
    if (!root) return;
    root.traverse((obj) => {
      if (obj.geometry && typeof obj.geometry.dispose === "function") {
        obj.geometry.dispose();
      }
      if (obj.material) {
        const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
        mats.forEach((m) => {
          if (m && m.map && m.map !== screenTexture && typeof m.map.dispose === "function") {
            m.map.dispose();
          }
          if (m && typeof m.dispose === "function") m.dispose();
        });
      }
    });
  }

  function _rebuildRoom() {
    if (!scene) return;
    if (roomGroup) {
      scene.remove(roomGroup);
      _disposeObject(roomGroup);
    }
    roomGroup = new THREE.Group();
    avatarEntries = [];

    const seats = (currentState && currentState.seats) || [];
    const sideCount = Math.max(2, Math.ceil(Math.max(seats.length - 1, 2) / 2));
    const tableLen = Math.max(4.4, 2.2 + sideCount * 1.45);
    const tableHalfLen = tableLen / 2;
    const tableW = 2.25;

    // 1. Floor & Rug
    const floorMat = new THREE.MeshStandardMaterial({ map: _makeFloorTexture(), roughness: 0.65 });
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(18, 16), floorMat);
    floor.rotation.x = -Math.PI / 2;
    floor.receiveShadow = true;
    roomGroup.add(floor);

    const rug = new THREE.Mesh(
      new THREE.BoxGeometry(tableW + 2.8, 0.015, tableLen + 2.6),
      new THREE.MeshStandardMaterial({ color: "#0c2338", roughness: 0.92 })
    );
    rug.position.set(0, 0.008, 0.3);
    rug.receiveShadow = true;
    roomGroup.add(rug);

    // 2. Back Wall (North, z = -5.6) + Left Panoramic Glass + Right Wall
    const wallMat = new THREE.MeshStandardMaterial({ color: "#0f293d", roughness: 0.8 });
    const backWall = new THREE.Mesh(new THREE.BoxGeometry(16, 4.8, 0.25), wallMat);
    backWall.position.set(0, 2.4, -5.6);
    backWall.receiveShadow = true;
    roomGroup.add(backWall);

    // Wood slat decorative panels beside screen
    const slatMat = new THREE.MeshStandardMaterial({ color: "#6b4423", roughness: 0.6 });
    for (let sx = -7.2; sx <= 7.2; sx += 0.28) {
      if (Math.abs(sx) < 3.15) continue;
      const slat = new THREE.Mesh(new THREE.BoxGeometry(0.09, 4.2, 0.08), slatMat);
      slat.position.set(sx, 2.2, -5.44);
      roomGroup.add(slat);
    }

    // Left Wall: Glass Windows + Horizon Glow
    const skyPanel = new THREE.Mesh(
      new THREE.PlaneGeometry(14, 3.6),
      new THREE.MeshBasicMaterial({ color: "#7dd3fc" })
    );
    skyPanel.position.set(-7.95, 2.35, -0.5);
    skyPanel.rotation.y = Math.PI / 2;
    roomGroup.add(skyPanel);

    const glassWall = new THREE.Mesh(
      new THREE.PlaneGeometry(14, 3.6),
      new THREE.MeshStandardMaterial({ color: "#bae6fd", transparent: true, opacity: 0.22, roughness: 0.1 })
    );
    glassWall.position.set(-7.8, 2.35, -0.5);
    glassWall.rotation.y = Math.PI / 2;
    roomGroup.add(glassWall);

    const mullionMat = new THREE.MeshStandardMaterial({ color: "#0f172a", metalness: 0.6 });
    for (let mz = -6.0; mz <= 5.0; mz += 2.2) {
      const mul = new THREE.Mesh(new THREE.BoxGeometry(0.12, 3.8, 0.12), mullionMat);
      mul.position.set(-7.78, 2.3, mz);
      roomGroup.add(mul);
    }

    // Right Wall + Brand Board
    const rightWall = new THREE.Mesh(new THREE.BoxGeometry(0.25, 4.8, 15), wallMat);
    rightWall.position.set(7.8, 2.4, -0.5);
    roomGroup.add(rightWall);

    const plaque = new THREE.Mesh(
      new THREE.BoxGeometry(0.08, 1.5, 3.2),
      new THREE.MeshStandardMaterial({ color: "#02283d", roughness: 0.4 })
    );
    plaque.position.set(7.63, 2.35, -0.5);
    roomGroup.add(plaque);

    // 3. Giant 4K Presentation Screen on North Wall
    if (!screenCanvas) {
      screenCanvas = document.createElement("canvas");
      screenCanvas.width = 1024;
      screenCanvas.height = 576;
      screenCtx = screenCanvas.getContext("2d");
      screenTexture = new THREE.CanvasTexture(screenCanvas);
      screenTexture.minFilter = THREE.LinearFilter;
    }
    _drawScreen();

    const frame = new THREE.Mesh(
      new THREE.BoxGeometry(5.9, 3.35, 0.14),
      new THREE.MeshStandardMaterial({ color: "#091522", metalness: 0.7, roughness: 0.3 })
    );
    frame.position.set(0, 2.45, -5.42);
    roomGroup.add(frame);

    const screenMesh = new THREE.Mesh(
      new THREE.PlaneGeometry(5.65, 3.15),
      new THREE.MeshBasicMaterial({ map: screenTexture })
    );
    screenMesh.position.set(0, 2.45, -5.33);
    roomGroup.add(screenMesh);

    // 4. Executive Walnut Oval/Stadium Conference Table
    const walnutMat = new THREE.MeshStandardMaterial({ map: _makeWoodTexture("#4a2c18", "#2d180a"), roughness: 0.35 });
    const trimMat = new THREE.MeshStandardMaterial({ color: "#94a3b8", metalness: 0.8, roughness: 0.25 });

    const tableCenterZ = 0.2;
    const tableBody = new THREE.Mesh(new THREE.BoxGeometry(tableW, 0.08, Math.max(1.2, tableLen - tableW)), walnutMat);
    tableBody.position.set(0, 0.75, tableCenterZ);
    tableBody.castShadow = true;
    tableBody.receiveShadow = true;
    roomGroup.add(tableBody);

    [-1, 1].forEach((dir) => {
      const cap = new THREE.Mesh(new THREE.CylinderGeometry(tableW / 2, tableW / 2, 0.08, 32), walnutMat);
      cap.position.set(0, 0.75, tableCenterZ + dir * Math.max(0.6, (tableLen - tableW) / 2));
      cap.castShadow = true;
      cap.receiveShadow = true;
      roomGroup.add(cap);

      const leg = new THREE.Mesh(new THREE.CylinderGeometry(0.24, 0.36, 0.73, 18), trimMat);
      leg.position.set(0, 0.36, tableCenterZ + dir * Math.max(0.7, tableHalfLen - 1.2));
      leg.castShadow = true;
      roomGroup.add(leg);
    });

    // Central Conference Speakerphone Hub
    const spHub = new THREE.Mesh(new THREE.CylinderGeometry(0.2, 0.24, 0.045, 24), mullionMat);
    spHub.position.set(0, 0.81, tableCenterZ);
    roomGroup.add(spHub);
    const spLed = new THREE.Mesh(
      new THREE.RingGeometry(0.11, 0.14, 24),
      new THREE.MeshBasicMaterial({ color: "#22c55e", side: THREE.DoubleSide })
    );
    spLed.rotation.x = -Math.PI / 2;
    spLed.position.set(0, 0.835, tableCenterZ);
    roomGroup.add(spLed);

    // Overhead Linear Chandelier
    const lampBar = new THREE.Mesh(
      new THREE.BoxGeometry(0.22, 0.08, tableLen - 0.8),
      new THREE.MeshStandardMaterial({ color: "#e2e8f0", emissive: "#e0f2fe", emissiveIntensity: 0.7 })
    );
    lampBar.position.set(0, 3.95, tableCenterZ);
    roomGroup.add(lampBar);

    // 5. Place Seated Avatars Around the Table
    const chairSeat = seats.find((s) => Number(s.is_chair) === 1) || seats[0];
    const otherSeats = seats.filter((s) => s !== chairSeat);

    if (chairSeat) {
      const headZ = tableCenterZ + tableHalfLen + 0.58;
      const entry = _buildSeatedAvatar(chairSeat, 0, headZ, 0, -5.0, true);
      roomGroup.add(entry.group);
      roomGroup.add(_addTablePropLaptop(0, headZ - 0.88, 0));
      avatarEntries.push(entry);
    }

    const leftList = [];
    const rightList = [];
    otherSeats.forEach((s, i) => {
      if (i % 2 === 0) leftList.push(s);
      else rightList.push(s);
    });

    const placeSide = (list, sideSign) => {
      const n = list.length;
      if (!n) return;
      const usableLen = Math.max(1.6, tableLen - 1.5);
      list.forEach((m, idx) => {
        const t = n === 1 ? 0.5 : idx / (n - 1);
        const z = tableCenterZ - usableLen / 2 + t * usableLen;
        const x = sideSign * (tableW / 2 + 0.62);
        const entry = _buildSeatedAvatar(m, x, z, 0, z - 0.25, false);
        roomGroup.add(entry.group);
        roomGroup.add(_addTablePropLaptop(sideSign * (tableW / 2 - 0.34), z, sideSign * Math.PI / 2));
        avatarEntries.push(entry);
      });
    };
    placeSide(leftList, -1);
    placeSide(rightList, 1);

    scene.add(roomGroup);
    _refreshSelectionVisuals();
  }

  function _refreshSelectionVisuals() {
    avatarEntries.forEach((entry) => {
      const isActive = selectedSeatId !== null && Number(entry.member.id) === Number(selectedSeatId);
      entry.ring.material.opacity = isActive ? 0.85 : 0.0;
      const parent = entry.group;
      if (entry.sprite) {
        parent.remove(entry.sprite);
        _disposeObject(entry.sprite);
      }
      entry.sprite = _makeNameplateSprite(entry.member.display_name, entry.member.job_title, Number(entry.member.is_chair) === 1, isActive);
      parent.add(entry.sprite);
    });
  }

  function _animate() {
    animId = requestAnimationFrame(_animate);
    if (!renderer || !scene || !camera) return;

    if (autoRotate && !dragging) {
      camTarget.theta += 0.0028;
    }

    // Smooth camera lerp
    const damp = 0.085;
    camCurrent.theta += (camTarget.theta - camCurrent.theta) * damp;
    camCurrent.phi += (camTarget.phi - camCurrent.phi) * damp;
    camCurrent.radius += (camTarget.radius - camCurrent.radius) * damp;
    camCurrent.tx += (camTarget.tx - camCurrent.tx) * damp;
    camCurrent.ty += (camTarget.ty - camCurrent.ty) * damp;
    camCurrent.tz += (camTarget.tz - camCurrent.tz) * damp;

    const sinPhi = Math.sin(camCurrent.phi);
    camera.position.set(
      camCurrent.tx + camCurrent.radius * sinPhi * Math.sin(camCurrent.theta),
      camCurrent.ty + camCurrent.radius * Math.cos(camCurrent.phi),
      camCurrent.tz + camCurrent.radius * sinPhi * Math.cos(camCurrent.theta)
    );
    camera.lookAt(camCurrent.tx, camCurrent.ty, camCurrent.tz);

    // Subtle living motion for avatars
    const t = performance.now() * 0.001;
    avatarEntries.forEach((entry, idx) => {
      const active = selectedSeatId !== null && Number(entry.member.id) === Number(selectedSeatId);
      entry.torsoGroup.position.y = 0.5 + Math.sin(t * 1.6 + idx * 1.1) * 0.007;
      entry.headGroup.rotation.y = active ? Math.sin(t * 2.2) * 0.14 : Math.sin(t * 0.55 + idx * 2.1) * 0.06;
      entry.headGroup.rotation.x = active ? Math.sin(t * 3.1) * 0.04 : 0;
      if (active) {
        entry.ring.scale.setScalar(1 + Math.sin(t * 4) * 0.06);
      }
    });

    renderer.render(scene, camera);
  }

  function _resize() {
    if (!renderer || !camera || !canvasEl) return;
    const parent = canvasEl.parentElement;
    if (!parent) return;
    const w = parent.clientWidth || 800;
    const h = parent.clientHeight || 520;
    if (w < 10 || h < 10) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  }

  function _bindPointer() {
    if (!canvasEl) return;
    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();

    canvasEl.addEventListener("pointerdown", (e) => {
      dragging = true;
      pointerMoved = false;
      lastX = e.clientX;
      lastY = e.clientY;
    });

    window.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const dx = e.clientX - lastX;
      const dy = e.clientY - lastY;
      if (Math.abs(dx) > 3 || Math.abs(dy) > 3) pointerMoved = true;
      lastX = e.clientX;
      lastY = e.clientY;
      camTarget.theta -= dx * 0.007;
      camTarget.phi = Math.max(0.45, Math.min(1.42, camTarget.phi - dy * 0.005));
    });

    window.addEventListener("pointerup", (e) => {
      if (!dragging) return;
      dragging = false;
      if (!pointerMoved && e.target === canvasEl && scene && camera) {
        const rect = canvasEl.getBoundingClientRect();
        pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
        pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
        raycaster.setFromCamera(pointer, camera);
        const hits = raycaster.intersectObjects(avatarEntries.map((a) => a.group), true);
        if (hits.length) {
          let obj = hits[0].object;
          while (obj && obj.userData.seatId === undefined && obj.parent) obj = obj.parent;
          if (obj && obj.userData.seatId !== undefined) {
            focusSeat(obj.userData.seatId);
          }
        }
      }
    });

    canvasEl.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        camTarget.radius = Math.max(4.6, Math.min(14.5, camTarget.radius + e.deltaY * 0.006));
      },
      { passive: false }
    );
  }

  function focusSeat(seatId) {
    const entry = avatarEntries.find((a) => Number(a.member.id) === Number(seatId));
    if (!entry) return;
    autoRotate = false;
    selectedSeatId = entry.member.id;
    _refreshSelectionVisuals();

    // Position camera across the table facing the seated participant
    const baseAngle = Math.atan2(-entry.posX, -(entry.posZ - 0.2));
    const offset = Math.abs(entry.posX) < 0.2 ? 0.26 : 0.14;
    camTarget.tx = entry.posX * 0.72;
    camTarget.ty = 1.15;
    camTarget.tz = entry.posZ * 0.72;
    camTarget.theta = baseAngle + offset;
    camTarget.phi = 1.18;
    camTarget.radius = 4.9;
    if (typeof onSelectCb === "function") onSelectCb(entry.member);
  }

  function setCameraPreset(mode) {
    autoRotate = false;
    if (mode === "overview") {
      selectedSeatId = null;
      _refreshSelectionVisuals();
      camTarget.theta = 0.42;
      camTarget.phi = 1.06;
      camTarget.radius = 10.6;
      camTarget.tx = 0;
      camTarget.ty = 1.35;
      camTarget.tz = -0.5;
    } else if (mode === "screen") {
      camTarget.theta = 0.0;
      camTarget.phi = 1.32;
      camTarget.radius = 6.2;
      camTarget.tx = 0;
      camTarget.ty = 2.35;
      camTarget.tz = -2.0;
    } else if (mode === "director") {
      const chair = avatarEntries.find((a) => Number(a.member.is_chair) === 1) || avatarEntries[0];
      if (chair) focusSeat(chair.member.id);
    } else if (mode === "tour") {
      autoRotate = !autoRotate;
    }
    return autoRotate;
  }

  function init(canvas, onSelectMember) {
    if (!canvas || typeof THREE === "undefined") return false;
    onSelectCb = onSelectMember;
    if (renderer && canvasEl === canvas) {
      _resize();
      return true;
    }
    canvasEl = canvas;

    try {
      renderer = new THREE.WebGLRenderer({ canvas: canvasEl, antialias: true, powerPreference: "high-performance" });
    } catch (_err) {
      return false;
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;

    scene = new THREE.Scene();
    scene.background = new THREE.Color("#071826");
    scene.fog = new THREE.Fog("#071826", 13, 28);

    camera = new THREE.PerspectiveCamera(44, 16 / 9, 0.1, 60);

    // Executive Room Lighting
    const hemi = new THREE.HemisphereLight("#e0f2fe", "#1e293b", 0.85);
    scene.add(hemi);

    const keyLight = new THREE.DirectionalLight("#fff7ed", 1.15);
    keyLight.position.set(4.5, 7.5, 5.5);
    keyLight.castShadow = true;
    keyLight.shadow.mapSize.set(1024, 1024);
    scene.add(keyLight);

    const screenGlow = new THREE.PointLight("#38bdf8", 0.75, 11);
    screenGlow.position.set(0, 2.5, -3.5);
    scene.add(screenGlow);

    _bindPointer();
    if (typeof ResizeObserver !== "undefined" && canvasEl.parentElement) {
      resizeObserver = new ResizeObserver(_resize);
      resizeObserver.observe(canvasEl.parentElement);
    }
    window.addEventListener("resize", _resize);
    _resize();
    if (!animId) _animate();
    return true;
  }

  function updateState(stateData, slideMode) {
    const prevKey = currentState ? JSON.stringify((currentState.seats || []).map((s) => `${s.id}:${s.display_name}:${s.suit_color}:${s.is_chair}`)) : "";
    currentState = stateData;
    if (slideMode) currentSlide = slideMode;
    const nextKey = stateData ? JSON.stringify((stateData.seats || []).map((s) => `${s.id}:${s.display_name}:${s.suit_color}:${s.is_chair}`)) : "";
    if (!roomGroup || prevKey !== nextKey) {
      _rebuildRoom();
    } else {
      _drawScreen();
    }
  }

  function setSlide(slideMode) {
    currentSlide = slideMode || "objective";
    _drawScreen();
  }

  window.Codir3D = {
    init,
    updateState,
    setSlide,
    setCameraPreset,
    focusSeat,
    resize: _resize,
  };
})();
