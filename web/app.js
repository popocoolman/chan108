(function () {
  'use strict';

  const COLORS = {
    up: '#ef4444',        // 阳线：红（通达信风格：阳线空心红框）
    down: '#22d3ee',      // 阴线：青（通达信风格：阴线实体青色）
    bi: '#60a5fa',
    seg: '#f59e0b',
    zsBi: '#a855f7',
    zsSeg: '#22d3ee',
    fxTop: '#fb7185',
    fxBottom: '#34d399',
    buy: '#f43f5e',
    sell: '#22c55e',
    dif: '#eab308',
    dea: '#38bdf8',
    grid: 'rgba(148,163,184,0.10)',
    axis: '#64748b',
    text: '#cbd5e1',
    muted: '#94a3b8',
    tl: 'rgba(148,163,184,0.75)',
    highlight: 'rgba(34,197,94,0.12)',
    highlightBorder: 'rgba(74,222,128,0.55)',
  };

  const FONT = '11px -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif';
  const FONT_BOLD = 'bold 11px -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif';
  const FONT_SMALL = '10px -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif';

  const els = {
    symbolInput: document.getElementById('symbolInput'),
    freqSelect: document.getElementById('freqSelect'),
    childFreqSelect: document.getElementById('childFreqSelect'),
    lastSelect: document.getElementById('lastSelect'),
    loadBtn: document.getElementById('loadBtn'),
    resetBtn: document.getElementById('resetBtn'),
    autoRefreshChip: document.getElementById('autoRefreshChip'),
    quickSymbols: document.getElementById('quickSymbols'),
    symbolList: document.getElementById('symbolList'),
    tParentChild: document.getElementById('tParentChild'),
    tFx: document.getElementById('tFx'),
    tBi: document.getElementById('tBi'),
    tSeg: document.getElementById('tSeg'),
    tZs: document.getElementById('tZs'),
    tBsp: document.getElementById('tBsp'),
    tTl: document.getElementById('tTl'),
    tVol: document.getElementById('tVol'),
    tMacd: document.getElementById('tMacd'),
    chartMeta: document.getElementById('chartMeta'),
    container: document.getElementById('chartContainer'),
    parentPane: document.getElementById('parentPane'),
    childPane: document.getElementById('childPane'),
    parentCaption: document.getElementById('parentCaption'),
    childCaption: document.getElementById('childCaption'),
    chartCanvas: document.getElementById('chartCanvas'),
    childCanvas: document.getElementById('childCanvas'),
    legend: document.getElementById('chartLegend'),
    childLegend: document.getElementById('childLegend'),
    tooltip: document.getElementById('chartTooltip'),
    childTooltip: document.getElementById('childTooltip'),
    loadingMask: document.getElementById('loadingMask'),
    errorBox: document.getElementById('errorBox'),
    reportSummary: document.getElementById('reportSummary'),
    scoreBars: document.getElementById('scoreBars'),
    counts: document.getElementById('counts'),
    pcCard: document.getElementById('pcCard'),
    parentChildInfo: document.getElementById('parentChildInfo'),
    pcBspSelect: document.getElementById('pcBspSelect'),
    liCard: document.getElementById('liCard'),
    levelInfluenceInfo: document.getElementById('levelInfluenceInfo'),
    recursiveCard: document.getElementById('recursiveCard'),
    recursiveInfo: document.getElementById('recursiveInfo'),
    assocCard: document.getElementById('assocCard'),
    assocInfo: document.getElementById('assocInfo'),
    strictCard: document.getElementById('strictCard'),
    strictInfo: document.getElementById('strictInfo'),
    structureInfo: document.getElementById('structureInfo'),
    lessonCard: document.getElementById('lessonCard'),
    lessonRulesInfo: document.getElementById('lessonRulesInfo'),
    signalList: document.getElementById('signalList'),
    boundaryList: document.getElementById('boundaryList'),
    // 日线交易决策面板（trade_view 轻量路径）
    tradeViewPanel: document.getElementById('tradeViewPanel'),
    tvSymbol: document.getElementById('tvSymbol'),
    tvAsOf: document.getElementById('tvAsOf'),
    tvPhase: document.getElementById('tvPhase'),
    tvHeadline: document.getElementById('tvHeadline'),
    tvVerdictEmpty: document.getElementById('tvVerdictEmpty'),
    tvVerdictHold: document.getElementById('tvVerdictHold'),
    tvEmptyBadge: document.getElementById('tvEmptyBadge'),
    tvEmptySub: document.getElementById('tvEmptySub'),
    tvEmptyPlan: document.getElementById('tvEmptyPlan'),
    tvEmptyStats: document.getElementById('tvEmptyStats'),
    tvHoldBadge: document.getElementById('tvHoldBadge'),
    tvHoldSub: document.getElementById('tvHoldSub'),
    tvToggle: document.getElementById('tvToggle'),
    tvBody: document.getElementById('tvBody'),
    tvNotice: document.getElementById('tvNotice'),
    tvGrid: document.getElementById('tvGrid'),
    tvColStructure: document.getElementById('tvColStructure'),
    tvColEmpty: document.getElementById('tvColEmpty'),
    tvColHold: document.getElementById('tvColHold'),
    tvColJoint: document.getElementById('tvColJoint'),
    tvExtra: document.getElementById('tvExtra'),
    tvExtraBody: document.getElementById('tvExtraBody'),
  };

  const FREQ_SECONDS = {
    '1m': 60, '5m': 300, '15m': 900, '30m': 1800, '60m': 3600,
    '1d': 86400, '1w': 604800, '1M': 2592000,
  };
  const FREQ_LABELS = {
    '1m': '1分钟', '5m': '5分钟', '15m': '15分钟', '30m': '30分钟',
    '60m': '60分钟', '1d': '日线', '1w': '周线', '1M': '月线',
  };

  const state = {
    mode: 'single',
    data: null,
    pcData: null,
    selectedBspIndex: 0,
    loading: false,
    pendingReload: false,
    childMap: {
      '1d': '60m', '1w': '1d', '1M': '1w',
      '60m': '30m', '30m': '15m', '15m': '5m', '5m': '1m',
    },
    pcFallbackMsg: '',
    tradeView: null,
    tradeMeta: null,
    tradeFallbackMsg: '',
    // 最近一次成功加载的视图参数（自动刷新只刷新已加载的视图，不跟随未点「加载」的控件改动）
    loaded: null,
    // 交易时段自动刷新（/api/session 判定交易中 → 每 60 秒 refresh=1 重取 K 线并重算缠论）
    auto: {
      enabled: true,
      timer: null,
      session: null,
      sessionAt: 0,
      lastRefreshAt: 0,
      lastAsOf: '',
      staleCount: 0,
      inflight: false,
      lastError: '',
    },
  };

  // ---------- helpers ----------
  const fmt = (v, d = 2) => (v === null || v === undefined || Number.isNaN(Number(v)) ? '-' : Number(v).toFixed(d));
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const pct = (v) => (v === null || v === undefined ? '-' : `${v > 0 ? '+' : ''}${Number(v).toFixed(2)}%`);
  const dirZh = (d) => (d === 'up' ? '向上' : d === 'down' ? '向下' : d || '-');

  function biasClass(bias) {
    if (bias === 'bullish' || bias === 'cautious_bullish') return 'bullish';
    if (bias === 'bearish' || bias === 'cautious_bearish') return 'bearish';
    return 'neutral';
  }
  function directionClass(d) {
    if (d === 'bullish') return 'bullish';
    if (d === 'bearish') return 'bearish';
    if (d === 'warning') return 'warning';
    return 'neutral';
  }
  function directionZh(d) {
    return { bullish: '偏多', bearish: '偏空', warning: '警示', neutral: '中性' }[d] || d || '-';
  }
  function bspExtra(b) {
    const f = (b && b.features) || {};
    const parts = [];
    if (b && b.kind) parts.push(b.kind);
    if (f.macd_zero_pullback !== undefined) {
      parts.push(Number(f.macd_zero_pullback) >= 1 ? '黄白线回拉0轴' : '未回拉0轴');
    }
    if (b && b.strict_tag) parts.push(b.strict_tag);
    else if (b && b.loose_tag) parts.push(b.loose_tag);
    return parts.length ? '·' + parts.join('·') : '';
  }
  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  function niceStep(raw) {
    const steps = [1, 2, 3, 5, 10, 15, 20, 30, 50, 60, 100, 150, 200, 300, 500, 1000];
    for (const s of steps) if (s >= raw) return s;
    return steps[steps.length - 1];
  }

  // 将时间区间映射到K线下标（日线按日期，分钟按完整时间）
  function timeIndexRange(bars, sDt, eDt) {
    if (!bars || !bars.length) return [0, 0];
    const daily = String(sDt).length <= 10;
    const key = (b) => (daily ? b.dt.slice(0, 10) : b.dt);
    const s = daily ? String(sDt).slice(0, 10) : String(sDt);
    const e = daily ? String(eDt).slice(0, 10) : String(eDt);
    let i0 = bars.findIndex((b) => key(b) >= s);
    let i1 = -1;
    for (let i = bars.length - 1; i >= 0; i -= 1) {
      if (key(bars[i]) <= e) {
        i1 = i;
        break;
      }
    }
    if (i0 < 0) i0 = 0;
    if (i1 < 0) i1 = bars.length - 1;
    if (i1 < i0) i1 = i0;
    return [i0, i1];
  }

  function getFlags() {
    return {
      fx: els.tFx.checked,
      bi: els.tBi.checked,
      seg: els.tSeg.checked,
      zs: els.tZs.checked,
      bsp: els.tBsp.checked,
      tl: els.tTl.checked,
      vol: els.tVol.checked,
      macd: els.tMacd.checked,
    };
  }

  function syncChildOptions() {
    const parent = els.freqSelect.value;
    const pSec = FREQ_SECONDS[parent] || 0;
    const candidates = ['1m', '5m', '15m', '30m', '60m', '1d', '1w'].filter((f) => FREQ_SECONDS[f] < pSec);
    const prev = els.childFreqSelect.value;
    els.childFreqSelect.innerHTML = candidates
      .map((f) => `<option value="${f}">${FREQ_LABELS[f] || f}</option>`)
      .join('');
    let want = state.childMap[parent];
    if (!want || !candidates.includes(want)) want = candidates[candidates.length - 1];
    if (prev && candidates.includes(prev)) want = prev;
    if (want) els.childFreqSelect.value = want;
    els.childFreqSelect.disabled = !candidates.length;
    const def = state.childMap[parent];
    els.childFreqSelect.title = def && want && want !== def
      ? `显式次级别：${want}（非相邻阶梯）→ 即时递归构造 ${parent}←${want}（父级仍保留全历史），可作旧口径对照`
      : `相邻阶梯默认：${parent}←${def || want || ''}`;
  }

  // =====================================================================
  // ChartView: 单个画布视图（主图 + 可选成交量/MACD；支持父级/次级两套）
  // =====================================================================
  class ChartView {
    constructor({ canvas, tooltip, getFlags, onSelectBsp }) {
      this.canvas = canvas;
      this.tooltip = tooltip;
      this.getFlags = getFlags;
      this.onSelectBsp = onSelectBsp || null;
      this.data = null;
      this.compact = false;
      this.highlight = null;
      this.marker = null;
      this.geom = null;
      this.state = { viewStart: 0, viewCount: 0, drag: null, hover: { idx: null, x: null, y: null, inPlot: false }, down: null };
      this.bind();
      this.resize();
    }

    resize() {
      const pane = this.canvas.parentElement;
      const rect = pane.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      const w = Math.max(1, Math.floor(rect.width));
      const h = Math.max(1, Math.floor(rect.height));
      this.canvas.width = Math.round(w * dpr);
      this.canvas.height = Math.round(h * dpr);
      this.canvas._w = w;
      this.canvas._h = h;
      this.canvas._dpr = dpr;
    }

    setData(data, opts = {}) {
      const prevN = this.data && this.data.bars ? this.data.bars.length : 0;
      const prevStart = this.state.viewStart;
      const prevCount = this.state.viewCount;
      // 自动刷新（reset:false）时：若视图原本贴在右端（看最新K线），新增K线后保持贴右端
      const atRightEdge = prevN > 0 && prevStart + prevCount >= prevN - 1;
      this.data = data;
      this.compact = !!opts.compact;
      this.highlight = opts.highlight || null;
      this.marker = opts.marker || null;
      const n = data && data.bars ? data.bars.length : 0;
      this.initialCount = opts.initialCount || null;
      if (opts.reset !== false) {
        const wantCount = this.initialCount ? clamp(Math.min(n, Number(this.initialCount) || n), 20, Math.max(20, n)) : n;
        this.state.viewStart = Math.max(0, n - wantCount);
        this.state.viewCount = wantCount;
      } else {
        this.state.viewCount = clamp(prevCount || n, 20, Math.max(20, n));
        const shift = Math.max(0, n - prevN);
        const start = atRightEdge ? prevStart + shift : prevStart;
        this.state.viewStart = clamp(start, 0, Math.max(0, n - this.state.viewCount));
      }
      this.state.hover = { idx: null, x: null, y: null, inPlot: false };
      this.state.drag = null;
      this.hideTooltip();
      this.resize();
      this.draw();
    }

    resetView() {
      const data = this.data;
      if (!data || !data.bars) return;
      const n = data.bars.length;
      const wantCount = this.initialCount ? clamp(Math.min(n, Number(this.initialCount) || n), 20, Math.max(20, n)) : n;
      this.state.viewStart = Math.max(0, n - wantCount);
      this.state.viewCount = wantCount;
      this.draw();
    }

    zoomToTimeRange(sDt, eDt, margin = 12) {
      const data = this.data;
      if (!data || !data.bars || !data.bars.length) return;
      const n = data.bars.length;
      const [i0, i1] = timeIndexRange(data.bars, sDt, eDt);
      const span = i1 - i0 + 1 + 2 * margin;
      const count = clamp(span, Math.min(25, n), n);
      const start = clamp(i0 - margin, 0, Math.max(0, n - count));
      this.state.viewCount = count;
      this.state.viewStart = start;
      this.draw();
    }

    setHighlight(highlight) {
      this.highlight = highlight || null;
      this.draw();
    }

    setMarker(marker) {
      this.marker = marker || null;
      this.draw();
    }

    hideTooltip() {
      if (this.tooltip) this.tooltip.classList.add('hidden');
    }

    layout() {
      const W = this.canvas._w || 1;
      const H = this.canvas._h || 1;
      const flags = this.getFlags();
      const showVol = !this.compact && flags.vol;
      const showMacd = !this.compact && flags.macd;
      const left = 10;
      const right = 66;
      const top = this.compact ? 26 : 10;
      const bottom = 24;
      const gap = 10;
      const plotLeft = left;
      const plotRight = W - right;
      const plotW = Math.max(10, plotRight - plotLeft);
      const avail = Math.max(100, H - top - bottom - (showVol ? gap : 0) - (showMacd ? gap : 0));
      let mainH;
      let volH = 0;
      let macdH = 0;
      if (showVol && showMacd) {
        mainH = avail * 0.58;
        volH = avail * 0.15;
        macdH = avail * 0.27;
      } else if (showVol) {
        mainH = avail * 0.76;
        volH = avail * 0.24;
      } else if (showMacd) {
        mainH = avail * 0.74;
        macdH = avail * 0.26;
      } else {
        mainH = avail;
      }
      const mainTop = top;
      const volTop = mainTop + mainH + (showVol ? gap : 0);
      const macdTop = volTop + volH + (showMacd ? gap : 0);
      return {
        W, H, plotLeft, plotRight, plotW,
        mainTop, mainH, volTop, volH, macdTop, macdH,
        bottomY: H - bottom, showVol, showMacd, flags,
      };
    }

    draw() {
      const canvas = this.canvas;
      const ctx = canvas.getContext('2d');
      const W = canvas._w || 1;
      const H = canvas._h || 1;
      const dpr = canvas._dpr || 1;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);
      const data = this.data;
      if (!data || !data.bars || !data.bars.length) {
        this.geom = null;
        return;
      }
      const bars = data.bars;
      const n = bars.length;
      const st = this.state;
      st.viewCount = clamp(st.viewCount || n, 20, n);
      st.viewStart = clamp(st.viewStart, 0, Math.max(0, n - st.viewCount));
      const L = this.layout();
      const flags = L.flags;
      const barW = L.plotW / st.viewCount;
      const xOf = (i) => L.plotLeft + (i - st.viewStart + 0.5) * barW;
      const i0 = Math.max(0, Math.floor(st.viewStart) - 1);
      const i1 = Math.min(n - 1, Math.ceil(st.viewStart + st.viewCount) + 1);

      let pMin = Infinity;
      let pMax = -Infinity;
      for (let i = i0; i <= i1; i += 1) {
        const b = bars[i];
        if (b.l < pMin) pMin = b.l;
        if (b.h > pMax) pMax = b.h;
      }
      if (!Number.isFinite(pMin) || !Number.isFinite(pMax)) {
        pMin = 0;
        pMax = 1;
      }
      if (pMax - pMin < 1e-9) {
        pMin -= 1;
        pMax += 1;
      }
      const padP = (pMax - pMin) * 0.06;
      pMin -= padP;
      pMax += padP;
      const priceToY = (p) => L.mainTop + ((pMax - p) / (pMax - pMin)) * L.mainH;
      this.geom = { L, xOf, priceToY, barW, pMin, pMax };

      // ----- grid & axes -----
      ctx.save();
      ctx.strokeStyle = COLORS.grid;
      ctx.lineWidth = 1;
      ctx.font = FONT_SMALL;
      ctx.fillStyle = COLORS.muted;
      const hLines = 5;
      for (let k = 0; k <= hLines; k += 1) {
        const p = pMax - ((pMax - pMin) * k) / hLines;
        const y = priceToY(p);
        ctx.beginPath();
        ctx.moveTo(L.plotLeft, y);
        ctx.lineTo(L.plotRight, y);
        ctx.stroke();
        ctx.textAlign = 'left';
        ctx.fillText(fmt(p), L.plotRight + 6, y + 3.5);
      }
      const maxLabels = Math.max(3, Math.floor(L.plotW / 105));
      const step = niceStep(st.viewCount / maxLabels);
      const firstTick = Math.ceil(st.viewStart / step) * step;
      const bottomChartY = L.showMacd ? L.macdTop + L.macdH : L.showVol ? L.volTop + L.volH : L.mainTop + L.mainH;
      for (let i = firstTick; i < st.viewStart + st.viewCount; i += step) {
        if (i < 0 || i >= n) continue;
        const x = xOf(i);
        ctx.beginPath();
        ctx.moveTo(x, L.mainTop);
        ctx.lineTo(x, bottomChartY);
        ctx.stroke();
        const b = bars[i];
        const label = data.freq === '1d' || data.freq === '1w' || data.freq === '1M' ? b.dt.slice(0, 10) : b.dt.slice(5, 16);
        ctx.textAlign = 'center';
        ctx.fillText(label, x, H - 8);
      }
      ctx.restore();

      // ----- main clip -----
      ctx.save();
      ctx.beginPath();
      ctx.rect(L.plotLeft, L.mainTop, L.plotW, L.mainH);
      ctx.clip();

      // 0) 父级区间高亮（次级别对应的父级别笔/段范围，绿色底）
      let hlRange = null;
      if (this.highlight) {
        hlRange = timeIndexRange(bars, this.highlight.s_dt, this.highlight.e_dt);
        const hx1 = xOf(hlRange[0] - 0.5);
        const hx2 = xOf(hlRange[1] + 0.5);
        ctx.fillStyle = COLORS.highlight;
        ctx.fillRect(hx1, L.mainTop, Math.max(1, hx2 - hx1), L.mainH);
        ctx.strokeStyle = COLORS.highlightBorder;
        ctx.lineWidth = 1;
        ctx.setLineDash([5, 4]);
        ctx.strokeRect(hx1, L.mainTop, Math.max(1, hx2 - hx1), L.mainH);
        ctx.setLineDash([]);
      }

      if (flags.zs) this.drawPivots(ctx, data, xOf, priceToY, L, false);

      // candles（通达信风格：阳线红色空心实体、阴线青色实心实体；十字星为一条横线）
      const cw = clamp(barW * 0.68, 1, 16);
      for (let i = i0; i <= i1; i += 1) {
        const b = bars[i];
        const x = xOf(i);
        const up = b.c >= b.o;
        const color = up ? COLORS.up : COLORS.down;
        ctx.strokeStyle = color;
        ctx.lineWidth = clamp(barW * 0.12, 1, 1.4);
        const yO = priceToY(b.o);
        const yC = priceToY(b.c);
        const top = Math.min(yO, yC);
        const bottom = Math.max(yO, yC);
        const h = Math.max(1, Math.abs(yC - yO));
        // 影线只画在实体上/下两端（实体内部不画线：空心阳线中间保持空白，与通达信一致）
        const yH = priceToY(b.h);
        const yL = priceToY(b.l);
        ctx.beginPath();
        if (yH < top - 0.5) {
          ctx.moveTo(x, yH);
          ctx.lineTo(x, top);
        }
        if (yL > bottom + 0.5) {
          ctx.moveTo(x, bottom);
          ctx.lineTo(x, yL);
        }
        ctx.stroke();
        if (up && cw >= 3) {
          // 阳线空心：只描红色边框，内部不填充（背景透出，与通达信一致）
          if (h <= 1) {
            ctx.beginPath();
            ctx.moveTo(x - cw / 2, top + 0.5);
            ctx.lineTo(x + cw / 2, top + 0.5);
            ctx.stroke();
          } else {
            ctx.strokeRect(x - cw / 2 + 0.5, top + 0.5, Math.max(1, cw - 1), Math.max(1, h - 1));
          }
        } else {
          // 阴线实体（或缩放过窄时的阳线）：青色/红色实心填充
          ctx.fillStyle = color;
          ctx.fillRect(x - cw / 2, top, cw, h);
        }
      }

      if (flags.tl) this.drawTrendLines(ctx, data, xOf, priceToY, L);
      if (flags.bi) this.drawBi(ctx, data, xOf, priceToY, L);
      if (flags.seg) this.drawSeg(ctx, data, xOf, priceToY, L);
      if (flags.fx && barW >= 1.1) this.drawFx(ctx, data, xOf, priceToY, L);
      if (flags.bsp) this.drawBsp(ctx, data, xOf, priceToY, L);
      if (flags.zs) this.drawPivots(ctx, data, xOf, priceToY, L, true);

      // 高亮区间标签
      if (this.highlight && hlRange) {
        const label = this.highlight.label || '';
        if (label) {
          ctx.font = FONT_SMALL;
          const tw = ctx.measureText(label).width;
          const lx = clamp(xOf(hlRange[0]) + 4, L.plotLeft + 2, L.plotRight - tw - 4);
          const ly = L.mainTop + 14;
          ctx.fillStyle = 'rgba(8,12,20,0.78)';
          ctx.fillRect(lx - 2, ly - 10, tw + 4, 13);
          ctx.fillStyle = '#86efac';
          ctx.textAlign = 'left';
          ctx.fillText(label, lx, ly);
        }
      }

      // 次级别买卖点标记线
      if (this.marker && this.marker.dt) {
        const [mi] = timeIndexRange(bars, this.marker.dt, this.marker.dt);
        const mx = xOf(mi);
        if (mx >= L.plotLeft && mx <= L.plotRight) {
          ctx.strokeStyle = 'rgba(251,191,36,0.8)';
          ctx.lineWidth = 1;
          ctx.setLineDash([4, 4]);
          ctx.beginPath();
          ctx.moveTo(mx, L.mainTop);
          ctx.lineTo(mx, L.mainTop + L.mainH);
          ctx.stroke();
          ctx.setLineDash([]);
          if (this.marker.label) {
            ctx.font = FONT_BOLD;
            const tw = ctx.measureText(this.marker.label).width;
            const lx = clamp(mx - tw / 2, L.plotLeft + 2, L.plotRight - tw - 2);
            const ly = L.mainTop + 30;
            ctx.fillStyle = 'rgba(8,12,20,0.85)';
            ctx.fillRect(lx - 3, ly - 11, tw + 6, 14);
            ctx.fillStyle = '#fde68a';
            ctx.textAlign = 'left';
            ctx.fillText(this.marker.label, lx, ly);
          }
        }
      }

      ctx.restore();

      // ----- last price line -----
      const lastBar = bars[n - 1];
      if (n - 1 >= st.viewStart && n - 1 <= st.viewStart + st.viewCount) {
        const y = priceToY(lastBar.c);
        const up = lastBar.c >= lastBar.o;
        ctx.save();
        ctx.strokeStyle = up ? COLORS.up : COLORS.down;
        ctx.setLineDash([4, 4]);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(L.plotLeft, y);
        ctx.lineTo(L.plotRight, y);
        ctx.stroke();
        ctx.setLineDash([]);
        const txt = fmt(lastBar.c);
        ctx.font = FONT_BOLD;
        const tw = ctx.measureText(txt).width + 8;
        ctx.fillStyle = up ? COLORS.up : COLORS.down;
        ctx.fillRect(L.plotRight + 2, y - 8, tw, 16);
        ctx.fillStyle = up ? '#fff' : '#06232b';
        ctx.textAlign = 'left';
        ctx.fillText(txt, L.plotRight + 6, y + 4);
        ctx.restore();
      }

      // ----- volume -----
      if (L.showVol) {
        let vMax = 0;
        for (let i = i0; i <= i1; i += 1) vMax = Math.max(vMax, bars[i].v);
        if (vMax <= 0) vMax = 1;
        ctx.save();
        ctx.strokeStyle = 'rgba(148,163,184,0.12)';
        ctx.beginPath();
        ctx.moveTo(L.plotLeft, L.volTop);
        ctx.lineTo(L.plotRight, L.volTop);
        ctx.stroke();
        for (let i = i0; i <= i1; i += 1) {
          const b = bars[i];
          const x = xOf(i);
          const vh = (b.v / vMax) * (L.volH - 2);
          const up = b.c >= b.o;
          ctx.fillStyle = up ? 'rgba(239,68,68,0.68)' : 'rgba(34,211,238,0.68)';
          ctx.fillRect(x - cw / 2, L.volTop + L.volH - vh, cw, vh);
        }
        ctx.fillStyle = COLORS.muted;
        ctx.font = FONT_SMALL;
        ctx.textAlign = 'left';
        ctx.fillText('VOL', L.plotLeft + 4, L.volTop + 11);
        ctx.fillText(fmt(vMax, 0), L.plotRight + 6, L.volTop + 10);
        ctx.restore();
      }

      // ----- MACD -----
      if (L.showMacd) {
        let maxAbs = 0;
        for (let i = i0; i <= i1; i += 1) {
          const b = bars[i];
          maxAbs = Math.max(maxAbs, Math.abs(b.dif), Math.abs(b.dea), Math.abs(b.macd));
        }
        if (maxAbs <= 0) maxAbs = 1;
        const zeroY = L.macdTop + L.macdH / 2;
        const scale = (L.macdH / 2 - 4) / maxAbs;
        ctx.save();
        ctx.strokeStyle = 'rgba(148,163,184,0.22)';
        ctx.beginPath();
        ctx.moveTo(L.plotLeft, zeroY);
        ctx.lineTo(L.plotRight, zeroY);
        ctx.stroke();
        for (let i = i0; i <= i1; i += 1) {
          const b = bars[i];
          const x = xOf(i);
          const y = zeroY - b.macd * scale;
          ctx.fillStyle = b.macd >= 0 ? 'rgba(239,68,68,0.80)' : 'rgba(34,211,238,0.80)';
          const h = Math.max(1, Math.abs(y - zeroY));
          ctx.fillRect(x - cw * 0.35, Math.min(y, zeroY), Math.max(1, cw * 0.7), h);
        }
        const drawLine = (key, color) => {
          ctx.strokeStyle = color;
          ctx.lineWidth = 1.2;
          ctx.beginPath();
          let started = false;
          for (let i = Math.max(0, i0); i <= i1; i += 1) {
            const x = xOf(i);
            const y = zeroY - bars[i][key] * scale;
            if (!started) {
              ctx.moveTo(x, y);
              started = true;
            } else {
              ctx.lineTo(x, y);
            }
          }
          ctx.stroke();
        };
        drawLine('dif', COLORS.dif);
        drawLine('dea', COLORS.dea);
        ctx.fillStyle = COLORS.muted;
        ctx.font = FONT_SMALL;
        ctx.textAlign = 'left';
        ctx.fillText('MACD(12,26,9)', L.plotLeft + 4, L.macdTop + 11);
        ctx.fillStyle = COLORS.dif;
        ctx.fillText('DIF', L.plotRight + 6, zeroY - 4);
        ctx.fillStyle = COLORS.dea;
        ctx.fillText('DEA', L.plotRight + 6, zeroY + 10);
        ctx.restore();
      }

      // ----- crosshair -----
      if (st.hover.inPlot && st.hover.idx !== null) {
        const hi = clamp(Math.round(st.hover.idx), 0, n - 1);
        if (hi >= st.viewStart - 0.5 && hi <= st.viewStart + st.viewCount + 0.5) {
          const x = xOf(hi);
          ctx.save();
          ctx.strokeStyle = 'rgba(226,232,240,0.35)';
          ctx.setLineDash([3, 3]);
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(x, L.mainTop);
          ctx.lineTo(x, bottomChartY);
          ctx.stroke();
          const hy = st.hover.y;
          if (hy >= L.mainTop && hy <= L.mainTop + L.mainH) {
            ctx.beginPath();
            ctx.moveTo(L.plotLeft, hy);
            ctx.lineTo(L.plotRight, hy);
            ctx.stroke();
            const p = pMax - ((hy - L.mainTop) / L.mainH) * (pMax - pMin);
            ctx.setLineDash([]);
            ctx.fillStyle = '#1e293b';
            const txt = fmt(p);
            ctx.font = FONT_SMALL;
            const tw = ctx.measureText(txt).width + 8;
            ctx.fillRect(L.plotRight + 2, hy - 8, tw, 15);
            ctx.fillStyle = '#e2e8f0';
            ctx.textAlign = 'left';
            ctx.fillText(txt, L.plotRight + 6, hy + 3.5);
          }
          ctx.restore();
        }
      }
    }

    drawPivots(ctx, data, xOf, priceToY, L, labelsOnly) {
      for (const z of data.zs || []) {
        const x1 = xOf(z.s_i);
        const x2 = xOf(z.e_i);
        if (x2 < L.plotLeft - 20 || x1 > L.plotRight + 20) continue;
        const yT = priceToY(z.zg);
        const yB = priceToY(z.zd);
        const top = Math.min(yT, yB);
        const h = Math.max(1.5, Math.abs(yB - yT));
        const isSeg = z.level === 'seg';
        if (!labelsOnly) {
          ctx.fillStyle = isSeg ? 'rgba(34,211,238,0.08)' : 'rgba(168,85,247,0.12)';
          ctx.strokeStyle = isSeg ? 'rgba(34,211,238,0.72)' : 'rgba(192,132,252,0.85)';
          ctx.lineWidth = isSeg ? 1.2 : 1.1;
          ctx.setLineDash(isSeg ? [5, 4] : []);
          ctx.fillRect(x1, top, Math.max(1, x2 - x1), h);
          ctx.strokeRect(x1, top, Math.max(1, x2 - x1), h);
          ctx.setLineDash([2, 4]);
          ctx.strokeStyle = isSeg ? 'rgba(34,211,238,0.30)' : 'rgba(192,132,252,0.30)';
          ctx.beginPath();
          ctx.moveTo(x1, priceToY(z.gg));
          ctx.lineTo(x2, priceToY(z.gg));
          ctx.stroke();
          ctx.beginPath();
          ctx.moveTo(x1, priceToY(z.dd));
          ctx.lineTo(x2, priceToY(z.dd));
          ctx.stroke();
          ctx.setLineDash([]);
        } else if (x2 - x1 > 52 && h > 8) {
          const label = `${isSeg ? 'S' : ''}#${z.idx} ZG ${fmt(z.zg)} / ZD ${fmt(z.zd)}${z.lines ? ` · ${z.lines}段` : ''}`;
          ctx.font = FONT_SMALL;
          const tw = ctx.measureText(label).width;
          const lx = Math.max(L.plotLeft + 2, Math.min(x1 + 4, L.plotRight - tw - 4));
          const ly = clamp(top - 4, L.mainTop + 11, L.mainTop + L.mainH - 4);
          ctx.fillStyle = 'rgba(8,12,20,0.72)';
          ctx.fillRect(lx - 2, ly - 10, tw + 4, 12);
          ctx.fillStyle = isSeg ? '#67e8f9' : '#d8b4fe';
          ctx.textAlign = 'left';
          ctx.fillText(label, lx, ly);
        }
      }
    }

    drawTrendLines(ctx, data, xOf, priceToY, L) {
      const drawOne = (seg, tl) => {
        if (!tl) return;
        const iA = seg.s.i;
        const iB = seg.e.i;
        const xa = xOf(iA);
        const xb = xOf(iB);
        if (Math.max(xa, xb) < L.plotLeft - 10 || Math.min(xa, xb) > L.plotRight + 10) return;
        const ya = priceToY(tl.y + tl.k * (iA - tl.x));
        const yb = priceToY(tl.y + tl.k * (iB - tl.x));
        if (![xa, xb, ya, yb].every(Number.isFinite)) return;
        ctx.save();
        ctx.strokeStyle = COLORS.tl;
        ctx.lineWidth = 1;
        ctx.setLineDash([4, 4]);
        ctx.beginPath();
        ctx.moveTo(xa, ya);
        ctx.lineTo(xb, yb);
        ctx.stroke();
        ctx.restore();
      };
      for (const seg of data.seg || []) {
        drawOne(seg, seg.tl_support);
        drawOne(seg, seg.tl_resistance);
      }
    }

    drawBi(ctx, data, xOf, priceToY, L) {
      for (const bi of data.bi || []) {
        const xa = xOf(bi.s.i);
        const xb = xOf(bi.e.i);
        if (Math.max(xa, xb) < L.plotLeft - 10 || Math.min(xa, xb) > L.plotRight + 10) continue;
        const ya = priceToY(bi.s.p);
        const yb = priceToY(bi.e.p);
        ctx.save();
        ctx.strokeStyle = COLORS.bi;
        ctx.lineWidth = 1.6;
        ctx.setLineDash(bi.sure ? [] : [5, 4]);
        ctx.beginPath();
        ctx.moveTo(xa, ya);
        ctx.lineTo(xb, yb);
        ctx.stroke();
        if (bi.sure) {
          ctx.fillStyle = COLORS.bi;
          ctx.beginPath();
          ctx.arc(xb, yb, 2, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      }
    }

    drawSeg(ctx, data, xOf, priceToY, L) {
      for (const seg of data.seg || []) {
        const xa = xOf(seg.s.i);
        const xb = xOf(seg.e.i);
        if (Math.max(xa, xb) < L.plotLeft - 10 || Math.min(xa, xb) > L.plotRight + 10) continue;
        const ya = priceToY(seg.s.p);
        const yb = priceToY(seg.e.p);
        ctx.save();
        ctx.strokeStyle = COLORS.seg;
        ctx.lineWidth = 2.4;
        ctx.setLineDash(seg.sure ? [] : [7, 5]);
        ctx.beginPath();
        ctx.moveTo(xa, ya);
        ctx.lineTo(xb, yb);
        ctx.stroke();
        ctx.fillStyle = COLORS.seg;
        ctx.beginPath();
        ctx.arc(xa, ya, 3, 0, Math.PI * 2);
        ctx.fill();
        ctx.beginPath();
        ctx.arc(xb, yb, 3, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
    }

    drawFx(ctx, data, xOf, priceToY, L) {
      const size = 3.2;
      for (const fx of data.fx || []) {
        const x = xOf(fx.i);
        if (x < L.plotLeft - 6 || x > L.plotRight + 6) continue;
        const y = priceToY(fx.p);
        const isTop = fx.mark === 'top';
        const cy = isTop ? y - 6 : y + 6;
        ctx.save();
        ctx.fillStyle = isTop ? COLORS.fxTop : COLORS.fxBottom;
        ctx.globalAlpha = 0.72;
        ctx.beginPath();
        if (isTop) {
          ctx.moveTo(x, cy + size);
          ctx.lineTo(x - size, cy - size);
          ctx.lineTo(x + size, cy - size);
        } else {
          ctx.moveTo(x, cy - size);
          ctx.lineTo(x - size, cy + size);
          ctx.lineTo(x + size, cy + size);
        }
        ctx.closePath();
        ctx.fill();
        ctx.restore();
      }
    }

    drawBsp(ctx, data, xOf, priceToY, L) {
      const groups = new Map();
      (data.bsp || []).forEach((b, idx) => {
        if (!groups.has(b.i)) groups.set(b.i, []);
        groups.get(b.i).push({ b, idx });
      });
      // 第101课：二类/类二类/关联买卖点与一类买卖点的关联虚线（B2/B2S/T3 等 rel_b1）
      const links = (data.bsp || []).filter((b) => b && b.rel_b1 && Number.isFinite(Number(b.rel_b1.i)));
      if (links.length) {
        ctx.save();
        ctx.strokeStyle = 'rgba(245,158,11,0.55)';
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        links.forEach((b) => {
          const x0 = xOf(Number(b.rel_b1.i));
          const x1 = xOf(b.i);
          if ((x0 < L.plotLeft - 40 && x1 < L.plotLeft - 40) || (x0 > L.plotRight + 40 && x1 > L.plotRight + 40)) return;
          const rp = Number(b.rel_b1.price);
          const y0 = Number.isFinite(rp) ? priceToY(rp) : priceToY(b.price);
          const y1 = priceToY(b.price) + (b.is_buy ? 13 : -13);
          ctx.beginPath();
          ctx.moveTo(x0, y0);
          ctx.lineTo(x1, y1);
          ctx.stroke();
        });
        ctx.restore();
      }
      for (const [i, list] of groups.entries()) {
        const baseX = xOf(i);
        if (baseX < L.plotLeft - 12 || baseX > L.plotRight + 12) continue;
        const m = list.length;
        list.forEach(({ b }, k) => {
          const dx = m > 1 ? (k - (m - 1) / 2) * 11 : 0;
          const x = baseX + dx;
          const y = priceToY(b.price);
          const off = 13;
          const my = b.is_buy ? y + off : y - off;
          const size = b.seg ? 5.5 : 4.8;
          ctx.save();
          ctx.globalAlpha = b.sure ? 1 : 0.62;
          ctx.fillStyle = b.is_buy ? COLORS.buy : COLORS.sell;
          ctx.beginPath();
          if (b.is_buy) {
            ctx.moveTo(x, my - size);
            ctx.lineTo(x - size, my + size);
            ctx.lineTo(x + size, my + size);
          } else {
            ctx.moveTo(x, my + size);
            ctx.lineTo(x - size, my - size);
            ctx.lineTo(x + size, my - size);
          }
          ctx.closePath();
          ctx.fill();
          if (b.seg) {
            ctx.strokeStyle = '#fde68a';
            ctx.lineWidth = 1.1;
            ctx.beginPath();
            ctx.arc(x, my, size + 3, 0, Math.PI * 2);
            ctx.stroke();
          }
          ctx.globalAlpha = 1;
          // 标签防裁剪：贴近绘图区左右边缘时改为右/左对齐，避免文字被边界截断
          const drawBspText = (text, tx, ty, color, font) => {
            ctx.font = font;
            const w = ctx.measureText(text).width;
            let ax = tx;
            ctx.textAlign = 'center';
            if (w >= L.plotRight - L.plotLeft - 8) {
              ctx.textAlign = 'left';
              ax = L.plotLeft + 4;
            } else if (tx + w / 2 > L.plotRight - 4) {
              ctx.textAlign = 'right';
              ax = Math.min(L.plotRight - 4, tx + w / 2);
            } else if (tx - w / 2 < L.plotLeft + 4) {
              ctx.textAlign = 'left';
              ax = Math.max(L.plotLeft + 4, tx - w / 2);
            }
            ctx.lineWidth = 3;
            ctx.strokeStyle = 'rgba(6,10,18,0.92)';
            ctx.strokeText(text, ax, ty);
            ctx.fillStyle = color;
            ctx.fillText(text, ax, ty);
          };
          const label = b.label;
          const ly = b.is_buy ? my + size + 12 : my - size - 5;
          drawBspText(label, x, ly, b.is_buy ? '#fecdd3' : '#bbf7d0', FONT_BOLD);
          // 第101课：严格/宽松口径第二行标注（B1 本身不标，避免图上噪音）
          let sub = '';
          if (b.rel_b1 && b.rel_b1.label) sub = `↳ ${b.strict_tag || '关联' + b.rel_b1.label}`;
          else if (b.strict_tag && !b.is_b1) sub = `↳ ${b.strict_tag}`;
          else if (b.loose_tag) sub = `↳ ${b.loose_tag}`;
          if (sub) {
            const sy = b.is_buy ? ly + 11 : ly - 11;
            drawBspText(sub, x, sy, b.loose_tag && !b.strict_tag ? '#fca5a5' : '#fcd34d', FONT_SMALL);
          }
          ctx.restore();
        });
      }
    }

    updateTooltip(idx, mx, my) {
      const data = this.data;
      if (!data) return;
      const b = data.bars[idx];
      if (!b) return;
      const prev = data.bars[idx - 1];
      const chg = prev ? ((b.c - prev.c) / prev.c) * 100 : null;
      const cls = b.c >= b.o ? 'tt-up' : 'tt-down';
      const rows = [];
      rows.push(`<div class="tt-title">${b.dt}</div>`);
      rows.push(`<div class="tt-row"><span class="tt-label">开/高/低/收</span><span class="${cls}">${fmt(b.o)} / ${fmt(b.h)} / ${fmt(b.l)} / ${fmt(b.c)}</span></div>`);
      rows.push(`<div class="tt-row"><span class="tt-label">涨跌 / 量</span><span>${chg === null ? '-' : pct(chg)} · ${fmt(b.v, 0)}</span></div>`);
      rows.push(`<div class="tt-row"><span class="tt-label">DIF / DEA / MACD</span><span>${fmt(b.dif, 3)} / ${fmt(b.dea, 3)} / ${fmt(b.macd, 3)}</span></div>`);
      const fxs = (data.fx || []).filter((f) => f.i === idx);
      if (fxs.length) {
        rows.push(`<div><span class="tt-tag">分型</span>${fxs.map((f) => `${f.power}${f.mark === 'top' ? '顶' : '底'} @${fmt(f.p)}`).join('；')}</div>`);
      }
      const bsps = (data.bsp || []).filter((x) => x.i === idx);
      if (bsps.length) {
        rows.push(`<div><span class="tt-tag">买卖点</span>${bsps.map((x) => {
          const rel = x.rel_b1 && x.rel_b1.label ? `（关联${x.rel_b1.label}@${fmt(x.rel_b1.price)}）` : '';
          const st = x.strict_tag ? `<span class="tt-strict">[${escapeHtml(x.strict_tag)}]</span>` : (x.loose_tag ? `<span class="tt-loose">[${escapeHtml(x.loose_tag)}]</span>` : '');
          return `${x.label} @${fmt(x.price)}${st}${rel}${x.kind ? '·' + escapeHtml(String(x.kind)) : ''}${x.sure ? '' : '·未确认'}`;
        }).join('；')}</div>`);
      }
      const zss = (data.zs || []).filter((z) => z.s_i <= idx && idx <= z.e_i);
      if (zss.length) {
        const z = zss[zss.length - 1];
        rows.push(`<div><span class="tt-tag">中枢${z.level === 'seg' ? 'S' : ''}#${z.idx}</span>ZG ${fmt(z.zg)} / ZD ${fmt(z.zd)} / DD ${fmt(z.dd)} / GG ${fmt(z.gg)}</div>`);
      }
      const segEnd = (data.seg || []).find((s) => s.e.i === idx || s.s.i === idx);
      if (segEnd) {
        rows.push(`<div><span class="tt-tag">线段</span>${dirZh(segEnd.dir)} ${fmt(segEnd.s.p)} → ${fmt(segEnd.e.p)}${segEnd.sure ? '' : '（未确认）'}</div>`);
      }
      const biEnd = (data.bi || []).find((x) => x.e.i === idx);
      if (biEnd) {
        rows.push(`<div><span class="tt-tag">笔</span>${dirZh(biEnd.dir)}笔终点 ${fmt(biEnd.e.p)}${biEnd.sure ? '' : '（虚拟）'}</div>`);
      }
      this.tooltip.innerHTML = rows.join('');
      this.tooltip.classList.remove('hidden');
      const pane = this.canvas.parentElement;
      const rect = pane.getBoundingClientRect();
      const tw = this.tooltip.offsetWidth;
      const th = this.tooltip.offsetHeight;
      let left = mx + 16;
      let top = my + 16;
      if (left + tw > rect.width - 6) left = mx - tw - 14;
      if (top + th > rect.height - 6) top = my - th - 14;
      this.tooltip.style.left = `${Math.max(4, left)}px`;
      this.tooltip.style.top = `${Math.max(4, top)}px`;
    }

    hitTestBsp(mx, my) {
      const g = this.geom;
      const data = this.data;
      if (!g || !data || !data.bsp) return null;
      const { xOf, priceToY } = g;
      let best = null;
      let bestD = 18;
      data.bsp.forEach((b, idx) => {
        const x = xOf(b.i);
        const y = priceToY(b.price);
        const myMark = b.is_buy ? y + 13 : y - 13;
        const d = Math.hypot(mx - x, my - myMark);
        if (d < bestD) {
          bestD = d;
          best = { bsp: b, index: idx };
        }
      });
      return best;
    }

    bind() {
      const canvas = this.canvas;
      canvas.addEventListener('wheel', (e) => {
        if (!this.data || !this.data.bars) return;
        e.preventDefault();
        const rect = canvas.getBoundingClientRect();
        const mx = e.clientX - rect.left;
        const L = this.layout();
        if (mx < L.plotLeft || mx > L.plotRight) return;
        const n = this.data.bars.length;
        const st = this.state;
        const barW = L.plotW / st.viewCount;
        const anchorIdx = st.viewStart + (mx - L.plotLeft) / barW;
        const factor = e.deltaY > 0 ? 1.15 : 0.87;
        const newCount = clamp(st.viewCount * factor, 25, n);
        const newBarW = L.plotW / newCount;
        const newStart = anchorIdx - (mx - L.plotLeft) / newBarW;
        st.viewCount = newCount;
        st.viewStart = clamp(newStart, 0, Math.max(0, n - newCount));
        this.hideTooltip();
        this.draw();
      }, { passive: false });

      canvas.addEventListener('mousedown', (e) => {
        if (e.button !== 0 || !this.data || !this.data.bars) return;
        const rect = canvas.getBoundingClientRect();
        this.state.drag = { x: e.clientX, start: this.state.viewStart, moved: false };
        this.state.down = { x: e.clientX - rect.left, y: e.clientY - rect.top };
        canvas.style.cursor = 'grabbing';
        this.hideTooltip();
      });

      window.addEventListener('mousemove', (e) => {
        const st = this.state;
        const data = this.data;
        if (st.drag && data && data.bars) {
          const L = this.layout();
          const n = data.bars.length;
          const barW = L.plotW / st.viewCount;
          const dx = e.clientX - st.drag.x;
          if (Math.abs(dx) > 2) st.drag.moved = true;
          st.viewStart = clamp(st.drag.start - dx / barW, 0, Math.max(0, n - st.viewCount));
          this.draw();
          return;
        }
        const rect = canvas.getBoundingClientRect();
        const mx = e.clientX - rect.left;
        const my = e.clientY - rect.top;
        if (!data || !data.bars || mx < 0 || my < 0 || mx > rect.width || my > rect.height) {
          if (st.hover.inPlot) {
            st.hover = { idx: null, x: null, y: null, inPlot: false };
            this.hideTooltip();
            this.draw();
          }
          return;
        }
        const L = this.layout();
        if (mx < L.plotLeft || mx > L.plotRight || my < L.mainTop || my > L.bottomY) {
          if (st.hover.inPlot) {
            st.hover = { idx: null, x: null, y: null, inPlot: false };
            this.hideTooltip();
            this.draw();
          }
          return;
        }
        const barW = L.plotW / st.viewCount;
        const rawIdx = st.viewStart + (mx - L.plotLeft) / barW - 0.5;
        const idx = clamp(Math.round(rawIdx), 0, data.bars.length - 1);
        st.hover = { idx, x: mx, y: my, inPlot: true };
        this.draw();
        this.updateTooltip(idx, mx, my);
      });

      window.addEventListener('mouseup', () => {
        const st = this.state;
        if (st.drag) {
          const wasClick = !st.drag.moved;
          st.drag = null;
          canvas.style.cursor = 'crosshair';
          if (wasClick && st.down && this.onSelectBsp) {
            const hit = this.hitTestBsp(st.down.x, st.down.y);
            if (hit) this.onSelectBsp(hit.index);
          }
          st.down = null;
        }
      });

      canvas.addEventListener('mouseleave', () => {
        if (!this.state.drag) {
          this.state.hover = { idx: null, x: null, y: null, inPlot: false };
          this.hideTooltip();
          this.draw();
        }
      });

      canvas.addEventListener('dblclick', () => this.resetView());
    }
  }

  // =====================================================================
  // 视图实例
  // =====================================================================
  let parentView;
  let childView;

  function buildViews() {
    parentView = new ChartView({
      canvas: els.chartCanvas,
      tooltip: els.tooltip,
      getFlags,
      onSelectBsp: (idx) => {
        if (state.mode === 'pc') selectParentBsp(idx);
      },
    });
    childView = new ChartView({
      canvas: els.childCanvas,
      tooltip: els.childTooltip,
      getFlags,
    });
  }

  // =====================================================================
  // 图例 / 侧边栏
  // =====================================================================
  function updateLegend() {
    const items = [];
    if (els.tBi.checked) items.push(`<span class="legend-item"><span class="legend-line" style="border-color:${COLORS.bi}"></span>笔</span>`);
    if (els.tSeg.checked) items.push(`<span class="legend-item"><span class="legend-line" style="border-color:${COLORS.seg}"></span>线段</span>`);
    if (els.tZs.checked) {
      items.push(`<span class="legend-item"><span class="legend-box" style="border-color:${COLORS.zsBi};background:rgba(168,85,247,0.18)"></span>笔级中枢</span>`);
      items.push(`<span class="legend-item"><span class="legend-box" style="border-color:${COLORS.zsSeg};background:rgba(34,211,238,0.10)"></span>线段级中枢</span>`);
    }
    if (els.tBsp.checked) {
      items.push(`<span class="legend-item"><span style="color:${COLORS.buy}">▲</span>买点</span>`);
      items.push(`<span class="legend-item"><span style="color:${COLORS.sell}">▼</span>卖点</span>`);
      items.push(`<span class="legend-item">半透明=待确认</span>`);
      const sbs = (state.data && state.data.strict_bsp) || null;
      if (sbs && sbs.label) {
        const modeTxt = sbs.mode === 'strict' ? '严格二类' : sbs.mode === 'partial' ? '部分严格' : '宽松';
        items.push(`<span class="legend-item"><span class="legend-line" style="border-color:#f59e0b;border-top-style:dashed"></span>虚线=关联一类（${escapeHtml(modeTxt)}）</span>`);
        items.push(`<span class="legend-item"><span style="color:#fcd34d">↳</span>第101课严格标识</span>`);
      }
    }
    if (els.tFx.checked) items.push(`<span class="legend-item"><span style="color:${COLORS.fxTop}">▽</span>/<span style="color:${COLORS.fxBottom}">△</span>分型</span>`);
    if (els.tTl.checked) items.push(`<span class="legend-item"><span class="legend-line" style="border-color:${COLORS.tl};border-top-style:dashed"></span>趋势线</span>`);
    els.legend.innerHTML = items.join('');
    els.childLegend.innerHTML = '';
  }

  // =====================================================================
  // 108课增强：递归构造链 / 结合律重组 / 严格二类口径
  // =====================================================================
  function resolveAssociativity(rep, data, pc) {
    const r = rep || {};
    const st = r.structure || {};
    const stType = r.structure_type || {};
    const mi = stType.multi_interpretation || st.multi_interpretation || {};
    const list = [
      data && data.associativity,
      r.associativity,
      stType.associativity,
      stType.assoc_reorg,
      stType.associativity_reorganization,
      mi.associativity,
      mi.assoc_reorg,
      mi.associativity_reorganization,
      mi.reorg_by_associativity,
      st.associativity,
      st.assoc_reorg,
      st.reorg_by_associativity,
      pc && pc.associativity,
      pc && pc.child_associativity,
    ];
    let fallback = null;
    for (const c of list) {
      if (!c || typeof c !== 'object') continue;
      if (c.available === true) return c;
      if (c.available === undefined && (c.old || c.new || c.candidates || c.summary)) return c;
      if (fallback === null) fallback = c;
    }
    return fallback || { available: false, source: 'none', note: '结合律重组不可用（分析层尚未提供 associativity 字段/函数）' };
  }

  function fmtPivotBrief(p) {
    if (!p || typeof p !== 'object') return '';
    const parts = [];
    const lo = p.zd ?? p.ZD;
    const hi = p.zg ?? p.ZG;
    if (lo !== undefined || hi !== undefined) parts.push(`${p.label ? escapeHtml(String(p.label)) + ' ' : ''}[${fmt(lo)} ~ ${fmt(hi)}]`);
    else if (p.label) parts.push(escapeHtml(String(p.label)));
    if (p.dd !== undefined || p.gg !== undefined) parts.push(`DD ${fmt(p.dd)}/GG ${fmt(p.gg)}`);
    if (p.trend_zh || p.trend_dir) parts.push(escapeHtml(String(p.trend_zh || p.trend_dir)));
    if (p.begin_seg !== undefined || p.end_seg !== undefined) parts.push(`段${p.begin_seg ?? '?'}~${p.end_seg ?? '?'}`);
    if (p.line_count !== undefined) parts.push(`${p.line_count}笔`);
    if (p.extension_count) parts.push(`延伸${p.extension_count}`);
    if (p.is_extended) parts.push('已延伸');
    if (p.is_level_upgraded) parts.push('级别升级');
    if (p.absorbed_before || p.absorbed_after) parts.push(`吸收前${p.absorbed_before || 0}/后${p.absorbed_after || 0}`);
    if (p.parent_pivot !== undefined && p.parent_pivot !== null) parts.push(`母中枢#${p.parent_pivot}`);
    if (p.in_higher_level_pivot) parts.push('高级别子中枢');
    if (p.source) parts.push(`来源${escapeHtml(String(p.source))}`);
    return parts.join(' · ');
  }

  function fmtAssocUnit(u) {
    if (!u || typeof u !== 'object') return '';
    const parts = [];
    const kind = u.kind === 'pivot' ? '中枢单元' : u.kind === 'leg' ? '走势段' : (u.kind || '');
    if (kind) parts.push(`${escapeHtml(String(kind))}${u.role ? '(' + escapeHtml(String(u.role)) + ')' : ''}`);
    if (u.label) parts.push(escapeHtml(String(u.label)));
    if (u.direction) parts.push(u.direction === 'up' ? '向上' : u.direction === 'down' ? '向下' : escapeHtml(String(u.direction)));
    if (u.begin_val !== undefined || u.end_val !== undefined) parts.push(`${fmt(u.begin_val)}→${fmt(u.end_val)}`);
    if (u.begin_seg !== undefined || u.end_seg !== undefined) parts.push(`段${u.begin_seg ?? '?'}~${u.end_seg ?? '?'}`);
    if (u.seg_count !== undefined) parts.push(`${u.seg_count}段`);
    if (u.note) parts.push(escapeHtml(String(u.note)));
    return parts.join(' ');
  }

  function fmtAssocGaps(g) {
    if (!g || typeof g !== 'object') return '';
    const t = g.total ?? 0;
    const ex = g.exposed ?? 0;
    const ab = g.absorbed ?? 0;
    const un = g.uncovered ?? 0;
    return `缺口${t}（暴露${ex}/吸收${ab}/未覆盖${un}）`;
  }

  function fmtAssocScalar(v) {
    if (v === null || v === undefined) return '';
    if (typeof v === 'number') return fmt(v, Number.isInteger(v) ? 0 : 2);
    if (typeof v === 'object') {
      try { return JSON.stringify(v); } catch (e) { return String(v); }
    }
    return String(v);
  }

  // basis 可能是 dict（seg_count/engine_segzs/...）或字符串，统一格式化为中文短语
  function fmtAssocBasis(b) {
    if (!b) return '';
    if (typeof b !== 'object') return String(b);
    const names = {
      seg_count: '线段', segseg_count: '线段级中枢', engine_segzs: '引擎中枢', scan_pivots: '重扫中枢',
      gap_count: '缺口', uncovered_gap_count: '未覆盖缺口', base_source: '来源', pivot_count: '中枢',
    };
    const parts = [];
    Object.keys(b).forEach((k) => {
      const v = b[k];
      if (v === null || v === undefined || v === '') return;
      parts.push(`${names[k] || k} ${fmtAssocScalar(v)}`);
    });
    return parts.join(' · ');
  }

  function fmtAssocWeights(w) {
    if (!w || typeof w !== 'object') return '';
    const names = {
      standard_units: '标准单元', boundary_extremes: '边界高低点', direction_consistency: '方向一致',
      extension: '延伸', coverage: '覆盖', gaps: '跳空',
    };
    return Object.keys(w).map((k) => `${names[k] || k} ${fmtAssocScalar(w[k])}`).join(' · ');
  }

  function renderAssocCandBody(c, opts) {
    if (!c || typeof c !== 'object') return '';
    const o = opts || {};
    const head = [];
    if (c.is_default) head.push('<span class="lesson-tag ok">默认分解</span>');
    if (c.selected) head.push('<span class="lesson-tag ok">当前选定</span>');
    if (c.valid === false) head.push('<span class="lesson-tag bad">无效</span>');
    if (c.standard === true) head.push('<span class="lesson-tag ok">标准</span>');
    else if (c.standard === false) head.push('<span class="lesson-tag warn">非标准</span>');
    if (c.trend_zh || c.trend) head.push(`<span class="assoc-trend">${escapeHtml(String(c.trend_zh || c.trend))}</span>`);
    if (c.direction_zh || c.direction) head.push(`<span class="assoc-dir">${escapeHtml(String(c.direction_zh || c.direction))}</span>`);
    const scoreTxt = c.score !== undefined && c.score !== null ? `评分 ${fmt(c.score, 2)}` : '';
    const metaBits = [];
    if (c.unit_count !== undefined) metaBits.push(`单元${c.unit_count}`);
    if (c.seg_count !== undefined) metaBits.push(`线段${c.seg_count}`);
    if (c.pivot_count !== undefined) metaBits.push(`中枢${c.pivot_count}`);
    if (c.standard_count !== undefined) metaBits.push(`标准单元${c.standard_count}`);
    if (c.net_change_pct !== undefined && c.net_change_pct !== null) metaBits.push(`净变${pct(c.net_change_pct)}`);
    if (c.coverage && typeof c.coverage === 'object') {
      const cov = c.coverage;
      if (cov.covered_seg_count !== undefined && cov.seg_count !== undefined) metaBits.push(`覆盖${cov.covered_seg_count}/${cov.seg_count}段`);
      if (cov.complete === false) metaBits.push('覆盖不完整');
    }
    if (c.gaps) {
      const gt = fmtAssocGaps(c.gaps);
      if (gt) metaBits.push(gt);
    }
    let html = `<div class="assoc-cand-head"><span class="assoc-cand-label">${escapeHtml(String(c.label || c.id || '候选'))}</span>${head.join('')}${scoreTxt ? `<span class="assoc-score">${scoreTxt}</span>` : ''}</div>`;
    if (metaBits.length) html += `<div class="assoc-cand-meta">${metaBits.join(' · ')}</div>`;
    const pivots = Array.isArray(c.pivots) ? c.pivots : [];
    if (pivots.length) {
      html += '<div class="assoc-pivots">' + pivots.map((p, i) => `<div class="assoc-pivot"><span class="assoc-pivot-idx">${escapeHtml(String((p && p.label) || ('P' + (i + 1))))}</span> ${fmtPivotBrief(p)}</div>`).join('') + '</div>';
    }
    const units = Array.isArray(c.units) ? c.units : [];
    if (units.length && o.units !== false) {
      html += `<div class="assoc-units"><span class="assoc-units-label">单元（${units.length}）</span>${units.map(fmtAssocUnit).join(' ｜ ')}</div>`;
    }
    if (o.reasons !== false && Array.isArray(c.reasons) && c.reasons.length) {
      html += `<div class="assoc-reasons">${c.reasons.map((x) => escapeHtml(String(x))).join('；')}</div>`;
    }
    if (c.higher_level_pivot && typeof c.higher_level_pivot === 'object') {
      const hp = c.higher_level_pivot;
      const bits = [];
      if (hp.zg !== undefined || hp.zd !== undefined) bits.push(`[${fmt(hp.zd)} ~ ${fmt(hp.zg)}]`);
      if (hp.begin_seg !== undefined || hp.end_seg !== undefined) bits.push(`段${hp.begin_seg ?? '?'}~${hp.end_seg ?? '?'}`);
      if (hp.sub_pivot_count !== undefined) bits.push(`${hp.sub_pivot_count}个子中枢`);
      if (hp.note) bits.push(escapeHtml(String(hp.note)));
      if (bits.length) html += `<div class="assoc-higher">高级别中枢：${bits.join(' · ')}</div>`;
    }
    return html;
  }

  function renderAssocCompare(a) {
    const oldC = a.old;
    const newC = a.new;
    if (!oldC && !newC) return '';
    let html = '<div class="assoc-compare">';
    if (!a.changed) {
      // 未替换：只展示一份当前分解，避免旧/新两块完全重复
      html += '<div class="assoc-side"><div class="assoc-side-title">当前分解（默认即最优，结合律重组未替换）</div>';
      const cur = newC || oldC;
      html += cur ? renderAssocCandBody(cur, { units: true, reasons: false }) : '<div class="assoc-note">无</div>';
      html += '</div>';
      return html;
    }
    html += '<div class="assoc-side"><div class="assoc-side-title">默认分解（旧）</div>';
    html += oldC ? renderAssocCandBody(oldC, { units: true, reasons: false }) : '<div class="assoc-note">无</div>';
    html += '</div><div class="assoc-arrow">↓ 结合律重组</div><div class="assoc-side"><div class="assoc-side-title">重组分解（新）</div>';
    html += newC ? renderAssocCandBody(newC, { units: true, reasons: false }) : '<div class="assoc-note">无</div>';
    html += '</div></div>';
    return html;
  }

  // 评分依据折叠区：默认/重组/其余候选的 reasons + 权重，避免主视图文字墙
  function renderAssocReasons(a, cands) {
    const seen = new Set();
    const items = [];
    const push = (tag, c) => {
      if (!c || typeof c !== 'object') return;
      const key = c.id !== undefined && c.id !== null ? String(c.id) : '';
      if (key && seen.has(key)) return;
      if (key) seen.add(key);
      const reasons = Array.isArray(c.reasons) ? c.reasons : [];
      if (!reasons.length) return;
      items.push(`<div class="assoc-reason-item"><div class="assoc-reason-head">${escapeHtml(tag)} · ${escapeHtml(String(c.label || c.id || '候选'))}（评分 ${fmt(c.score, 2)}）</div><div class="assoc-reasons">${reasons.map((x) => escapeHtml(String(x))).join('；')}</div></div>`);
    };
    push('默认分解（旧）', a.old);
    push('重组分解（新）', a.new);
    (cands || []).forEach((c) => push(c && c.selected ? '选定候选' : '候选', c));
    let html = '';
    if (a.weights && typeof a.weights === 'object') {
      const w = fmtAssocWeights(a.weights);
      if (w) html += `<div class="assoc-note">权重（满分）：${escapeHtml(w)}</div>`;
    }
    if (items.length) html += items.join('');
    return html;
  }

  function renderAssociativityCard(assoc, childAssoc, pc) {
    if (!els.assocCard || !els.assocInfo) return;
    const a = assoc || {};
    const child = childAssoc && childAssoc.available ? childAssoc : null;
    const ok = !!a.available;
    els.assocCard.classList.remove('hidden');
    if (!ok && !child) {
      els.assocInfo.innerHTML = `<div class="assoc-status"><span class="lesson-tag warn">结合律重组不可用</span></div>
        <div class="assoc-note">${escapeHtml(a.note || '结合律重组结果不可用（本级别线段不足 3 段或分析层未提供）。')}</div>`;
      return;
    }
    let html = '';
    if (ok) {
      const src = a.source && a.source !== 'none' ? `来源：${escapeHtml(String(a.source))}` : '';
      const cands = Array.isArray(a.candidates) ? a.candidates : [];
      const total = a.candidates_total !== undefined ? a.candidates_total : cands.length;
      const changedTxt = a.changed ? '已改变默认分解' : '与默认分解一致';
      html += `<div class="assoc-head"><span class="lesson-tag ${a.changed ? 'ok' : 'warn'}">${changedTxt}</span><span class="assoc-meta">候选 ${cands.length}/${total}${a.selected_id ? ' · 选定 ' + escapeHtml(String(a.selected_id)) : ''}${src ? ' · ' + src : ''}</span></div>`;
      if (a.summary) html += `<div class="assoc-summary">${escapeHtml(String(a.summary))}</div>`;
      const scoreBits = [];
      if (a.old_score !== undefined && a.old_score !== null) scoreBits.push(`默认 ${fmt(a.old_score, 2)}`);
      if (a.new_score !== undefined && a.new_score !== null) scoreBits.push(`选定 ${fmt(a.new_score, 2)}`);
      if (a.delta_score !== undefined && a.delta_score !== null) scoreBits.push(`Δ ${Number(a.delta_score) > 0 ? '+' : ''}${fmt(a.delta_score, 2)}`);
      if (a.basis) scoreBits.push(`依据 ${escapeHtml(fmtAssocBasis(a.basis))}`);
      if (scoreBits.length) html += `<div class="assoc-meta">${scoreBits.join(' · ')}</div>`;
      html += renderAssocCompare(a);
      if (cands.length) {
        const shownIds = new Set();
        [a.old, a.new].forEach((x) => { if (x && x.id !== undefined && x.id !== null) shownIds.add(String(x.id)); });
        const altAll = cands.filter((c) => !(c && c.id !== undefined && c.id !== null && shownIds.has(String(c.id))));
        const shown = altAll.slice(0, 8);
        if (shown.length) {
          html += `<div class="assoc-section-title">替代候选分解（${shown.length}/${altAll.length}，按评分降序；共 ${total} 个候选，默认/选定见上）</div><div class="assoc-cand-list">`;
          shown.forEach((c) => {
            const picked = c && (c.selected === true || (a.selected_id !== undefined && c.id === a.selected_id));
            html += `<div class="assoc-cand${picked ? ' picked' : ''}">${renderAssocCandBody(c, { units: false, reasons: false })}</div>`;
          });
          html += '</div>';
          if (altAll.length > shown.length) html += `<div class="assoc-note">其余 ${altAll.length - shown.length} 个替代候选已截断。</div>`;
        }
        if (total > cands.length) html += `<div class="assoc-note">另有 ${total - cands.length} 个候选未返回（服务端默认最多返回 12 个）。</div>`;
      }
      const reasonsHtml = renderAssocReasons(a, cands);
      if (reasonsHtml) html += `<details class="assoc-details"><summary>评分依据与候选理由（默认 / 重组 / 其余候选）</summary>${reasonsHtml}</details>`;
      if (a.note) html += `<div class="assoc-note">${escapeHtml(String(a.note))}</div>`;
    } else {
      html += `<div class="assoc-note">${escapeHtml(a.note || '结合律重组不可用')}</div>`;
    }
    if (child) {
      html += `<div class="assoc-section-title">次级别 ${escapeHtml((pc && pc.child_freq) || '')} 结合律重组</div>`;
      const childScore = [];
      if (child.old_score !== undefined && child.old_score !== null) childScore.push(`默认 ${fmt(child.old_score, 2)}`);
      if (child.new_score !== undefined && child.new_score !== null) childScore.push(`选定 ${fmt(child.new_score, 2)}`);
      if (child.delta_score !== undefined && child.delta_score !== null) childScore.push(`Δ ${Number(child.delta_score) > 0 ? '+' : ''}${fmt(child.delta_score, 2)}`);
      html += `<div class="assoc-head"><span class="lesson-tag ${child.changed ? 'ok' : 'warn'}">${child.changed ? '已改变默认分解' : '与默认分解一致'}</span>${childScore.length ? `<span class="assoc-meta">${childScore.join(' · ')}${child.selected_id ? ' · 选定 ' + escapeHtml(String(child.selected_id)) : ''}</span>` : ''}</div>`;
      if (child.summary) html += `<div class="assoc-summary">${escapeHtml(String(child.summary))}</div>`;
      if (child.new) html += `<div class="assoc-cand">${renderAssocCandBody(child.new, { units: true, reasons: false })}</div>`;
      if (child.note) html += `<div class="assoc-note">${escapeHtml(String(child.note))}</div>`;
    }
    html += '<div class="assoc-note">说明：结合律重组按第33/36课动态选择中枢组合后的分解；默认分解优先，评分更高且结构签名变化时才替换（changed=true）；重组结果用于观察与提示，不改变原始笔/线段/中枢绘制。</div>';
    els.assocInfo.innerHTML = html;
  }

  function recCoverage(lv) {
    const c = (lv && lv.coverage) || {};
    const ratio = c.coverage_ratio ?? c.recursive_ratio;
    const covered = c.covered_bars ?? c.recursive_bars;
    const total = c.parent_bars ?? c.bars_total;
    const start = c.covered_start ?? c.start_dt;
    const end = c.covered_end ?? c.end_dt;
    const fallback = c.fallback_bars;
    const selfRatio = c.parent_self_ratio;
    return { ratio, covered, total, start, end, fallback, selfRatio };
  }

  function renderRecursiveCard(rec, pc, data) {
    if (!els.recursiveCard || !els.recursiveInfo) return;
    const r = rec || {};
    const pcr = (pc && pc.parent_recursive) || {};
    let levels = Array.isArray(r.levels) ? r.levels : [];
    const base = r.base || null;
    const used = r.used || {};
    const isPc = !!pc;
    if (isPc && used.explicit_recursive && used.parent_coverage && used.parent_freq && used.child_freq) {
      const pcov = used.parent_coverage;
      const rawCounts = (pc && pc.parent && pc.parent.counts)
        || (levels.find((x) => x && x.parent_freq === used.parent_freq) || {}).counts
        || {};
      const pCounts = {
        bi: rawCounts.bi ?? rawCounts.bi_count,
        seg: rawCounts.seg ?? rawCounts.seg_count,
        zs: rawCounts.zs ?? rawCounts.zs_count,
        bs_points: rawCounts.bs_points ?? rawCounts.bsp ?? rawCounts.bs ?? 0,
      };
      const explicitRow = {
        parent_freq: used.parent_freq,
        child_freq: used.child_freq,
        kind: 'recursive',
        coverage: {
          ...pcov,
          parent_bars: pcov.parent_bars || pcov.bars_total,
          covered_bars: pcov.covered_bars ?? pcov.recursive_bars,
          fallback_bars: pcov.fallback_bars,
        },
        counts: pCounts,
        note: `显式次级别 ${used.child_freq} 即时递归构造（非相邻默认阶梯）`,
        influence: used.parent_influence || null,
      };
      levels = levels.map((x) => (x && x.parent_freq === used.parent_freq ? explicitRow : x));
    }
    els.recursiveCard.classList.remove('hidden');
    if (!r.available && !levels.length) {
      const statusTxt = isPc ? '递归构造不可用' : '递归链不可用';
      const fallbackNote = '递归构造链不可用（分析层未返回 recursive 字段或构造失败）；当前展示独立构造结果。';
      els.recursiveInfo.innerHTML = `<div class="rec-status"><span class="lesson-tag warn">${statusTxt}</span></div>
        <div class="rec-note">${escapeHtml(r.note || fallbackNote)}</div>`;
      return;
    }
    let html = '';
    const usedOk = used.recursive_level_used !== undefined ? !!used.recursive_level_used : (isPc ? !!pcr.used : !!used.recursive);
    const recMode = used.mode || '';
    let badgeTxt;
    if (isPc) badgeTxt = usedOk ? '父级已用递归构造' : '递归链可用';
    else if (recMode === 'base') badgeTxt = '基部级别（原始1m）';
    else if (recMode === 'recursive') badgeTxt = '本级别已用递归构造';
    else badgeTxt = '独立构造（未命中递归链）';
    const curFreq = (data && data.freq) || used.freq || '';
    const curLv = levels.find((x) => x && x.parent_freq === curFreq) || null;
    let usedParent;
    let usedChild;
    if (isPc) {
      usedParent = used.parent_freq || pcr.parent_freq || '';
      usedChild = used.child_freq || pcr.child_freq || '';
    } else {
      usedParent = curFreq;
      usedChild = (curLv && curLv.child_freq) || '';
    }
    const usedRange = usedParent && usedChild ? `${usedParent} ← ${usedChild}` : (usedParent || '');
    html += `<div class="rec-head"><span class="lesson-tag ${usedOk ? 'ok' : 'warn'}">${badgeTxt}</span>${usedRange ? `<span class="rec-used-txt">${escapeHtml(usedRange)}</span>` : ''}${used.explicit_recursive ? '<span class="lesson-tag warn rec-role">显式次级别即时递归</span>' : ''}<span class="rec-source">${escapeHtml(r.source || 'recursive.py')}</span></div>`;
    if (used.note) html += `<div class="rec-used">${escapeHtml(used.note)}</div>`;
    if (base) {
      const bc = base.counts || {};
      html += `<div class="rec-base"><b>基础级别 ${escapeHtml(base.parent_freq || '')}</b>${base.role ? ' · ' + escapeHtml(base.role) : ''}：${bc.bi ?? '-'}笔 / ${bc.seg ?? '-'}段 / ${bc.zs ?? '-'}中枢 / ${bc.bs_points ?? '-'}买点</div>`;
    }
    const chain = Array.isArray(r.chain) ? r.chain : [];
    const order = [];
    if (base && base.parent_freq) order.push(base.parent_freq);
    chain.forEach((x) => { if (x && x.parent && !order.includes(x.parent)) order.push(x.parent); });
    let detailHtml = '';
    if (levels.length) {
      html += '<table class="rec-table"><thead><tr><th>级别/阶梯</th><th>结构</th><th>递归覆盖（子级递归 / 父级自身回退）</th></tr></thead><tbody>';
      levels.forEach((lv) => {
        const c = lv.counts || {};
        const cov = recCoverage(lv);
        const ratioTxt = cov.ratio !== undefined && cov.ratio !== null ? `${(Number(cov.ratio) * 100).toFixed(1)}%` : '-';
        const recTxt = cov.covered !== undefined ? `递归${cov.covered}根` : '';
        const fbTxt = cov.fallback !== undefined && cov.fallback !== null ? `回退${cov.fallback}根` : '';
        const totTxt = cov.total !== undefined ? `共${cov.total}根` : '';
        const covTxt = [recTxt, fbTxt, totTxt].filter(Boolean).join(' / ');
        const selfTxt = cov.selfRatio !== undefined && cov.selfRatio !== null ? `自身回退${(Number(cov.selfRatio) * 100).toFixed(1)}%` : '';
        const title = [cov.start || cov.end ? `递归结构覆盖 ${cov.start || '?'} ~ ${cov.end || '?'}` : '', selfTxt].filter(Boolean).join('；');
        html += `<tr>
          <td class="rec-lv"><b>${escapeHtml(lv.parent_freq || '')}</b>${lv.child_freq ? `<span class="rec-child">←${escapeHtml(lv.child_freq)}</span>` : ''}<span class="lesson-tag ok rec-role">递归</span></td>
          <td>${c.bi ?? '-'}笔/${c.seg ?? '-'}段/${c.zs ?? '-'}中枢</td>
          <td${title ? ` title="${escapeHtml(title)}"` : ''}>${ratioTxt}${covTxt ? `<div class="rec-cov">${covTxt}</div>` : ''}</td>
        </tr>`;
      });
      html += '</tbody></table>';
      const notes = [];
      levels.forEach((lv) => {
        if (lv && lv.note) notes.push(`<div class="rec-note">${escapeHtml(lv.parent_freq || '')}：${escapeHtml(String(lv.note))}</div>`);
        const inf = lv && lv.influence;
        if (inf && inf.child_used) {
          const infParts = [];
          if (inf.child_freq) infParts.push(`子级${inf.child_freq}${inf.child_bar_count !== undefined ? ` ${inf.child_bar_count}根` : ''}`);
          if (inf.child_seg_total !== undefined) infParts.push(`次级别线段${inf.child_seg_total}条→映射${inf.mapped_child_segs ?? '-'}条`);
          if (inf.recursive_bis !== undefined) infParts.push(`递归笔${inf.recursive_bis}（${((Number(inf.recursive_bi_ratio || 0)) * 100).toFixed(1)}%） / 回退笔${inf.fallback_bis ?? '-'}（${((Number(inf.fallback_bi_ratio || 0)) * 100).toFixed(1)}%）`);
          if (infParts.length) detailHtml += `<div class="rec-note">${escapeHtml(lv.parent_freq || '')} 子级影响：${escapeHtml(infParts.join('，'))}</div>`;
        }
      });
      const summaryTxt = r.summary || levels
        .filter((lv) => lv && lv.summary)
        .map((lv) => `${lv.parent_freq || ''}：${lv.summary}`)
        .join(' → ');
      if (summaryTxt) detailHtml += `<div class="rec-note">各级覆盖率与回退结构：${escapeHtml(String(summaryTxt))}</div>`;
      if (notes.length) detailHtml += notes.join('');
    }
    if (order.length) html += `<div class="rec-chain">递归链：${escapeHtml(order.join(' → '))}</div>`;
    const wm = (Array.isArray(pcr.wm_loaded) && pcr.wm_loaded.length ? pcr.wm_loaded : null) || r.wm_loaded || [];
    if (wm.length) html += `<div class="rec-note">按需加载：${escapeHtml(wm.join('、'))}</div>`;
    if (r.note) detailHtml += `<div class="rec-note">${escapeHtml(String(r.note))}</div>`;
    if (detailHtml) html += `<details class="rec-details"><summary>构造细节（递归映射 / 覆盖率 / 回退笔 / 子级影响 / 各级说明）</summary>${detailHtml}</details>`;
    html += '<div class="rec-note">说明：相邻递归阶梯 1m→5m→15m→30m→60m→1d→1w→1M；父级K线保留全历史不裁剪（子级别已有数据覆盖的区间使用递归构造结果，未覆盖的历史段由父级自身结构回退）；1m 为递归链基部，各周期在翻页可得数量内取全量。</div>';
    els.recursiveInfo.innerHTML = html;
  }

  function strictLevelRows(cfg) {
    const lv = (cfg && cfg.levels) || {};
    const labels = { bi_buy: '笔·买', bi_sell: '笔·卖', seg_buy: '线段·买', seg_sell: '线段·卖' };
    return Object.keys(labels).map((k) => {
      const x = lv[k];
      if (!x) return '';
      const on = (v) => `<span class="lesson-tag ${v ? 'ok' : 'warn'}">${v ? '开' : '关'}</span>`;
      return `<tr><td>${labels[k]}</td><td>${on(x.bsp2_follow_1)}</td><td>${on(x.bsp2s_follow_2)}</td><td>${on(x.strict_bsp3)}</td></tr>`;
    }).join('');
  }

  function renderStrictCard(cfg, data, rep) {
    if (!els.strictCard || !els.strictInfo) return;
    const c = cfg || (data && data.strict_bsp) || (rep && rep.strict_bsp) || {};
    if (!c.mode && !c.label) {
      els.strictCard.classList.remove('hidden');
      els.strictInfo.innerHTML = '<span class="muted">严格二类口径未提供</span>';
      return;
    }
    els.strictCard.classList.remove('hidden');
    const mode = c.mode || (c.bsp2_follow_1 ? 'strict' : c.bsp2s_follow_2 ? 'partial' : 'loose');
    const tagCls = mode === 'strict' ? 'ok' : mode === 'partial' ? 'warn' : 'bad';
    const tagTxt = mode === 'strict' ? '严格' : mode === 'partial' ? '部分严格' : '宽松';
    let html = `<div class="strict-head"><span class="lesson-tag ${tagCls}">${tagTxt}</span><b>${escapeHtml(c.label || '')}</b></div>`;
    if (c.note) html += `<div class="strict-note">${escapeHtml(c.note)}</div>`;
    html += '<div class="strict-flags">'
      + `<span class="strict-flag ${c.bsp2_follow_1 ? 'on' : 'off'}">二类跟随一类：${c.bsp2_follow_1 ? '开' : '关'}</span>`
      + `<span class="strict-flag ${c.bsp2s_follow_2 ? 'on' : 'off'}">类二类跟随二类：${c.bsp2s_follow_2 ? '开' : '关'}</span>`
      + `<span class="strict-flag ${c.strict_bsp3 ? 'on' : 'off'}">严格三买：${c.strict_bsp3 ? '开' : '关'}</span>`
      + '</div>';
    if (c.levels) html += '<table class="strict-table"><thead><tr><th>范围</th><th>二类跟随一类</th><th>类二类跟随二类</th><th>严格三买</th></tr></thead><tbody>' + strictLevelRows(c) + '</tbody></table>';
    const bsps = (data && data.bsp) || [];
    const marked = bsps.filter((b) => b && (b.strict_tag || b.loose_tag));
    if (marked.length) {
      const groups = {};
      marked.forEach((b) => {
        const tag = b.strict_tag || b.loose_tag || '';
        const kind = b.is_b1 ? '一类' : b.is_b2 ? (b.is_b2s ? '类二类' : '二类') : (b.is_b3 ? '三类' : '关联');
        const key = `${tag}·${kind}`;
        groups[key] = (groups[key] || 0) + 1;
      });
      html += `<div class="strict-marked">本图买卖点标识：${escapeHtml(Object.entries(groups).map(([k, v]) => `${k} ×${v}`).join('；'))}</div>`;
    }
    const sigs = ((rep && rep.signals) || []).filter((s) => s && (s.strict_tag || s.loose_tag));
    if (sigs.length) {
      html += '<div class="strict-sigs">';
      sigs.slice(0, 6).forEach((s) => {
        const tag = s.strict_tag || s.loose_tag || '';
        html += `<div class="strict-sig"><span class="lesson-tag ${s.strict_tag ? 'ok' : 'warn'}">${escapeHtml(tag)}</span>${escapeHtml(s.name || '')}${s.rel_b1 && s.rel_b1.label ? ` → 关联 ${escapeHtml(s.rel_b1.label)}@${fmt(s.rel_b1.price)}` : ''}</div>`;
      });
      html += '</div>';
    }
    html += '<div class="strict-note">说明：第二类/类二类买卖点须跟随有效一类买卖点（第101课）；信号文案随配置动态生成，未关联 B1 的 B2/T2S 在严格口径下被剔除、宽松口径下标注并折价。</div>';
    els.strictInfo.innerHTML = html;
  }

  function matchParentBsp(b) {
    const list = (state.data && state.data.bsp) || [];
    for (let i = 0; i < list.length; i += 1) {
      const x = list[i];
      if (x && x.label === b.label && Math.abs(Number(x.price) - Number(b.price)) < 1e-6 && String(x.dt) === String(b.dt)) return x;
    }
    return null;
  }

  function renderSidebar(rep, data, pcr) {
    const bars = data.bars;
    const lastBar = bars[bars.length - 1];
    if (!rep) {
      els.reportSummary.innerHTML = '<div class="muted">分析报告生成失败，仅显示K线结构。</div>';
      els.scoreBars.innerHTML = '';
      els.counts.innerHTML = '';
    } else {
      els.reportSummary.innerHTML = `
        <div><span class="sym">${data.symbol}</span><span class="badge ${biasClass(rep.bias)}">${rep.bias_zh}</span></div>
        <div>周期 ${data.freq} · 截止 ${data.as_of} · 现价 ${fmt(lastBar.c)}</div>
        <div>走势类型：${rep.regime_zh} ｜ 位置：${rep.pivot_zone_zh}</div>
        <div>净分：<b>${rep.net_score > 0 ? '+' : ''}${fmt(rep.net_score, 1)}</b></div>
      `;
      els.scoreBars.innerHTML = `
        <div class="score-row">
          <span class="score-name">机会</span>
          <div class="score-track"><div class="score-fill opp" style="width:${clamp(rep.opp_score, 0, 100)}%"></div></div>
          <span class="score-val">${fmt(rep.opp_score, 1)} ${rep.opp_level_zh}</span>
        </div>
        <div class="score-row">
          <span class="score-name">风险</span>
          <div class="score-track"><div class="score-fill risk" style="width:${clamp(rep.risk_score, 0, 100)}%"></div></div>
          <span class="score-val">${fmt(rep.risk_score, 1)} ${rep.risk_level_zh}</span>
        </div>
      `;
      const c = rep.counts || {};
      const pills = [
        ['笔', c.bi], ['确认笔', c.sure_bi], ['线段', c.seg], ['中枢', c.valid_zs],
        ['买卖点', c.bsp], ['线段买卖点', c.seg_bsp], ['分型', c.fx], ['缺口', c.gaps],
      ].filter(([, v]) => v !== undefined);
      els.counts.innerHTML = pills.map(([k, v]) => `<span class="count-pill">${k} <b>${v}</b></span>`).join('');
    }

    // 108课增强数据：递归构造链 / 结合律重组 / 严格二类口径
    const pc = pcr ? state.pcData : null;
    const recInfo = pc ? (pc.recursive || {}) : ((data && data.recursive) || {});
    const assoc = resolveAssociativity(rep, data, pc);
    const childAssoc = pc ? resolveAssociativity(pc.child && pc.child.report, pc.child, null) : null;

    // 父级—次级卡片
    if (pcr) {
      els.pcCard.classList.remove('hidden');
      renderParentChildCard(pcr);
    } else {
      els.pcCard.classList.add('hidden');
      els.parentChildInfo.innerHTML = '—';
      els.pcBspSelect.innerHTML = '';
    }

    // 结构信息（父级/单级别）
    const rows = [];
    const lastBi = data.bi[data.bi.length - 1];
    if (lastBi) rows.push(['最新笔', `${dirZh(lastBi.dir)} ${fmt(lastBi.s.p)} → ${fmt(lastBi.e.p)}${lastBi.sure ? '' : '（虚拟）'}`]);
    const lastSeg = data.seg[data.seg.length - 1];
    if (lastSeg) {
      const lo = Math.min(lastSeg.s.p, lastSeg.e.p);
      const hi = Math.max(lastSeg.s.p, lastSeg.e.p);
      rows.push(['最新线段', `${dirZh(lastSeg.dir)} [${fmt(lo)} ~ ${fmt(hi)}]${lastSeg.sure ? '' : '（未确认）'}`]);
    }
    const biZs = (data.zs || []).filter((z) => z.level === 'bi');
    const lastZs = biZs[biZs.length - 1];
    if (lastZs) {
      rows.push(['最近笔级中枢', `#${lastZs.idx} ZD ${fmt(lastZs.zd)} / ZG ${fmt(lastZs.zg)}`]);
      rows.push(['中枢极值', `DD ${fmt(lastZs.dd)} / GG ${fmt(lastZs.gg)} · ${lastZs.lines}段`]);
      if (lastZs.upgraded && lastZs.effective_zd !== undefined) {
        rows.push(['中枢升级区间（第33课）', `[${fmt(lastZs.effective_zd)}, ${fmt(lastZs.effective_zg)}]（9段升级后生效）`]);
      }
    }
    const lastFx = data.fx[data.fx.length - 1];
    if (lastFx) rows.push(['最近分型', `${lastFx.power}${lastFx.mark === 'top' ? '顶分型' : '底分型'} @${fmt(lastFx.p)} (${lastFx.dt})`]);
    const lastBsp = data.bsp[data.bsp.length - 1];
    if (lastBsp) rows.push(['最近买卖点', `${lastBsp.label} @${fmt(lastBsp.price)} (${lastBsp.dt})${bspExtra(lastBsp)}${lastBsp.sure ? '' : '（待确认）'}`]);
    // 108课原文规则状态（服务端 report.structure）
    const st = (rep && rep.structure) || {};
    if (st.bi_state && st.bi_state.available) {
      rows.push(['笔状态（第91课）', `${st.bi_state.state} ${st.bi_state.state_zh} → 下一步 ${(st.bi_state.next_states || []).join('/')}`]);
    }
    if (st.zs_relation) rows.push(['中枢关系（第20课）', st.zs_relation]);
    if (st.zs_level_upgrade) rows.push(['中枢延伸/升级（第33课）', st.zs_level_upgrade]);
    const sld = st.same_level_decomposition || {};
    if (sld.available || sld.current_rule) {
      rows.push(['同级别分解（第38-40课）', `${sld.mode || '当前级别'}·${sld.active_level || '线段'}：${sld.current_rule || '-'}${sld.upgrade_hint ? '；' + sld.upgrade_hint : ''}`]);
    }
    const mi = st.multi_interpretation || {};
    if (mi.available && mi.items) {
      mi.items.slice(0, 3).forEach((it) => rows.push([it.kind || '走势多义性', it.detail || '']));
    }
    const evo = st.divergence_evolution || {};
    if (evo.available) {
      rows.push(['背驰后演化（第29课）', `${evo.stage || ''}${evo.evolution ? '（' + evo.evolution + '）' : ''}${evo.detail ? '：' + evo.detail : ''}`]);
    }
    const zy = st.zhongyin_state || {};
    if (zy.active || zy.boll_hint) {
      rows.push(['中阴阶段（第89/90/99课）', `${zy.stage || '-'}${zy.health ? '/' + zy.health : ''}${zy.detail ? '：' + zy.detail : ''}`]);
    }
    const pm = (rep && rep.pivot_monitor) || {};
    if (pm.available) rows.push(['中枢震荡监视器（第92课）', pm.text || '-']);
    const gc = (rep && rep.gap_classification) || [];
    if (gc.length) {
      rows.push(['缺口分类（第77课）', gc.slice(-3).map((g) => `${g.dt} ${g.kind === 'up' ? '向上' : '向下'}缺口[${fmt(g.low)},${fmt(g.high)}]→${g.gap_type}`).join('；')]);
    }
    // 原文规则状态（第46/93/106/107/108课）摘要
    const lr = (rep && rep.lesson_rules) || {};
    const d30 = (rep && rep.daily_from_30m) || {};
    const ma106 = lr.ma_rotation || {};
    if (ma106.available) rows.push(['均线轮动（第106课）', `${ma106.class_zh || ma106.short_zh || '-'}${ma106.anchor_date ? `（锚定 ${ma106.anchor_date}）` : ''}`]);
    const tf107 = lr.trend_formation || {};
    if (tf107.available) rows.push(['趋势形成/反转（第107课）', `${tf107.active_zh || '-'}${tf107.text ? '：' + tf107.text : ''}`]);
    const bt108 = lr.bottom_top || {};
    if (bt108.available) {
      rows.push(['底/顶构造（第108课）', `${bt108.active_zh || '-'} · ${bt108.active_status_zh || '-'}${bt108.active_signal_zh ? '（' + bt108.active_signal_zh + '）' : ''}`]);
    }
    if (d30.available) rows.push(['每日走势（第46课）', `${d30.date || ''} ${d30.label || ''}`]);
    // 108课增强摘要行（详情见下方独立卡片）
    if (recInfo && recInfo.available) {
      const used = recInfo.used || {};
      const mode = used.mode || '';
      if (mode === 'base') {
        rows.push(['递归构造（第17/18/61课）', `1m 为递归链基部（原始1分钟K线，全量 ${(data && data.bar_count) || '-'} 根）`]);
      } else {
        const lv = (recInfo.levels || []).find((x) => x && x.parent_freq === data.freq);
        const covTxt = lv ? (() => { const cv = recCoverage(lv); return cv.ratio !== undefined && cv.ratio !== null ? `${(Number(cv.ratio) * 100).toFixed(1)}%` : '-'; })() : '-';
        const childTxt = used.child_freq || (lv && lv.child_freq) || '?';
        const missTxt = (pc && used.recursive_level_used === false) || (!pc && mode === 'independent') ? '（未命中，回退独立构造）' : '';
        rows.push(['递归构造（第17/18/61课）', `${data.freq} ← ${childTxt}${missTxt} · 覆盖 ${covTxt}`]);
      }
    }
    if (assoc && assoc.available) {
      const cands = Array.isArray(assoc.candidates) ? assoc.candidates : [];
      rows.push(['结合律重组（第33/36课）', `${assoc.changed ? '已改变默认分解' : '与默认分解一致'} · 选定 ${assoc.selected_id || '-'} · 候选 ${assoc.candidates_total !== undefined ? assoc.candidates_total : cands.length}`]);
    }
    els.structureInfo.innerHTML = rows.length
      ? rows.map(([k, v]) => `<div class="info-row"><span class="info-label">${k}</span><span class="info-val">${v}</span></div>`).join('')
      : '<span class="muted">暂无结构数据</span>';
    renderLessonCard(lr, d30);

    // 108课增强卡片：递归构造链 / 结合律动态重组 / 严格二类口径
    renderRecursiveCard(recInfo, pc, data);
    renderAssociativityCard(assoc, childAssoc, pc);
    renderStrictCard((data && data.strict_bsp) || (rep && rep.strict_bsp), data, rep);

    if (rep && rep.signals && rep.signals.length) {
      els.signalList.innerHTML = rep.signals.slice(0, 10).map((s) => {
        const tags = [];
        if (s.strict_tag) tags.push(`<span class="lesson-tag ok">${escapeHtml(s.strict_tag)}</span>`);
        if (s.loose_tag) tags.push(`<span class="lesson-tag warn">${escapeHtml(s.loose_tag)}</span>`);
        if (s.rel_b1 && s.rel_b1.label) tags.push(`<span class="signal-rel">关联 ${escapeHtml(s.rel_b1.label)}@${fmt(s.rel_b1.price)}</span>`);
        return `
        <div class="signal-item">
          <div class="signal-head">
            <span class="signal-name"><span class="badge ${directionClass(s.direction)}">${directionZh(s.direction)}</span>${escapeHtml(s.name)}</span>
            <span class="signal-score">${fmt(s.score, 0)}</span>
          </div>
          ${tags.length ? `<div class="signal-tags">${tags.join('')}</div>` : ''}
          <div class="signal-desc">${escapeHtml(s.desc || s.description || '')}</div>
        </div>
      `;
      }).join('');
    } else {
      els.signalList.innerHTML = '<span class="muted">暂无信号</span>';
    }
    if (rep && rep.boundaries && rep.boundaries.length) {
      els.boundaryList.innerHTML = rep.boundaries.slice(0, 10).map((b) => `<div class="boundary-item">${escapeHtml(b)}</div>`).join('');
    } else {
      els.boundaryList.innerHTML = '<span class="muted">暂无边界</span>';
    }
  }

  // 第46/93/106/107/108课原文规则状态卡片
  function renderLessonCard(lr, d30) {
    if (!els.lessonCard || !els.lessonRulesInfo) return;
    lr = lr || {};
    d30 = d30 || {};
    const ma = lr.ma_rotation || {};
    const bi93 = lr.bi_state_10 || {};
    const tf = lr.trend_formation || {};
    const bt = lr.bottom_top || {};
    const blocks = [];
    const row = (k, v) => `<div class="lesson-row"><span class="k">${escapeHtml(k)}</span><span class="v">${v}</span></div>`;
    const txt = (v) => escapeHtml(v === null || v === undefined || v === '' ? '-' : v);
    const tag = (ok, s) => `<span class="lesson-tag ${ok === true ? 'ok' : ok === false ? 'bad' : 'warn'}">${escapeHtml(s || '')}</span>`;

    // 第46课
    if (d30.available || d30.label) {
      let h = '<div class="lesson-head">第46课 · 每日走势分类（30分钟K线）</div>';
      if (d30.available) {
        const pct = (d30.change_pct === null || d30.change_pct === undefined) ? '' : `（${Number(d30.change_pct) >= 0 ? '+' : ''}${fmt(d30.change_pct, 2)}%）`;
        h += row('日期', `${txt(d30.date)}${d30.complete === false ? '（未收盘）' : ''} ${txt(d30.label || d30.type_zh)}${pct}`);
        h += row('走势类型 / 平衡', `${txt(d30.type_zh || d30.type)}${d30.balance ? ' · ' + txt(d30.balance) : ''}${d30.subtype ? ' · ' + txt(d30.subtype) : ''}`);
        if (d30.strength_note) h += `<div class="lesson-note">${escapeHtml(d30.strength_note)}</div>`;
        if (d30.note) h += `<div class="lesson-note">${escapeHtml(d30.note)}</div>`;
        const recent = (d30.recent || []).slice(-5);
        if (recent.length) {
          h += '<table class="lesson-table"><tr><th>日期</th><th>分类</th><th>收盘</th></tr>';
          recent.forEach((it) => {
            h += `<tr><td>${escapeHtml(String(it.date || '').slice(5))}</td><td style="text-align:left">${escapeHtml(it.label || it.type_zh || '')}</td><td>${fmt(it.close)}</td></tr>`;
          });
          h += '</table>';
        }
      } else {
        h += `<div class="lesson-note">${escapeHtml(d30.note || d30.label || '数据不足')}</div>`;
      }
      blocks.push(`<div class="lesson-block">${h}</div>`);
    }

    // 第93课
    if (bi93.available) {
      let h = '<div class="lesson-head">第93课 · 笔的完全分类与力度（当下位置）</div>';
      h += row('笔的完全分类', `${txt(bi93.state)} ${txt(bi93.state_zh)}${bi93.direction_zh ? ' · 方向 ' + txt(bi93.direction_zh) : ''}${bi93.is_10 ? tag(false, '可能是第10种情况') : ''}`);
      const f = (o) => (o && o.available) ? `${fmt(o.ratio, 3)}（本段/前段，${o.count || 0}段，未完成${o.last_in_progress ? '是' : '否'}）` : '-';
      h += row('向上笔力度比（MACD面积）', txt(f(bi93.up_force)));
      h += row('向下笔力度比（MACD面积）', txt(f(bi93.down_force)));
      if (bi93.scenario_zh) h += row('情景', txt(bi93.scenario_zh));
      if (bi93.signal_zh) h += row('信号', tag(bi93.signal === 'buy' ? true : bi93.signal === 'sell' ? false : null, bi93.signal_zh));
      if (bi93.text) h += `<div class="lesson-note">${escapeHtml(bi93.text)}</div>`;
      if (bi93.note) h += `<div class="lesson-note">${escapeHtml(bi93.note)}</div>`;
      blocks.push(`<div class="lesson-block">${h}</div>`);
    }

    // 第106课
    if (ma.available) {
      let h = '<div class="lesson-head">第106课 · 均线轮动与强弱分类</div>';
      h += row('当前分类', `${txt(ma.class_zh || ma.short_zh)}${ma.anchor_date ? `（锚定低点 ${txt(ma.anchor_date)}）` : ''}`);
      const periods = ma.periods || [];
      const vals = ma.ma_values || {};
      const above = ma.above_now || {};
      if (periods.length) {
        h += '<table class="lesson-table"><tr><th>均线</th>' + periods.map((p) => `<th>${p}日</th>`).join('') + '</tr>';
        h += '<tr><td>均线值</td>' + periods.map((p) => `<td>${fmt(vals[String(p)])}</td>`).join('') + '</tr>';
        h += '<tr><td>站上</td>' + periods.map((p) => `<td>${above[String(p)] === true ? '✓' : above[String(p)] === false ? '×' : '-'}</td>`).join('') + '</tr>';
        h += '</table>';
      }
      if (ma.note) h += `<div class="lesson-note">${escapeHtml(ma.note)}</div>`;
      blocks.push(`<div class="lesson-block">${h}</div>`);
    }

    // 第107课
    if (tf.available) {
      let h = '<div class="lesson-head">第107课 · 趋势形成与反转（第一类/第三类买卖点）</div>';
      h += row('当前有效趋势', txt(tf.active_zh || '-'));
      const fmtTrend = (t) => {
        if (!t || !t.available) return '';
        let s = `<div class="lesson-event"><b>${txt(t.direction_zh || '')}</b> ${tag(t.status === 'formed' ? true : t.status === 'formed_then_reversed' ? false : null, t.status_zh || t.formed_zh || '')}`;
        if (t.base) s += `<div class="lesson-note">第一类${t.direction === 'up' ? '买点' : '卖点'}：${escapeHtml(t.base.type || '')} @${fmt(t.base.price)} (${escapeHtml(t.base.date || '')})</div>`;
        if (t.zs && t.zs.zg !== undefined) s += `<div class="lesson-note">参考中枢：ZD ${fmt(t.zs.zd)} / ZG ${fmt(t.zs.zg)}（${escapeHtml(t.zs.begin_date || '')} ~ ${escapeHtml(t.zs.end_date || '')}）</div>`;
        if (t.t3) s += `<div class="lesson-note">第三类${t.t3.is_buy ? '买点' : '卖点'}：${escapeHtml(t.t3.type || '')} @${fmt(t.t3.price)} (${escapeHtml(t.t3.date || '')})</div>`;
        if (t.post_divergence) s += `<div class="lesson-note">其后背驰：${escapeHtml(t.post_divergence.type || '')} @${fmt(t.post_divergence.price)} (${escapeHtml(t.post_divergence.date || '')})</div>`;
        if (t.opposite_t3) s += `<div class="lesson-note">反向第三类${t.opposite_t3.is_buy ? '买点' : '卖点'}：${escapeHtml(t.opposite_t3.type || '')} @${fmt(t.opposite_t3.price)} (${escapeHtml(t.opposite_t3.date || '')})</div>`;
        if (t.ended_by) s += `<div class="lesson-note">结束原因：${escapeHtml(t.ended_by)}${t.superseded_by ? '；已被' + (t.superseded_by === 'up' ? '向上' : t.superseded_by === 'down' ? '下降' : escapeHtml(t.superseded_by)) + '趋势取代' : ''}</div>`;
        if (t.note) s += `<div class="lesson-note">${escapeHtml(t.note)}</div>`;
        return s + '</div>';
      };
      const up = fmtTrend(tf.uptrend);
      const dn = fmtTrend(tf.downtrend);
      if (up) h += `<div class="lesson-events">${up}</div>`;
      if (dn) h += `<div class="lesson-events">${dn}</div>`;
      if (tf.note) h += `<div class="lesson-note">${escapeHtml(tf.note)}</div>`;
      blocks.push(`<div class="lesson-block">${h}</div>`);
    }

    // 第108课
    if (bt.available) {
      let h = '<div class="lesson-head">第108课 · 底部/顶部构造（分型区间与第一类买卖点）</div>';
      h += row('当前观察重点', `${txt(bt.active_zh || '-')}${bt.active_status_zh ? ' · ' + txt(bt.active_status_zh) : ''}${bt.active_stale ? '（信号已陈旧）' : ''}`);
      if (bt.active_signal_zh) h += row('信号', tag(bt.active_signal === 'buy' ? true : bt.active_signal === 'sell' ? false : null, bt.active_signal_zh + (bt.active_action ? '：' + bt.active_action : '')));
      const fmtSide = (s) => {
        if (!s || !s.available) return '';
        let o = `<div class="lesson-event"><b>${txt(s.type_zh || '')}</b> ${tag(s.status === 'completed' ? true : s.status === 'failed' ? false : null, s.status_zh || '')}`;
        if (s.event_date) o += `<span class="lesson-note">（事件日 ${escapeHtml(s.event_date)}，距今 ${s.bars_ago !== undefined ? s.bars_ago : '-'} 根${s.stale ? '，已陈旧' : ''}）</span>`;
        const fr = s.fractal || {};
        if (fr.low !== undefined && fr.high !== undefined) o += `<div class="lesson-note">分型区间 [${fmt(fr.low)}, ${fmt(fr.high)}]${fr.date ? '（' + escapeHtml(fr.date) + '）' : ''}；站上上沿=${s.fractal_stand ? '是' : '否'} / 跌破下沿=${s.fractal_break ? '是' : '否'}</div>`;
        if (s.b1) o += `<div class="lesson-note">第一类买点：${escapeHtml(s.b1.type || '')} @${fmt(s.b1.price)} (${escapeHtml(s.b1.date || '')})</div>`;
        if (s.s1) o += `<div class="lesson-note">第一类卖点：${escapeHtml(s.s1.type || '')} @${fmt(s.s1.price)} (${escapeHtml(s.s1.date || '')})</div>`;
        if (s.zs && s.zs.zg !== undefined) o += `<div class="lesson-note">中枢：ZD ${fmt(s.zs.zd)} / ZG ${fmt(s.zs.zg)}</div>`;
        if (s.first_t3) o += `<div class="lesson-note">第三类${s.first_t3.is_buy ? '买点' : '卖点'}：${escapeHtml(s.first_t3.type || '')} @${fmt(s.first_t3.price)} (${escapeHtml(s.first_t3.date || '')})</div>`;
        if (s.level_zh) o += `<div class="lesson-note">级别：${escapeHtml(s.level_zh)}${s.path ? '（路径 ' + escapeHtml(s.path) + '）' : ''}</div>`;
        if (s.note) o += `<div class="lesson-note">${escapeHtml(s.note)}</div>`;
        return o + '</div>';
      };
      const bot = fmtSide(bt.bottom);
      const top = fmtSide(bt.top);
      if (bot || top) h += `<div class="lesson-events">${bot}${top}</div>`;
      if (bt.text) h += `<div class="lesson-note">${escapeHtml(bt.text)}</div>`;
      blocks.push(`<div class="lesson-block">${h}</div>`);
    }

    if (!blocks.length) {
      els.lessonCard.classList.add('hidden');
      els.lessonRulesInfo.innerHTML = '—';
      return;
    }
    els.lessonCard.classList.remove('hidden');
    els.lessonRulesInfo.innerHTML = blocks.join('');
  }

  function renderParentChildCard(pcr) {
    const bsps = pcr.parent_bsps || [];
    const biRel = (pcr.parent_child_bi_state || {}).relation || {};
    const pState = (pcr.parent_child_bi_state || {}).parent || {};
    const cState = (pcr.parent_child_bi_state || {}).child || {};
    const chain = (pcr.recursive_chain || []).map((c) => `${c.parent_freq}→${c.child_freq}：${c.status}`).join('；');
    const pivotNote = pcr.parent_pivot ? pcr.parent_pivot.note : '';
    let html = '';
    html += `<div class="pc-summary">${escapeHtml(pcr.summary || '')}</div>`;
    html += `<div class="pc-linkage">联动结论：<b>${escapeHtml(pcr.linkage_status || '-')}</b><div class="pc-meta">${escapeHtml(pcr.linkage_detail || '')}</div></div>`;
    html += `<div class="pc-meta">父级 ${escapeHtml(pcr.parent_freq)}：${escapeHtml(pcr.parent_trend || '-')} ｜ 次级 ${escapeHtml(pcr.child_freq)}：${escapeHtml(pcr.child_trend || '-')}</div>`;
    if (biRel.relation) {
      html += `<div class="pc-meta">笔状态表里（第91课）：父 ${escapeHtml(pState.state || '-')} ${escapeHtml(pState.state_zh || '')} / 次级 ${escapeHtml(cState.state || '-')} ${escapeHtml(cState.state_zh || '')} → ${escapeHtml(biRel.relation || '')}</div>`;
    }
    if (pivotNote) html += `<div class="pc-meta">中枢递归：${escapeHtml(pivotNote)}</div>`;
    if (bsps.length) {
      html += '<div class="pc-bsp-list">';
      bsps.forEach((b, i) => {
        const cd = b.child_divergence || {};
        const cb = b.child_bsp;
        const divTxt = `${cd.kind || '-'}${cd.rate !== null && cd.rate !== undefined ? `(力度比${Number(cd.rate).toFixed(2)})` : ''}`;
        const full = matchParentBsp(b);
        const stTag = full ? (full.strict_tag || full.loose_tag || '') : '';
        const relTxt = full && full.rel_b1 && full.rel_b1.label ? ` · 关联${escapeHtml(full.rel_b1.label)}@${fmt(full.rel_b1.price)}` : '';
        html += `
          <div class="pc-bsp-item" data-idx="${i}">
            <div class="pc-bsp-head"><span>${escapeHtml(b.label)} @${fmt(b.price)}（${b.dt}）${b.sure ? '' : ' · 待确认'}${stTag ? ` <span class="pc-strict-tag">${escapeHtml(stTag)}</span>` : ''}${relTxt}</span><span>${b.confirmed ? '✅ 确认' : '待确认'}</span></div>
            <div class="pc-bsp-status">次级别：${escapeHtml(divTxt)}${cb ? ` + ${escapeHtml(cb.label)}@${fmt(cb.price)}` : ''} → ${escapeHtml(b.status)}</div>
          </div>`;
      });
      html += '</div>';
    }
    if (chain) html += `<div class="pc-chain">递归链：${escapeHtml(chain)}</div>`;
    els.parentChildInfo.innerHTML = html;
    els.parentChildInfo.querySelectorAll('.pc-bsp-item').forEach((el) => {
      el.addEventListener('click', () => selectParentBsp(Number(el.dataset.idx)));
    });
    els.pcBspSelect.innerHTML = bsps.map((b, i) => `<option value="${i}">${escapeHtml(b.label)} @${fmt(b.price)} ${b.dt}${b.sure ? '' : '（待确认）'} · ${escapeHtml(b.status)}</option>`).join('');
    els.pcBspSelect.disabled = !bsps.length;
  }

  function renderLevelInfluence(li) {
    if (!li) {
      els.liCard.classList.add('hidden');
      els.levelInfluenceInfo.innerHTML = '—';
      return;
    }
    els.liCard.classList.remove('hidden');
    let html = `<div class="li-composite">${escapeHtml(li.composite || '')}</div>`;
    if (li.level_states && li.level_states.length) {
      html += '<div class="li-section-title">各级别状态（小→大）</div>';
      html += '<table class="li-table"><thead><tr><th>级别</th><th>类型</th><th>笔状态</th><th>最新买卖点</th></tr></thead><tbody>';
      li.level_states.forEach((st) => {
        const b = st.latest_bsp;
        const btxt = b ? `${b.label}@${fmt(b.price)}` : '-';
        html += `<tr><td>${escapeHtml(st.freq)}</td><td>${escapeHtml(st.trend || '')}</td><td>${escapeHtml(st.bi_state || '')}</td><td>${escapeHtml(btxt)}</td></tr>`;
      });
      html += '</tbody></table>';
    }
    if (li.pair_relations && li.pair_relations.length) {
      html += '<div class="li-section-title">父级 ↔ 次级互相影响</div>';
      li.pair_relations.forEach((rel) => {
        const pb = rel.parent_bsp;
        const cd = rel.child_divergence || {};
        const cb = rel.child_bsp;
        const bsr = (rel.bi_state_relation || {}).relation || '';
        const divTxt = `${cd.kind || '-'}${cd.rate !== null && cd.rate !== undefined ? `(力度比${Number(cd.rate).toFixed(2)})` : ''}`;
        html += `<div class="li-pair">
          <div class="li-pair-head">${escapeHtml(rel.parent_freq)}→${escapeHtml(rel.child_freq)}：${escapeHtml(rel.mutual_state || '')}</div>
          <div class="li-pair-sub">大→小：${escapeHtml(rel.parent_constraint || '')}</div>
          <div class="li-pair-sub">${pb ? `父级买卖点 ${escapeHtml(pb.label)}@${fmt(pb.price)}；` : ''}次级别${escapeHtml(divTxt)}${cb ? ` + ${escapeHtml(cb.label)}@${fmt(cb.price)}` : ''}；笔状态表里：${escapeHtml(bsr)}</div>
        </div>`;
      });
    }
    if (li.chain_confirmations && li.chain_confirmations.length) {
      html += `<div class="li-section-title">区间套链：${escapeHtml(li.chain_status || '')}</div>`;
      li.chain_confirmations.forEach((c) => {
        const cd = c.child_divergence || {};
        const cb = c.child_bsp;
        const divTxt = `${cd.kind || '-'}${cd.rate !== null && cd.rate !== undefined ? `(力度比${Number(cd.rate).toFixed(2)})` : ''}`;
        html += `<div class="li-pair-sub">${escapeHtml(c.freq)}：${escapeHtml(divTxt)}${cb ? ` + ${escapeHtml(cb.label)}@${fmt(cb.price)}` : ''} → ${escapeHtml(c.status || '')}</div>`;
      });
    }
    if (li.small_to_large && li.small_to_large.detail) {
      html += `<div class="li-note">小转大（第44课）：${escapeHtml(li.small_to_large.detail)}</div>`;
    }
    if (li.high_to_low && li.high_to_low.summary) {
      html += `<div class="li-note">大→小约束（第91/102课）：${escapeHtml(li.high_to_low.summary)}</div>`;
    }
    if (li.recursive_checks && li.recursive_checks.length) {
      const ok = li.recursive_checks.filter((x) => x.status === 'ok').length;
      html += `<div class="li-note">递归构成校验（第17/18课）：${ok}/${li.recursive_checks.length} 对级别满足父中枢由次级别走势类型构成</div>`;
    }
    els.levelInfluenceInfo.innerHTML = html;
  }

  // =====================================================================
  // 父子级别联动
  // =====================================================================
  function showPcMode(on) {
    state.mode = on ? 'pc' : 'single';
    els.childPane.classList.toggle('hidden', !on);
    els.parentCaption.classList.toggle('hidden', !on);
    els.pcCard.classList.toggle('hidden', !on || !state.pcData);
    els.liCard.classList.toggle('hidden', !on || !state.pcData || !state.pcData.level_influence);
    if (!on) {
      els.childLegend.innerHTML = '';
    }
    parentView.resize();
    if (on) childView.resize();
    updateLegend();
  }

  function focusParentRange(sDt, eDt, label, marker, childCaptionText) {
    const pc = state.pcData;
    if (!pc) return;
    parentView.setHighlight({ s_dt: sDt, e_dt: eDt, label });
    childView.zoomToTimeRange(sDt, eDt, 14);
    childView.setMarker(marker || null);
    if (childCaptionText) els.childCaption.textContent = childCaptionText;
  }

  function selectParentBsp(idx) {
    const pc = state.pcData;
    if (!pc) return;
    const pcr = pc.parent_child || {};
    const bsps = pcr.parent_bsps || [];
    const b = bsps[idx];
    if (!b) return;
    state.selectedBspIndex = idx;
    els.pcBspSelect.value = String(idx);
    els.parentChildInfo.querySelectorAll('.pc-bsp-item').forEach((el) => {
      el.classList.toggle('active', Number(el.dataset.idx) === idx);
    });
    const label = `父级${b.label}@${fmt(b.price)}（${b.dt}）· 次级别${(b.child_divergence || {}).kind || '-'}`;
    let marker = null;
    if (b.child_bsp) marker = { dt: b.child_bsp.dt, label: `次级别${b.child_bsp.label}@${fmt(b.child_bsp.price)}` };
    focusParentRange(
      b.leg_s_dt,
      b.leg_e_dt,
      label,
      marker,
      `次级别 ${pc.child_freq}（对应父级别 ${b.leg_s_dt} ~ ${b.leg_e_dt} · ${b.label}）`
    );
  }

  function setupParentChild(pc, opts = {}) {
    const preserve = !!opts.preserveView;
    showPcMode(true);
    const p = pc.parent;
    const c = pc.child;
    const pcr = pc.parent_child || {};
    const rec = pc.recursive || {};
    const recUsed = rec.used || pc.parent_recursive || {};
    const recLevels = Array.isArray(rec.levels) ? rec.levels : [];
    const pRecLv = recLevels.find((lv) => lv && lv.parent_freq === p.freq);
    const pCov = recUsed.parent_coverage
      ? recCoverage({ coverage: recUsed.parent_coverage })
      : (pRecLv ? recCoverage(pRecLv) : null);
    const pCovTxt = pCov && pCov.ratio !== undefined && pCov.ratio !== null ? ` ${(Number(pCov.ratio) * 100).toFixed(1)}%` : '';
    const strictTxt = pc.strict_bsp && pc.strict_bsp.label ? ` · ${pc.strict_bsp.label}` : '';
    const lastShown = Number(els.lastSelect.value) || 600;
    const explicitTxt = recUsed.explicit_recursive ? ' · 显式次级别即时递归' : '';
    els.parentCaption.textContent = `父级别 ${p.freq} · ${p.source} · ${p.bar_count}根${recUsed.recursive_level_used ? ` · 递归构造(覆盖${pCovTxt})` : ''}${explicitTxt}${strictTxt}`;
    els.childCaption.textContent = `次级别 ${c.freq} · ${c.source} · ${c.bar_count}根${rec.available ? ' · 递归链内' : ''}`;
    els.chartMeta.textContent = `${pc.symbol} · 父级 ${p.freq} / 次级 ${c.freq} · pytdx 全量（1m/5m/15m/30m/60m/日线${rec.available && rec.levels && rec.levels.length > 6 ? '+周/月' : ''}）· 父${p.bar_count}根 / 次${c.bar_count}根 · 默认显示最近${lastShown}根${explicitTxt}${recUsed.recursive_level_used ? ` · 递归覆盖${pCovTxt}` : ''}`;
    parentView.setData(p, { compact: true, reset: !preserve, initialCount: lastShown });
    childView.setData(c, { compact: true, reset: !preserve, initialCount: lastShown });
    renderLevelInfluence(pc.level_influence);
    state.loaded = {
      mode: 'pc',
      symbol: pc.symbol || p.symbol || '',
      freq: p.freq,
      child: c.freq,
      last: String(lastShown),
    };
    if (preserve) {
      // 自动刷新：保持缩放/拖动位置，只刷新当前选中买卖点的高亮与次级别标记（不改缩放）
      const bsps = pcr.parent_bsps || [];
      if (bsps.length) {
        const idx = clamp(Number(state.selectedBspIndex) || 0, 0, bsps.length - 1);
        const b = bsps[idx];
        if (b) {
          const label = `父级${b.label}@${fmt(b.price)}（${b.dt}）· 次级别${(b.child_divergence || {}).kind || '-'}`;
          let marker = null;
          if (b.child_bsp) marker = { dt: b.child_bsp.dt, label: `次级别${b.child_bsp.label}@${fmt(b.child_bsp.price)}` };
          parentView.setHighlight({ s_dt: b.leg_s_dt, e_dt: b.leg_e_dt, label });
          childView.setHighlight({ s_dt: b.leg_s_dt, e_dt: b.leg_e_dt, label: `次级别 ${c.freq}（对应父级别 ${b.leg_s_dt} ~ ${b.leg_e_dt} · ${b.label}）` });
          childView.setMarker(marker);
        }
      }
      return;
    }
    const bsps = pcr.parent_bsps || [];
    if (bsps.length) {
      selectParentBsp(0);
    } else {
      const legs = pcr.parent_legs || [];
      const leg = legs.find((x) => x.level === 'bi') || legs[0];
      if (leg) {
        focusParentRange(
          leg.s_dt,
          leg.e_dt,
          `父级${leg.level} ${leg.s_dt}~${leg.e_dt} · 次级别${(leg.child_divergence || {}).kind || '-'}`,
          null,
          `次级别 ${c.freq}（对应父级别 ${leg.s_dt} ~ ${leg.e_dt}）`
        );
      } else {
        childView.resetView();
      }
    }
  }

  // =====================================================================
  // 日线交易决策面板（/api/trade_view 轻量路径）
  // =====================================================================
  const TV_EMPTY_CLASS = { yes: 'tv-good', conditional: 'tv-warn', no: 'tv-bad' };
  const TV_HOLD_CLASS = { hold: 'tv-info', reduce: 'tv-warn', take_profit: 'tv-warn', sell: 'tv-bad', stop_out: 'tv-bad' };
  const TV_HOLD_SHORT = { hold: '持有', reduce: '减仓', take_profit: '止盈', sell: '卖出', stop_out: '止损/清仓' };
  const TV_ALIGN_CLASS = { same: 'tv-align-same', mixed: 'tv-align-mixed', against: 'tv-align-against' };
  const TV_STEP_CLASS = { ok: 'tv-step-ok', warn: 'tv-step-warn', info: 'tv-step-info' };
  const TV_CONF_LABEL = { low: '低', medium: '中', high: '高' };

  const tvEsc = (v) => escapeHtml(v === null || v === undefined ? '' : String(v));
  const tvHas = (v) => v !== null && v !== undefined && v !== '';
  const tvNum = (v, d = 2) => (tvHas(v) && !Number.isNaN(Number(v)) ? Number(v).toFixed(d) : '-');
  const tvPct = (v) => (tvHas(v) && !Number.isNaN(Number(v)) ? `${Number(v) > 0 ? '+' : ''}${Number(v).toFixed(1)}%` : '');
  const tvColHead = (title, badgeHtml) => `<div class="tv-col-title"><span>${tvEsc(title)}</span>${badgeHtml || ''}</div>`;
  const tvMiniRow = (k, html) => `<div class="tv-row"><span class="k">${tvEsc(k)}</span><span class="v">${html}</span></div>`;
  const tvKv = (k, html) => `<div class="tv-kv"><span class="k">${tvEsc(k)}</span><span class="v">${html}</span></div>`;
  const tvMore = (summary, html) => `<details class="tv-more"><summary>${tvEsc(summary)}</summary>${html}</details>`;

  function tvScoreRow(sc) {
    sc = sc || {};
    const cell = (label, value, cls) => `<span class="tv-score ${cls}"><b>${tvNum(value, 1)}</b> ${label}</span>`;
    let html = '<div class="tv-score-row">'
      + cell('机会', sc.opportunity, 'opp')
      + cell('风险', sc.risk, 'risk')
      + cell('净分', sc.net, 'net');
    if (tvHas(sc.rr)) html += cell('盈亏比', sc.rr, 'net');
    html += '</div>';
    if (sc.confidence) html += `<div class="tv-muted">置信度：${tvEsc(TV_CONF_LABEL[sc.confidence] || sc.confidence)}</div>`;
    return html;
  }

  // 顶部「空仓视角」卡片用的四项评分（机会/风险/净分/盈亏比），与空仓列同款胶囊。
  // 缺字段时不硬凑“-”，全部缺失返回空串，由 CSS :empty 隐藏。
  function tvScoreChips(sc, rrFallback) {
    sc = sc || {};
    const rr = tvHas(sc.rr) ? sc.rr : rrFallback;
    const cell = (label, value, cls) => `<span class="tv-score ${cls}"><b>${tvNum(value, 1)}</b> ${label}</span>`;
    const parts = [];
    if (tvHas(sc.opportunity)) parts.push(cell('机会', sc.opportunity, 'opp'));
    if (tvHas(sc.risk)) parts.push(cell('风险', sc.risk, 'risk'));
    if (tvHas(sc.net)) parts.push(cell('净分', sc.net, 'net'));
    if (tvHas(rr)) parts.push(cell('盈亏比', rr, 'net'));
    return parts.join('');
  }

  function tvPoints(list) {
    const arr = Array.isArray(list)
      ? list.filter((x) => x && (typeof x === 'string' ? x : (x.text || x.detail || x.name)))
      : [];
    if (!arr.length) return '';
    return '<ul class="tv-points">' + arr.map((x) => {
      if (typeof x === 'string') return `<li><span>${tvEsc(x)}</span></li>`;
      const src = x.source || x.level || x.title || x.date || x.name || '';
      return `<li>${src ? `<span class="tv-src">${tvEsc(src)}</span>` : ''}<span>${tvEsc(x.text || x.detail || '')}</span></li>`;
    }).join('') + '</ul>';
  }

  function tvList(list) {
    const arr = Array.isArray(list) ? list.filter((x) => tvHas(x) || (x && typeof x === 'object')) : [];
    if (!arr.length) return '';
    return '<ul class="tv-points">' + arr.map((x) => {
      const txt = typeof x === 'string' ? x : (x.text || x.detail || x.name || '');
      return `<li><span>${tvEsc(txt)}</span></li>`;
    }).join('') + '</ul>';
  }

  function tvLevelChips(list, cls, max = 4) {
    const arr = (Array.isArray(list) ? list : []).filter((x) => x && tvHas(x.price)).slice(0, max);
    if (!arr.length) return '';
    return arr.map((x) => {
      const tip = [x.name, x.source].filter(Boolean).join(' · ');
      const dist = tvHas(x.distance_pct) ? ` ${tvPct(x.distance_pct)}` : '';
      return `<span class="tv-lvl ${cls}" title="${tvEsc(tip)}"><b>${tvNum(x.price)}</b>${dist}</span>`;
    }).join('');
  }

  function setTradePanelVisible(on) {
    if (!els.tradeViewPanel) return;
    els.tradeViewPanel.classList.toggle('hidden', !on);
  }

  function toggleTradePanel() {
    if (!els.tradeViewPanel || els.tradeViewPanel.classList.contains('hidden')) return;
    const collapsed = !els.tradeViewPanel.classList.contains('tv-collapsed');
    els.tradeViewPanel.classList.toggle('tv-collapsed', collapsed);
    els.tvToggle.textContent = collapsed ? '展开详情' : '收起详情';
  }

  function renderTradeUnavailable(tv, fallbackMsg) {
    if (!els.tradeViewPanel) return;
    setTradePanelVisible(true);
    els.tvSymbol.textContent = '';
    els.tvAsOf.textContent = '';
    els.tvPhase.textContent = '不可用';
    els.tvHeadline.textContent = '交易决策视图暂不可用';
    els.tvVerdictEmpty.className = 'tv-verdict';
    els.tvEmptyBadge.textContent = '—';
    els.tvEmptySub.textContent = '—';
    if (els.tvEmptyPlan) els.tvEmptyPlan.textContent = '';
    if (els.tvEmptyStats) els.tvEmptyStats.innerHTML = '';
    els.tvVerdictHold.className = 'tv-verdict';
    els.tvHoldBadge.textContent = '—';
    els.tvHoldSub.textContent = '—';
    const detail = tv ? (tv.error || tv.note || '') : '';
    const msg = [fallbackMsg ? `已回退旧版视图：${fallbackMsg}` : '', detail].filter(Boolean).join('；')
      || '请稍后重试，或切换子级别 / 取消父子级别使用单级别视图。';
    els.tvNotice.textContent = msg;
    els.tvNotice.classList.remove('hidden');
    els.tvGrid.classList.add('hidden');
    els.tvExtra.classList.add('hidden');
  }

  function renderTradePanel(tv) {
    if (!els.tradeViewPanel) return;
    if (!tv || tv.available === false) {
      renderTradeUnavailable(tv, '');
      return;
    }
    setTradePanelVisible(true);
    els.tradeViewPanel.classList.remove('tv-loading');
    const sn = tv.structure_now || {};
    const ep = tv.empty_position || {};
    const hd = tv.holding || {};
    const jt = tv.joint || {};
    const plan = ep.plan || {};
    const emCls = TV_EMPTY_CLASS[ep.worth_buying] || 'tv-warn';
    const hdCls = TV_HOLD_CLASS[hd.action] || 'tv-info';
    const alCls = TV_ALIGN_CLASS[jt.alignment] || 'tv-align-mixed';

    els.tvSymbol.textContent = `${tv.symbol || ''} · ${tv.freq || '日线'}`;
    els.tvAsOf.textContent = `截止 ${tv.as_of || '-'} · 现价 ${tvNum(tv.current_price)}`;
    els.tvPhase.textContent = sn.phase_zh || sn.phase || '—';
    els.tvHeadline.textContent = tv.headline || '';

    els.tvVerdictEmpty.className = `tv-verdict ${emCls}`;
    els.tvEmptyBadge.textContent = ep.worth_buying_zh || '—';
    els.tvEmptySub.textContent = ep.verdict_zh || '—';
    if (els.tvEmptyPlan) els.tvEmptyPlan.textContent = plan.action_zh || ep.one_liner || '';
    if (els.tvEmptyStats) els.tvEmptyStats.innerHTML = tvScoreChips(ep.score, plan.rr);
    els.tvVerdictHold.className = `tv-verdict ${hdCls}`;
    els.tvHoldBadge.textContent = TV_HOLD_SHORT[hd.action] || hd.action_zh || hd.action || '—';
    els.tvHoldSub.textContent = hd.action_zh || hd.one_liner || '—';
    els.tvNotice.classList.add('hidden');
    els.tvNotice.textContent = '';
    els.tvGrid.classList.remove('hidden');
    els.tvExtra.classList.remove('hidden');

    // ① 结构定位
    let s = tvColHead('① 结构定位', `<span class="tv-badge tv-neutral">${tvEsc(sn.phase_zh || '')}</span>`);
    if (sn.label) s += `<div class="tv-label">${tvEsc(sn.label)}</div>`;
    if (sn.summary) s += `<div class="tv-summary">${tvEsc(sn.summary)}</div>`;
    const steps = Array.isArray(sn.steps) ? sn.steps : [];
    if (steps.length) {
      s += '<div class="tv-steps">' + steps.map((st) => `<div class="tv-step ${TV_STEP_CLASS[st.status] || ''}"><span class="tv-dot"></span><b>${tvEsc(st.title || '')}</b><span class="tv-step-text">${tvEsc(st.text || '')}</span></div>`).join('') + '</div>';
    }
    const sup = tvLevelChips(sn.support, 'sup', 4);
    const res = tvLevelChips(sn.resistance, 'res', 4);
    if (sup || res) {
      s += `<div class="tv-levels">${res ? `<span class="tv-muted">压力</span>${res}` : ''}${sup ? `<span class="tv-muted">支撑</span>${sup}` : ''}</div>`;
    }
    const sRows = [];
    if (sn.latest_bi && sn.latest_bi.text) sRows.push(['最新笔', sn.latest_bi.text]);
    if (sn.latest_seg && sn.latest_seg.text) sRows.push(['最新线段', sn.latest_seg.text]);
    if (sn.active_zs && sn.active_zs.text) sRows.push(['最近中枢', sn.active_zs.text]);
    if (sn.zs_relation) sRows.push(['中枢关系', sn.zs_relation]);
    if (sn.bi_state && sn.bi_state.text) sRows.push(['笔状态', sn.bi_state.text]);
    if (sn.divergence && sn.divergence.text) sRows.push(['背驰', sn.divergence.text]);
    if (Array.isArray(sn.bsp_recent) && sn.bsp_recent.length) {
      sRows.push(['近端买卖点', sn.bsp_recent.map((b) => (b && b.text) || `${(b && (b.label || b.name)) || ''}@${tvNum(b && b.price)}`).filter(Boolean).join('；')]);
    }
    if (Array.isArray(sn.price_events) && sn.price_events.length) {
      sRows.push(['价格事件', sn.price_events.map((e) => (e && e.text) || `${(e && e.date) || ''} ${tvNum(e && e.price)}`).filter(Boolean).join('；')]);
    }
    if (sn.invalidation && sn.invalidation.text) sRows.push(['失效位', sn.invalidation.text]);
    if (sRows.length) {
      s += tvMore('最新笔 / 线段 / 中枢 / 背驰 / 近端形态', `<div class="tv-mini">${sRows.map(([k, v]) => tvMiniRow(k, tvEsc(v))).join('')}</div>`);
    }
    els.tvColStructure.innerHTML = s;

    // ② 空仓视角
    let e = tvColHead('② 空仓视角', `<span class="tv-badge ${emCls}">${tvEsc(ep.worth_buying_zh || '—')}</span>`);
    if (ep.one_liner) e += `<div class="tv-oneliner">${tvEsc(ep.one_liner)}</div>`;
    if (plan.action_zh) e += `<div class="tv-action">${tvEsc(plan.action_zh)}</div>`;
    e += tvScoreRow(ep.score || {});
    const ez = Array.isArray(plan.entry_zone) && plan.entry_zone.length >= 2
      ? `${tvNum(plan.entry_zone[0])}–${tvNum(plan.entry_zone[1])}` : '—';
    const tgts = Array.isArray(plan.targets) ? plan.targets.filter((t) => t && tvHas(t.price)) : [];
    const tgtHtml = tgts.length
      ? tgts.map((t) => `<span class="tv-lvl res"><b>${tvNum(t.price)}</b>${tvHas(t.pct) ? ` ${tvPct(t.pct)}` : ''}</span>`).join('')
      : '—';
    e += '<div class="tv-plan-grid">';
    e += `<div><span>入场区</span><b>${ez}</b></div>`;
    e += `<div><span>止损</span><b class="tv-bad-text">${tvNum(plan.stop)}</b></div>`;
    e += `<div style="grid-column: span 2"><span>目标</span><div class="tv-levels" style="margin-top:0">${tgtHtml}</div></div>`;
    e += `<div><span>仓位</span><b>${tvEsc(plan.position_zh || '—')}</b></div>`;
    e += `<div><span>盈亏比</span><b>${tvHas(plan.rr) ? tvNum(plan.rr) : '—'}</b></div>`;
    e += '</div>';
    if (plan.trigger) e += tvKv('触发', tvEsc(plan.trigger));
    let eDet = '';
    if (ep.why) eDet += `<div class="tv-muted">${tvEsc(ep.why)}</div>`;
    if (Array.isArray(plan.conditions) && plan.conditions.length) eDet += `<div class="tv-sub-title">触发条件</div>${tvList(plan.conditions)}`;
    if (Array.isArray(plan.invalidate) && plan.invalidate.length) eDet += `<div class="tv-sub-title">失效条件</div>${tvList(plan.invalidate)}`;
    if (plan.stop_zh) eDet += tvKv('止损说明', tvEsc(plan.stop_zh));
    if (ep.if_not_now) eDet += tvKv('现在', tvEsc(ep.if_not_now));
    if (ep.opportunity) {
      eDet += `<div class="tv-sub-title">机会依据（${tvNum(ep.opportunity.score, 1)} · ${tvEsc(ep.opportunity.level_zh || '')}）</div>${tvPoints(ep.opportunity.points)}`;
    }
    if (ep.risk) {
      eDet += `<div class="tv-sub-title">风险依据（${tvNum(ep.risk.score, 1)} · ${tvEsc(ep.risk.level_zh || '')}）</div>${tvPoints(ep.risk.points)}`;
    }
    if (eDet) e += tvMore('依据与条件（触发 / 失效 / 机会 / 风险）', eDet);
    els.tvColEmpty.innerHTML = e;

    // ③ 持仓视角
    let h = tvColHead('③ 持仓视角', `<span class="tv-badge ${hdCls}">${tvEsc(TV_HOLD_SHORT[hd.action] || hd.action_zh || '—')}</span>`);
    if (hd.one_liner) h += `<div class="tv-oneliner">${tvEsc(hd.one_liner)}</div>`;
    if (hd.action_zh) h += `<div class="tv-action">${tvEsc(hd.action_zh)}</div>`;
    const df = hd.defend || {};
    const hs = hd.hard_stop || {};
    if (tvHas(df.price) || tvHas(hs.price)) {
      h += '<div class="tv-mini">';
      if (tvHas(df.price)) h += tvMiniRow('防守位', `<b class="tv-bad-text">${tvNum(df.price)}</b> ${tvEsc(df.name || '')}`);
      if (tvHas(hs.price)) h += tvMiniRow('硬止损', `<b class="tv-bad-text">${tvNum(hs.price)}</b> ${tvEsc(hs.name || '')}`);
      h += '</div>';
    }
    const sells = Array.isArray(hd.sell_triggers) ? hd.sell_triggers.filter((x) => x && (x.text || tvHas(x.price))) : [];
    if (sells.length) h += tvKv('卖出触发', tvPoints(sells));
    if (Array.isArray(hd.hold_conditions) && hd.hold_conditions.length) h += tvKv('持有条件', tvList(hd.hold_conditions));
    let hDet = '';
    if (df.text) hDet += tvKv('防守说明', tvEsc(df.text));
    if (hs.text) hDet += tvKv('硬止损说明', tvEsc(hs.text));
    const tps = Array.isArray(hd.take_profit) ? hd.take_profit.filter((t) => t && tvHas(t.price)) : [];
    if (tps.length) {
      hDet += `<div class="tv-sub-title">分批止盈</div><div class="tv-levels">${tps.map((t) => `<span class="tv-lvl res"><b>${tvNum(t.price)}</b>${tvHas(t.pct) ? ` ${tvPct(t.pct)}` : ''}${t.name ? ` ${tvEsc(t.name)}` : ''}</span>`).join('')}</div>`;
    }
    const costs = Array.isArray(hd.cost_scenarios) ? hd.cost_scenarios.filter((c) => c && (c.range || c.advice_zh)) : [];
    if (costs.length) {
      hDet += `<div class="tv-sub-title">成本情景</div>${costs.map((c) => tvMiniRow(c.range || '—', tvEsc(c.advice_zh || ''))).join('')}`;
    }
    if (hd.opportunity) hDet += `<div class="tv-sub-title">持仓机会（${tvNum(hd.opportunity.score, 1)} · ${tvEsc(hd.opportunity.level_zh || '')}）</div>${tvPoints(hd.opportunity.points)}`;
    if (hd.risk) hDet += `<div class="tv-sub-title">持仓风险（${tvNum(hd.risk.score, 1)} · ${tvEsc(hd.risk.level_zh || '')}）</div>${tvPoints(hd.risk.points)}`;
    if (hDet) h += tvMore('止盈 / 成本情景 / 防守依据', hDet);
    els.tvColHold.innerHTML = h;

    // ④ 父子联合
    let j = tvColHead('④ 父子联合', `<span class="tv-badge ${alCls}">${tvEsc(jt.alignment_zh || jt.alignment || '—')}</span>`);
    if (jt.conclusion) j += `<div class="tv-joint-concl">${tvEsc(jt.conclusion)}</div>`;
    const fa = jt.father || null;
    if (fa) {
      j += `<div class="tv-joint-father"><div class="tv-joint-head"><span class="tv-tag">父级</span><span>${tvEsc(fa.freq || '')} · ${tvEsc(fa.trend_zh || '')}</span><span class="tv-badge tv-neutral">${tvEsc(fa.bias || '')}</span></div>`;
      if (fa.label) j += `<div class="tv-label">${tvEsc(fa.label)}</div>`;
      if (fa.text) j += `<div class="tv-summary">${tvEsc(fa.text)}</div>`;
      j += '</div>';
    }
    const kids = Array.isArray(jt.child) ? jt.child.filter(Boolean) : [];
    kids.forEach((c) => {
      const cfCls = `tv-cf-${c.confirm || 'not_yet'}`;
      j += `<div class="tv-joint-child"><div class="tv-joint-head"><span class="tv-tag">${tvEsc(c.freq || '')}</span><span class="tv-confirm ${cfCls}">${tvEsc(c.confirm_zh || c.confirm || '')}</span></div>`;
      if (c.label) j += `<div class="tv-label">${tvEsc(c.label)}${c.trend_zh ? `（${tvEsc(c.trend_zh)}）` : ''}</div>`;
      if (c.text) j += `<div class="tv-summary">${tvEsc(c.text)}</div>`;
      const basis = Array.isArray(c.basis) ? c.basis.filter(Boolean) : [];
      if (basis.length) j += `<div class="tv-muted">依据：${tvEsc(basis.join('；'))}</div>`;
      const cbi = c.latest_bi || {};
      if (cbi.end_dt) j += `<div class="tv-muted">最新笔：${tvEsc(cbi.direction_zh || '')} ${tvNum(cbi.begin)}→${tvNum(cbi.end)}（${tvEsc(cbi.end_dt)}${cbi.is_sure ? '' : ' · 未确认'}）</div>`;
      const czs = c.zs || {};
      if (tvHas(czs.zd) && tvHas(czs.zg)) j += `<div class="tv-muted">最近中枢：ZD ${tvNum(czs.zd)} / ZG ${tvNum(czs.zg)}（${tvEsc(czs.sdt || '')} ~ ${tvEsc(czs.edt || '')}）</div>`;
      j += '</div>';
    });
    const auxs = Array.isArray(jt.aux) ? jt.aux.filter(Boolean) : [];
    if (auxs.length) {
      j += '<div class="tv-joint-aux">' + auxs.map((a) => {
        const txt = a.text || a.label || '';
        return `<div><span class="tv-tag">${tvEsc(a.freq || '')}</span>${tvEsc(a.trend_zh || '')} · <b>${tvEsc(a.bias_zh || a.bias || '')}</b>${txt ? ` — ${tvEsc(txt)}` : ''}</div>`;
      }).join('') + '</div>';
    }
    const keys = Array.isArray(jt.keys) ? jt.keys.filter(Boolean) : [];
    if (keys.length) j += `<div class="tv-sub-title">关键价位</div><div class="tv-levels">${keys.map((k) => `<span class="tv-key">${tvEsc(k)}</span>`).join('')}</div>`;
    els.tvColJoint.innerHTML = j;

    renderTradeExtra(tv);
  }

  function renderTradeExtra(tv) {
    if (!els.tvExtra || !els.tvExtraBody) return;
    const notes = Array.isArray(tv.risk_notes) ? tv.risk_notes.filter(Boolean) : [];
    const method = tv.method || {};
    const rules = Array.isArray(method.rules) ? method.rules.filter(Boolean) : [];
    const win = tv.window || {};
    const hasWin = tvHas(win.parent_bars);
    if (!notes.length && !method.summary && !rules.length && !hasWin) {
      els.tvExtra.classList.add('hidden');
      els.tvExtraBody.innerHTML = '';
      return;
    }
    let html = '';
    if (notes.length) html += `<div class="tv-sub-title">风险提示</div>${tvList(notes)}`;
    if (method.summary || rules.length) {
      html += '<div class="tv-sub-title">方法说明</div>';
      if (method.summary) html += `<div class="tv-muted">${tvEsc(method.summary)}</div>`;
      if (rules.length) html += tvList(rules);
    }
    if (hasWin) {
      const cw = win.child || {};
      const aw = win.child_aux || {};
      const rows = [
        ['父级日线', `全量 ${win.parent_bars} 根（${win.parent_start || '-'} ~ ${win.parent_end || '-'}）`],
        ['最近段', `自 ${win.recent_start || '-'} 起，共 ${win.recent_bars || '-'} 根`],
      ];
      if (tvHas(cw.bars)) rows.push([`次级 ${cw.freq || ''}`, `${cw.bars} 根（${cw.start || '-'} ~ ${cw.end || '-'}）自动窗口：${cw.reason || '-'}`]);
      if (tvHas(aw.bars)) rows.push([`辅助 ${aw.freq || ''}`, `${aw.bars} 根（${aw.start || '-'} ~ ${aw.end || '-'}）`]);
      const auxs = Array.isArray(win.aux) ? win.aux.filter((a) => a && tvHas(a.bars)) : [];
      auxs.forEach((a) => rows.push([a.freq || '辅助', `由日线重采样 ${a.bars} 根（${a.start || '-'} ~ ${a.end || '-'}）`]));
      rows.push(['说明', '轻量路径：日线全量 + 60m/30m 按需窗口 + 周/月重采样；未构建六级别递归链，图表父级为日线全量、次级为确认窗口。']);
      html += `<div class="tv-sub-title">数据窗口（轻量路径）</div><div class="tv-mini">${rows.map(([k, v]) => tvMiniRow(k, tvEsc(v))).join('')}</div>`;
    }
    els.tvExtraBody.innerHTML = html;
    els.tvExtra.classList.remove('hidden');
  }

  function applyTradeView(payload, last, opts = {}) {
    const preserve = !!opts.preserveView;
    const tv = payload.trade_view;
    const parent = payload.chart.parent;
    const child = payload.chart.child;
    const win = tv.window || {};
    const lastShown = Number(last) || 600;
    state.data = parent;
    state.pcData = null;
    state.tradeView = tv;
    state.tradeMeta = payload.meta || {};
    state.tradeFallbackMsg = '';
    state.pcFallbackMsg = '';
    state.loaded = {
      mode: 'trade',
      symbol: payload.symbol || parent.symbol || '',
      freq: parent.freq || '1d',
      child: child.freq || '60m',
      last: String(lastShown),
    };
    showPcMode(true);
    const childFreqTxt = child.freq || '60分钟';
    const auxFreqTxt = payload.chart.child_aux_freq || '';
    const childWin = win.child || {};
    const auxWin = win.child_aux || {};
    els.parentCaption.textContent = `父级别 ${parent.freq} · ${parent.source} · ${parent.bar_count}根 · 默认显示最近${lastShown}根（全量可缩放）`;
    els.childCaption.textContent = `次级别 ${childFreqTxt}（主确认）${auxFreqTxt ? ` / ${auxFreqTxt}（辅助）` : ''} · ${child.source} · ${child.bar_count}根 · 窗口 ${childWin.start || '-'} ~ ${childWin.end || '-'}`;
    const strictTxt = parent.strict_bsp && parent.strict_bsp.label ? ` · ${parent.strict_bsp.label}` : '';
    els.chartMeta.textContent = `${payload.symbol} · 日线交易决策（轻量视图）· 父级日线 ${parent.bar_count}根 / 次级 ${childFreqTxt} ${child.bar_count}根${auxFreqTxt ? ` / ${auxFreqTxt} ${auxWin.bars || 0}根` : ''} · 默认显示最近${lastShown}根 · 截止 ${tv.as_of || payload.as_of || '-'}${strictTxt}`;
    parentView.setData(parent, { compact: true, reset: !preserve, initialCount: lastShown });
    childView.setData(child, { compact: true, reset: !preserve, initialCount: (child.bars && child.bars.length) || 300 });
    renderLevelInfluence(null);
    renderSidebar(parent.report, parent, null);
    renderTradePanel(tv);
    updateLegend();

    // 联动标定：父图高亮日线最新线段（或笔）；子图缩放到最近段窗口并标出图上次级别最新笔终点
    const sn = tv.structure_now || {};
    const seg = sn.latest_seg || {};
    const bi = sn.latest_bi || {};
    const pBegin = seg.begin_dt || bi.begin_dt;
    const pEnd = seg.end_dt || bi.end_dt;
    if (pBegin && pEnd) {
      parentView.setHighlight({ s_dt: pBegin, e_dt: pEnd, label: `日线最新${seg.begin_dt ? '线段' : '笔'} ${pBegin} → ${pEnd}` });
    } else {
      parentView.setHighlight(null);
    }
    const kids = (tv.joint && Array.isArray(tv.joint.child)) ? tv.joint.child.filter(Boolean) : [];
    const chartKid = kids.find((c) => c && c.freq === child.freq) || kids[0] || null;
    const mbi = (chartKid && chartKid.latest_bi) || {};
    const cBars = child.bars || [];
    const cLastDt = cBars.length ? cBars[cBars.length - 1].dt : (childWin.end || child.as_of || '');
    const zStart = win.recent_start || childWin.start || '';
    if (!preserve) {
      if (zStart && cLastDt) childView.zoomToTimeRange(zStart, cLastDt, 18);
      else childView.resetView();
    }
    if (mbi.begin_dt && mbi.end_dt) {
      childView.setHighlight({ s_dt: mbi.begin_dt, e_dt: mbi.end_dt, label: `${(chartKid && chartKid.freq) || childFreqTxt}最新笔 ${mbi.direction_zh || ''}` });
    } else {
      childView.setHighlight(null);
    }
    if (mbi.end_dt) childView.setMarker({ dt: mbi.end_dt, label: `${(chartKid && chartKid.freq) || childFreqTxt}最新笔终点 ${tvNum(mbi.end)}` });
    else childView.setMarker(null);
    if (zStart) els.childCaption.textContent += ` · 缩放自 ${zStart}（覆盖日线最近 ${win.recent_bars || '?'} 根）`;
  }

  // =====================================================================
  // 数据加载
  // =====================================================================
  async function fetchJSON(url) {
    const res = await fetch(url, { cache: 'no-store' });
    const payload = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(payload.error || `请求失败 (${res.status})`);
    if (payload.error) throw new Error(payload.error);
    return payload;
  }

  // 个股代码规范化（与后端 _resolve_tdx_market 一致）：002565 → sz002565，600519 → sh600519
  function normalizeSymbolText(raw) {
    const text = String(raw || '').trim().toLowerCase();
    if (/^(?:sz|sh|bj)\d{6}$/.test(text)) return text;
    const m = /^(\d{6})(?:\.(?:sz|sh|bj))?$/.exec(text);
    if (!m) return text;
    const suffix = /\.(sz|sh|bj)$/.exec(text);
    if (suffix) return suffix[1] + m[1];
    if (/^[659]/.test(m[1])) return 'sh' + m[1];
    if (/^[0123]/.test(m[1])) return 'sz' + m[1];
    return 'bj' + m[1];
  }

  // 个股代码直达解析：/002565、/sz002565、/stock/002565（含尾斜杠），兼容 ?symbol= 与 ?code=。
  // 路径优先于查询参数；无法识别时返回空串（沿用默认标的）。
  function symbolFromUrl() {
    let pathSym = '';
    try {
      const segs = location.pathname.split('/').filter(Boolean).map((s) => decodeURIComponent(s));
      if (segs.length === 2 && ['stock', 's', 'quote'].includes(segs[0].toLowerCase())) segs.shift();
      if (segs.length === 1 && /^(?:(?:sz|sh|bj)\d{6}|\d{6}(?:\.(?:sz|sh|bj))?)$/i.test(segs[0])) {
        pathSym = normalizeSymbolText(segs[0]);
      }
    } catch (e) {
      pathSym = '';
    }
    if (pathSym) return pathSym;
    const usp = new URLSearchParams(location.search);
    const raw = (usp.get('symbol') || usp.get('code') || '').trim();
    return raw ? normalizeSymbolText(raw) : '';
  }

  // 加载成功后把当前个股同步进地址栏，复制链接即可直达；旧链接的 ?symbol=/?code= 并入路径，
  // 其余查询参数（freq/child/last 等）原样保留。history 不可用时静默跳过。
  function syncUrlForSymbol(canonical) {
    const sym = normalizeSymbolText(canonical);
    if (!/^(?:sz|sh|bj)\d{6}$/.test(sym)) return;
    try {
      const usp = new URLSearchParams(location.search);
      usp.delete('symbol');
      usp.delete('code');
      const qs = usp.toString();
      const next = `/${encodeURIComponent(sym)}${qs ? '?' + qs : ''}`;
      if (next !== `${location.pathname}${location.search}`) {
        history.replaceState(null, '', next);
      }
      document.title = `${sym} · chan_fusion · 缠论K线可视化`;
    } catch (e) {
      // 忽略：地址栏同步失败不影响行情加载
    }
  }

  async function loadMeta() {
    try {
      const meta = await fetchJSON('/api/meta');
      if (meta.default_symbol) els.symbolInput.value = meta.default_symbol;
      if (meta.default_freq) els.freqSelect.value = meta.default_freq;
      if (meta.default_last) els.lastSelect.value = String(meta.default_last);
      if (meta.parent_child && meta.parent_child.child_map) {
        state.childMap = meta.parent_child.child_map;
      }
      // 支持个股代码直达：/sz002565、/002565、/stock/002565，以及 ?symbol=/?code=；可带 freq/child/last
      const usp = new URLSearchParams(location.search);
      const qSym = symbolFromUrl();
      const qFreq = (usp.get('freq') || '').trim();
      const qChild = (usp.get('child') || '').trim();
      const qLast = (usp.get('last') || '').trim();
      if (qSym) els.symbolInput.value = qSym;
      if (qFreq && Array.from(els.freqSelect.options).some((o) => o.value === qFreq)) els.freqSelect.value = qFreq;
      if (qLast && Array.from(els.lastSelect.options).some((o) => o.value === qLast)) els.lastSelect.value = qLast;
      syncChildOptions();
      if (qChild && Array.from(els.childFreqSelect.options).some((o) => o.value === qChild)) els.childFreqSelect.value = qChild;
      els.quickSymbols.innerHTML = '';
      (meta.quick_symbols || []).forEach((sym) => {
        const btn = document.createElement('button');
        btn.className = 'chip';
        btn.type = 'button';
        btn.textContent = sym;
        btn.addEventListener('click', () => {
          els.symbolInput.value = sym;
          loadChart();
        });
        els.quickSymbols.appendChild(btn);
      });
      try {
        const syms = await fetchJSON('/api/symbols?q=');
        els.symbolList.innerHTML = '';
        (syms.symbols || []).forEach((s) => {
          const opt = document.createElement('option');
          opt.value = s;
          els.symbolList.appendChild(opt);
        });
      } catch (e) {
        // datalist 仅作辅助
      }
    } catch (e) {
      showError(`初始化失败：${e.message}`);
    }
  }

  async function loadChart() {
    if (state.loading) {
      // 加载中再次触发（切换周期/次级别/标的）：记录待重载，当前请求结束后按最新控件值补一次加载
      state.pendingReload = true;
      return;
    }
    const symbol = els.symbolInput.value.trim() || 'sh600519';
    const freq = els.freqSelect.value;
    const last = els.lastSelect.value;
    const child = els.childFreqSelect.value || state.childMap[freq];
    const wantPc = els.tParentChild.checked && !!child && (FREQ_SECONDS[child] || 0) < (FREQ_SECONDS[freq] || 0);
    state.loading = true;
    showLoading(true);
    hideError();
    try {
      // 日线交易决策轻量路径：父=日线全量，子=60m/30m 确认窗口（仅 1d 且子级别为 60m/30m 时启用）
      if (wantPc && freq === '1d' && (child === '60m' || child === '30m')) {
        let tvPayload = null;
        try {
          tvPayload = await fetchJSON(`/api/trade_view?symbol=${encodeURIComponent(symbol)}&freq=${encodeURIComponent(freq)}&child=${encodeURIComponent(child)}`);
        } catch (err) {
          state.tradeFallbackMsg = err.message || String(err);
          console.warn('交易决策视图不可用，已回退旧版父子视图:', err);
        }
        const tv = tvPayload && tvPayload.trade_view;
        if (tvPayload && tv && tv.available !== false && tvPayload.chart && tvPayload.chart.parent && tvPayload.chart.child) {
          applyTradeView(tvPayload, last);
          syncUrlForSymbol(tv.symbol || (tvPayload.chart.parent && tvPayload.chart.parent.symbol) || symbol);
          return;
        }
        if (tv && tv.available === false) {
          state.tradeFallbackMsg = tv.error || tv.note || '交易决策模块不可用';
        } else if (!state.tradeFallbackMsg) {
          state.tradeFallbackMsg = '交易决策视图返回数据不完整';
        }
      }
      if (wantPc) {
        let pc = null;
        try {
          pc = await fetchJSON(
            `/api/parent_child?symbol=${encodeURIComponent(symbol)}&parent=${encodeURIComponent(freq)}&child=${encodeURIComponent(child)}&last=${encodeURIComponent(last)}`
          );
        } catch (err) {
          state.pcFallbackMsg = err.message || String(err);
          console.warn('父级—次级数据不可用，回退单级别:', err);
        }
        if (pc) {
          state.data = pc.parent;
          state.pcData = pc;
          state.tradeView = null;
          state.tradeMeta = null;
          state.pcFallbackMsg = '';
          setupParentChild(pc);
          renderSidebar(pc.parent.report, pc.parent, pc.parent_child);
          if (state.tradeFallbackMsg) {
            // 轻量决策视图失败时保留提示条，但图表仍用旧版父子数据正常工作
            renderTradeUnavailable(null, state.tradeFallbackMsg);
            els.parentCaption.textContent += ' · 交易决策轻量视图不可用，已回退旧版父子视图';
            els.chartMeta.textContent += ' · 交易决策轻量视图不可用';
          } else {
            setTradePanelVisible(false);
          }
          updateLegend();
          syncUrlForSymbol((pc.parent && pc.parent.symbol) || symbol);
          return;
        }
      }
      const data = await fetchJSON(`/api/chart?symbol=${encodeURIComponent(symbol)}&freq=${encodeURIComponent(freq)}&last=${encodeURIComponent(last)}`);
      state.data = data;
      state.pcData = null;
      state.tradeView = null;
      state.tradeMeta = null;
      state.loaded = {
        mode: 'single',
        symbol: data.symbol || symbol,
        freq: data.freq || freq,
        child: '',
        last: String(last),
      };
      setTradePanelVisible(false);
      showPcMode(false);
      const recMeta = (data.recursive && data.recursive.used) || {};
      const recModeTxt = recMeta.mode === 'recursive' ? ' · 递归链' : recMeta.mode === 'base' ? ' · 递归基部' : '';
      const tradeFallbackTxt = state.tradeFallbackMsg ? '（交易决策视图不可用，已回退单级别）' : '';
      els.chartMeta.textContent = `${data.symbol} · ${data.freq} · ${data.source} · 全量${data.bar_count}根（默认显示最近${last}根，可缩放/拖动看全量） · 截止 ${data.as_of}${recModeTxt}${state.pcFallbackMsg ? '（父子级别不可用，已回退单级别）' : ''}${tradeFallbackTxt}`;
      parentView.setData(data, { compact: false, reset: true, initialCount: Number(last) });
      renderSidebar(data.report, data, null);
      updateLegend();
      state.pcFallbackMsg = '';
      state.tradeFallbackMsg = '';
      syncUrlForSymbol(data.symbol || symbol);
    } catch (e) {
      showError(e.message || String(e));
    } finally {
      state.loading = false;
      showLoading(false);
      // 手动/切换加载完成后重新计时：自动刷新从此刻起满一个周期再触发
      state.auto.lastRefreshAt = Date.now();
      state.auto.lastAsOf = '';
      state.auto.staleCount = 0;
      updateAutoChip();
      if (state.pendingReload) {
        state.pendingReload = false;
        loadChart();
      }
    }
  }

  // =====================================================================
  // 交易时段自动刷新：/api/session 判定交易中 → 每 60 秒 refresh=1 重取 K 线并重算缠论
  // =====================================================================
  function autoRefreshIntervalMs() {
    const a = state.auto;
    const sec = (a.session && Number(a.session.refresh_sec)) || 60;
    // 连续 3 次 as_of 未变化（节假日/数据源未更新）→ 退避到 5 分钟
    return (a.staleCount >= 3 ? Math.max(300, sec) : sec) * 1000;
  }

  function updateAutoChip() {
    const el = els.autoRefreshChip;
    if (!el) return;
    const a = state.auto;
    const s = a.session;
    let txt = '';
    let cls = 'auto-chip';
    if (!a.enabled) {
      txt = '自动刷新：关';
      cls += ' off';
    } else if (!s) {
      txt = '自动刷新：连接中…';
      cls += ' wait';
    } else if (!s.is_trading) {
      txt = `自动刷新：${s.label}（暂停）`;
      cls += ' off';
    } else {
      const t = a.lastRefreshAt
        ? new Date(a.lastRefreshAt).toLocaleTimeString('zh-CN', { hour12: false })
        : '—';
      if (a.staleCount >= 3) {
        txt = `交易中 · 行情未更新（退避5分钟）· 上次 ${t}`;
        cls += ' wait';
      } else {
        txt = `交易中 · 每1分钟自动刷新 · 上次 ${t}`;
        cls += ' on';
      }
    }
    if (a.lastError) txt += ' · 刷新失败';
    el.textContent = txt;
    el.className = cls;
    el.title = `${(s && s.note) || '交易时段每 60 秒自动刷新 K 线并重算缠论结构'}${a.lastError ? `\n最近错误：${a.lastError}` : ''}\n点击切换自动刷新开关`;
  }

  function noteAutoRefresh(asOf) {
    const a = state.auto;
    a.lastRefreshAt = Date.now();
    a.lastError = '';
    if (asOf && asOf === a.lastAsOf) {
      a.staleCount += 1;
    } else {
      a.staleCount = 0;
      a.lastAsOf = asOf || '';
    }
    updateAutoChip();
  }

  function currentAsOf(payload) {
    if (!payload) return '';
    if (payload.as_of) return String(payload.as_of);
    if (payload.trade_view && payload.trade_view.as_of) return String(payload.trade_view.as_of);
    if (payload.parent && payload.parent.as_of) return String(payload.parent.as_of);
    return '';
  }

  // 原地刷新已加载的视图：refresh=1 强制取最新 K 线，保留缩放/拖动位置，重算并重绘缠论结构
  async function refreshInPlace() {
    const a = state.auto;
    const ld = state.loaded;
    if (!ld || state.loading || a.inflight) return;
    a.inflight = true;
    const symbol = ld.symbol;
    const last = ld.last;
    try {
      if (ld.mode === 'trade') {
        const payload = await fetchJSON(
          `/api/trade_view?symbol=${encodeURIComponent(symbol)}&freq=${encodeURIComponent(ld.freq)}&child=${encodeURIComponent(ld.child)}&refresh=1`
        );
        const tv = payload && payload.trade_view;
        if (payload && tv && tv.available !== false && payload.chart && payload.chart.parent && payload.chart.child) {
          applyTradeView(payload, last, { preserveView: true });
          syncUrlForSymbol(payload.symbol || symbol);
          noteAutoRefresh(currentAsOf(payload));
          return;
        }
        throw new Error((tv && (tv.error || tv.note)) || '交易决策视图返回数据不完整');
      }
      if (ld.mode === 'pc') {
        const pc = await fetchJSON(
          `/api/parent_child?symbol=${encodeURIComponent(symbol)}&parent=${encodeURIComponent(ld.freq)}&child=${encodeURIComponent(ld.child)}&last=${encodeURIComponent(last)}&refresh=1`
        );
        state.data = pc.parent;
        state.pcData = pc;
        state.tradeView = null;
        state.tradeMeta = null;
        setupParentChild(pc, { preserveView: true });
        renderSidebar(pc.parent.report, pc.parent, pc.parent_child);
        updateLegend();
        noteAutoRefresh(currentAsOf(pc));
        return;
      }
      const data = await fetchJSON(
        `/api/chart?symbol=${encodeURIComponent(symbol)}&freq=${encodeURIComponent(ld.freq)}&last=${encodeURIComponent(last)}&refresh=1`
      );
      state.data = data;
      state.pcData = null;
      state.tradeView = null;
      state.tradeMeta = null;
      showPcMode(false);
      parentView.setData(data, { compact: false, reset: false, initialCount: Number(last) });
      renderSidebar(data.report, data, null);
      updateLegend();
      const recMeta = (data.recursive && data.recursive.used) || {};
      const recModeTxt = recMeta.mode === 'recursive' ? ' · 递归链' : recMeta.mode === 'base' ? ' · 递归基部' : '';
      els.chartMeta.textContent = `${data.symbol} · ${data.freq} · ${data.source} · 全量${data.bar_count}根（默认显示最近${last}根，可缩放/拖动看全量） · 截止 ${data.as_of}${recModeTxt}`;
      noteAutoRefresh(currentAsOf(data));
    } catch (e) {
      a.lastError = e.message || String(e);
      a.lastRefreshAt = Date.now();
      updateAutoChip();
    } finally {
      a.inflight = false;
    }
  }

  async function pollSession() {
    const a = state.auto;
    try {
      a.session = await fetchJSON('/api/session');
    } catch (e) {
      a.session = null;
    }
    a.sessionAt = Date.now();
    updateAutoChip();
    maybeAutoRefresh();
  }

  function maybeAutoRefresh() {
    const a = state.auto;
    if (!a.enabled) return;
    if (!a.session || !a.session.is_trading) return;
    if (state.loading || a.inflight || !state.loaded) return;
    if (Date.now() - a.lastRefreshAt < autoRefreshIntervalMs()) return;
    refreshInPlace();
  }

  function toggleAutoRefresh() {
    const a = state.auto;
    a.enabled = !a.enabled;
    try {
      window.localStorage.setItem('chan_auto_refresh', a.enabled ? '1' : '0');
    } catch (e) {
      // localStorage 不可用时忽略
    }
    a.lastRefreshAt = Date.now();
    updateAutoChip();
    if (a.enabled) pollSession();
  }

  function startAutoRefresh() {
    const a = state.auto;
    try {
      const saved = window.localStorage.getItem('chan_auto_refresh');
      if (saved === '0') a.enabled = false;
    } catch (e) {
      // ignore
    }
    updateAutoChip();
    if (a.timer) return;
    pollSession();
    // 每 15 秒检查：会话状态每 30 秒刷新一次；交易中且距上次刷新满 60 秒则原地刷新
    a.timer = window.setInterval(() => {
      if (!a.enabled) return;
      if (Date.now() - a.sessionAt > 30000) pollSession();
      else maybeAutoRefresh();
    }, 15000);
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) pollSession();
    });
  }

  function showLoading(on) {
    els.loadingMask.classList.toggle('hidden', !on);
  }
  function showError(msg) {
    els.errorBox.textContent = msg;
    els.errorBox.classList.remove('hidden');
  }
  function hideError() {
    els.errorBox.classList.add('hidden');
  }

  function resetView() {
    if (state.mode === 'pc') {
      parentView.resetView();
      childView.resetView();
    } else {
      parentView.resetView();
    }
  }

  function bindEvents() {
    els.loadBtn.addEventListener('click', loadChart);
    if (els.autoRefreshChip) els.autoRefreshChip.addEventListener('click', toggleAutoRefresh);
    els.symbolInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') loadChart();
    });
    els.freqSelect.addEventListener('change', () => {
      syncChildOptions();
      loadChart();
    });
    els.childFreqSelect.addEventListener('change', () => {
      if (els.tParentChild.checked) loadChart();
    });
    els.lastSelect.addEventListener('change', loadChart);
    els.resetBtn.addEventListener('click', resetView);
    els.tParentChild.addEventListener('change', loadChart);
    els.pcBspSelect.addEventListener('change', () => selectParentBsp(Number(els.pcBspSelect.value)));
    if (els.tvToggle) els.tvToggle.addEventListener('click', toggleTradePanel);

    [els.tFx, els.tBi, els.tSeg, els.tZs, els.tBsp, els.tTl, els.tVol, els.tMacd].forEach((el) => {
      el.addEventListener('change', () => {
        updateLegend();
        parentView.draw();
        if (state.mode === 'pc') childView.draw();
      });
    });

    if (window.ResizeObserver) {
      const ro = new ResizeObserver(() => {
        parentView.resize();
        parentView.draw();
        if (state.mode === 'pc') {
          childView.resize();
          childView.draw();
        }
      });
      ro.observe(els.container);
    } else {
      window.addEventListener('resize', () => {
        parentView.resize();
        parentView.draw();
        if (state.mode === 'pc') {
          childView.resize();
          childView.draw();
        }
      });
    }
  }

  function init() {
    buildViews();
    bindEvents();
    updateLegend();
    loadMeta().then(() => loadChart());
    startAutoRefresh();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
