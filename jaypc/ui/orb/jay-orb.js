/*
 * jay-orb.js — audio-reactive holographic orb for JAY / Nova
 * Author: Alex (SugaredHat15159) — JAY project
 *
 * A sphere of broken, glowing arc fragments (gyroscope shells), with motion
 * smear, a swirling core, debris shards, glitch slices and a HUD frame.
 *
 * Usage:
 *   const orb = JayOrb.mount(el, { persona: 'jay' });
 *   orb.setPersona('nova');           // 'jay' | 'nova' | '#rrggbb'
 *   orb.setSpeaking(true);
 *   orb.setLevel(0.6);                // 0..1 loudness, ~25-60x/sec
 *   orb.setBands([...16 values 0..1]);// optional spectrum
 *   orb.attachAudio(audioEl | MediaStream);
 *   JayOrb.connectWS(orb, 'wss://host/ws/orb');
 *   orb.destroy();
 *
 * Options: { persona, transparent:false, fps:60, quality:'high'|'low', hud:true }
 * HUD frame turns itself off below 260px wide (side box / tiny LCDs).
 * No dependencies. Canvas 2D.
 */
(function (root) {
  'use strict';

  var PERSONAS = { jay: '#ff7a1a', nova: '#2f6bff' };
  var TAU = Math.PI * 2;
  var NB = 16;

  function hexToRgb(h) {
    h = String(h).replace('#', '');
    if (h.length === 3) h = h.split('').map(function (c) { return c + c; }).join('');
    var n = parseInt(h, 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }
  function mix(a, b, t) { return a + (b - a) * t; }
  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }
  function rgba(c, a) {
    return 'rgba(' + (c[0] | 0) + ',' + (c[1] | 0) + ',' + (c[2] | 0) + ',' + clamp(a, 0, 1).toFixed(3) + ')';
  }
  function tint(c, w) { return [mix(c[0], 255, w), mix(c[1], 255, w), mix(c[2], 255, w)]; }
  function rng(seed) {
    var s = seed >>> 0;
    return function () { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; };
  }

  // ring fragments on several tilted shells
  function buildFrags(lowQ) {
    var r = rng(1337), out = [], fams = [], i;
    for (i = 0; i < 7; i++) fams.push([r() * Math.PI, r() * TAU]);
    var N = lowQ ? 80 : 170, NC = lowQ ? 8 : 18;
    for (i = 0; i < N; i++) {
      var core = i < NC;
      var f = fams[(r() * fams.length) | 0];
      var roll = r();
      var kind = core ? 0 : roll < 0.40 ? 0 : roll < 0.60 ? 1 : roll < 0.80 ? 2 : 3;
      out.push({
        tx: f[0] + (r() - 0.5) * 0.6, tz: f[1] + (r() - 0.5) * 0.6,
        rad: core ? 0.05 + r() * 0.17 : (r() < 0.55 ? 0.84 + r() * 0.18 : 0.40 + r() * 0.44),
        a0: r() * TAU, phase: 0,
        len: kind === 3 ? 0.04 + r() * 0.10 : core ? 0.8 + r() * 2.4 : 0.15 + r() * 1.5,
        kind: kind, w: kind === 3 ? 2.5 + r() * 4 : 0.6 + r() * 1.8,
        spd: (r() - 0.5) * (core ? 3.2 : 0.7), band: (r() * NB) | 0,
        br: 0.35 + r() * 0.65, core: core
      });
    }
    return out;
  }

  function mount(target, opts) {
    opts = opts || {};
    var ownCanvas = !(target && target.tagName === 'CANVAS');
    var canvas = ownCanvas ? document.createElement('canvas') : target;
    if (ownCanvas) {
      canvas.style.cssText = 'width:100%;height:100%;display:block';
      (target || document.body).appendChild(canvas);
    }
    var ctx = canvas.getContext('2d');
    var layer = document.createElement('canvas'), lctx = layer.getContext('2d');
    var transparent = !!opts.transparent;
    var lowQ = opts.quality === 'low';
    var hudOn = opts.hud !== false;
    var frameMin = 1000 / (opts.fps || 60);

    var st = {
      color: hexToRgb(PERSONAS[opts.persona] || opts.persona || PERSONAS.jay),
      colorTarget: null, name: (PERSONAS[opts.persona] ? opts.persona : 'jay').toUpperCase(),
      target: 0, level: 0, slow: 0,
      speak: 0, speaking: false, lastLevelAt: 0,
      bandsT: new Float32Array(NB), bands: new Float32Array(NB), haveBands: false, lastBandsAt: 0,
      spin: 0, t: 0, kick: 0, glitch: 0, cooldown: 0
    };
    st.colorTarget = st.color.slice();

    var W = 0, H = 0, dpr = 1, frags = buildFrags(lowQ), shards = [], hist = [];
    var raf = 0, last = 0, analyser = null, tbuf = null, fbuf = null;

    function resize() {
      dpr = Math.min(window.devicePixelRatio || 1, lowQ ? 1 : 2);
      var r = canvas.getBoundingClientRect();
      W = Math.max(50, r.width); H = Math.max(50, r.height);
      canvas.width = layer.width = Math.round(W * dpr);
      canvas.height = layer.height = Math.round(H * dpr);
    }

    // --- per-frame audio state ----------------------------------------------
    function updateAudio(now, dt) {
      var i, b;
      if (analyser) {
        analyser.getByteTimeDomainData(tbuf);
        var sum = 0;
        for (i = 0; i < tbuf.length; i++) { var v = (tbuf[i] - 128) / 128; sum += v * v; }
        var rms = Math.sqrt(sum / tbuf.length);
        st.target = Math.min(1, rms * 4.5); st.lastLevelAt = now;
        if (rms > 0.01) st.speaking = true;
        analyser.getByteFrequencyData(fbuf);
        var nyq = (analyser.context.sampleRate || 48000) / 2;
        for (b = 0; b < NB; b++) {
          var f0 = 80 * Math.pow(100, b / NB), f1 = 80 * Math.pow(100, (b + 1) / NB);
          var i0 = Math.floor(f0 / nyq * fbuf.length), i1 = Math.max(i0 + 1, Math.floor(f1 / nyq * fbuf.length));
          var m = 0; for (var j = i0; j < i1 && j < fbuf.length; j++) m = Math.max(m, fbuf[j]);
          st.bandsT[b] = clamp((m - 90) / 140, 0, 1);
        }
        st.haveBands = true; st.lastBandsAt = now;
      }
      if (now - st.lastLevelAt > 400) st.target *= Math.pow(0.02, dt);

      var k = st.target > st.level ? 1 - Math.pow(0.0005, dt) : 1 - Math.pow(0.05, dt);
      st.level += (st.target - st.level) * k;
      st.slow += (st.level - st.slow) * (1 - Math.pow(0.15, dt));
      st.speak += ((st.speaking ? 1 : 0) - st.speak) * (1 - Math.pow(0.02, dt));
      for (var c = 0; c < 3; c++) st.color[c] += (st.colorTarget[c] - st.color[c]) * (1 - Math.pow(0.004, dt));

      if (!st.haveBands || now - st.lastBandsAt > 500) {
        for (b = 0; b < NB; b++) {
          var n1 = 0.5 + 0.5 * Math.sin(b * 1.9 + st.t * 9.0) * Math.sin(b * 0.7 - st.t * 3.3);
          st.bandsT[b] = clamp(st.level * (1 - b / NB * 0.5) * (0.4 + n1), 0, 1);
        }
      }
      for (b = 0; b < NB; b++) {
        var kb = st.bandsT[b] > st.bands[b] ? 1 - Math.pow(0.0005, dt) : 1 - Math.pow(0.03, dt);
        st.bands[b] += (st.bandsT[b] - st.bands[b]) * kb;
      }

      st.cooldown -= dt;
      var onset = st.level - st.slow > 0.09 && st.level > 0.25 && st.cooldown <= 0;
      if (onset) { st.cooldown = 0.16; st.kick = 1; st.glitch = Math.min(1, 0.5 + st.level); }
      st.kick *= Math.pow(0.004, dt);
      st.glitch *= Math.pow(0.002, dt);
      hist.push(st.level); if (hist.length > 160) hist.shift();
      return onset;
    }

    // --- 3D helpers -----------------------------------------------------------
    var gy = 0, gx = 0, sgy = 0, cgy = 1, sgx = 0, cgx = 1;
    function proj(x, y, z, cx, cy, R, out) {
      // global spin
      var x1 = x * cgy + z * sgy, z1 = -x * sgy + z * cgy;
      var y1 = y * cgx - z1 * sgx, z2 = y * sgx + z1 * cgx;
      var p = 1 / (1 + z2 * 0.22);
      out[0] = cx + x1 * R * p; out[1] = cy + y1 * R * p; out[2] = z2;
      return out;
    }

    var P = [0, 0, 0], Q = [0, 0, 0];
    function drawFrag(f, cx, cy, R, col, lvl, dt) {
      var b = st.bands[f.band];
      f.phase += f.spd * dt * (1 + lvl * 2.5 + st.kick * 2);
      if (Math.random() < 0.012 + lvl * 0.07) return;          // glitch dropout
      var rr = f.rad * (1 + b * (f.core ? 0.45 : 0.16) + st.kick * 0.04);
      var cX = Math.cos(f.tx), sX = Math.sin(f.tx), cZ = Math.cos(f.tz), sZ = Math.sin(f.tz);
      var steps = f.kind === 3 ? 2 : Math.max(3, Math.ceil(f.len * (lowQ ? 9 : 18)));
      var a0 = f.a0 + f.phase, da = f.len / (steps - 1);
      var heat = clamp(0.25 + b * 1.3 + (1 - st.speak) * 0.15, 0, 1);
      var c = tint(col, f.br * 0.45 + b * 0.35 + (f.core ? 0.3 : 0));
      var pts = [], depth = 0, i;
      for (i = 0; i < steps; i++) {
        var a = a0 + da * i;
        var lx = Math.cos(a) * rr, ly = Math.sin(a) * rr;
        // tilt ring plane: rotate about X (tx) then Y (tz)
        var y1 = ly * cX, z1 = ly * sX;
        var x2 = lx * cZ + z1 * sZ, z2 = -lx * sZ + z1 * cZ;
        proj(x2, y1, z2, cx, cy, R, P);
        pts.push([P[0], P[1], x2, y1, z2]); depth += P[2];
      }
      depth /= steps;
      var al = f.br * (0.25 + 0.75 * heat) * (0.4 + 0.6 * clamp(0.5 - depth * 0.6, 0, 1));
      lctx.strokeStyle = rgba(c, al);
      lctx.lineWidth = f.w * (1 + b * 1.2);

      if (f.kind === 2) {                                         // radial ticks
        var tl = 1.05 + b * 0.12;
        lctx.beginPath();
        for (i = 0; i < steps; i++) {
          var q = pts[i];
          proj(q[2] * tl, q[3] * tl, q[4] * tl, cx, cy, R, Q);
          lctx.moveTo(q[0], q[1]); lctx.lineTo(Q[0], Q[1]);
        }
        lctx.stroke();
      } else if (f.kind === 1) {                                  // dashed
        lctx.beginPath();
        for (i = 0; i < steps - 1; i += 2) { lctx.moveTo(pts[i][0], pts[i][1]); lctx.lineTo(pts[i + 1][0], pts[i + 1][1]); }
        lctx.stroke();
      } else {                                                    // arc / block
        lctx.beginPath(); lctx.moveTo(pts[0][0], pts[0][1]);
        for (i = 1; i < steps; i++) lctx.lineTo(pts[i][0], pts[i][1]);
        lctx.stroke();
      }
    }


    // --- glass octahedron at the centre ---------------------------------------
    var OV = [[0, 1, 0], [0, -1, 0], [1, 0, 0], [-1, 0, 0], [0, 0, 1], [0, 0, -1]];
    var OF = [[0, 2, 4], [0, 4, 3], [0, 3, 5], [0, 5, 2], [1, 4, 2], [1, 3, 4], [1, 5, 3], [1, 2, 5]];
    var OE = [[0, 2], [0, 3], [0, 4], [0, 5], [1, 2], [1, 3], [1, 4], [1, 5], [2, 4], [4, 3], [3, 5], [5, 2]];
    var dspin = 0;

    function oproj(v, R, cx, cy, ay, ax, az) {
      var x = v[0] * R, y = -v[1] * R * 1.2, z = v[2] * R;
      var c = Math.cos(ay), s = Math.sin(ay);
      var x1 = x * c + z * s, z1 = -x * s + z * c;
      c = Math.cos(ax); s = Math.sin(ax);
      var y1 = y * c - z1 * s, z2 = y * s + z1 * c;
      c = Math.cos(az); s = Math.sin(az);
      var x2 = x1 * c - y1 * s, y2 = x1 * s + y1 * c;
      var p = 1 / (1 + z2 / (R * 5));
      return [cx + x2 * p, cy + y2 * p, z2];
    }

    function drawDiamond(cx, cy, R, col, lvl) {
      var ay = dspin, ax = 0.24, az = -0.14 + Math.sin(st.t * 0.21) * 0.06;
      var P = OV.map(function (v) { return oproj(v, R, cx, cy, ay, ax, az); });
      var glow = 0.6 + lvl * 0.9 + st.kick * 0.6;

      // dark glass body so it reads in front of the sphere
      ctx.globalCompositeOperation = 'source-over';
      OF.forEach(function (f) {
        var a = P[f[0]], b = P[f[1]], c = P[f[2]];
        ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.lineTo(c[0], c[1]); ctx.closePath();
        ctx.fillStyle = rgba([col[0] * 0.05, col[1] * 0.05, col[2] * 0.05 + 4], 0.18); ctx.fill();
      });
      ctx.globalCompositeOperation = 'lighter';

      var faces = OF.map(function (f) {
        return { f: f, z: (P[f[0]][2] + P[f[1]][2] + P[f[2]][2]) / 3 };
      }).sort(function (a, b) { return b.z - a.z; });
      faces.forEach(function (o) {
        var a = P[o.f[0]], b = P[o.f[1]], c = P[o.f[2]], front = o.z < 0;
        ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.lineTo(c[0], c[1]); ctx.closePath();
        var g = ctx.createLinearGradient(a[0], a[1], (b[0] + c[0]) / 2, (b[1] + c[1]) / 2);
        g.addColorStop(0, rgba(tint(col, 0.7), (front ? 0.10 : 0.04) * glow));
        g.addColorStop(1, rgba(col, front ? 0.015 : 0.008));
        ctx.fillStyle = g; ctx.fill();
      });

      var ab = lowQ ? 0 : Math.max(1, R * 0.012) * (1 + lvl * 2.5 + st.kick * 2);
      ctx.lineCap = 'round';
      OE.forEach(function (e) {
        var a = P[e[0]], b = P[e[1]], front = (a[2] + b[2]) / 2 < 0;
        var al = (front ? 0.6 : 0.18) * Math.min(1.6, glow);
        if (front && !lowQ) {
          var k = 0.07 + lvl * 0.03;
          var a2 = [mix(a[0], cx, k), mix(a[1], cy, k)], b2 = [mix(b[0], cx, k), mix(b[1], cy, k)];
          var bg = ctx.createLinearGradient(a[0], a[1], a2[0], a2[1]);
          bg.addColorStop(0, 'rgba(240,248,255,' + (0.18 * glow) + ')');
          bg.addColorStop(1, rgba(col, 0.02));
          ctx.fillStyle = bg;
          ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.lineTo(b2[0], b2[1]); ctx.lineTo(a2[0], a2[1]); ctx.closePath(); ctx.fill();
        }
        var w = front ? Math.max(1.2, R * 0.012) : 0.8;
        if (ab) {
          ctx.lineWidth = w;
          ctx.strokeStyle = 'rgba(255,70,70,' + (al * 0.4) + ')';
          ctx.beginPath(); ctx.moveTo(a[0] - ab, a[1]); ctx.lineTo(b[0] - ab, b[1]); ctx.stroke();
          ctx.strokeStyle = 'rgba(70,220,255,' + (al * 0.4) + ')';
          ctx.beginPath(); ctx.moveTo(a[0] + ab, a[1]); ctx.lineTo(b[0] + ab, b[1]); ctx.stroke();
        }
        ctx.lineWidth = w; ctx.strokeStyle = 'rgba(240,248,255,' + al + ')';
        ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
      });

      // fracture web, flickers with the voice
      var hub = P[3][0] < P[2][0] ? P[3] : P[2];
      hub = [mix(hub[0], P[0][0], 0.55), mix(hub[1], P[0][1], 0.55)];
      var r = rng(31), n = lowQ ? 4 : 10;
      ctx.lineWidth = 0.6;
      for (var i = 0; i < n; i++) {
        var ang = r() * TAU, len = R * (0.08 + r() * (i < 3 ? 0.9 : 0.3));
        var fl = 0.06 + r() * 0.14 + lvl * 0.3 * (0.5 + 0.5 * Math.sin(st.t * 20 + i));
        ctx.strokeStyle = 'rgba(235,245,255,' + fl + ')';
        ctx.beginPath(); ctx.moveTo(hub[0], hub[1]);
        ctx.lineTo(hub[0] + Math.cos(ang) * len, hub[1] + Math.sin(ang) * len);
        ctx.stroke();
      }
    }

    // --- HUD frame (sharp, on main canvas) ------------------------------------
    function drawHud(cx, cy, R, col, lvl) {
      var m = Math.max(12, Math.min(W, H) * 0.04);
      var c = tint(col, 0.35), dim = rgba(c, 0.35), mid = rgba(c, 0.6);
      ctx.lineWidth = 1;
      ctx.font = Math.round(clamp(m * 0.62, 9, 12)) + 'px ui-monospace,Consolas,monospace';
      ctx.textBaseline = 'middle';

      // top bar
      ctx.strokeStyle = dim;
      ctx.beginPath(); ctx.moveTo(m, m); ctx.lineTo(W - m, m); ctx.stroke();
      ctx.fillStyle = rgba(c, 0.35 + lvl * 0.4);
      ctx.fillRect(m, m - 2, W * 0.22 * (0.6 + lvl * 0.8), 4);
      ctx.strokeStyle = mid; ctx.strokeRect(W - m - m * 2.6, m - m * 0.35, m * 2.6, m * 0.7);
      ctx.fillStyle = rgba(c, 0.25 + lvl * 0.6);
      ctx.fillRect(W - m - m * 2.6 + 2, m - m * 0.35 + 2, (m * 2.6 - 4) * clamp(lvl * 1.4, 0, 1), m * 0.7 - 4);
      ctx.fillStyle = mid;
      ctx.fillText(st.name + (st.speak > 0.5 ? ' // SPEAKING' : ' // STANDBY'), m, m * 2);

      // side brackets with a level marker
      [-1, 1].forEach(function (s) {
        var x = cx + s * R * 1.38, y0 = cy - R * 0.95, y1 = cy + R * 0.95;
        if (x < m * 2 || x > W - m * 2) return;
        ctx.strokeStyle = dim;
        ctx.beginPath(); ctx.moveTo(x, y0); ctx.lineTo(x, y1); ctx.stroke();
        for (var i = 0; i <= 18; i++) {
          var y = mix(y0, y1, i / 18), L = i % 6 === 0 ? m * 0.7 : m * 0.3;
          ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x - s * L, y); ctx.stroke();
        }
        var my = mix(y1, y0, clamp(lvl, 0, 1));
        ctx.fillStyle = rgba(tint(col, 0.6), 0.5 + lvl * 0.5);
        ctx.beginPath(); ctx.moveTo(x, my); ctx.lineTo(x - s * m * 0.8, my - m * 0.35); ctx.lineTo(x - s * m * 0.8, my + m * 0.35); ctx.closePath(); ctx.fill();
      });

      // bottom bar: voice history
      var by = H - m, bw = W * 0.5, bx = m;
      ctx.strokeStyle = dim;
      ctx.beginPath(); ctx.moveTo(m, by); ctx.lineTo(W - m, by); ctx.stroke();
      var n = hist.length, step = bw / 160;
      ctx.fillStyle = rgba(tint(col, 0.4), 0.7);
      for (var i = 0; i < n; i++) {
        var h = hist[i] * m * 2.2;
        if (h > 0.6) ctx.fillRect(bx + (160 - n + i) * step, by - h - 3, Math.max(1, step * 0.6), h);
      }
      ctx.fillStyle = mid; ctx.textAlign = 'right';
      ctx.fillText('VOX ' + String(Math.round(lvl * 100)).padStart(3, '0'), W - m * 5.2, by - m * 0.7);
      ctx.textAlign = 'left';

      // corner gauge
      var gx0 = W - m * 2.6, gy0 = H - m * 2.6, gr = m * 1.5;
      ctx.strokeStyle = dim;
      ctx.beginPath(); ctx.arc(gx0, gy0, gr, 0, TAU); ctx.stroke();
      ctx.strokeStyle = rgba(tint(col, 0.5), 0.9); ctx.lineWidth = 2.5;
      ctx.beginPath(); ctx.arc(gx0, gy0, gr * 0.78, -Math.PI / 2, -Math.PI / 2 + TAU * clamp(lvl * 1.2, 0.02, 1)); ctx.stroke();
      ctx.lineWidth = 1; ctx.strokeStyle = mid;
      for (i = 0; i < 12; i++) {
        var a = i / 12 * TAU + st.t * (0.6 + lvl * 3);
        ctx.beginPath(); ctx.moveTo(gx0 + Math.cos(a) * gr * 1.08, gy0 + Math.sin(a) * gr * 1.08);
        ctx.lineTo(gx0 + Math.cos(a) * gr * 1.25, gy0 + Math.sin(a) * gr * 1.25); ctx.stroke();
      }
    }

    // --- frame ----------------------------------------------------------------
    function frame(now) {
      raf = requestAnimationFrame(frame);
      if (now - last < frameMin - 1) return;
      var dt = Math.min(0.1, (now - (last || now)) / 1000); last = now;
      st.t += dt;
      var onset = updateAudio(now, dt), i;

      var lvl = st.level, sp = st.speak, col = st.color;
      var showHud = hudOn && W >= 260;
      var cx = W / 2, cy = H / 2;
      var R = showHud ? Math.min(W * 0.30, H * 0.36) : Math.min(W, H) * 0.44;
      var idle = 0.06 + 0.04 * Math.sin(st.t * 1.6);
      var energy = Math.max(lvl, idle * (1 - sp * 0.6));

      gy += dt * (0.16 + lvl * 0.9 + st.kick * 0.8);
      gx = 0.35 + Math.sin(st.t * 0.23) * 0.15;
      sgy = Math.sin(gy); cgy = Math.cos(gy); sgx = Math.sin(gx); cgx = Math.cos(gx);

      // ---- layer: fragments with motion smear
      lctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      lctx.globalCompositeOperation = 'destination-out';
      lctx.fillStyle = 'rgba(0,0,0,' + (1 - Math.pow(0.62 + lvl * 0.18, dt * 60)).toFixed(3) + ')';
      lctx.fillRect(0, 0, W, H);
      lctx.globalCompositeOperation = 'lighter';
      lctx.lineCap = 'butt';

      for (i = 0; i < frags.length; i++) drawFrag(frags[i], cx, cy, R, col, lvl, dt);

      // scratchy streaks inside the sphere
      var ns = Math.round((lowQ ? 2 : 4) + lvl * (lowQ ? 6 : 16));
      for (i = 0; i < ns; i++) {
        var a = Math.random() * TAU, d = Math.sqrt(Math.random()) * R * 0.95;
        var x = cx + Math.cos(a) * d, y = cy + Math.sin(a) * d * 0.95;
        var L = R * (0.04 + Math.random() * 0.22), ang = (Math.random() - 0.5) * 0.5 + (Math.random() < 0.3 ? Math.PI / 2 : 0);
        lctx.strokeStyle = rgba(tint(col, 0.5), 0.15 + Math.random() * 0.35 * (0.4 + lvl));
        lctx.lineWidth = 0.6 + Math.random() * 1.2;
        lctx.beginPath(); lctx.moveTo(x, y); lctx.lineTo(x + Math.cos(ang) * L, y + Math.sin(ang) * L); lctx.stroke();
      }

      // debris shards on syllable hits
      if (onset) {
        var nsh = lowQ ? 6 : 16;
        for (i = 0; i < nsh; i++) {
          var a1 = Math.random() * TAU, v = R * (1.2 + Math.random() * 2.2);
          shards.push({ x: cx + Math.cos(a1) * R * 0.2, y: cy + Math.sin(a1) * R * 0.2,
            vx: Math.cos(a1) * v, vy: Math.sin(a1) * v, life: 1, w: 1 + Math.random() * 2 });
        }
      }
      for (i = shards.length - 1; i >= 0; i--) {
        var s = shards[i];
        var px = s.x, py = s.y;
        s.x += s.vx * dt; s.y += s.vy * dt; s.vx *= Math.pow(0.15, dt); s.vy *= Math.pow(0.15, dt);
        s.life -= dt * 1.6;
        if (s.life <= 0) { shards.splice(i, 1); continue; }
        lctx.strokeStyle = rgba(tint(col, 0.7), s.life); lctx.lineWidth = s.w;
        lctx.beginPath(); lctx.moveTo(px, py); lctx.lineTo(s.x, s.y); lctx.stroke();
      }

      // ---- main canvas
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.globalCompositeOperation = 'source-over';
      if (transparent) ctx.clearRect(0, 0, W, H);
      else { ctx.fillStyle = 'rgb(3,3,5)'; ctx.fillRect(0, 0, W, H); }

      // faint backing disk + broken outer HUD ring
      var dg = ctx.createRadialGradient(cx, cy, R * 0.2, cx, cy, R * 1.18);
      dg.addColorStop(0, rgba(col, 0.02)); dg.addColorStop(0.85, rgba(col, 0.06 + energy * 0.05)); dg.addColorStop(1, rgba(col, 0));
      ctx.fillStyle = dg; ctx.beginPath(); ctx.arc(cx, cy, R * 1.18, 0, TAU); ctx.fill();
      ctx.globalCompositeOperation = 'lighter';
      ctx.lineWidth = Math.max(1, R * 0.012);
      for (i = 0; i < 24; i++) {
        var bb = st.bands[i % NB];
        var s0 = i / 24 * TAU + st.t * 0.05, s1 = s0 + TAU / 24 * (0.35 + 0.5 * ((i * 7) % 5) / 5);
        ctx.strokeStyle = rgba(tint(col, 0.3), 0.10 + bb * 0.6);
        ctx.beginPath(); ctx.arc(cx, cy, R * (1.2 + bb * 0.04), s0, s1); ctx.stroke();
      }

      // bloom + sharp fragments
      if (!lowQ) {
        ctx.filter = 'blur(' + Math.max(2, Math.round(R * 0.035)) + 'px)';
        ctx.globalAlpha = 0.9;
        ctx.drawImage(layer, 0, 0, W, H);
        ctx.filter = 'none'; ctx.globalAlpha = 1;
      }
      ctx.drawImage(layer, 0, 0, W, H);

      // core glow
      var coreR = R * (0.28 + energy * 0.45 + st.kick * 0.12);
      var cg = ctx.createRadialGradient(cx, cy, 0, cx, cy, coreR);
      cg.addColorStop(0, rgba([255, 250, 235], 0.45 + energy * 0.5));
      cg.addColorStop(0.25, rgba(tint(col, 0.5), 0.25 + energy * 0.35));
      cg.addColorStop(1, rgba(col, 0));
      ctx.fillStyle = cg; ctx.fillRect(cx - coreR, cy - coreR, coreR * 2, coreR * 2);

      // crystal in the middle
      dspin += dt * (0.35 + lvl * 1.6 + st.kick * 1.2);
      drawDiamond(cx, cy, R * (0.36 + lvl * 0.04 + st.kick * 0.025), col, lvl);
      var hr = R * (0.08 + energy * 0.12 + st.kick * 0.05);
      var hg = ctx.createRadialGradient(cx, cy, 0, cx, cy, hr);
      hg.addColorStop(0, rgba([255, 252, 240], 0.55 + energy * 0.45));
      hg.addColorStop(1, rgba(tint(col, 0.5), 0));
      ctx.fillStyle = hg; ctx.fillRect(cx - hr, cy - hr, hr * 2, hr * 2);

      ctx.globalCompositeOperation = 'source-over';
      if (showHud) drawHud(cx, cy, R, col, lvl);

      // glitch slices
      if (st.glitch > 0.15 && Math.random() < st.glitch) {
        var nsl = 1 + ((Math.random() * 3) | 0);
        for (i = 0; i < nsl; i++) {
          var sy = Math.random() * H, sh = H * (0.01 + Math.random() * 0.05);
          var dx = (Math.random() - 0.5) * R * 0.18 * st.glitch;
          ctx.drawImage(canvas, 0, sy * dpr, W * dpr, sh * dpr, dx, sy, W, sh);
        }
      }
    }

    var api = {
      canvas: canvas,
      setLevel: function (v) { st.target = clamp(+v || 0, 0, 1); st.lastLevelAt = performance.now(); },
      setBands: function (arr) {
        if (!arr || !arr.length) return;
        for (var b = 0; b < NB; b++) st.bandsT[b] = clamp(+arr[Math.floor(b * arr.length / NB)] || 0, 0, 1);
        st.haveBands = true; st.lastBandsAt = performance.now();
      },
      setSpeaking: function (on) { st.speaking = !!on; if (!on) st.target = 0; },
      setPersona: function (p, name) {
        st.colorTarget = hexToRgb(PERSONAS[p] || p);
        if (name) st.name = String(name).toUpperCase();
        else if (PERSONAS[p]) st.name = String(p).toUpperCase();
      },
      attachAudio: function (src) {
        var AC = window.AudioContext || window.webkitAudioContext;
        var ac = api._ac || (api._ac = new AC());
        if (ac.state === 'suspended') ac.resume();
        var node;
        if (src instanceof MediaStream) node = ac.createMediaStreamSource(src);
        else { node = ac.createMediaElementSource(src); node.connect(ac.destination); }
        analyser = ac.createAnalyser(); analyser.fftSize = 2048; analyser.smoothingTimeConstant = 0.5;
        tbuf = new Uint8Array(analyser.fftSize); fbuf = new Uint8Array(analyser.frequencyBinCount);
        node.connect(analyser);
        if (src.addEventListener) {
          src.addEventListener('play', function () { st.speaking = true; });
          src.addEventListener('ended', function () { st.speaking = false; });
          src.addEventListener('pause', function () { st.speaking = false; });
        }
        return function detach() { try { node.disconnect(); } catch (e) {} analyser = null; st.haveBands = false; st.speaking = false; };
      },
      destroy: function () {
        cancelAnimationFrame(raf);
        if (ro) ro.disconnect(); else window.removeEventListener('resize', resize);
        if (ownCanvas) canvas.remove();
      }
    };

    var ro = window.ResizeObserver ? new ResizeObserver(resize) : null;
    if (ro) ro.observe(canvas); else window.addEventListener('resize', resize);
    resize();
    raf = requestAnimationFrame(frame);
    return api;
  }

  /*
   * Server-driven mode. JSON messages:
   *   {"type":"orb","persona":"nova","speaking":true,"level":0.42,"bands":[...]}
   */
  function connectWS(orb, url) {
    var ws, closed = false, wait = 1000;
    function open() {
      ws = new WebSocket(url);
      ws.onopen = function () { wait = 1000; };
      ws.onmessage = function (ev) {
        var m; try { m = JSON.parse(ev.data); } catch (e) { return; }
        if (m.type && m.type !== 'orb') return;
        if (m.color || m.persona) orb.setPersona(m.color || m.persona, m.name);
        if (typeof m.speaking === 'boolean') orb.setSpeaking(m.speaking);
        if (typeof m.level === 'number') orb.setLevel(m.level);
        if (m.bands) orb.setBands(m.bands);
      };
      ws.onclose = function () { if (!closed) setTimeout(open, wait = Math.min(wait * 2, 15000)); };
    }
    open();
    return function () { closed = true; try { ws.close(); } catch (e) {} };
  }

  root.JayOrb = { mount: mount, connectWS: connectWS, PERSONAS: PERSONAS };
})(typeof window !== 'undefined' ? window : this);
