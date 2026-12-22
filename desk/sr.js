// Support & resistance engine for UBR Desk.
//   1. Price action & swing clustering : confirmed swing highs/lows (this timeframe + the next one up) grouped into zones
//   2. Zone & structure mapping        : HH/HL/LH/LL, BOS / CHoCH, unbroken demand & supply zones
//   3. Dynamic & flow overlays         : volume profile (POC, value area), VWAP anchored to the major swing low / high
//   4. Plan                            : higher timeframe first -> wait for confirmation at the edge -> risk to invalidation
// Pure functions on bars [{time, open, high, low, close, volume}]. A swing counts only after `k` later bars have closed.
const SR = (() => {
  const K = {'1h': 5, '4h': 4, '1D': 5, '1W': 3, '1M': 2};
  const LOOK = {'1h': 500, '4h': 400, '1D': 500, '1W': 260, '1M': 120};
  const HTF = {'1h': '1D', '4h': '1D', '1D': '1W', '1W': '1M', '1M': null};        // zones are merged with this one
  const TOP = {'1h': ['1W', '1D'], '4h': ['1W', '1D'], '1D': ['1M', '1W'], '1W': ['1M'], '1M': []}; // trend, highest first
  const sec = t => typeof t === 'number' ? t : Date.parse(t + 'T00:00:00Z') / 1000;
  const closed = b => b.forming ? b.slice(0, -1) : b;

  function atrArr(b, n = 14) {
    const o = Array(b.length).fill(null); let e = null, s = 0;
    for (let i = 0; i < b.length; i++) {
      const p = i ? b[i - 1].close : b[i].open, tr = Math.max(b[i].high, p) - Math.min(b[i].low, p);
      if (i < n) { s += tr; if (i === n - 1) e = s / n; } else e = (e * (n - 1) + tr) / n;
      o[i] = e;
    }
    return o;
  }

  function pivots(b, k) {
    const out = [];
    for (let i = k; i < b.length - k; i++) {
      let hi = true, lo = true;
      for (let j = i - k; j <= i + k; j++) {
        if (j === i) continue;
        if (b[j].high > b[i].high || (j < i && b[j].high === b[i].high)) hi = false;
        if (b[j].low < b[i].low || (j < i && b[j].low === b[i].low)) lo = false;
      }
      if (hi) out.push({i, t: b[i].time, p: b[i].high, d: 1});
      if (lo) out.push({i, t: b[i].time, p: b[i].low, d: -1});
    }
    return out;
  }

  // HH / HL / LH / LL, breaks of structure and the trend they leave behind
  function structure(b, k) {
    const pv = pivots(b, k), sw = [];
    for (const x of pv) {                                  // alternate highs and lows, keeping the more extreme one
      const l = sw[sw.length - 1];
      if (l && l.d === x.d) { if ((x.p - l.p) * x.d > 0) sw[sw.length - 1] = {...x}; } else sw.push({...x});
    }
    sw.forEach((x, n) => { const q = sw[n - 2]; if (q) x.lab = x.d === 1 ? (x.p > q.p ? 'HH' : 'LH') : (x.p > q.p ? 'HL' : 'LL'); });
    const ev = []; let H = null, L = null, trend = 0, n = 0;
    for (let i = 0; i < b.length; i++) {
      while (n < pv.length && pv[n].i + k <= i) { if (pv[n].d === 1) H = pv[n]; else L = pv[n]; n++; }
      if (H && b[i].close > H.p) { ev.push({i, from: H.i, p: H.p, d: 1, lab: trend === -1 ? 'CHoCH' : 'BOS'}); trend = 1; H = null; }
      if (L && b[i].close < L.p) { ev.push({i, from: L.i, p: L.p, d: -1, lab: trend === 1 ? 'CHoCH' : 'BOS'}); trend = -1; L = null; }
    }
    const lh = [...sw].reverse().find(x => x.d === 1 && x.lab), ll = [...sw].reverse().find(x => x.d === -1 && x.lab);
    const bias = trend === 1 && ll && ll.lab === 'HL' ? 'up' : trend === -1 && lh && lh.lab === 'LH' ? 'down' : 'range';
    return {pv, sw, ev, bias, last: [lh && lh.lab, ll && ll.lab].filter(Boolean).join(' + ')};
  }

  // group swing prices that sit close together; a zone needs repeated touches or a higher-timeframe swing
  function zones(b, tf, hb, opt) {
    const n = b.length, A = atrArr(b)[n - 1], px = b[n - 1].close, look = LOOK[tf], start = Math.max(0, n - look);
    if (!A) return [];
    const pts = pivots(b, K[tf]).filter(x => x.i >= start).map(x => ({p: x.p, d: x.d, i: x.i, w: 1}));
    if (hb && HTF[tf]) {
      const T = b.map(x => sec(x.time)), t0 = T[start];
      for (const x of pivots(closed(hb), K[HTF[tf]])) {
        const s = sec(x.t); if (s < t0) continue;
        let i = T.findIndex(v => v >= s); if (i < 0) i = n - 1;
        pts.push({p: x.p, d: x.d, i, w: 2, h: true});
      }
    }
    pts.sort((a, c) => a.p - c.p);
    const gap = 0.5 * A, wide = 1.3 * A, g = [];
    for (const x of pts) {
      const z = g[g.length - 1];
      if (z && x.p - z[z.length - 1].p <= gap && x.p - z[0].p <= wide) z.push(x); else g.push([x]);
    }
    let Z = g.map(q => {
      let lo = q[0].p, hi = q[q.length - 1].p; const pad = Math.max(0, 0.3 * A - (hi - lo)) / 2; lo -= pad; hi += pad;
      const own = q.filter(x => !x.h), htf = q.some(x => x.h);
      // the same swing seen on both timeframes is one touch
      const touches = new Set(own.map(x => x.i)); q.filter(x => x.h).forEach(x => { if (!own.some(o => Math.abs(o.i - x.i) <= 8)) touches.add(x.i); });
      const score = q.reduce((s, x) => s + x.w * Math.exp(-(n - 1 - x.i) / (look / 2)), 0) + 0.4 * touches.size;
      const hiN = q.filter(x => x.d === 1).length, loN = q.length - hiN;
      return {lo, hi, mid: (lo + hi) / 2, n: touches.size, htf, score, from: Math.min(...q.map(x => x.i)), hiN, loN};
    }).filter(z => z.n >= opt.touches || z.htf);
    Z.forEach(z => {
      z.side = px > z.hi ? 'S' : px < z.lo ? 'R' : 'IN';
      z.flip = (z.side === 'S' && z.hiN > z.loN) || (z.side === 'R' && z.loN > z.hiN);
      z.dist = z.side === 'S' ? px - z.hi : z.side === 'R' ? z.lo - px : 0;
      z.stars = z.score >= 5 ? 3 : z.score >= 2.5 ? 2 : 1;
    });
    const pick = s => {                                    // always the nearest one, then the strongest nearby
      const q = Z.filter(z => z.side === s).sort((a, c) => a.dist - c.dist); if (!q.length) return [];
      const rest = q.slice(1).filter(z => z.dist < 0.4 * px).sort((a, c) => c.score / (1 + c.dist / (10 * A)) - a.score / (1 + a.dist / (10 * A)));
      return [q[0], ...rest.slice(0, opt.show - 1)];
    };
    return [...pick('R'), ...Z.filter(z => z.side === 'IN'), ...pick('S')].sort((a, c) => c.mid - a.mid);
  }

  // demand / supply: the last opposite candle before a strong move that broke structure, while no close has gone through it
  function orderZones(b, st, show = 2) {
    const A = atrArr(b), n = b.length, px = b[n - 1].close, out = [];
    for (const e of st.ev) {
      if (n - e.i > 400) continue;
      let o = -1;
      for (let j = e.i - 1; j >= Math.max(0, e.from, e.i - 40); j--) if (e.d === 1 ? b[j].close < b[j].open : b[j].close > b[j].open) {
        if (Math.abs(b[e.i].close - b[j].close) >= 1.5 * (A[j] || Infinity)) { o = j; break; }
      }
      if (o < 0) continue;
      const lo = b[o].low, hi = b[o].high;
      let ok = true; for (let j = o + 1; j < n; j++) if (e.d === 1 ? b[j].close < lo : b[j].close > hi) { ok = false; break; }
      if (ok && !out.some(z => z.i === o)) out.push({i: o, lo, hi, d: e.d, dist: e.d === 1 ? px - hi : lo - px});
    }
    const near = d => out.filter(z => z.d === d).sort((a, c) => Math.abs(a.dist) - Math.abs(c.dist)).slice(0, show);
    return [...near(1), ...near(-1)];
  }

  // volume by price, each bar's volume spread over its range (an estimate: Yahoo has no tick data)
  function profile(b, len, bins = 60) {
    const q = b.slice(-len), lo = Math.min(...q.map(x => x.low)), hi = Math.max(...q.map(x => x.high)), h = (hi - lo) / bins;
    const v = Array(bins).fill(0); let tot = 0;
    if (!(h > 0)) return null;
    for (const x of q) {
      const a = Math.min(bins - 1, Math.floor((x.low - lo) / h)), z = Math.min(bins - 1, Math.floor((x.high - lo) / h));
      for (let j = a; j <= z; j++) v[j] += x.volume / (z - a + 1); tot += x.volume;
    }
    if (!tot) return null;
    const poc = v.indexOf(Math.max(...v)); let a = poc, z = poc, s = v[poc];
    while (s < 0.7 * tot && (a > 0 || z < bins - 1)) { const d = a > 0 ? v[a - 1] : -1, u = z < bins - 1 ? v[z + 1] : -1; if (u >= d) s += v[++z]; else s += v[--a]; }
    return {lo, h, v, max: v[poc], poc: lo + (poc + 0.5) * h, val: lo + a * h, vah: lo + (z + 1) * h, a, z};
  }

  function avwap(b, i0) {
    let pv = 0, vv = 0;
    return b.map((x, i) => { if (i < i0) return null; pv += (x.high + x.low + x.close) / 3 * x.volume; vv += x.volume; return vv ? pv / vv : null; });
  }
  function anchors(b, len) {
    const s = Math.max(0, b.length - len); let l = s, h = s;
    for (let i = s; i < b.length; i++) { if (b[i].low < b[l].low) l = i; if (b[i].high > b[h].high) h = i; }
    return {low: l, high: h};
  }

  // the three rules, judged on closed bars only
  function plan(b, Z, tops) {
    const c = closed(b), n = c.length - 1, A = atrArr(c)[n], px = b[b.length - 1].close, last = c[n].close;
    const htf = tops.filter(x => x.b.length > 20).map(x => ({tf: x.tf, ...structure(closed(x.b), K[x.tf])}));
    const against = htf.length > 0 && htf[htf.length - 1].bias === 'down', mixed = !against && htf.some(x => x.bias !== 'up');
    const broken = Z.find(z => last < z.lo && [1, 2, 3].some(k => c[n - k] && c[n - k].close >= z.lo));
    // hardly moves (penny / untraded stock): zones and risk would be meaningless
    if (A / px < 0.004) return {htf, against, mixed, A, px, last, forming: !!b.forming, state: 'thin'};
    const sup = Z.filter(z => last >= z.lo).sort((a, d) => d.hi - a.hi)[0], res = {htf, against, mixed, broken, A, px, last, forming: !!b.forming};
    if (!sup) return {...res, state: broken ? 'broken' : 'none'};
    let touch = -1; for (let j = n; j > Math.max(0, n - 5); j--) if (c[j].low <= sup.hi + 0.1 * A) { touch = j; break; }
    let ok = -1;
    if (touch >= 0) for (let j = n; j >= Math.max(1, touch, n - 2); j--) {
      const x = c[j], y = c[j - 1], r = x.high - x.low || 1e-9;
      const reject = (x.close - x.low) / r >= 0.6 && x.close > y.close, engulf = x.close > x.open && y.close < y.open && x.close >= y.open && x.open <= y.close;
      if (x.close > sup.hi && x.close > x.open && (reject || engulf)) { ok = j; break; }
    }
    const back = last > sup.hi, avg = k => { let s = 0, m = 0; for (let j = Math.max(0, k - 20); j < k; j++) { s += c[j].volume; m++; } return m ? s / m : 0; };
    const vj = ok >= 0 ? ok : n, volx = avg(vj) ? c[vj].volume / avg(vj) : null, confirmed = touch >= 0 && ok >= 0 && back;
    const inval = sup.lo - 0.25 * A, late = confirmed && px - sup.hi > 1.5 * A;
    const entry = confirmed ? px : sup.hi, risk = entry - inval;
    const over = Z.filter(z => z.lo > entry + 0.25 * A).sort((a, d) => a.lo - d.lo);
    const t1 = over.length ? over[0].lo : entry + 2 * risk, rr = (t1 - entry) / risk;
    const state = px < inval ? 'failing' : against ? 'against' : broken ? 'broken' : late ? 'late' : confirmed ? (rr < 1.5 ? 'poor' : 'confirmed') : touch >= 0 ? 'edge' : 'mid';
    return {...res, state, sup, touched: touch >= 0, candle: ok >= 0, back, volx, confirmed, entry, inval, risk, t1, t2: over[1] ? over[1].lo : null, open: !over.length, rr};
  }

  // ---- drawing (Lightweight Charts series primitive): sits behind the candles, does not change the price scale
  class Layer {
    constructor(b, d) { this.b = b; this.d = d; }
    attached({chart, series}) { this.c = chart; this.s = series; }
    updateAllViews() {}
    paneViews() { return [{zOrder: () => 'bottom', renderer: () => ({draw: t => t.useMediaCoordinateSpace(s => this.back(s.context, s.mediaSize))})},
                          {zOrder: () => 'top', renderer: () => ({draw: t => t.useMediaCoordinateSpace(s => this.front(s.context, s.mediaSize))})}]; }
    x(i) { return this.c.timeScale().logicalToCoordinate(i); }
    y(p) { return this.s.priceToCoordinate(p); }
    simple(g, m, top) {                                   // soft bands beside the latest bars, one short label each
      const x = Math.max(0, this.x(Math.max(0, this.b.length - 70)) ?? 0), f = v => v.toLocaleString('en-IN', {maximumFractionDigits: v < 100 ? 1 : 0});
      const tags = [], NAME = {S: 'Support', R: 'Resistance', IN: 'In this zone', X: 'Wrong below'}, COL = {S: '#4fd1b5', R: '#ff7a86', IN: '#f7a21b', X: '#f23645'};
      this.d.simple.forEach(z => {
        const y1 = this.y(z.hi), y2 = this.y(z.lo); if (y1 == null || y2 == null || y2 < 0 || y1 > m.height) return;
        if (!top) { if (z.side === 'X') return; const c = z.side === 'S' ? '8,153,129' : z.side === 'R' ? '242,54,69' : '247,162,27'; g.fillStyle = `rgba(${c},.16)`; g.fillRect(x, y1, m.width - x, Math.max(3, y2 - y1)); return; }
        tags.push({y: (y1 + y2) / 2, t: `${NAME[z.side]} ${f(z.lo)}${z.hi > z.lo ? '–' + f(z.hi) : ''}`, c: COL[z.side]});
      });
      if (!top || !tags.length) return;
      tags.sort((a, b) => a.y - b.y);                      // top to bottom, at least 15px apart, inside the pane
      tags.forEach((a, k) => { a.y = Math.max(a.y, k ? tags[k - 1].y + 15 : 9); });
      for (let k = tags.length - 1; k >= 0; k--) tags[k].y = Math.min(tags[k].y, k === tags.length - 1 ? m.height - 9 : tags[k + 1].y - 15);
      g.font = "600 11px 'Trebuchet MS',sans-serif"; g.textBaseline = 'middle'; g.textAlign = 'right';
      tags.forEach(a => { const w = g.measureText(a.t).width; g.fillStyle = 'rgba(19,23,34,.7)'; g.fillRect(m.width - w - 12, a.y - 7, w + 8, 14); g.fillStyle = a.c; g.fillText(a.t, m.width - 8, a.y); });
    }
    back(g, m) {
      if (this.d.simple) return this.simple(g, m, false);
      const {zones: Z = [], order = [], prof} = this.d;
      const box = (i, lo, hi, fill, line, dash) => {
        const y1 = this.y(hi), y2 = this.y(lo), x = Math.max(0, this.x(i) ?? 0); if (y1 == null || y2 == null || y2 < 0 || y1 > m.height) return;
        g.fillStyle = fill; g.fillRect(x, y1, m.width - x, Math.max(2, y2 - y1));
        g.strokeStyle = line; g.lineWidth = 1; g.setLineDash(dash || []); g.strokeRect(x + .5, y1 + .5, m.width - x, Math.max(2, y2 - y1)); g.setLineDash([]);
      };
      if (prof) prof.v.forEach((v, j) => {
        const y1 = this.y(prof.lo + (j + 1) * prof.h), y2 = this.y(prof.lo + j * prof.h); if (y1 == null) return;
        g.fillStyle = j >= prof.a && j <= prof.z ? 'rgba(255,193,7,.16)' : 'rgba(120,123,134,.13)'; g.fillRect(0, y1 + .5, v / prof.max * m.width * .13, Math.max(1, y2 - y1 - 1));
      });
      order.forEach(z => box(z.i, z.lo, z.hi, z.d === 1 ? 'rgba(38,198,218,.07)' : 'rgba(224,64,251,.07)', z.d === 1 ? 'rgba(38,198,218,.45)' : 'rgba(224,64,251,.45)', [3, 3]));
      Z.forEach(z => { const c = z.side === 'S' ? '8,153,129' : z.side === 'R' ? '242,54,69' : '247,162,27'; box(z.from, z.lo, z.hi, `rgba(${c},${.09 + .05 * z.stars})`, `rgba(${c},.55)`); });
    }
    front(g, m) {
      if (this.d.simple) return this.simple(g, m, true);
      const {zones: Z = [], order = [], st} = this.d; g.font = "600 11px 'Trebuchet MS',sans-serif"; g.textBaseline = 'middle';
      const used = [], tag = (txt, y, col) => {
        if (y == null || y < 8 || y > m.height - 8 || used.some(u => Math.abs(u - y) < 13)) return; used.push(y);
        const w = g.measureText(txt).width; g.fillStyle = 'rgba(19,23,34,.78)'; g.fillRect(m.width - w - 88, y - 7, w + 8, 14); g.fillStyle = col; g.textAlign = 'right'; g.fillText(txt, m.width - 84, y);   // leaves room for price-line titles
      };
      Z.forEach(z => tag(`${z.side === 'S' ? 'Support' : z.side === 'R' ? 'Resistance' : 'Testing zone'} ${'★'.repeat(z.stars)} ${z.n} touch${z.n > 1 ? 'es' : ''}${z.htf ? ' · higher TF' : ''}${z.flip ? ' · flipped' : ''}`,
        this.y(z.mid), z.side === 'S' ? '#4fd1b5' : z.side === 'R' ? '#ff7a86' : '#f7a21b'));
      order.forEach(z => tag(z.d === 1 ? 'Demand' : 'Supply', this.y((z.lo + z.hi) / 2), z.d === 1 ? '#26c6da' : '#e57df5'));
      if (!st) return;
      g.textAlign = 'center'; let px = -99;
      st.sw.slice(-30).forEach(w => {
        if (!w.lab) return; const x = this.x(w.i), y = this.y(w.p); if (x == null || y == null || x < 0 || x > m.width || x - px < 16) return; px = x;
        g.fillStyle = w.lab[0] === 'H' ? '#4fd1b5' : '#ff7a86'; g.fillText(w.lab, x, y + (w.d === 1 ? -11 : 12));
      });
      st.ev.slice(-7).forEach(e => {
        const x1 = this.x(e.from), x2 = this.x(e.i), y = this.y(e.p); if (x1 == null || x2 == null || y == null || x2 < 0 || x1 > m.width) return;
        const c = e.d === 1 ? '#089981' : '#f23645'; g.strokeStyle = c; g.setLineDash([4, 3]); g.beginPath(); g.moveTo(x1, y); g.lineTo(x2, y); g.stroke(); g.setLineDash([]);
        if (x2 - x1 > 34) { g.fillStyle = c; g.fillText(e.lab, (x1 + x2) / 2, y + (e.d === 1 ? -7 : 8)); }
      });
    }
  }
  return {K, HTF, TOP, closed, atrArr, pivots, structure, zones, orderZones, profile, avwap, anchors, plan, Layer};
})();
