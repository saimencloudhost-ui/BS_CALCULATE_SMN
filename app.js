let currentReport = null;
let catChartInst = null;
let topItemChartInst = null;
let trendQtyChartInst = null;
let trendAmtChartInst = null;
let donutLeftInst = null;
let donutRightInst = null;
let trendPointsCache = [];
let allDailyMap = {};
let compareMode = 'month'; // 'month' | 'week' | 'day' | 'range'
let sortState = { key: 'qtyBS', asc: false };
let itemPage = 1;
let itemPageSize = 20;

const CAT_PALETTE = {
  'Bakery': '#16162e',
  'Cake': '#9358c9',
  'Tradisional': '#3330f2',
  'Retail': '#0d9488'
};
const EXCLUDED_CATS_LOWER = new Set(['food', 'beverages', 'beverage', 'consignment', 'consigment', 'voucher']);
const FALLBACK_COLORS = ['#16162e', '#9358c9', '#3330f2', '#967a8a', '#0d9488', '#f59e0b', '#ec4899', '#64748b'];

function getCatColor(cat, idx = 0) {
  return CAT_PALETTE[cat] || FALLBACK_COLORS[idx % FALLBACK_COLORS.length];
}

// Plugin Chart.js untuk menggambar kapsul persentase (xx,xx %) langsung di atas potongan Doughnut seperti ESB Core
const slicePctPillsPlugin = {
  id: 'slicePctPills',
  afterDatasetsDraw(chart) {
    const { ctx } = chart;
    const meta = chart.getDatasetMeta(0);
    const dataset = chart.data.datasets[0];
    if (!meta || !dataset || !dataset.data.length) return;
    const total = dataset.data.reduce((a, b) => a + (Number(b) || 0), 0);
    if (total <= 0) return;

    ctx.save();
    ctx.font = 'bold 11px "Segoe UI", system-ui, sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';

    meta.data.forEach((arc, i) => {
      const val = Number(dataset.data[i]) || 0;
      if (val <= 0) return;
      const pct = (val / total) * 100;
      if (pct < 4.5) return; // sembunyikan pil di potongan tipis agar tidak saling bertumpuk

      const pos = arc.tooltipPosition();
      const label = pct.toFixed(2).replace('.', ',') + ' %';
      const padX = 8;
      const h = 20;
      const w = ctx.measureText(label).width + padX * 2;
      const x = pos.x - w / 2;
      const y = pos.y - h / 2;
      const r = h / 2;

      ctx.beginPath();
      ctx.roundRect(x, y, w, h, r);
      ctx.fillStyle = Array.isArray(dataset.backgroundColor) ? dataset.backgroundColor[i] : '#16162e';
      ctx.fill();
      ctx.lineWidth = 1.6;
      ctx.strokeStyle = '#ffffff';
      ctx.stroke();

      ctx.fillStyle = '#ffffff';
      ctx.fillText(label, pos.x, pos.y + 0.5);
    });
    ctx.restore();
  }
};

const fmtNum = (n) => new Intl.NumberFormat('id-ID', { maximumFractionDigits: 2 }).format(n || 0);
const fmtInt = (n) => new Intl.NumberFormat('id-ID', { maximumFractionDigits: 0 }).format(Math.round(n || 0));
const fmtRp = (n) => 'Rp ' + new Intl.NumberFormat('id-ID', { maximumFractionDigits: 0 }).format(n || 0);
const fmtPct = (v) => (v === null || v === undefined) ? '-' : v.toFixed(2) + '%';

function showToast(msg, duration = 3500) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.display = 'block';
  clearTimeout(el._timer);
  el._timer = setTimeout(() => { el.style.display = 'none'; }, duration);
}

function playNotifChime(isSuccess = true) {
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const notes = isSuccess ? [523.25, 659.25, 783.99] : [330, 261.63];
    notes.forEach((freq, idx) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.value = freq;
      const t0 = ctx.currentTime + idx * 0.11;
      gain.gain.setValueAtTime(0.001, t0);
      gain.gain.exponentialRampToValueAtTime(0.12, t0 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.24);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(t0);
      osc.stop(t0 + 0.25);
    });
  } catch (_) {}
}

function requestBrowserNotifPermission() {
  try {
    if ('Notification' in window && Notification.permission === 'default') {
      Notification.requestPermission().catch(() => {});
    }
  } catch (_) {}
}

function fireDesktopNotif(title, bodyText) {
  try {
    if ('Notification' in window && Notification.permission === 'granted' && document.hidden) {
      new Notification(title, { body: bodyText });
    }
  } catch (_) {}
}

function showCompletionNotif({ ok = true, title, subtitle, rows = [], btnLabel = 'Lihat Dashboard Laporan' }) {
  playNotifChime(ok);
  fireDesktopNotif(title, subtitle);

  const modal = document.getElementById('notifModal');
  if (!modal) {
    showToast(subtitle || title, 5000);
    return;
  }
  const iconEl = document.getElementById('notifIcon');
  const titleEl = document.getElementById('notifTitle');
  const subEl = document.getElementById('notifSubtitle');
  const detEl = document.getElementById('notifDetails');
  const btnEl = document.getElementById('notifPrimaryBtn');

  iconEl.className = 'notif-icon ' + (ok ? 'notif-icon-ok' : 'notif-icon-err');
  iconEl.textContent = ok ? '✓' : '!';
  titleEl.textContent = title;
  subEl.textContent = subtitle || '';
  btnEl.textContent = ok ? btnLabel : 'Tutup';
  btnEl.className = 'btn ' + (ok ? 'btn-primary' : 'btn-secondary');

  if (rows && rows.length) {
    detEl.style.display = 'block';
    detEl.innerHTML = rows.map(([k, v]) => `
      <div class="notif-detail-row">
        <span>${k}</span>
        <strong>${v}</strong>
      </div>
    `).join('');
  } else {
    detEl.style.display = 'none';
    detEl.innerHTML = '';
  }
  modal.style.display = 'flex';
}

function closeNotifModal() {
  const modal = document.getElementById('notifModal');
  if (modal) modal.style.display = 'none';
}

function fmtElapsedSec(startMs) {
  const sec = Math.max(0, Math.floor((Date.now() - startMs) / 1000));
  const mm = String(Math.floor(sec / 60)).padStart(2, '0');
  const ss = String(sec % 60).padStart(2, '0');
  return `${mm}:${ss}`;
}

function setLiveProgress(el, msg, startMs) {
  if (!el) return;
  el.innerHTML = `
    <div class="live-progress-box">
      <span class="live-progress-spinner"></span>
      <span>${msg}</span>
      <span class="live-progress-time">${fmtElapsedSec(startMs)}</span>
    </div>
  `;
}

function switchLayer(layer) {
  const isDash = layer === 'dashboard';
  document.getElementById('layerDashboard').style.display = isDash ? 'block' : 'none';
  document.getElementById('layerUpload').style.display = isDash ? 'none' : 'block';
  const topCtrl = document.getElementById('dashboardControls');
  if (topCtrl) topCtrl.style.display = isDash ? 'flex' : 'none';
  document.getElementById('navDashboard').classList.toggle('active', isDash);
  document.getElementById('navUpload').classList.toggle('active', !isDash);
  if (!isDash) {
    // Sync initial values from dashboard selectors if empty
    const upM = document.getElementById('uploadMonthInput');
    if (upM && !upM.value) upM.value = document.getElementById('monthInput').value;
    loadSavedReportsList();
  }
}

function updateTargetLabels() {
  const b = document.getElementById('branchSelect')?.value || 'SAIA';
  const m = document.getElementById('monthInput')?.value || '';
  const lb = document.getElementById('lblTargetBranch');
  const lm = document.getElementById('lblTargetMonth');
  if (lb) lb.textContent = b;
  if (lm) lm.textContent = m;
}

let savedReportsCache = [];
let serverSystemMonth = null;

const MONTH_NAMES_ID = ['Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus', 'September', 'Oktober', 'November', 'Desember'];

function fmtMonthIndo(ym) {
  if (!ym || !ym.includes('-')) return ym || '-';
  const [y, m] = ym.split('-').map(Number);
  return `${MONTH_NAMES_ID[(m || 1) - 1] || ym} ${y}`;
}

function fmtMonthShortIndo(ym) {
  if (!ym || !ym.includes('-')) return ym || '-';
  const [y, m] = ym.split('-').map(Number);
  const shortM = (MONTH_NAMES_ID[(m || 1) - 1] || ym).slice(0, 3);
  return `${shortM} ${y}`;
}

function getSystemMonthYm() {
  if (serverSystemMonth && /^\d{4}-\d{2}$/.test(serverSystemMonth)) {
    return serverSystemMonth;
  }
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
}

function getPrev3Months(baseYm) {
  const refYm = (baseYm && /^\d{4}-\d{2}$/.test(baseYm)) ? baseYm : getSystemMonthYm();
  const [y, m] = refYm.split('-').map(Number);
  const result = [];
  for (let offset = 3; offset >= 1; offset--) {
    const dt = new Date(y, (m - 1) - offset, 1);
    result.push(`${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}`);
  }
  return result;
}

function fmtDateIndo(iso) {
  if (!iso || !iso.includes('-')) return iso || '-';
  const [y, m, d] = iso.split('-').map(Number);
  const shortM = (MONTH_NAMES_ID[(m || 1) - 1] || '').slice(0, 3);
  return `${String(d).padStart(2, '0')} ${shortM} ${y}`;
}

function fmtDateTimeIndo(dtStr) {
  if (!dtStr) return '-';
  const clean = String(dtStr).trim().replace('T', ' ');
  const [dPart, tPart] = clean.split(' ');
  if (!dPart || !dPart.includes('-')) return clean;
  const hhmm = tPart ? tPart.slice(0, 5) : '';
  return hhmm ? `${fmtDateIndo(dPart)}, ${hhmm}` : fmtDateIndo(dPart);
}

async function loadSavedReportsList() {
  const tbody = document.getElementById('savedReportsBody');
  if (!tbody) return;
  try {
    const res = await fetch('api.php?action=list_reports');
    const data = await res.json();
    savedReportsCache = (data.ok && Array.isArray(data.reports)) ? data.reports : [];
    savedReportsCache.sort((a, b) => b.month.localeCompare(a.month) || (a.branchCode === 'ALL' ? -1 : b.branchCode === 'ALL' ? 1 : a.branchCode.localeCompare(b.branchCode)));

    // Populate branch filter dropdown in archive
    const bSel = document.getElementById('archBranchFilter');
    if (bSel) {
      const prev = bSel.value;
      const seen = new Map();
      for (const r of savedReportsCache) {
        if (!seen.has(r.branchCode)) seen.set(r.branchCode, r.branchName || r.branchCode);
      }
      bSel.innerHTML = '<option value="">Semua Cabang</option>' +
        [...seen.entries()].map(([code, name]) => `<option value="${code}">${code} — ${name}</option>`).join('');
      if ([...bSel.options].some(o => o.value === prev)) bSel.value = prev;
    }

    renderSavedReportsTable();
  } catch (_) {}
}

function resetArchiveFilters() {
  const s = document.getElementById('archSearch');
  const b = document.getElementById('archBranchFilter');
  const m = document.getElementById('archMonthFilter');
  if (s) s.value = '';
  if (b) b.value = '';
  if (m) m.value = '';
  renderSavedReportsTable();
}

function renderSavedReportsTable() {
  const tbody = document.getElementById('savedReportsBody');
  if (!tbody) return;
  const q = (document.getElementById('archSearch')?.value || '').trim().toLowerCase();
  const bf = document.getElementById('archBranchFilter')?.value || '';
  const mf = document.getElementById('archMonthFilter')?.value || '';

  const filtered = savedReportsCache.filter(r => {
    if (bf && r.branchCode !== bf) return false;
    if (mf && r.month !== mf) return false;
    if (q) {
      const hay = `${r.branchCode} ${r.branchName} ${r.month} ${fmtMonthIndo(r.month)}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const lbl = document.getElementById('archCountLabel');
  if (lbl) lbl.textContent = `Menampilkan ${filtered.length} dari ${savedReportsCache.length} arsip laporan`;

  if (!filtered.length) {
    tbody.innerHTML = '<tr><td colspan="9" style="text-align:center; color:#64748b; padding:24px;">Tidak ada arsip laporan yang sesuai filter.</td></tr>';
    return;
  }

  tbody.innerHTML = filtered.map(r => {
    const periodText = (r.startDate && r.endDate)
      ? `${fmtDateIndo(r.startDate)} – ${fmtDateIndo(r.endDate)}`
      : fmtMonthIndo(r.month);
    const isAll = r.branchCode === 'ALL';
    return `
      <tr style="${isAll ? 'background:#f8fafc;' : ''}">
        <td>
          <code>${r.branchCode}</code>
          <strong style="margin-left:6px;">${r.branchName || r.branchCode}</strong>
        </td>
        <td><strong>${fmtMonthIndo(r.month)}</strong></td>
        <td style="font-size:12px; color:#475569;">${periodText}</td>
        <td class="num">${fmtNum(r.qtyIn)}</td>
        <td class="num">${fmtNum(r.qtySold)}</td>
        <td class="num"><strong>${fmtNum(r.qtyBS)}</strong></td>
        <td class="num">${ratioBadge(r.bsRatioInPct)}</td>
        <td style="color:#64748b; font-size:12px;">${r.updatedAt}</td>
        <td>
          <button class="btn btn-primary" style="padding:5px 11px; font-size:12px;" onclick="openSavedReport('${r.branchCode}', '${r.month}')">Buka</button>
        </td>
      </tr>
    `;
  }).join('');
}

function openSavedReport(branchCode, month) {
  const sel = document.getElementById('branchSelect');
  if ([...sel.options].some(o => o.value === branchCode)) sel.value = branchCode;
  document.getElementById('monthInput').value = month;
  syncDateRangeFromMonth();
  switchLayer('dashboard');
  loadReport();
}

function switchTab(tabId) {
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === tabId));
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.toggle('active', p.id === tabId));
  if (tabId === 'tabTrend') {
    setTimeout(() => renderCategoryComparisonDonuts(), 20);
  }
}

function fmtRangeNice(s, e) {
  if (!s || !e) return '';
  if (s === e) return fmtDateIndo(s);
  return `${fmtDateIndo(s)} – ${fmtDateIndo(e)}`;
}

function applyQuickPreset(side) {
  const sel = document.getElementById(side === 'left' ? 'quickPresetLeft' : 'quickPresetRight');
  if (!sel || !sel.value || sel.value === 'custom') return;
  const [s, e] = sel.value.split('|');
  if (!s || !e) return;
  document.getElementById(side === 'left' ? 'cmpRngL1' : 'cmpRngR1').value = s;
  document.getElementById(side === 'left' ? 'cmpRngL2' : 'cmpRngR2').value = e;
  renderCategoryComparisonDonuts();
}

function onManualDateChange(side) {
  const sel = document.getElementById(side === 'left' ? 'quickPresetLeft' : 'quickPresetRight');
  const s = document.getElementById(side === 'left' ? 'cmpRngL1' : 'cmpRngR1')?.value || '';
  const e = document.getElementById(side === 'left' ? 'cmpRngL2' : 'cmpRngR2')?.value || '';
  if (sel) {
    const matchVal = `${s}|${e}`;
    const hasMatch = [...sel.options].some(o => o.value === matchVal);
    sel.value = hasMatch ? matchVal : 'custom';
  }
  renderCategoryComparisonDonuts();
}

function lockSyncDatesToCurrentMonth() {
  const sysYm = getSystemMonthYm();
  const now = new Date();
  const todayIso = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
  const minStr = `${sysYm}-01`;
  // Jika jam browser sedikit beda dari server tapi masih bulan yang sama, pakai todayIso, jika beda clamp ke akhir sysYm
  const [, sm] = sysYm.split('-').map(Number);
  const sy = Number(sysYm.slice(0, 4));
  const lastDay = String(new Date(sy, sm, 0).getDate()).padStart(2, '0');
  const maxMonthEnd = `${sysYm}-${lastDay}`;
  const maxStr = (todayIso >= minStr && todayIso <= maxMonthEnd) ? todayIso : maxMonthEnd;

  const sEl = document.getElementById('startInput');
  const eEl = document.getElementById('endInput');
  if (sEl) {
    sEl.min = minStr;
    sEl.max = maxStr;
    if (!sEl.value || sEl.value < minStr || sEl.value > maxStr) sEl.value = minStr;
  }
  if (eEl) {
    eEl.min = minStr;
    eEl.max = maxStr;
    if (!eEl.value || eEl.value < minStr || eEl.value > maxStr) eEl.value = maxStr;
  }
}

function syncDateRangeFromMonth() {
  lockSyncDatesToCurrentMonth();
}

async function init() {
  const now = new Date();
  const ym = now.getFullYear() + '-' + String(now.getMonth() + 1).padStart(2, '0');
  const monthInput = document.getElementById('monthInput');
  monthInput.value = ym;
  const mSelIndo = document.getElementById('monthSelectIndo');
  if (mSelIndo) {
    mSelIndo.innerHTML = MONTH_NAMES_ID.map((name, idx) => {
      const mm = String(idx + 1).padStart(2, '0');
      return `<option value="${mm}">${name}</option>`;
    }).join('');
    mSelIndo.value = String(now.getMonth() + 1).padStart(2, '0');
  }
  const ySelTop = document.getElementById('yearSelectTop');
  if (ySelTop) {
    const yStr = String(now.getFullYear());
    ySelTop.innerHTML = `<option value="${yStr}">${yStr}</option>`;
    ySelTop.value = yStr;
  }
  const upMonth = document.getElementById('uploadMonthInput');
  if (upMonth) upMonth.value = ym;
  syncDateRangeFromMonth();

  const sel = document.getElementById('branchSelect');
  try {
    const savedTrendLimit = localStorage.getItem('bs_trend_limit');
    const trendLimEl = document.getElementById('trendLimitSelect');
    if (trendLimEl && savedTrendLimit && [...trendLimEl.options].some(o => o.value === savedTrendLimit)) {
      trendLimEl.value = savedTrendLimit;
    }
  } catch (_) {}
  const upBranchSel = document.getElementById('uploadBranchSelect');
  const syncBranchSel = document.getElementById('syncBranchSelect');
  try {
    const res = await fetch('api.php?action=branches');
    const data = await res.json();
    if (data.ok && Array.isArray(data.branches)) {
      const opts = data.branches
        .filter(b => !['HOF', 'SMTR', 'SAIL'].includes(b.branchCode))
        .map(b => `<option value="${b.branchCode}">${b.branchCode} — ${b.branchName}</option>`)
        .join('');
      sel.innerHTML = `<option value="ALL">ALL — Semua Cabang (Konsolidasi)</option>` + opts;
      if ([...sel.options].some(o => o.value === 'SAIA')) sel.value = 'SAIA';
      if (upBranchSel) {
        upBranchSel.innerHTML = `<option value="ALL">Otomatis dari Kolom Branch</option>` + opts;
      }
      if (syncBranchSel) {
        syncBranchSel.innerHTML = `<option value="">— Pilih Cabang Terlebih Dahulu —</option>` + opts;
        syncBranchSel.value = '';
      }
    }
  } catch (e) {
    showToast('Gagal memuat daftar cabang: ' + e.message);
  }

  sel.addEventListener('change', () => {
    updateTargetLabels();
    loadReport();
  });
  monthInput.addEventListener('change', () => {
    syncDateRangeFromMonth();
    updateTargetLabels();
    loadReport();
  });
  updateTargetLabels();
  await loadReport();
}

async function loadReport() {
  const branch = document.getElementById('branchSelect').value || 'SAIA';
  const month = document.getElementById('monthInput').value;
  document.getElementById('metaInfo').innerHTML = `<span class="meta-chip">Memuat laporan ${branch} (${fmtMonthIndo(month)})...</span>`;

  try {
    const [repRes, _] = await Promise.all([
      fetch(`api.php?action=report&branch=${encodeURIComponent(branch)}&month=${encodeURIComponent(month)}`),
      loadTrend(branch, month)
    ]);
    const data = await repRes.json();
    if (!data.ok || !data.exists) {
      currentReport = null;
      document.getElementById('dashboardContent').style.display = 'none';
      document.getElementById('emptyState').style.display = 'block';
      document.getElementById('metaInfo').innerHTML = `
        <span class="meta-chip">Cabang <strong>${branch}</strong></span>
        <span class="meta-chip">Periode <strong>${fmtMonthIndo(month)}</strong></span>
        <span class="meta-chip meta-chip-muted">Belum ada data</span>
      `;
      const txEl = document.getElementById('txInfo');
      if (txEl) { txEl.innerHTML = ''; txEl.style.display = 'none'; }
      return;
    }
    currentReport = data.report;
    renderDashboard(currentReport);
  } catch (e) {
    showToast('Error memuat laporan: ' + e.message);
  }
}

async function loadTrend(branch, activeMonth) {
  try {
    const res = await fetch(`api.php?action=trend&branch=${encodeURIComponent(branch)}`);
    const data = await res.json();
    if (data.systemMonth) {
      serverSystemMonth = data.systemMonth;
      lockSyncDatesToCurrentMonth();
    }
    const pts = (data.ok && Array.isArray(data.points)) ? data.points : [];
    trendPointsCache = pts;
    allDailyMap = {};
    for (const p of pts) {
      const dbc = p.dailyByCategory || {};
      if ( dbc && typeof dbc === 'object' && !Array.isArray(dbc) ) {
        for (const [d, cats] of Object.entries(dbc)) {
          allDailyMap[d] = cats;
        }
      }
    }

    // Render Year selector + 12-month compact strip (Jan - Des)
    renderSavedMonthsStrip(branch, pts, activeMonth);

    renderTrendSection(pts, activeMonth);
    setupComparisonSelectors(pts, activeMonth);
    if (currentReport && currentReport.meta?.branchCode === branch) {
      renderCategoryTable(currentReport);
      renderSubCategoryTable(currentReport);
    }
  } catch (_) {}
}

function countOverlapDays(sIso, eIso, mStartIso, mEndIso) {
  const a = sIso > mStartIso ? sIso : mStartIso;
  const b = eIso < mEndIso ? eIso : mEndIso;
  if (a > b) return 0;
  const d1 = new Date(a + 'T00:00:00');
  const d2 = new Date(b + 'T00:00:00');
  return Math.round((d2 - d1) / 86400000) + 1;
}

function aggregateDateRangeToPoint(startIso, endIso) {
  if (!startIso || !endIso) return null;
  const s = startIso <= endIso ? startIso : endIso;
  const e = startIso <= endIso ? endIso : startIso;
  const catAcc = {};
  let totIn = 0, totBS = 0;

  // Bulan mana saja yang sudah punya rincian harian di allDailyMap
  const monthsWithDaily = new Set(Object.keys(allDailyMap).map(d => d.slice(0, 7)));

  for (const [d, cats] of Object.entries(allDailyMap)) {
    if (d < s || d > e) continue;
    for (const [cat, v] of Object.entries(cats || {})) {
      if (!catAcc[cat]) catAcc[cat] = { category: cat, qtyIn: 0, qtySold: 0, qtyBS: 0 };
      catAcc[cat].qtyIn += Number(v.in || 0);
      catAcc[cat].qtySold += Number(v.sold || 0);
      catAcc[cat].qtyBS += Number(v.bs || 0);
      totIn += Number(v.in || 0);
      totBS += Number(v.bs || 0);
    }
  }

  // Untuk arsip bulan lama (seperti Oktober / Desember awal) yang belum punya rincian harian,
  // hitung porsi hari yang beririsan agar grafik tetap tampil penuh (tidak pernah kosong!)
  for (const pt of trendPointsCache) {
    if (monthsWithDaily.has(pt.month)) continue;
    const [mStart, mEnd] = monthBounds(pt.month);
    const effEnd = (pt.endDate && pt.endDate >= mStart && pt.endDate <= mEnd) ? pt.endDate : mEnd;
    const totalDays = Math.max(1, countOverlapDays(mStart, effEnd, mStart, effEnd));
    const overDays = countOverlapDays(s, e, mStart, effEnd);
    if (overDays <= 0) continue;
    const ratio = overDays / totalDays;
    for (const c of (pt.byCategory || [])) {
      if (!catAcc[c.category]) catAcc[c.category] = { category: c.category, qtyIn: 0, qtySold: 0, qtyBS: 0 };
      const addIn = Math.round(Number(c.qtyIn || 0) * ratio);
      const addSold = Math.round(Number(c.qtySold || 0) * ratio);
      const addBS = Math.round(Number(c.qtyBS || 0) * ratio);
      catAcc[c.category].qtyIn += addIn;
      catAcc[c.category].qtySold += addSold;
      catAcc[c.category].qtyBS += addBS;
      totIn += addIn;
      totBS += addBS;
    }
  }

  const byCategory = Object.values(catAcc).map(c => ({
    ...c,
    bsRatioInPct: c.qtyIn > 0 ? Number((c.qtyBS / c.qtyIn * 100).toFixed(2)) : null
  }));
  return {
    startDate: s,
    endDate: e,
    qtyIn: totIn,
    qtyBS: totBS,
    bsRatioInPct: totIn > 0 ? Number((totBS / totIn * 100).toFixed(2)) : 0,
    byCategory
  };
}

function monthBounds(ym) {
  const [y, m] = (ym || '2026-11').split('-').map(Number);
  const lastD = String(new Date(y, m, 0).getDate()).padStart(2, '0');
  const mm = String(m).padStart(2, '0');
  return [`${y}-${mm}-01`, `${y}-${mm}-${lastD}`];
}

function buildPresetDropdownHtml(pts) {
  if (!pts.length) return '<option value="custom">Pilih Tanggal</option>';
  const fullOpts = pts.map(p => {
    const [ms, me] = monthBounds(p.month);
    return `<option value="${ms}|${me}">${fmtMonthIndo(p.month)} (1 Bulan)</option>`;
  }).join('');

  const weekParts = [];
  for (const p of pts) {
    const [y, m] = p.month.split('-').map(Number);
    const shortM = (MONTH_NAMES_ID[(m || 1) - 1] || p.month).slice(0, 3);
    const lastD = String(new Date(y, m, 0).getDate()).padStart(2, '0');
    weekParts.push(`<option value="${p.month}-01|${p.month}-07">${shortM} ${y} — Minggu 1 (01–07)</option>`);
    weekParts.push(`<option value="${p.month}-08|${p.month}-14">${shortM} ${y} — Minggu 2 (08–14)</option>`);
    weekParts.push(`<option value="${p.month}-15|${p.month}-21">${shortM} ${y} — Minggu 3 (15–21)</option>`);
    weekParts.push(`<option value="${p.month}-22|${p.month}-${lastD}">${shortM} ${y} — Minggu 4 (22–${lastD})</option>`);
  }

  return `
    <optgroup label="Per Bulan Penuh">${fullOpts}</optgroup>
    <optgroup label="Per Minggu">${weekParts.join('')}</optgroup>
    <option value="custom">Rentang Tanggal Bebas</option>
  `;
}

function setupComparisonSelectors(pts, activeMonth) {
  const hint = document.getElementById('compareModeHint');
  if (hint) {
    const mNames = pts.map(p => fmtMonthIndo(p.month)).join(', ');
    hint.textContent = mNames ? `Periode tersimpan: ${mNames}` : '';
  }

  const selL = document.getElementById('quickPresetLeft');
  const selR = document.getElementById('quickPresetRight');
  const l1 = document.getElementById('cmpRngL1');
  const l2 = document.getElementById('cmpRngL2');
  const r1 = document.getElementById('cmpRngR1');
  const r2 = document.getElementById('cmpRngR2');
  if (!l1 || !l2 || !r1 || !r2) return;

  const optsHtml = buildPresetDropdownHtml(pts);
  if (selL) selL.innerHTML = optsHtml;
  if (selR) selR.innerHTML = optsHtml;

  const months = pts.map(p => p.month);
  const rightYm = months.includes(activeMonth) ? activeMonth : (months[months.length - 1] || activeMonth || '2026-11');
  const rIdx = months.indexOf(rightYm);

  let ls, le, rs, re;
  if (rIdx > 0) {
    [ls, le] = monthBounds(months[rIdx - 1]);
    [rs, re] = monthBounds(rightYm);
  } else {
    [, re] = monthBounds(rightYm);
    ls = `${rightYm}-01`; le = `${rightYm}-07`;
    rs = `${rightYm}-08`; re = `${rightYm}-14`;
  }

  l1.value = ls; l2.value = le;
  r1.value = rs; r2.value = re;

  if (selL) {
    const vL = `${ls}|${le}`;
    selL.value = [...selL.options].some(o => o.value === vL) ? vL : 'custom';
  }
  if (selR) {
    const vR = `${rs}|${re}`;
    selR.value = [...selR.options].some(o => o.value === vR) ? vR : 'custom';
  }

  renderCategoryComparisonDonuts();
}

function renderCategoryComparisonDonuts() {
  const sL = document.getElementById('cmpRngL1')?.value;
  const eL = document.getElementById('cmpRngL2')?.value;
  const sR = document.getElementById('cmpRngR1')?.value;
  const eR = document.getElementById('cmpRngR2')?.value;

  const ptL = aggregateDateRangeToPoint(sL, eL);
  const ptR = aggregateDateRangeToPoint(sR, eR);

  donutLeftInst = renderSingleCategoryDonut(ptL, 'donutLeftCanvas', 'donutLeftBody', 'donutLeftFoot', donutLeftInst);
  donutRightInst = renderSingleCategoryDonut(ptR, 'donutRightCanvas', 'donutRightBody', 'donutRightFoot', donutRightInst);
}

function renderSingleCategoryDonut(point, canvasId, tbodyId, tfootId, prevInst) {
  if (prevInst) prevInst.destroy();
  const tbody = document.getElementById(tbodyId);
  const tfoot = document.getElementById(tfootId);
  const canvas = document.getElementById(canvasId);
  if (!tbody || !tfoot || !canvas) return null;

  const catsRaw = (point && Array.isArray(point.byCategory))
    ? point.byCategory.filter(c => !EXCLUDED_CATS_LOWER.has(String(c.category || '').trim().toLowerCase()))
    : [];
  // Urutkan konsisten berdasarkan urutan kategori standar / qtyBS terbesar
  const ORDER = ['Bakery', 'Cake', 'Tradisional', 'Retail'];
  const cats = [...catsRaw].sort((a, b) => {
    const ia = ORDER.indexOf(a.category);
    const ib = ORDER.indexOf(b.category);
    if (ia !== -1 && ib !== -1) return ia - ib;
    if (ia !== -1) return -1;
    if (ib !== -1) return 1;
    return (b.qtyBS || 0) - (a.qtyBS || 0);
  });

  const totalBS = cats.reduce((s, c) => s + (c.qtyBS || 0), 0);

  if (!cats.length) {
    tbody.innerHTML = '<tr><td colspan="4" style="text-align:center; color:#94a3b8;">Tidak ada data kategori</td></tr>';
    tfoot.innerHTML = '';
    return null;
  }

  const colors = cats.map((c, idx) => getCatColor(c.category, idx));

  tbody.innerHTML = cats.map((c, idx) => {
    const sharePct = totalBS > 0 ? ((c.qtyBS || 0) / totalBS * 100) : 0;
    const shareTxt = sharePct.toFixed(2).replace('.', ',') + ' %';
    return `
      <tr>
        <td>
          <span class="swatch-cell">
            <span class="color-swatch" style="background:${colors[idx]};"></span>
            ${c.category}
          </span>
        </td>
        <td class="num">${fmtNum(c.qtyBS)}</td>
        <td class="num">${shareTxt}</td>
        <td class="num">${ratioBadge(c.bsRatioInPct)}</td>
      </tr>
    `;
  }).join('');

  tfoot.innerHTML = `
    <tr>
      <td>Total</td>
      <td class="num">${fmtNum(totalBS)}</td>
      <td class="num">${totalBS > 0 ? '100,00 %' : '0,00 %'}</td>
      <td class="num">${point ? ratioBadge(point.bsRatioInPct) : '-'}</td>
    </tr>
  `;

  const chartValues = totalBS > 0 ? cats.map(c => c.qtyBS || 0) : [1];
  const chartColors = totalBS > 0 ? colors : ['#e2e8f0'];
  const chartLabels = totalBS > 0 ? cats.map(c => c.category) : ['Belum ada BS'];

  return new Chart(canvas.getContext('2d'), {
    type: 'doughnut',
    data: {
      labels: chartLabels,
      datasets: [{
        data: chartValues,
        backgroundColor: chartColors,
        borderColor: '#ffffff',
        borderWidth: 2,
        hoverOffset: 6
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      cutout: '50%',
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            label(ctx) {
              if (totalBS <= 0) return ' 0 BS';
              const v = Number(ctx.raw) || 0;
              const p = ((v / totalBS) * 100).toFixed(2).replace('.', ',');
              return ` ${ctx.label}: ${fmtNum(v)} (${p} %)`;
            }
          }
        }
      }
    },
    plugins: totalBS > 0 ? [slicePctPillsPlugin] : []
  });
}

function renderDynamicTrendChart(pts) {
  const el1 = document.getElementById('trendQtyChart');
  const titleEl = document.getElementById('trendChartTitle');
  if (!el1) return;
  if (titleEl) titleEl.textContent = 'Tren Qty BS & Persentase BS (%) per Bulan';
  const labels = pts.map(p => fmtMonthIndo(p.month));
  const bsVals = pts.map(p => p.qtyBS);
  const pctVals = pts.map(p => p.bsRatioInPct);

  if (trendQtyChartInst) trendQtyChartInst.destroy();
  trendQtyChartInst = new Chart(el1.getContext('2d'), {
    data: {
      labels,
      datasets: [
        {
          type: 'bar',
          label: 'Qty BS',
          data: bsVals,
          backgroundColor: '#ef4444',
          yAxisID: 'y'
        },
        {
          type: 'line',
          label: '% BS (vs Masuk)',
          data: pctVals,
          borderColor: '#0f766e',
          backgroundColor: '#0f766e',
          tension: 0.25,
          borderWidth: 2,
          yAxisID: 'y1'
        }
      ]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { position: 'bottom' } },
      scales: {
        y: { beginAtZero: true, position: 'left', title: { display: true, text: 'Qty BS' } },
        y1: { beginAtZero: true, position: 'right', grid: { drawOnChartArea: false }, title: { display: true, text: '% BS' } }
      }
    }
  });
}

function jumpToMonth(ym) {
  const monthInput = document.getElementById('monthInput');
  monthInput.value = ym;
  syncDateRangeFromMonth();
  loadReport();
}

function onTopPeriodSelectChange() {
  const mm = document.getElementById('monthSelectIndo')?.value || '01';
  const yy = document.getElementById('yearSelectTop')?.value || getSystemMonthYm().slice(0, 4);
  jumpToMonth(`${yy}-${mm}`);
}

function renderSavedMonthsStrip(branch, pts, activeMonth, forcedYear = null) {
  const bar = document.getElementById('savedMonthsBar');
  if (!bar) return;

  const activeYm = activeMonth || document.getElementById('monthInput')?.value || getSystemMonthYm();
  const [actY, actM] = activeYm.split('-');
  const sysY = getSystemMonthYm().slice(0, 4);

  const yearSet = new Set([sysY, actY]);
  const ptByYm = {};
  for (const p of pts) {
    if (p.month && p.month.includes('-')) {
      yearSet.add(p.month.slice(0, 4));
      ptByYm[p.month] = p;
    }
  }
  const years = [...yearSet].filter(Boolean).sort((a, b) => b.localeCompare(a));
  const selectedYear = forcedYear || actY || years[0];

  const savedInYearCount = Array.from({ length: 12 }, (_, i) => `${selectedYear}-${String(i + 1).padStart(2, '0')}`)
    .filter(ym => Boolean(ptByYm[ym])).length;

  // Sinkronkan dropdown Bulan & Tahun di baris kontrol atas
  const mSelIndo = document.getElementById('monthSelectIndo');
  if (mSelIndo && actM) mSelIndo.value = actM;

  const ySelTop = document.getElementById('yearSelectTop');
  if (ySelTop) {
    ySelTop.innerHTML = years.map(y => `<option value="${y}" ${y === selectedYear ? 'selected' : ''}>${y}</option>`).join('');
    ySelTop.value = selectedYear;
  }

  const fillBadge = document.getElementById('yearFillBadge');
  if (fillBadge) {
    fillBadge.textContent = `${savedInYearCount}/12 bln`;
  }

  const monthSlotsHtml = MONTH_NAMES_ID.map((fullM, idx) => {
    const mm = String(idx + 1).padStart(2, '0');
    const ym = `${selectedYear}-${mm}`;
    const shortM = fullM.slice(0, 3);
    const pt = ptByYm[ym];
    const isAct = ym === activeYm;

    if (!pt) {
      return `
        <button type="button" class="month-slot is-empty ${isAct ? 'active-empty' : ''}"
          onclick="jumpToMonth('${ym}')"
          title="${fullM} ${selectedYear} — Belum ada data tersimpan">
          <span class="ms-name">${shortM}</span>
          <span class="ms-val">—</span>
        </button>
      `;
    }

    const pct = Number(pt.bsRatioInPct || 0);
    const over2 = pct > 2.0 ? 'pill-danger' : 'pill-ok';
    const actCls = isAct ? 'active' : '';
    return `
      <button type="button" class="month-slot has-data ${over2} ${actCls}"
        onclick="jumpToMonth('${ym}')"
        title="${fullM} ${selectedYear} • BS: ${fmtPct(pct)} (Klik untuk buka)">
        <span class="ms-name">${shortM}</span>
        <span class="ms-val">${fmtPct(pct)}</span>
      </button>
    `;
  }).join('');

  bar.style.display = 'block';
  bar.innerHTML = `
    <div class="ym-strip-grid">
      ${monthSlotsHtml}
    </div>
  `;
}

function onHistoryYearChange(year) {
  const branch = document.getElementById('branchSelect')?.value || 'SAIA';
  const curYm = document.getElementById('monthInput')?.value || getSystemMonthYm();
  const curMM = curYm.split('-')[1] || '01';
  const sameMonthTarget = `${year}-${curMM}`;

  const inYear = trendPointsCache.filter(p => p.month && p.month.startsWith(`${year}-`));
  if (inYear.some(p => p.month === sameMonthTarget)) {
    jumpToMonth(sameMonthTarget);
  } else if (inYear.length > 0) {
    // Buka bulan terakhir yang tersimpan pada tahun tersebut
    jumpToMonth(inYear[inYear.length - 1].month);
  } else {
    renderSavedMonthsStrip(branch, trendPointsCache, curYm, year);
    renderTrendSection(trendPointsCache, curYm);
  }
}

function getFilteredTrendPoints(pts, activeMonth) {
  if (!Array.isArray(pts) || !pts.length) return [];
  const mode = document.getElementById('trendLimitSelect')?.value || '6';
  const customWrap = document.getElementById('trendCustomRangeWrap');
  if (customWrap) {
    customWrap.style.display = mode === 'custom' ? 'inline-flex' : 'none';
  }

  if (mode === 'all') return pts;

  if (mode === 'year') {
    const activeYm = activeMonth || document.getElementById('monthInput')?.value || getSystemMonthYm();
    const targetYear = document.getElementById('yearSelectTop')?.value || activeYm.slice(0, 4);
    return pts.filter(p => p.month && p.month.startsWith(`${targetYear}-`));
  }

  if (mode === 'custom') {
    const fromEl = document.getElementById('trendFromYm');
    const toEl = document.getElementById('trendToYm');
    let fromYm = fromEl?.value || pts[0].month;
    let toYm = toEl?.value || pts[pts.length - 1].month;
    if (fromYm > toYm) {
      [fromYm, toYm] = [toYm, fromYm];
    }
    return pts.filter(p => p.month >= fromYm && p.month <= toYm);
  }

  const limit = parseInt(mode, 10);
  if (!Number.isNaN(limit) && limit > 0) {
    return pts.slice(-limit);
  }
  return pts;
}

function syncTrendCustomMonthDropdowns(pts) {
  const fromEl = document.getElementById('trendFromYm');
  const toEl = document.getElementById('trendToYm');
  if (!fromEl || !toEl) return;

  if (!pts.length) {
    fromEl.innerHTML = '';
    toEl.innerHTML = '';
    return;
  }

  const prevFrom = fromEl.value;
  const prevTo = toEl.value;
  const optsHtml = pts.map(p => `<option value="${p.month}">${fmtMonthIndo(p.month)}</option>`).join('');
  fromEl.innerHTML = optsHtml;
  toEl.innerHTML = optsHtml;

  const months = pts.map(p => p.month);
  const defaultFromIdx = Math.max(0, months.length - 6);
  fromEl.value = months.includes(prevFrom) ? prevFrom : months[defaultFromIdx];
  toEl.value = months.includes(prevTo) ? prevTo : months[months.length - 1];
}

function onTrendPeriodFilterChange() {
  const mode = document.getElementById('trendLimitSelect')?.value || '6';
  try { localStorage.setItem('bs_trend_limit', mode); } catch (_) {}
  const activeMonth = document.getElementById('monthInput')?.value || getSystemMonthYm();
  renderTrendSection(trendPointsCache, activeMonth);
}

function onTrendCustomRangeChange() {
  const fromEl = document.getElementById('trendFromYm');
  const toEl = document.getElementById('trendToYm');
  if (fromEl && toEl && fromEl.value > toEl.value) {
    toEl.value = fromEl.value;
  }
  const activeMonth = document.getElementById('monthInput')?.value || getSystemMonthYm();
  renderTrendSection(trendPointsCache, activeMonth);
}

function updateTrendRangeBadge(filteredPts, totalCount) {
  const badge = document.getElementById('trendRangeBadge');
  if (!badge) return;
  if (!filteredPts.length) {
    badge.textContent = '0 bln';
    return;
  }
  const first = fmtMonthShortIndo(filteredPts[0].month);
  const last = fmtMonthShortIndo(filteredPts[filteredPts.length - 1].month);
  const rangeTxt = filteredPts.length === 1 ? first : `${first} – ${last}`;
  const countTxt = filteredPts.length < totalCount
    ? `${filteredPts.length} dari ${totalCount} bln`
    : `${filteredPts.length} bln`;
  badge.textContent = `${rangeTxt} (${countTxt})`;
}

function renderTrendSection(pts, activeMonth) {
  syncTrendCustomMonthDropdowns(pts);
  const filteredPts = getFilteredTrendPoints(pts, activeMonth);
  updateTrendRangeBadge(filteredPts, pts.length);

  const tbody = document.getElementById('trendBody');
  if (!filteredPts.length) {
    tbody.innerHTML = '<tr><td colspan="8" style="text-align:center; color:#64748b;">Belum ada riwayat bulanan pada periode ini.</td></tr>';
    renderDynamicTrendChart([]);
    return;
  }

  const fullIdxByMonth = new Map(pts.map((p, i) => [p.month, i]));

  tbody.innerHTML = filteredPts.map((p) => {
    const fullIdx = fullIdxByMonth.get(p.month) ?? -1;
    const prev = fullIdx > 0 ? pts[fullIdx - 1] : null;
    let deltaHtml = '<span class="badge">-</span>';
    if (prev && prev.bsRatioInPct !== null && p.bsRatioInPct !== null) {
      const diff = Number((p.bsRatioInPct - prev.bsRatioInPct).toFixed(2));
      if (diff > 0) deltaHtml = `<span class="badge badge-danger">+${diff.toFixed(2)}% ↑</span>`;
      else if (diff < 0) deltaHtml = `<span class="badge badge-ok">${diff.toFixed(2)}% ↓</span>`;
      else deltaHtml = `<span class="badge">0.00% =</span>`;
    }
    const rowStyle = p.month === activeMonth ? 'background:#f0fdfa; cursor:pointer;' : 'cursor:pointer;';
    return `
      <tr style="${rowStyle}" onclick="jumpToMonth('${p.month}')">
        <td><strong>${fmtMonthIndo(p.month)}</strong></td>
        <td style="font-size:12px; color:#475569;">${fmtDateIndo(p.startDate)} – ${fmtDateIndo(p.endDate)}</td>
        <td class="num">${fmtInt(p.qtyIn)}</td>
        <td class="num">${fmtInt(p.qtySold)}</td>
        <td class="num"><strong>${fmtInt(p.qtyBS)}</strong></td>
        <td class="num">${ratioBadge(p.bsRatioInPct)}</td>
        <td class="num">${deltaHtml}</td>
        <td style="font-size:12px; color:#64748b;">${p.generatedAt}</td>
      </tr>
    `;
  }).join('');

  renderDynamicTrendChart(filteredPts, activeMonth);
}

async function syncData(forceParam = null) {
  const branch = (document.getElementById('syncBranchSelect')?.value || '').trim();
  const start = document.getElementById('startInput')?.value || '';
  const end = document.getElementById('endInput')?.value || '';
  const username = (document.getElementById('esbUserInput')?.value || '').trim();
  const password = document.getElementById('esbPassInput')?.value || '';
  const force = forceParam !== null ? forceParam : Boolean(document.getElementById('forceSyncChk')?.checked);
  const btn = document.getElementById('syncBtn');
  const statusEl = document.getElementById('syncStatus');

  if (!branch || branch === 'ALL') {
    showToast('Silakan pilih 1 cabang spesifik yang akan ditarik terlebih dahulu!');
    document.getElementById('syncBranchSelect')?.focus();
    return;
  }
  if (!username || !password) {
    showToast('Silakan masukkan Username dan Password ESB Core Anda terlebih dahulu!');
    document.getElementById(username ? 'esbPassInput' : 'esbUserInput')?.focus();
    return;
  }

  const sysYm = getSystemMonthYm();
  if (start.slice(0, 7) !== sysYm || end.slice(0, 7) !== sysYm) {
    showToast(`Penarikan via API dikunci khusus untuk bulan berjalan (${fmtMonthIndo(sysYm)}).`, 5000);
    lockSyncDatesToCurrentMonth();
    return;
  }
  if (start > end) {
    showToast('Tanggal Mulai tidak boleh melebihi Tanggal Akhir!');
    return;
  }

  requestBrowserNotifPermission();
  const startedMs = Date.now();
  btn.disabled = true;
  btn.textContent = 'Memproses...';
  setLiveProgress(statusEl, `Menghubungi server untuk penarikan cabang ${branch}...`, startedMs);

  try {
    const res = await fetch('api.php?action=sync_start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ branch, start, end, username, password, force })
    });
    const data = await res.json();
    if (!data.ok || !data.jobId) {
      const errMsg = data.error || 'Gagal memulai sinkronisasi';
      if (statusEl) statusEl.innerHTML = '';
      showCompletionNotif({
        ok: false,
        title: 'Penarikan Data Ditolak',
        subtitle: errMsg
      });
      return;
    }

    const jobId = data.jobId;
    while (true) {
      await new Promise(r => setTimeout(r, 1500));
      const jr = await fetch(`api.php?action=job_status&jobId=${encodeURIComponent(jobId)}`);
      const jd = await jr.json();
      if (!jd.ok) {
        throw new Error(jd.error || 'Gagal membaca status sinkronisasi');
      }
      const job = jd.job || {};
      if (job.status === 'error') {
        if (statusEl) statusEl.innerHTML = '';
        showCompletionNotif({
          ok: false,
          title: 'Sinkronisasi API ESB Gagal',
          subtitle: job.message || 'Terjadi kesalahan saat menarik data dari ESB Core.'
        });
        return;
      }
      if (job.status === 'done') {
        if (statusEl) statusEl.innerHTML = '';
        const passInput = document.getElementById('esbPassInput');
        if (passInput) passInput.value = '';
        const targetMonth = job.month || sysYm;
        document.getElementById('branchSelect').value = branch;
        document.getElementById('monthInput').value = targetMonth;
        switchLayer('dashboard');
        await loadReport();

        const sm = job.summary || {};
        const detailRows = [
          ['Cabang', `${branch}${job.branchName ? ' — ' + job.branchName : ''}`],
          ['Periode Tanggal', `${fmtDateIndo(job.startDate || start)} – ${fmtDateIndo(job.endDate || end)}`],
          ['Produksi (Qty In)', fmtNum(sm.qtyIn)],
          ['Qty Terjual', fmtNum(sm.qtySold)],
          ['Bad Stock (Qty BS)', `${fmtNum(sm.qtyBS)} (${fmtPct(sm.bsRatioInPct)})`],
          ['Ditarik Oleh', `${job.syncedBy || username} • Durasi ${fmtElapsedSec(startedMs)}`]
        ];
        showCompletionNotif({
          ok: true,
          title: 'Sinkronisasi API ESB Berhasil!',
          subtitle: `Data cabang ${branch} berhasil diperbarui dan konsolidasi ALL sudah disinkronkan.`,
          rows: detailRows,
          btnLabel: 'Lihat Laporan Cabang'
        });
        return;
      }
      setLiveProgress(statusEl, job.message || 'Memproses penarikan data ESB...', startedMs);
    }
  } catch (e) {
    if (statusEl) statusEl.innerHTML = '';
    showCompletionNotif({
      ok: false,
      title: 'Koneksi Sinkronisasi Terputus',
      subtitle: e.message
    });
  } finally {
    btn.disabled = false;
    btn.textContent = 'Tarik Data via API ESB';
  }
}

function renderDashboard(rep) {
  document.getElementById('emptyState').style.display = 'none';
  document.getElementById('dashboardContent').style.display = 'block';

  const m = rep.meta;
  const s = rep.summary;
  const locChip = m.outletLocation
    ? `<span class="meta-chip meta-chip-teal">Gudang: <strong>${m.outletLocation}</strong></span>`
    : '';
  const rangeText = (m.startDate && m.endDate)
    ? `${fmtDateIndo(m.startDate)} – ${fmtDateIndo(m.endDate)} (${m.daysCount} hari)`
    : fmtMonthIndo(m.month);
  const byWho = m.syncedBy ? ` • oleh <strong>${m.syncedBy}</strong>` : '';

  document.getElementById('metaInfo').innerHTML = `
    <span class="meta-chip meta-chip-print-only"><strong>${m.branchCode} — ${m.branchName}</strong></span>
    ${locChip}
    <span class="meta-chip">Periode: <strong>${rangeText}</strong></span>
    <span class="meta-chip meta-chip-muted">Update: ${fmtDateTimeIndo(m.generatedAt)}${byWho}</span>
  `;

  const txEl = document.getElementById('txInfo');
  const txEntries = Object.entries(m.stockMovementTxSummary || {}).filter(([k]) => k !== 'Beginning');
  if (txEl) {
    if (txEntries.length) {
      txEl.style.display = 'flex';
      txEl.innerHTML = `<span class="tx-strip-title">Sumber Product In:</span>` +
        txEntries.map(([k, v]) => `<span class="tx-mini-pill">${k}: <strong>${fmtInt(v)}</strong></span>`).join('');
    } else {
      txEl.style.display = 'none';
      txEl.innerHTML = '';
    }
  }

  // Banner peringatan jika konsolidasi ALL belum mencakup seluruh cabang atau batas tanggal berbeda
  const warnEl = document.getElementById('allSyncWarning');
  if (warnEl) {
    const branchRows = rep.byBranch || [];
    const branchSel = document.getElementById('branchSelect');
    const totalOutletBranches = m.expectedBranchCount || (branchSel ? Math.max(0, branchSel.options.length - 1) : branchRows.length);
    if (m.branchCode === 'ALL' && branchRows.length > 0) {
      const endDates = [...new Set(branchRows.map(b => b.endDate).filter(Boolean))];
      const isPartialBranches = totalOutletBranches > 0 && branchRows.length < totalOutletBranches;
      const isMixedDates = endDates.length > 1;
      if (isPartialBranches || isMixedDates) {
        const parts = [];
        if (isPartialBranches) {
          parts.push(`baru <strong>${branchRows.length} dari ${totalOutletBranches} cabang</strong> yang tersimpan pada periode ini`);
        }
        if (isMixedDates) {
          const perBr = branchRows
            .filter(b => b.endDate)
            .map(b => `${b.branchCode} s/d ${fmtDateIndo(b.endDate)}`)
            .join(', ');
          parts.push(`batas tanggal penarikan antar cabang belum seragam (${perBr})`);
        }
        warnEl.style.display = 'flex';
        warnEl.innerHTML = `<span>⚠️</span><div><strong>Catatan Konsolidasi ALL:</strong> Saat ini ${parts.join(' dan ')}. Angka di bawah hanya menjumlahkan cabang yang sudah masuk.</div>`;
      } else {
        warnEl.style.display = 'none';
        warnEl.innerHTML = '';
      }
    } else {
      warnEl.style.display = 'none';
      warnEl.innerHTML = '';
    }
  }

  document.getElementById('kpiQtyIn').innerHTML = `${fmtInt(s.qtyIn)} <span class="kpi-unit">Pcs</span>`;
  document.getElementById('kpiQtySold').innerHTML = `${fmtInt(s.qtySold)} <span class="kpi-unit">Pcs</span>`;

  const isOver2 = (s.bsRatioInPct || 0) > 2.0;
  const kpiCardBSEl = document.getElementById('kpiCardBS');
  const kpiQtyEl = document.getElementById('kpiQtyBS');
  const kpiRatioEl = document.getElementById('kpiRatioBS');
  if (kpiCardBSEl) {
    kpiCardBSEl.classList.toggle('bs-danger', isOver2);
    kpiCardBSEl.classList.toggle('bs-ok', !isOver2);
  }
  kpiQtyEl.innerHTML = `${fmtInt(s.qtyBS)} <span class="kpi-unit">Pcs</span>`;
  kpiQtyEl.classList.toggle('text-danger', isOver2);
  kpiQtyEl.classList.toggle('text-ok', !isOver2);
  const statusTxt = isOver2 ? 'Melewati batas 2%' : 'Aman ≤ 2%';
  kpiRatioEl.textContent = `${fmtPct(s.bsRatioInPct)} vs Masuk • ${fmtPct(s.bsRatioOutPct)} vs Keluar (${statusTxt})`;
  kpiRatioEl.classList.toggle('text-danger', isOver2);
  kpiRatioEl.classList.toggle('text-ok', !isOver2);

  const activeItems = (rep.byItem || []).filter(
    it => !EXCLUDED_CATS_LOWER.has(String(it.category || '').trim().toLowerCase())
  );
  const bsItemCnt = activeItems.filter(it => (it.qtyBS || 0) > 0).length;
  const over2Cnt = activeItems.filter(it => (it.qtyBS || 0) > 0 && (it.bsRatioInPct || 0) > 2.0).length;
  const over2El = document.getElementById('kpiOver2Count');
  if (over2El) {
    over2El.innerHTML = `${fmtInt(over2Cnt)} <span class="kpi-unit">Jenis Menu</span>`;
    over2El.classList.toggle('text-danger', over2Cnt > 0);
    over2El.classList.toggle('text-ok', over2Cnt === 0);
  }
  document.getElementById('kpiItemSub').textContent = `${fmtInt(bsItemCnt)} menu ada BS dari ${fmtInt(activeItems.length)} jenis menu dijual (klik lihat)`;

  itemPage = 1;
  renderCategoryTable(rep);
  renderSubCategoryTable(rep);
  populateCategoryFilter(rep);
  renderItemsTable();
  renderBranchTable(rep);
}

function jumpToOver2Items() {
  const sEl = document.getElementById('searchItem');
  const cEl = document.getElementById('filterCat');
  const overEl = document.getElementById('onlyOver2');
  const bsEl = document.getElementById('onlyBS');
  if (sEl) sEl.value = '';
  if (cEl) cEl.value = '';
  if (bsEl) bsEl.checked = false;
  if (overEl) overEl.checked = true;
  switchTab('tabItem');
  onItemsFilterChange();
  document.getElementById('tabItem')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function renderBranchTable(rep) {
  const btn = document.getElementById('tabBranchBtn');
  const rows = rep.byBranch || [];
  if (!rows.length) {
    btn.style.display = 'none';
    if (document.getElementById('tabBranch').classList.contains('active')) {
      switchTab('tabCategory');
    }
    return;
  }
  btn.style.display = 'inline-block';
  const fallbackPeriod = (rep.meta?.startDate && rep.meta?.endDate)
    ? `${fmtDateIndo(rep.meta.startDate)} – ${fmtDateIndo(rep.meta.endDate)}`
    : fmtMonthIndo(rep.meta?.month);
  document.getElementById('branchBody').innerHTML = rows.map((b, idx) => {
    const pTxt = (b.startDate && b.endDate)
      ? `${fmtDateIndo(b.startDate)} – ${fmtDateIndo(b.endDate)}`
      : fallbackPeriod;
    const over2Txt = b.over2Count !== undefined ? `${fmtInt(b.over2Count)} menu` : '-';
    return `
    <tr style="cursor:pointer;" onclick="selectBranch('${b.branchCode}')">
      <td>${idx + 1}</td>
      <td><code>${b.branchCode}</code></td>
      <td><strong>${b.branchName}</strong></td>
      <td><span class="badge badge-info">${b.outletLocation}</span></td>
      <td style="font-size:12px; color:#475569;">${pTxt}</td>
      <td class="num">${fmtInt(b.qtyIn)}</td>
      <td class="num">${fmtInt(b.qtySold)}</td>
      <td class="num"><strong>${fmtInt(b.qtyBS)}</strong></td>
      <td class="num">${over2Txt}</td>
      <td class="num">${ratioBadge(b.bsRatioInPct)}</td>
    </tr>
  `;
  }).join('');
}

function selectBranch(code) {
  document.getElementById('branchSelect').value = code;
  loadReport();
}

function renderCharts(rep) {
  const cats = rep.byCategory.slice(0, 8);
  const ctx1 = document.getElementById('catChart').getContext('2d');
  if (catChartInst) catChartInst.destroy();
  catChartInst = new Chart(ctx1, {
    type: 'bar',
    data: {
      labels: cats.map(c => c.category),
      datasets: [
        { label: 'Qty Masuk', data: cats.map(c => c.qtyIn), backgroundColor: '#0ea5e9' },
        { label: 'Qty Terjual', data: cats.map(c => c.qtySold), backgroundColor: '#10b981' },
        { label: 'Qty BS', data: cats.map(c => c.qtyBS), backgroundColor: '#ef4444' }
      ]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { position: 'bottom' } },
      scales: { y: { beginAtZero: true } }
    }
  });

  const topItems = [...rep.byItem].filter(i => i.qtyBS > 0).sort((a, b) => b.qtyBS - a.qtyBS).slice(0, 10);
  const ctx2 = document.getElementById('topItemChart').getContext('2d');
  if (topItemChartInst) topItemChartInst.destroy();
  topItemChartInst = new Chart(ctx2, {
    type: 'bar',
    data: {
      labels: topItems.map(i => i.productName.length > 26 ? i.productName.slice(0, 26) + '...' : i.productName),
      datasets: [{
        label: 'Qty BS',
        data: topItems.map(i => i.qtyBS),
        backgroundColor: '#dc2626'
      }]
    },
    options: {
      indexAxis: 'y',
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: { x: { beginAtZero: true } }
    }
  });
}

function ratioBadge(pct) {
  if (pct === null || pct === undefined) return '<span class="badge badge-muted">—</span>';
  const num = Number(pct);
  if (Number.isNaN(num)) return '<span class="badge badge-muted">—</span>';
  if (num > 2.0) return `<span class="badge badge-danger">${num.toFixed(2)}%</span>`;
  return `<span class="badge badge-ok">${num.toFixed(2)}%</span>`;
}

function buildPrev3HistoryLookup(baseYm) {
  const prev3 = getPrev3Months(baseYm);
  const catPctByMonth = {};
  const subPctByMonth = {};
  const subOnlyPctByMonth = {};
  const summaryPctByMonth = {};
  const subTotPctByMonth = {};

  for (const ym of prev3) {
    catPctByMonth[ym] = {};
    subPctByMonth[ym] = {};
    subOnlyPctByMonth[ym] = {};
    summaryPctByMonth[ym] = null;
    subTotPctByMonth[ym] = null;

    const pt = trendPointsCache.find(p => p.month === ym);
    if (!pt) continue;

    summaryPctByMonth[ym] = (pt.bsRatioInPct !== undefined && pt.bsRatioInPct !== null)
      ? Number(pt.bsRatioInPct)
      : null;

    for (const c of (pt.byCategory || [])) {
      const key = String(c.category || '').trim().toLowerCase();
      if (!key) continue;
      const pct = (c.bsRatioInPct !== undefined && c.bsRatioInPct !== null)
        ? Number(c.bsRatioInPct)
        : (Number(c.qtyIn || 0) > 0 ? Number((Number(c.qtyBS || 0) / Number(c.qtyIn) * 100).toFixed(2)) : null);
      catPctByMonth[ym][key] = pct;
    }

    let sIn = 0, sBS = 0;
    for (const sc of (pt.bySubCategory || [])) {
      const catK = String(sc.category || '').trim().toLowerCase();
      const subK = String(sc.subCategory || '').trim().toLowerCase();
      if (!subK) continue;
      const qIn = Number(sc.qtyIn || 0);
      const qBS = Number(sc.qtyBS || 0);
      sIn += qIn;
      sBS += qBS;
      const pct = (sc.bsRatioInPct !== undefined && sc.bsRatioInPct !== null)
        ? Number(sc.bsRatioInPct)
        : (qIn > 0 ? Number((qBS / qIn * 100).toFixed(2)) : null);
      subPctByMonth[ym][`${catK}||${subK}`] = pct;
      if (subOnlyPctByMonth[ym][subK] === undefined) {
        subOnlyPctByMonth[ym][subK] = pct;
      }
    }
    if (sIn > 0) {
      subTotPctByMonth[ym] = Number((sBS / sIn * 100).toFixed(2));
    } else if (summaryPctByMonth[ym] !== null) {
      subTotPctByMonth[ym] = summaryPctByMonth[ym];
    }
  }

  return { prev3, catPctByMonth, subPctByMonth, subOnlyPctByMonth, summaryPctByMonth, subTotPctByMonth };
}

function renderCategoryTable(rep) {
  const activeMonth = rep.meta?.month || document.getElementById('monthInput')?.value || getSystemMonthYm();
  const { prev3, catPctByMonth, summaryPctByMonth } = buildPrev3HistoryLookup(activeMonth);
  const activeShort = fmtMonthShortIndo(activeMonth);
  const activeFull = fmtMonthIndo(activeMonth);

  const pillEl = document.getElementById('histMonthsPill');
  if (pillEl) {
    pillEl.textContent = `Pembanding 3 Bulan Sebelumnya: ${prev3.map(fmtMonthShortIndo).join(', ')}`;
  }
  const hintEl = document.getElementById('catPeriodHint');
  if (hintEl) {
    hintEl.textContent = `Data transaksi periode ${activeFull} disandingkan dengan % BS 3 bulan sebelumnya`;
  }

  const thead = document.getElementById('catHead');
  if (thead) {
    thead.innerHTML = `
      <tr class="th-group-row">
        <th rowspan="2" style="width:44px;">No</th>
        <th rowspan="2">Category</th>
        <th colspan="4" class="th-group-main">Data Periode Dipilih (${activeFull})</th>
        <th colspan="3" class="th-group-hist col-hist-start">Persentase BS — 3 Bulan Sebelumnya</th>
        <th rowspan="2" class="num th-active-pct col-active-pct">% BS<br><span>${activeShort}</span></th>
      </tr>
      <tr class="th-sub-row">
        <th class="num">Jml Item</th>
        <th class="num">Produksi (Qty In)</th>
        <th class="num">Qty Terjual</th>
        <th class="num">Bad Stock (Qty BS)</th>
        ${prev3.map((ym, i) => `<th class="num col-hist ${i === 0 ? 'col-hist-start' : ''}">% BS ${fmtMonthShortIndo(ym)}</th>`).join('')}
      </tr>
    `;
  }

  const visibleCats = (rep.byCategory || []).filter(
    c => !EXCLUDED_CATS_LOWER.has(String(c.category || '').trim().toLowerCase())
  );
  const visibleItemsCount = (rep.byItem || []).filter(
    it => !EXCLUDED_CATS_LOWER.has(String(it.category || '').trim().toLowerCase())
  ).length;

  const tbody = document.getElementById('catBody');
  tbody.innerHTML = visibleCats.map((c, idx) => {
    const catKey = String(c.category || '').trim().toLowerCase();
    const histCells = prev3.map((ym, i) => {
      const pct = catPctByMonth[ym]?.[catKey] ?? null;
      return `<td class="num col-hist ${i === 0 ? 'col-hist-start' : ''}">${ratioBadge(pct)}</td>`;
    }).join('');
    return `
      <tr>
        <td class="text-muted">${idx + 1}</td>
        <td><strong>${c.category}</strong></td>
        <td class="num">${fmtNum(c.itemCount)}</td>
        <td class="num">${fmtNum(c.qtyIn)}</td>
        <td class="num">${fmtNum(c.qtySold)}</td>
        <td class="num"><strong>${fmtNum(c.qtyBS)}</strong></td>
        ${histCells}
        <td class="num col-active-pct">${ratioBadge(c.bsRatioInPct)}</td>
      </tr>
    `;
  }).join('');

  const s = rep.summary;
  const footHistCells = prev3.map((ym, i) => {
    const pct = summaryPctByMonth[ym];
    return `<td class="num col-hist ${i === 0 ? 'col-hist-start' : ''}">${ratioBadge(pct)}</td>`;
  }).join('');

  document.getElementById('catFoot').innerHTML = `
    <tr>
      <td colspan="2">TOTAL KESELURUHAN</td>
      <td class="num">${fmtInt(visibleItemsCount)}</td>
      <td class="num">${fmtInt(s.qtyIn)}</td>
      <td class="num">${fmtInt(s.qtySold)}</td>
      <td class="num">${fmtInt(s.qtyBS)}</td>
      ${footHistCells}
      <td class="num col-active-pct">${ratioBadge(s.bsRatioInPct)}</td>
    </tr>
  `;
}

function renderSubCategoryTable(rep) {
  const activeMonth = rep.meta?.month || document.getElementById('monthInput')?.value || getSystemMonthYm();
  const { prev3, subPctByMonth, subOnlyPctByMonth, subTotPctByMonth } = buildPrev3HistoryLookup(activeMonth);
  const activeShort = fmtMonthShortIndo(activeMonth);
  const activeFull = fmtMonthIndo(activeMonth);

  const thead = document.getElementById('subCatHead');
  if (thead) {
    thead.innerHTML = `
      <tr class="th-group-row">
        <th rowspan="2" style="width:44px;">No</th>
        <th rowspan="2">Sub Category</th>
        <th rowspan="2">Category</th>
        <th colspan="2" class="th-group-main">Periode Dipilih (${activeFull})</th>
        <th colspan="3" class="th-group-hist col-hist-start">Persentase BS — 3 Bulan Sebelumnya</th>
        <th rowspan="2" class="num th-active-pct col-active-pct">% BS<br><span>${activeShort}</span></th>
      </tr>
      <tr class="th-sub-row">
        <th class="num">Produksi (Qty In)</th>
        <th class="num">Bad Stock (Qty BS)</th>
        ${prev3.map((ym, i) => `<th class="num col-hist ${i === 0 ? 'col-hist-start' : ''}">% BS ${fmtMonthShortIndo(ym)}</th>`).join('')}
      </tr>
    `;
  }

  let subs = rep.bySubCategory;
  if (!subs || !subs.length) {
    const map = {};
    for (const it of rep.byItem) {
      const k = it.subCategory || '-';
      if (!map[k]) map[k] = { subCategory: k, category: it.category, qtyIn: 0, qtyBS: 0 };
      map[k].qtyIn += it.qtyIn;
      map[k].qtyBS += it.qtyBS;
    }
    subs = Object.values(map).map(x => ({
      ...x,
      bsRatioInPct: x.qtyIn > 0 ? Number((x.qtyBS / x.qtyIn * 100).toFixed(2)) : null
    })).sort((a, b) => (b.qtyBS - a.qtyBS) || (b.qtyIn - a.qtyIn));
  }

  let totIn = 0, totBS = 0;
  document.getElementById('subCatBody').innerHTML = subs.map((s, idx) => {
    totIn += s.qtyIn;
    totBS += s.qtyBS;
    const catK = String(s.category || '').trim().toLowerCase();
    const subK = String(s.subCategory || '').trim().toLowerCase();
    const histCells = prev3.map((ym, i) => {
      const map1 = subPctByMonth[ym] || {};
      const map2 = subOnlyPctByMonth[ym] || {};
      const pct = (map1[`${catK}||${subK}`] !== undefined)
        ? map1[`${catK}||${subK}`]
        : (map2[subK] ?? null);
      return `<td class="num col-hist ${i === 0 ? 'col-hist-start' : ''}">${ratioBadge(pct)}</td>`;
    }).join('');
    return `
      <tr>
        <td class="text-muted">${idx + 1}</td>
        <td><strong>${s.subCategory}</strong></td>
        <td><span class="cat-chip">${s.category}</span></td>
        <td class="num">${fmtNum(s.qtyIn)}</td>
        <td class="num"><strong>${fmtNum(s.qtyBS)}</strong></td>
        ${histCells}
        <td class="num col-active-pct">${ratioBadge(s.bsRatioInPct)}</td>
      </tr>
    `;
  }).join('');

  const pct = totIn > 0 ? Number((totBS / totIn * 100).toFixed(2)) : 0;
  const footHistCells = prev3.map((ym, i) => {
    const hPct = subTotPctByMonth[ym];
    return `<td class="num col-hist ${i === 0 ? 'col-hist-start' : ''}">${ratioBadge(hPct)}</td>`;
  }).join('');

  document.getElementById('subCatFoot').innerHTML = `
    <tr>
      <td colspan="3">TOTAL SUB CATEGORY</td>
      <td class="num">${fmtNum(totIn)}</td>
      <td class="num">${fmtNum(totBS)}</td>
      ${footHistCells}
      <td class="num col-active-pct">${ratioBadge(pct)}</td>
    </tr>
  `;
}

function populateCategoryFilter(rep) {
  const sel = document.getElementById('filterCat');
  const prev = sel.value;
  sel.innerHTML = '<option value="">Semua Kategori</option>' +
    rep.byCategory.map(c => `<option value="${c.category}">${c.category} (${c.itemCount})</option>`).join('');
  if ([...sel.options].some(o => o.value === prev)) sel.value = prev;
}

function onItemsFilterChange() {
  itemPage = 1;
  renderItemsTable();
}

function sortItems(key) {
  if (sortState.key === key) sortState.asc = !sortState.asc;
  else { sortState.key = key; sortState.asc = false; }
  itemPage = 1;
  renderItemsTable();
}

function goToItemPage(p) {
  itemPage = p;
  renderItemsTable();
}

function onItemPageSizeChange(val) {
  itemPageSize = Number(val) || 20;
  itemPage = 1;
  renderItemsTable();
}

function buildPageNumbers(current, total) {
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1);
  const pages = [1];
  if (current > 3) pages.push('...');
  const start = Math.max(2, current - 1);
  const end = Math.min(total - 1, current + 1);
  for (let i = start; i <= end; i++) pages.push(i);
  if (current < total - 2) pages.push('...');
  pages.push(total);
  return pages;
}

function renderItemsTable() {
  if (!currentReport) return;
  const q = document.getElementById('searchItem').value.trim().toLowerCase();
  const cat = document.getElementById('filterCat').value;
  const onlyBS = document.getElementById('onlyBS').checked;
  const onlyOver2 = document.getElementById('onlyOver2')?.checked;

  const baseItems = (currentReport.byItem || []).filter(
    it => !EXCLUDED_CATS_LOWER.has(String(it.category || '').trim().toLowerCase())
  );

  let list = baseItems.filter(it => {
    if (cat && it.category !== cat) return false;
    if (onlyBS && it.qtyBS <= 0) return false;
    if (onlyOver2 && (it.bsRatioInPct === null || it.bsRatioInPct <= 2.0)) return false;
    if (q && !(it.productName.toLowerCase().includes(q) || it.productCode.toLowerCase().includes(q))) return false;
    return true;
  });

  const k = sortState.key;
  const dir = sortState.asc ? 1 : -1;
  list.sort((a, b) => {
    const va = a[k] ?? -1;
    const vb = b[k] ?? -1;
    if (typeof va === 'string') return va.localeCompare(vb) * dir;
    return (va - vb) * dir;
  });

  const totalFiltered = list.length;
  const effectiveSize = itemPageSize > 0 ? itemPageSize : Math.max(1, totalFiltered);
  const totalPages = Math.max(1, Math.ceil(totalFiltered / effectiveSize));
  if (itemPage > totalPages) itemPage = totalPages;
  if (itemPage < 1) itemPage = 1;

  const startIdx = (itemPage - 1) * effectiveSize;
  const endIdx = Math.min(totalFiltered, startIdx + effectiveSize);
  const pageItems = list.slice(startIdx, endIdx);

  const rangeInfo = totalFiltered === 0
    ? `0 dari ${baseItems.length} item aktif`
    : `Menampilkan ${fmtNum(startIdx + 1)}–${fmtNum(endIdx)} dari ${fmtNum(totalFiltered)} item` +
      (totalFiltered !== baseItems.length ? ` (total ${fmtNum(baseItems.length)} item aktif)` : ' aktif');

  document.getElementById('itemCountLabel').textContent = rangeInfo;

  if (!pageItems.length) {
    document.getElementById('itemBody').innerHTML = `
      <tr><td colspan="10" style="text-align:center; color:#64748b; padding:26px;">Tidak ada item yang sesuai filter pencarian.</td></tr>
    `;
  } else {
    document.getElementById('itemBody').innerHTML = pageItems.map((it, idx) => `
      <tr>
        <td class="text-muted">${startIdx + idx + 1}</td>
        <td><code>${it.productCode}</code></td>
        <td><strong>${it.productName}</strong></td>
        <td><span class="cat-chip">${it.category}</span></td>
        <td>${it.subCategory || '-'}</td>
        <td>${it.uom}</td>
        <td class="num">${fmtNum(it.qtyIn)}</td>
        <td class="num">${fmtNum(it.qtySold)}</td>
        <td class="num"><strong>${fmtNum(it.qtyBS)}</strong></td>
        <td class="num">${ratioBadge(it.bsRatioInPct)}</td>
      </tr>
    `).join('');
  }

  const pagEl = document.getElementById('itemPagination');
  if (pagEl) {
    const sizeOptions = [15, 20, 30, 50, 100, 0].map(sz => {
      const lbl = sz === 0 ? 'Semua baris' : `${sz} baris / hal`;
      return `<option value="${sz}" ${itemPageSize === sz ? 'selected' : ''}>${lbl}</option>`;
    }).join('');

    const numsHtml = buildPageNumbers(itemPage, totalPages).map(p => {
      if (p === '...') return `<span class="pg-ellipsis">…</span>`;
      const act = p === itemPage ? 'active' : '';
      return `<button type="button" class="pg-btn ${act}" onclick="goToItemPage(${p})">${p}</button>`;
    }).join('');

    pagEl.innerHTML = `
      <div class="pg-left">
        <span class="pg-summary">${rangeInfo}</span>
        <select class="pg-size-select" onchange="onItemPageSizeChange(this.value)" title="Jumlah baris per halaman">
          ${sizeOptions}
        </select>
      </div>
      <div class="pg-controls">
        <button type="button" class="pg-btn pg-nav" ${itemPage <= 1 ? 'disabled' : ''} onclick="goToItemPage(${itemPage - 1})">‹ Sebelumnya</button>
        ${numsHtml}
        <button type="button" class="pg-btn pg-nav" ${itemPage >= totalPages ? 'disabled' : ''} onclick="goToItemPage(${itemPage + 1})">Berikutnya ›</button>
      </div>
    `;
  }
}

function renderAuditTable(rep) {
  const rows = rep.meta.bsPaymentAudit || [];
  let totCnt = 0, totAmt = 0;
  document.getElementById('auditBody').innerHTML = rows.map(r => {
    totCnt += r.count;
    totAmt += r.amount;
    return `
      <tr>
        <td><strong>${r.paymentMethodName}</strong></td>
        <td class="num">${fmtNum(r.count)}</td>
        <td class="num">${fmtRp(r.amount)}</td>
      </tr>
    `;
  }).join('');
  document.getElementById('auditFoot').innerHTML = `
    <tr>
      <td>TOTAL PAYMENT SUMMARY BS</td>
      <td class="num">${fmtNum(totCnt)}</td>
      <td class="num">${fmtRp(totAmt)}</td>
    </tr>
  `;
}

async function exportExcel() {
  if (!currentReport) { showToast('Tidak ada data untuk diexport'); return; }
  const m = currentReport.meta;
  const btn = document.getElementById('exportBtn');
  const origTxt = btn ? btn.textContent : 'Export Excel (.xlsx)';

  try {
    if (btn) {
      btn.disabled = true;
      btn.textContent = 'Menyiapkan Excel...';
    }
    const url = `api.php?action=export_excel&branch=${encodeURIComponent(m.branchCode)}&month=${encodeURIComponent(m.month)}`;
    const res = await fetch(url);
    const ct = res.headers.get('Content-Type') || '';
    if (res.ok && !ct.includes('application/json')) {
      const blob = await res.blob();
      const dlUrl = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = dlUrl;
      a.download = `Laporan_BS_${m.branchCode}_${m.month}.xlsx`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(dlUrl), 1500);
      showToast(`Laporan Excel ${m.branchCode} (${fmtMonthIndo(m.month)}) berhasil diunduh!`);
      return;
    }
  } catch (_) {
    // Fallback ke SheetJS di bawah jika server tidak terjangkau
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = origTxt;
    }
  }

  // Fallback client-side
  const { prev3, catPctByMonth, subPctByMonth, subOnlyPctByMonth } = buildPrev3HistoryLookup(m.month);
  const prevHeaders = prev3.map(ym => `% BS ${fmtMonthShortIndo(ym)}`);
  const actHeader = `% BS ${fmtMonthShortIndo(m.month)}`;

  const catSheetData = [
    ['LAPORAN BAD STOCK STANDAR'],
    ['Cabang', `${m.branchCode} - ${m.branchName}`],
    ['Periode', m.month],
    [],
    ['Category', 'Jml Item', 'Produksi (Qty In)', 'Qty Terjual', 'Bad Stock (Qty BS)', ...prevHeaders, actHeader],
    ...currentReport.byCategory.map(c => {
      const catK = String(c.category || '').trim().toLowerCase();
      return [
        c.category,
        c.itemCount ?? 0,
        c.qtyIn,
        c.qtySold,
        c.qtyBS,
        ...prev3.map(ym => catPctByMonth[ym]?.[catK] ?? '-'),
        c.bsRatioInPct ?? 0
      ];
    }),
    [],
    ['Sub Category', 'Category', 'Produksi (Qty In)', 'Bad Stock (Qty BS)', ...prevHeaders, actHeader],
    ...(currentReport.bySubCategory || []).map(s => {
      const catK = String(s.category || '').trim().toLowerCase();
      const subK = String(s.subCategory || '').trim().toLowerCase();
      return [
        s.subCategory,
        s.category,
        s.qtyIn,
        s.qtyBS,
        ...prev3.map(ym => {
          const m1 = subPctByMonth[ym] || {};
          const m2 = subOnlyPctByMonth[ym] || {};
          return (m1[`${catK}||${subK}`] !== undefined) ? m1[`${catK}||${subK}`] : (m2[subK] ?? '-');
        }),
        s.bsRatioInPct ?? 0
      ];
    })
  ];

  const itemSheetData = [
    ['Category', 'Sub Category', 'Kode', 'Product / Menu Name', 'UOM', 'Produksi', 'Terjual', 'Bad Stock', 'Persentase (%)'],
    ...currentReport.byItem.map(it => [
      it.category, it.subCategory || '-', it.productCode, it.productName, it.uom,
      it.qtyIn, it.qtySold, it.qtyBS, it.bsRatioInPct ?? 0
    ])
  ];

  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(catSheetData), 'REKAP BS KATEGORI');
  XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(itemSheetData), 'REPORT PER-ITEM');
  XLSX.writeFile(wb, `Laporan_BS_${m.branchCode}_${m.month}.xlsx`);
}

let masterByCode = null;
let masterByName = null;

async function ensureMasterProduct() {
  if (masterByCode) return;
  masterByCode = {};
  masterByName = {};
  try {
    const res = await fetch('data/master_product.json');
    if (!res.ok) return;
    const list = await res.json();
    for (const it of list) {
      const code = String(it.productCode || '').trim();
      const name = String(it.productName || '').trim();
      if (code) masterByCode[code] = it;
      if (name) masterByName[name.toLowerCase()] = it;
    }
  } catch (_) {}
}

function openImportModal() {
  document.getElementById('importStatus').textContent = '';
  document.getElementById('importModal').style.display = 'flex';
}

function closeImportModal() {
  document.getElementById('importModal').style.display = 'none';
}

function parseSheet(ws) {
  const raw = XLSX.utils.sheet_to_json(ws, { header: 1, defval: '' });
  let headerIdx = 0;
  for (const i in raw.slice(0, 25)) {
    const line = raw[i].map(c => String(c).toLowerCase()).join('|');
    if (
      (line.includes('menu name') || line.includes('product name') || line.includes('nama') || line.includes('sales number')) &&
      (line.includes('qty') || line.includes('uom') || line.includes('start') || line.includes('in'))
    ) {
      headerIdx = Number(i);
      break;
    }
  }
  const headers = raw[headerIdx].map(h => String(h).trim());
  const rows = [];
  for (let i = headerIdx + 1; i < raw.length; i++) {
    const r = raw[i];
    if (!r || r.every(c => c === '' || c === null || c === undefined)) continue;
    const obj = {};
    headers.forEach((h, idx) => { if (h) obj[h] = r[idx]; });
    rows.push(obj);
  }
  return rows;
}

async function readWorkbookSheets(file) {
  const buf = await file.arrayBuffer();
  const wb = XLSX.read(buf, { type: 'array' });
  const out = {};
  for (const name of wb.SheetNames) {
    out[name] = parseSheet(wb.Sheets[name]);
  }
  return { names: wb.SheetNames, sheets: out };
}

function pickField(row, candidates, suffixMatch = null) {
  const keys = Object.keys(row);
  for (const cand of candidates) {
    const found = keys.find(k => k.toLowerCase().trim() === cand);
    if (found !== undefined && row[found] !== '') return row[found];
  }
  if (suffixMatch) {
    const found = keys.find(k => k.toLowerCase().trim().endsWith(suffixMatch));
    if (found !== undefined && row[found] !== '') return row[found];
  }
  for (const cand of candidates) {
    const found = keys.find(k => k.toLowerCase().includes(cand));
    if (found !== undefined && row[found] !== '') return row[found];
  }
  return '';
}

function toNum(v) {
  if (typeof v === 'number') return v;
  const s = String(v || '').replace(/[^0-9.,-]/g, '').replace(/,/g, '');
  const n = parseFloat(s);
  return isNaN(n) ? 0 : n;
}

async function processImportsFolder() {
  const branch = document.getElementById('branchSelect').value || 'ALL';
  const month = document.getElementById('monthInput').value;
  const statusEl = document.getElementById('importStatus');
  statusEl.textContent = 'Memproses file .zip / .xlsx di folder imports/ (streaming)...';

  try {
    const res = await fetch('api.php?action=import_folder', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ branch, month })
    });
    const data = await res.json();
    if (!data.ok) {
      statusEl.textContent = data.error || 'Gagal memproses folder imports/';
      showToast(data.error || 'Gagal memproses', 5000);
      return;
    }
    closeImportModal();
    showToast('Berhasil memproses & split semua cabang dari folder imports/!');
    await loadReport();
  } catch (e) {
    statusEl.textContent = 'Error: ' + e.message;
  }
}

async function uploadFileInChunks(file, onProgress) {
  const CHUNK_SIZE = 2 * 1024 * 1024; // 2 MB per chunk (aman dari batas upload PHP)
  const fileId = 'up_' + Date.now() + '_' + Math.random().toString(36).slice(2, 8);
  const totalChunks = Math.ceil(file.size / CHUNK_SIZE);
  for (let idx = 0; idx < totalChunks; idx++) {
    const start = idx * CHUNK_SIZE;
    const end = Math.min(file.size, start + CHUNK_SIZE);
    const fd = new FormData();
    fd.append('fileId', fileId);
    fd.append('chunkIndex', String(idx));
    fd.append('fileName', file.name);
    fd.append('chunk', file.slice(start, end));
    const pct = Math.round(((idx + 1) / totalChunks) * 100);
    const msg = `Mengupload ${file.name}: ${pct}%...`;
    if (typeof onProgress === 'function') onProgress(msg);
    else if (onProgress) onProgress.textContent = msg;
    const res = await fetch('api.php?action=upload_chunk', { method: 'POST', body: fd });
    const data = await res.json();
    if (!data.ok) throw new Error(data.error || 'Gagal upload chunk');
  }
  return { fileId, fileName: file.name };
}

async function processImportedFiles() {
  const fileBS = document.getElementById('fileBS').files[0];
  const fileIn = document.getElementById('fileIn').files[0];
  const fileSales = document.getElementById('fileSales')?.files[0];
  if (!fileBS && !fileIn) {
    showToast('Minimal pilih file BS atau file Stock Movement Product In');
    return;
  }

  const statusEl = document.getElementById('importStatus');
  const upBranchSel = document.getElementById('uploadBranchSelect') || document.getElementById('branchSelect');
  const branchCode = upBranchSel.value || 'ALL';
  const month = document.getElementById('uploadMonthInput')?.value || document.getElementById('monthInput').value;

  requestBrowserNotifPermission();
  const startedMs = Date.now();

  // Jika ada file .zip atau file > 5MB, pakai chunked upload + streaming Python di server!
  const selected = [fileBS, fileIn].filter(Boolean);
  const needsServerStream = selected.some(f => f.name.toLowerCase().endsWith('.zip') || f.size > 5 * 1024 * 1024);
  if (needsServerStream) {
    try {
      const uploaded = [];
      for (const f of selected) {
        uploaded.push(await uploadFileInChunks(f, (msg) => setLiveProgress(statusEl, msg, startedMs)));
      }
      setLiveProgress(statusEl, 'Menjalankan pemrosesan dokumen ESB di server...', startedMs);
      const res = await fetch('api.php?action=process_uploaded', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ branch: branchCode === 'ALL' ? 'SAIA' : branchCode, month, files: uploaded })
      });
      const data = await res.json();
      if (!data.ok || !data.jobId) {
        if (statusEl) statusEl.innerHTML = '';
        showCompletionNotif({
          ok: false,
          title: 'Gagal Memulai Pemrosesan File',
          subtitle: data.error || 'Gagal memulai proses file'
        });
        return;
      }

      // Poll job_status setiap 1.5 detik (bebas timeout PHP/Browser!)
      const jobId = data.jobId;
      while (true) {
        await new Promise(r => setTimeout(r, 1500));
        const jr = await fetch(`api.php?action=job_status&jobId=${encodeURIComponent(jobId)}`);
        const jd = await jr.json();
        if (!jd.ok) {
          throw new Error(jd.error || 'Gagal membaca status proses');
        }
        const job = jd.job || {};
        if (job.status === 'error') {
          if (statusEl) statusEl.innerHTML = '';
          showCompletionNotif({
            ok: false,
            title: 'Pemrosesan Dokumen Gagal',
            subtitle: job.message || 'Gagal memproses file dokumen ESB.'
          });
          return;
        }
        if (job.status === 'done') {
          if (statusEl) statusEl.innerHTML = '';
          document.getElementById('fileBS').value = '';
          document.getElementById('fileIn').value = '';
          const targetViewBranch = (branchCode === 'ALL' && job.hasAll) ? 'ALL' : (job.branches?.[0] || 'SAIA');
          document.getElementById('branchSelect').value = targetViewBranch;
          document.getElementById('monthInput').value = month;
          switchLayer('dashboard');
          await loadReport();

          const sm = job.summary || {};
          const brList = job.branches || [];
          showCompletionNotif({
            ok: true,
            title: 'Upload & Pemrosesan Berhasil!',
            subtitle: `Seluruh dokumen periode ${fmtMonthIndo(month)} telah selesai diproses dan disimpan.`,
            rows: [
              ['Periode Laporan', fmtMonthIndo(month)],
              ['Cabang Tersimpan', `${brList.length} Cabang${job.hasAll ? ' + Konsolidasi ALL' : ''} (${brList.join(', ')})`],
              ['Total Produksi (Qty In)', fmtNum(sm.qtyIn)],
              ['Total Bad Stock (Qty BS)', `${fmtNum(sm.qtyBS)} (${fmtPct(sm.bsRatioInPct)})`],
              ['Waktu Pemrosesan', fmtElapsedSec(startedMs)]
            ],
            btnLabel: 'Lihat Dashboard Laporan'
          });
          return;
        }
        setLiveProgress(statusEl, job.message || 'Memproses dokumen...', startedMs);
      }
    } catch (e) {
      if (statusEl) statusEl.innerHTML = '';
      showCompletionNotif({
        ok: false,
        title: 'Upload / Pemrosesan Terhenti',
        subtitle: e.message
      });
    }
    return;
  }

  statusEl.textContent = 'Membaca & menggabungkan data...';
  await ensureMasterProduct();

  const effectiveBranch = branchCode === 'ALL' ? 'SAIA' : branchCode;
  const dashSel = document.getElementById('branchSelect');
  const branchName = [...dashSel.options].find(o => o.value === effectiveBranch)?.text.split('—')[1]?.trim() || effectiveBranch;

  const NON_FINISHED = new Set([
    'Raw Material', 'Semi Finished Goods', 'Verpacking',
    'Machine & Equipment', 'Building', 'Computer Hardware',
    'Computer Software', 'Furniture & Fixture', 'Operating Supplies'
  ]);

  let rowsBS = [];
  let rowsIn = [];
  let rowsSales = [];

  if (fileBS) {
    const wb1 = await readWorkbookSheets(fileBS);
    const bsSheetName = wb1.names.find(n => n.toUpperCase() === 'BS') || wb1.names[0];
    rowsBS = wb1.sheets[bsSheetName] || [];
    const smSheetName = wb1.names.find(n => n.toUpperCase().includes('STOCK MOVEMENT'));
    if (smSheetName && !fileIn) {
      rowsIn = wb1.sheets[smSheetName] || [];
    }
  }
  if (fileIn) {
    const wb2 = await readWorkbookSheets(fileIn);
    const smSheetName = wb2.names.find(n => n.toUpperCase().includes('STOCK MOVEMENT')) || wb2.names[0];
    rowsIn = wb2.sheets[smSheetName] || [];
  }
  if (fileSales) {
    const wb3 = await readWorkbookSheets(fileSales);
    rowsSales = wb3.sheets[wb3.names[0]] || [];
  }

  const itemsMap = {};
  const getOrCreate = (code, name, fallbackCat = '', fallbackSub = '', uom = '') => {
    const c = String(code || '').trim();
    const n = String(name || '').trim();
    const m = (c && masterByCode[c]) || (n && masterByName[n.toLowerCase()]);
    const canonCode = (m ? m.productCode : c) || n;
    const canonName = (m ? m.productName : n) || c;
    const cat = (m ? m.categoryName : fallbackCat) || fallbackCat || 'Lainnya';
    const sub = (m ? m.subCategoryName : fallbackSub) || fallbackSub || '-';
    if (!itemsMap[canonCode]) {
      itemsMap[canonCode] = {
        productCode: canonCode, productName: canonName, category: cat, subCategory: sub,
        uom: uom || 'Pcs', qtyIn: 0, amountIn: 0, qtySold: 0, salesAmount: 0, salesCogs: 0,
        qtyBS: 0, bsAmount: 0, bsCogs: 0, bsMethods: [], bsRatioInPct: null, bsRatioOutPct: null
      };
    }
    if (uom && itemsMap[canonCode].uom === 'Pcs') itemsMap[canonCode].uom = uom;
    return itemsMap[canonCode];
  };

  // Jika hanya upload Stock Movement (fileBS kosong) dan sudah ada laporan Sales/BS bulan ini, gabungkan!
  if (!fileBS && fileIn) {
    let baseRep = (currentReport && currentReport.meta.branchCode === effectiveBranch && currentReport.meta.month === month) ? currentReport : null;
    if (!baseRep) {
      try {
        const rPrev = await fetch(`api.php?action=report&branch=${encodeURIComponent(effectiveBranch)}&month=${encodeURIComponent(month)}`);
        const dPrev = await rPrev.json();
        if (dPrev.ok && dPrev.exists) baseRep = dPrev.report;
      } catch (_) {}
    }
    if (baseRep) {
      for (const old of baseRep.byItem || []) {
        const it = getOrCreate(old.productCode, old.productName, old.category, old.subCategory, old.uom);
        it.qtySold = old.qtySold || 0;
        it.salesAmount = old.salesAmount || 0;
        it.salesCogs = old.salesCogs || 0;
        it.qtyBS = old.qtyBS || 0;
        it.bsAmount = old.bsAmount || 0;
        it.bsCogs = old.bsCogs || 0;
        it.bsMethods = [...(old.bsMethods || [])];
      }
    }
  }

  for (const r of rowsIn) {
    const name = pickField(r, ['product name', 'productname', 'nama produk', 'nama item', 'item name', 'product']);
    const code = pickField(r, ['product code', 'productcode', 'kode produk', 'kode', 'sku']);
    if (!name && !code) continue;
    if (String(name).toLowerCase().includes('total')) continue;
    const qin = toNum(pickField(r, ['qty in', 'qtyin', 'product in', 'qty masuk'], ' in'));
    const ain = toNum(pickField(r, ['amount in', 'amountin', 'nilai masuk', 'total in']));
    const uom = String(pickField(r, ['uom name', 'uom', 'unit', 'satuan']) || 'Pcs');
    if (qin <= 0) continue;
    const it = getOrCreate(code, name, '', '', uom);
    it.qtyIn += qin;
    it.amountIn += ain;
  }

  const hasPaymentCol = rowsBS.length > 0 && Object.keys(rowsBS[0]).some(k => k.toLowerCase().includes('payment method'));

  for (const r of rowsBS) {
    const name = pickField(r, ['menu name', 'menuname', 'product name', 'nama menu', 'nama item', 'menu']);
    const code = pickField(r, ['menu code', 'menucode', 'product code', 'kode menu', 'kode']);
    if (!name && !code) continue;
    if (String(name).toLowerCase().includes('total')) continue;
    const cat = String(pickField(r, ['menu category', 'category', 'kategori']) || '');
    const sub = String(pickField(r, ['menu category detail', 'category detail', 'subcategory', 'sub category']) || '');
    const qty = toNum(pickField(r, ['qty', 'quantity', 'qty bs']));
    const amt = toNum(pickField(r, ['nett sales', 'subtotal', 'total', 'net sales', 'amount', 'nilai']));
    const cogs = toNum(pickField(r, ['cogs total', 'cogstotal', 'cogs', 'hpp']));
    const pm = String(pickField(r, ['payment method', 'paymentmethod', 'metode bayar']) || '');
    const st = String(pickField(r, ['sales type', 'salestype']) || '');
    if (qty <= 0 && amt <= 0) continue;

    if (hasPaymentCol) {
      // Sales Recapitulation Detail Report: pisahkan Sales vs BS berdasarkan Payment Method
      const pmLower = pm.toLowerCase();
      const isBS = pmLower.includes('bs ') || pmLower === 'bs' || pmLower.startsWith('bs-') || pmLower.includes('bad stock');
      if (isBS) {
        const it = getOrCreate(code, name, cat, sub);
        it.qtyBS += qty;
        it.bsAmount += amt;
        it.bsCogs += cogs;
        if (pm && !it.bsMethods.includes(pm)) it.bsMethods.push(pm);
      } else if (st.toLowerCase() === 'sales') {
        const it = getOrCreate(code, name, cat, sub);
        it.qtySold += qty;
        it.salesAmount += amt;
      }
      // Non Sales lain (Test Food, OC HO) otomatis diabaikan
    } else {
      // Daily Sales Menu Report (khusus BS)
      const it = getOrCreate(code, name, cat, sub);
      it.qtyBS += qty;
      it.bsAmount += amt;
      it.bsCogs += cogs;
      const pmLabel = pm || 'BS';
      if (!it.bsMethods.includes(pmLabel)) it.bsMethods.push(pmLabel);
    }
  }

  for (const r of rowsSales) {
    const name = pickField(r, ['menu name', 'menuname', 'product name', 'nama menu', 'nama item', 'menu']);
    const code = pickField(r, ['menu code', 'menucode', 'product code', 'kode menu', 'kode']);
    if (!name && !code) continue;
    if (String(name).toLowerCase().includes('total')) continue;
    const cat = String(pickField(r, ['category', 'menu category', 'kategori']) || '');
    const sub = String(pickField(r, ['category detail', 'subcategory', 'sub category']) || '');
    const qty = toNum(pickField(r, ['qty', 'quantity']));
    const amt = toNum(pickField(r, ['subtotal', 'total', 'net sales', 'amount']));
    if (qty <= 0) continue;
    const it = getOrCreate(code, name, cat, sub);
    it.qtySold += qty;
    it.salesAmount += amt;
  }

  const byItem = [];
  const catMap = {};
  const subMap = {};
  const totals = { qtyIn: 0, amountIn: 0, qtySold: 0, salesAmount: 0, salesCogs: 0, qtyBS: 0, bsAmount: 0, bsCogs: 0 };

  for (const it of Object.values(itemsMap)) {
    if (EXCLUDED_CATS_LOWER.has(String(it.category || '').trim().toLowerCase())) continue;
    if (NON_FINISHED.has(it.category) && it.qtyBS === 0) continue;
    if (it.qtyIn === 0 && it.qtySold === 0 && it.qtyBS === 0) continue;
    it.bsRatioInPct = it.qtyIn > 0 ? Number((it.qtyBS / it.qtyIn * 100).toFixed(2)) : null;
    const denom = it.qtySold + it.qtyBS;
    it.bsRatioOutPct = denom > 0 ? Number((it.qtyBS / denom * 100).toFixed(2)) : null;
    byItem.push(it);

    if (!catMap[it.category]) {
      catMap[it.category] = {
        category: it.category, itemCount: 0, bsItemCount: 0,
        qtyIn: 0, amountIn: 0, qtySold: 0, salesAmount: 0, salesCogs: 0, qtyBS: 0, bsAmount: 0, bsCogs: 0
      };
    }
    const cm = catMap[it.category];
    cm.itemCount += 1;
    if (it.qtyBS > 0) cm.bsItemCount += 1;
    for (const k of ['qtyIn', 'amountIn', 'qtySold', 'salesAmount', 'salesCogs', 'qtyBS', 'bsAmount', 'bsCogs']) {
      cm[k] += it[k];
      totals[k] += it[k];
    }

    const subKey = it.subCategory || '-';
    if (!subMap[subKey]) {
      subMap[subKey] = { subCategory: subKey, category: it.category, itemCount: 0, qtyIn: 0, qtySold: 0, qtyBS: 0, bsAmount: 0, bsCogs: 0 };
    }
    subMap[subKey].itemCount += 1;
    for (const k of ['qtyIn', 'qtySold', 'qtyBS', 'bsAmount', 'bsCogs']) {
      subMap[subKey][k] += it[k];
    }
  }

  const byCategory = Object.values(catMap).map(cm => ({
    ...cm,
    bsRatioInPct: cm.qtyIn > 0 ? Number((cm.qtyBS / cm.qtyIn * 100).toFixed(2)) : null,
    bsRatioOutPct: (cm.qtySold + cm.qtyBS) > 0 ? Number((cm.qtyBS / (cm.qtySold + cm.qtyBS) * 100).toFixed(2)) : null
  })).sort((a, b) => (b.qtyBS - a.qtyBS) || (b.bsAmount - a.bsAmount));

  const bySubCategory = Object.values(subMap).map(sm => ({
    ...sm,
    bsRatioInPct: sm.qtyIn > 0 ? Number((sm.qtyBS / sm.qtyIn * 100).toFixed(2)) : null
  })).sort((a, b) => (b.qtyBS - a.qtyBS) || (b.qtyIn - a.qtyIn));

  byItem.sort((a, b) => (b.qtyBS - a.qtyBS) || (b.bsAmount - a.bsAmount));
  totals.bsRatioInPct = totals.qtyIn > 0 ? Number((totals.qtyBS / totals.qtyIn * 100).toFixed(2)) : 0;
  totals.bsRatioOutPct = (totals.qtySold + totals.qtyBS) > 0 ? Number((totals.qtyBS / (totals.qtySold + totals.qtyBS) * 100).toFixed(2)) : 0;

  const report = {
    meta: {
      branchID: 0,
      branchCode: effectiveBranch,
      branchName,
      outletLocation: 'Import Report ESB',
      month,
      startDate: `${month}-01`,
      endDate: `${month}-30`,
      daysCount: 30,
      generatedAt: new Date().toISOString().slice(0, 19).replace('T', ' '),
      stockMovementTxSummary: {},
      bsPaymentAudit: []
    },
    summary: totals,
    byCategory,
    bySubCategory,
    byItem
  };

  await fetch('api.php?action=save_report', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(report)
  });

  currentReport = report;
  statusEl.innerHTML = '';
  document.getElementById('fileBS').value = '';
  document.getElementById('fileIn').value = '';
  document.getElementById('branchSelect').value = effectiveBranch;
  document.getElementById('monthInput').value = month;
  switchLayer('dashboard');
  renderDashboard(report);
  await loadTrend(effectiveBranch, month);
  showCompletionNotif({
    ok: true,
    title: 'Upload & Import Berhasil!',
    subtitle: `Berhasil memproses ${fmtNum(byItem.length)} item aktif untuk cabang ${effectiveBranch}.`,
    rows: [
      ['Cabang', `${effectiveBranch} — ${branchName}`],
      ['Periode Laporan', fmtMonthIndo(month)],
      ['Produksi (Qty In)', fmtNum(totals.qtyIn)],
      ['Bad Stock (Qty BS)', `${fmtNum(totals.qtyBS)} (${fmtPct(totals.bsRatioInPct)})`]
    ],
    btnLabel: 'Lihat Dashboard Laporan'
  });
}

init();
