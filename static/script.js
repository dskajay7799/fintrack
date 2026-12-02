/* ═══════════════════════════════════════════════════════════════════
   FINTRACK — script.js
   Auth · navigation · dynamic years · add/edit/delete · charts ·
   CSV import/export · AI assistant
═══════════════════════════════════════════════════════════════════ */
const API = '/api';   // the Flask server also serves this page, so a relative URL just works

const MONTHS = ['January','February','March','April','May','June','July','August','September','October','November','December'];
const SHORT = MONTHS.map(m => m.slice(0, 3));
const PALETTE = ['#a78bfa','#67e8f9','#6ee7b7','#fb7185','#fbbf24','#60a5fa','#f472b6','#2dd4bf','#f97316','#94a3b8','#84cc16','#e879f9'];

let currentUser = null;
let currentYear = new Date().getFullYear();
let currentPage = 'dashboard';
let charts = {};
let cache = { income: [], expenditure: [], investments: [] };   // last loaded rows (for editing)
let editing = null;                                            // {kind, id|null}
let chatHistory = [];
let chatReady = false;

const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = n => (Number(n) < 0 ? '-₹' : '₹') + Math.abs(Number(n || 0)).toLocaleString('en-IN', { maximumFractionDigits: 0 });
const fmtK = n => { const a = Math.abs(n), s = n < 0 ? '-' : ''; return a >= 1e7 ? `${s}₹${(a/1e7).toFixed(1)}Cr` : a >= 1e5 ? `${s}₹${(a/1e5).toFixed(1)}L` : a >= 1e3 ? `${s}₹${(a/1e3).toFixed(0)}K` : `${s}₹${a.toFixed(0)}`; };
const pct = n => `${Number(n || 0) >= 0 ? '+' : ''}${Number(n || 0).toFixed(1)}%`;
const plain = n => `${Number(n || 0).toFixed(1)}%`;

/* ── API helper ─────────────────────────────────────────────────── */
async function api(path, method = 'GET', body) {
  const opts = { method, credentials: 'include', headers: {} };
  if (body !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
  const res = await fetch(API + path, opts);
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && !path.startsWith('/login') && !path.startsWith('/me') && !path.startsWith('/signup')) { sessionExpired(); throw new Error('Your session expired. Please sign in again.'); }
  if (!res.ok) { const e = new Error(data.error || 'Something went wrong.'); e.data = data; throw e; }
  return data;
}

/* ── Boot ───────────────────────────────────────────────────────── */
document.addEventListener('DOMContentLoaded', () => {
  applyTheme();
  [['login-email','login-password'], ['signup-name','signup-email','signup-password','signup-confirm']].forEach((ids, i) =>
    ids.forEach(id => $(id).addEventListener('keydown', e => e.key === 'Enter' && (i ? handleSignup() : handleLogin()))));
  document.addEventListener('keydown', e => { if (e.key === 'Escape') { closeEntry(); closeChat(); } });
  checkSession();
});

async function checkSession() {
  try { currentUser = (await api('/me')).user; await enterApp(); } catch (_) { /* not signed in */ }
}

/* ── Auth ───────────────────────────────────────────────────────── */
const showSignup = () => { $('login-panel').classList.add('hidden'); $('signup-panel').classList.remove('hidden'); clearAuthErrors(); };
const showLogin  = () => { $('signup-panel').classList.add('hidden'); $('login-panel').classList.remove('hidden'); clearAuthErrors(); };
function clearAuthErrors() { ['login-error','signup-error'].forEach(id => { $(id).classList.add('hidden'); $(id).textContent = ''; }); }
function authError(id, text) { $(id).textContent = text; $(id).classList.remove('hidden'); }

async function handleLogin() {
  clearAuthErrors();
  const email = $('login-email').value.trim(), password = $('login-password').value;
  if (!email || !password) return authError('login-error', 'Enter your email and password.');
  const btn = $('login-btn'); btn.disabled = true; btn.textContent = 'Signing in…';
  try { currentUser = (await api('/login', 'POST', { email, password })).user; await enterApp(); }
  catch (e) { authError('login-error', e.message === 'Failed to fetch' ? 'Cannot reach the server. Is it running?' : e.message); }
  finally { btn.disabled = false; btn.innerHTML = 'Sign in <span>→</span>'; }
}

async function handleSignup() {
  clearAuthErrors();
  const full_name = $('signup-name').value.trim(), email = $('signup-email').value.trim();
  const password = $('signup-password').value, confirm = $('signup-confirm').value;
  if (!full_name || !email || !password || !confirm) return authError('signup-error', 'All fields are required.');
  if (password.length < 6) return authError('signup-error', 'Password must be at least 6 characters.');
  if (password !== confirm) return authError('signup-error', 'Passwords do not match.');
  const btn = $('signup-btn'); btn.disabled = true; btn.textContent = 'Creating account…';
  try { currentUser = (await api('/signup', 'POST', { full_name, email, password, with_sample_data: $('signup-sample').checked })).user; await enterApp(); }
  catch (e) { authError('signup-error', e.message === 'Failed to fetch' ? 'Cannot reach the server. Is it running?' : e.message); }
  finally { btn.disabled = false; btn.innerHTML = 'Create account <span>→</span>'; }
}

async function handleLogout() {
  try { await api('/logout', 'POST'); } catch (_) {}
  sessionExpired(true);
}

function sessionExpired(silent) {
  currentUser = null; chatReady = false; chatHistory = [];
  Object.values(charts).forEach(c => c.destroy()); charts = {};
  closeChat(); closeEntry();
  $('app').classList.add('hidden'); $('chat-fab').classList.add('hidden');
  $('auth-screen').classList.remove('hidden'); showLogin();
  if (!silent) authError('login-error', 'Your session expired. Please sign in again.');
}

async function enterApp() {
  $('auth-screen').classList.add('hidden'); $('app').classList.remove('hidden'); $('chat-fab').classList.remove('hidden');
  const initials = currentUser.full_name.split(' ').filter(Boolean).map(x => x[0]).join('').slice(0, 2).toUpperCase();
  ['sidebar-avatar', 'top-avatar'].forEach(id => $(id).textContent = initials);
  $('sidebar-name').textContent = currentUser.full_name;
  buildMonthSelects();
  await loadYears(true);
  loadMeta();
  initChat();
  navigate('dashboard');
}

/* ── Navigation / year / theme ──────────────────────────────────── */
const TITLES = { dashboard: 'Overview', income: 'Income', expenditure: 'Expenses', investments: 'Investments', analytics: 'Analytics', data: 'Import / Export' };

function navigate(page) {
  currentPage = page;
  document.querySelectorAll('.page').forEach(x => x.classList.remove('active'));
  $(`page-${page}`).classList.add('active');
  document.querySelectorAll('.nav-item').forEach(x => x.classList.toggle('active', x.dataset.page === page));
  $('topbar-title').textContent = TITLES[page] || page;
  $('sidebar').classList.remove('open');
  loadPage(page);
}
const toggleSidebar = () => $('sidebar').classList.toggle('open');

async function loadPage(page = currentPage) {
  document.querySelectorAll('.year-tag').forEach(e => e.textContent = currentYear);
  try {
    if (page === 'dashboard') await loadDashboard();
    else if (page === 'income') await loadIncome();
    else if (page === 'expenditure') await loadExpenses();
    else if (page === 'investments') await loadInvestments();
    else if (page === 'analytics') await loadAnalytics();
  } catch (e) { toast(e.message, true); }
}

/** The year list is built from the years that actually contain data. */
async function loadYears(pickDefault = false) {
  const { years, default: def } = await api('/years');
  const sel = $('year-select');
  if (pickDefault) currentYear = def;
  const list = [...new Set([...years, currentYear])].sort();
  sel.innerHTML = list.map(y => `<option value="${y}">${y}</option>`).join('');
  sel.value = currentYear;
}
function onYearChange() { currentYear = Number($('year-select').value); loadPage(); }
async function setYear(y) { currentYear = y; await loadYears(); }

function buildMonthSelects() {
  ['income', 'expenditure', 'investments'].forEach(k => {
    $(`${k}-month`).innerHTML = '<option value="">All months</option>' + MONTHS.map(m => `<option>${m}</option>`).join('');
  });
}
const monthQ = kind => { const m = $(`${kind}-month`).value; return m ? `&month=${encodeURIComponent(m)}` : ''; };

async function loadMeta() {
  try {
    const m = await api('/meta');
    const opts = a => a.map(x => `<option value="${esc(x)}">`).join('');
    $('dl-cats').innerHTML = opts(m.expense_categories); $('dl-sources').innerHTML = opts(m.income_sources); $('dl-types').innerHTML = opts(m.investment_types);
  } catch (_) {}
}

function applyTheme() {
  const t = localStorage.getItem('theme') || 'dark';
  document.documentElement.dataset.theme = t;
  $('theme-label').textContent = t === 'dark' ? 'Light mode' : 'Dark mode';
  $('auth-theme-label').textContent = t === 'dark' ? 'Switch to light' : 'Switch to dark';
}
function toggleTheme() {
  localStorage.setItem('theme', document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
  applyTheme();
  if (currentUser) loadPage();
}

/* ── Chart helpers ──────────────────────────────────────────────── */
function destroy(id) { if (charts[id]) { charts[id].destroy(); delete charts[id]; } }
function themeColors() {
  const dark = document.documentElement.dataset.theme === 'dark';
  return { dark, grid: dark ? 'rgba(255,255,255,.06)' : 'rgba(15,23,42,.08)', text: dark ? '#8c98ad' : '#64748b' };
}
function baseOptions(yFmt = fmtK, legend = false) {
  const c = themeColors();
  return { responsive: true, maintainAspectRatio: false, interaction: { mode: 'index', intersect: false },
    plugins: { legend: { display: legend, labels: { color: c.text, usePointStyle: true, boxWidth: 8 } },
      tooltip: { backgroundColor: c.dark ? '#172033' : '#fff', titleColor: c.dark ? '#f8fafc' : '#0f172a', bodyColor: c.text, borderColor: c.grid, borderWidth: 1, padding: 12,
        callbacks: { label: ctx => ` ${ctx.dataset.label ? ctx.dataset.label + ': ' : ''}${yFmt === fmtK ? fmt(ctx.parsed.y) : yFmt(ctx.parsed.y)}` } } },
    scales: { x: { grid: { display: false }, ticks: { color: c.text } }, y: { beginAtZero: true, grid: { color: c.grid }, ticks: { color: c.text, callback: v => yFmt(v) } } } };
}
function doughnutOptions() {
  const c = themeColors(), o = baseOptions();
  o.scales = {}; o.cutout = '66%'; o.interaction = {};
  o.plugins.legend = { display: true, position: 'bottom', labels: { color: c.text, usePointStyle: true, boxWidth: 8, padding: 14 } };
  o.plugins.tooltip.callbacks = { label: ctx => { const t = ctx.dataset.data.reduce((a, b) => a + b, 0); return ` ${ctx.label}: ${fmt(ctx.parsed)} (${t ? (ctx.parsed / t * 100).toFixed(1) : 0}%)`; } };
  return o;
}
/** Draw a chart, or show a friendly "no data" note when everything is zero. */
function draw(id, config, hasData) {
  destroy(id);
  const canvas = $(id), wrap = canvas.parentElement;
  let note = wrap.querySelector('.chart-empty');
  if (!note) { note = document.createElement('div'); note.className = 'chart-empty'; note.textContent = 'No data for this selection yet'; wrap.appendChild(note); }
  note.style.display = hasData ? 'none' : 'grid';
  canvas.style.visibility = hasData ? 'visible' : 'hidden';
  if (hasData) charts[id] = new Chart(canvas, config);
}
const series = (obj, key) => MONTHS.map(m => (obj[m] ? (key ? obj[m][key] : obj[m]) : 0) || 0);
const anyValue = (...arrs) => arrs.some(a => a.some(v => v));
const kpi = (icon, label, value, sub, accent = 'purple') =>
  `<div class="kpi ${accent}"><div class="kpi-icon">${icon}</div><div><span>${label}</span><strong>${value}</strong>${sub ? `<small>${sub}</small>` : ''}</div></div>`;
const emptyRow = (cols, msg) => `<tr class="empty-row"><td colspan="${cols}">${msg}</td></tr>`;
const actions = (kind, id) => `<td class="act"><button class="row-btn" title="Edit" onclick="openEntry('${kind}',${id})">✎</button><button class="row-btn del" title="Delete" onclick="removeEntry('${kind}',${id})">🗑</button></td>`;
function filterTable(tbodyId, q) {
  q = q.trim().toLowerCase();
  $(tbodyId).querySelectorAll('tr:not(.empty-row)').forEach(tr => tr.style.display = tr.textContent.toLowerCase().includes(q) ? '' : 'none');
}

/* ── Dashboard ──────────────────────────────────────────────────── */
async function loadDashboard() {
  const d = await api(`/analytics?year=${currentYear}`);
  const banner = $('dash-empty');
  banner.classList.toggle('hidden', d.has_data);
  if (!d.has_data) banner.innerHTML = `<div><b>No records for ${currentYear} yet.</b><span>Add your first entry, import a CSV, or load sample data to explore.</span></div><div class="row-actions"><button class="btn primary compact" onclick="openEntry('income')">＋ Add income</button><button class="btn secondary compact" onclick="navigate('data')">Import CSV</button></div>`;

  $('dash-kpis').innerHTML =
    kpi('↗', 'Total income', fmt(d.total_income), 'Across the year', 'green') +
    kpi('−', 'Total expenses', fmt(d.total_expense), plain(d.expense_ratio) + ' of income', 'red') +
    kpi('＋', 'Invested', fmt(d.total_invested), plain(d.investment_rate) + ' of income', 'blue') +
    kpi('✦', 'Savings', fmt(d.savings), 'After expenses + investing', d.savings >= 0 ? 'amber' : 'red') +
    kpi('◌', 'Net worth', fmt(d.net_worth), 'Savings + portfolio value', 'purple') +
    kpi('%', 'Savings rate', plain(d.savings_rate), d.savings_rate >= 20 ? 'Healthy 👍' : 'Target: 20%+', 'green');

  const mb = d.monthly_breakdown, inc = series(mb, 'income'), exp = series(mb, 'expense'), inv = series(mb, 'investment');
  draw('dash-cashflow-chart', { type: 'line', options: baseOptions(fmtK, true), data: { labels: SHORT, datasets: [
    { label: 'Income', data: inc, borderColor: '#6ee7b7', backgroundColor: 'rgba(110,231,183,.08)', fill: true, tension: .35 },
    { label: 'Expenses', data: exp, borderColor: '#fb7185', backgroundColor: 'rgba(251,113,133,.05)', fill: true, tension: .35 },
    { label: 'Invested', data: inv, borderColor: '#60a5fa', tension: .35 }] } }, anyValue(inc, exp, inv));
  draw('dash-pie-chart', { type: 'doughnut', options: doughnutOptions(), data: { labels: ['Expenses', 'Invested', 'Savings'],
    datasets: [{ data: [d.total_expense, d.total_invested, Math.max(d.savings, 0)], backgroundColor: ['#fb7185', '#60a5fa', '#6ee7b7'], borderWidth: 0 }] } },
    d.total_expense + d.total_invested + Math.max(d.savings, 0) > 0);
  $('insight-list').innerHTML = (d.insights || []).map(i => `<li class="${i.tone}"><i></i>${esc(i.text)}</li>`).join('');
}

/* ── Income ─────────────────────────────────────────────────────── */
async function loadIncome() {
  const d = await api(`/income?year=${currentYear}${monthQ('income')}`);
  cache.income = d.records; const s = d.summary;
  $('inc-kpis').innerHTML =
    kpi('Σ', 'Total income', fmt(s.total), `${s.count} entr${s.count === 1 ? 'y' : 'ies'}`, 'green') +
    kpi('≈', 'Monthly average', fmt(s.average), 'A useful baseline', 'amber') +
    kpi('↑', 'Highest month', fmt(s.highest), esc(s.highest_month) || 'Earning peak', 'blue') +
    kpi('↓', 'Lowest month', fmt(s.lowest), esc(s.lowest_month) || 'Plan around it', 'purple');
  const amounts = MONTHS.map(m => s.by_month[m] || 0);
  draw('income-trend-chart', { type: 'bar', options: baseOptions(), data: { labels: SHORT, datasets: [{ label: 'Income', data: amounts, backgroundColor: 'rgba(110,231,183,.8)', borderRadius: 6 }] } }, anyValue(amounts));
  const growth = MONTHS.map(m => (d.records.find(r => r.month === m) || {}).growth_pct || 0);
  draw('income-growth-chart', { type: 'line', options: baseOptions(v => v.toFixed(1) + '%'), data: { labels: SHORT, datasets: [{ label: 'Growth', data: growth, borderColor: '#a78bfa', backgroundColor: 'rgba(167,139,250,.1)', fill: true, tension: .35, pointRadius: 4 }] } }, anyValue(amounts));
  $('income-tbody').innerHTML = d.records.length ? d.records.map(r =>
    `<tr><td>${esc(r.month)}</td><td>${esc(r.date)}</td><td><span class="tag green">${esc(r.source)}</span></td><td><b>${fmt(r.amount)}</b></td>
     <td class="${r.growth_pct >= 0 ? 'positive' : 'negative'}">${r.growth_pct ? pct(r.growth_pct) : '—'}</td>${actions('income', r.id)}</tr>`).join('')
    : emptyRow(6, 'No income recorded for this selection. Use “Add income” to create one.');
}

/* ── Expenses ───────────────────────────────────────────────────── */
async function loadExpenses() {
  const [d, inc] = await Promise.all([api(`/expenditure?year=${currentYear}${monthQ('expenditure')}`), api(`/income?year=${currentYear}${monthQ('expenditure')}`)]);
  cache.expenditure = d.records; const s = d.summary;
  const cats = Object.entries(s.by_category).sort((a, b) => b[1] - a[1]);
  $('exp-kpis').innerHTML =
    kpi('−', 'Total expenses', fmt(s.total), `${s.count} transaction${s.count === 1 ? '' : 's'}`, 'red') +
    kpi('%', 'Expense ratio', inc.summary.total ? plain(s.total / inc.summary.total * 100) : '—', 'Compared with income', 'amber') +
    kpi('⌁', 'Top category', esc(s.top_category) || '—', s.top_category ? fmt(s.by_category[s.top_category]) : 'The biggest lever', 'purple') +
    kpi('#', 'Categories', cats.length, 'Your spending map', 'blue');
  draw('exp-pie-chart', { type: 'doughnut', options: doughnutOptions(), data: { labels: cats.map(c => c[0]), datasets: [{ data: cats.map(c => c[1]), backgroundColor: PALETTE, borderWidth: 0 }] } }, cats.length > 0);
  const monthly = MONTHS.map(m => s.by_month[m] || 0);
  draw('exp-trend-chart', { type: 'line', options: baseOptions(), data: { labels: SHORT, datasets: [{ label: 'Expenses', data: monthly, borderColor: '#fb7185', backgroundColor: 'rgba(251,113,133,.1)', fill: true, tension: .35, pointRadius: 4 }] } }, anyValue(monthly));
  $('exp-tbody').innerHTML = cats.length ? cats.map(([c, a]) =>
    `<tr><td><b>${esc(c)}</b></td><td>${fmt(a)}</td><td><span class="tag red">${(a / s.total * 100).toFixed(1)}%</span></td><td>${fmt(a / Math.max(s.months_active, 1))}</td></tr>`).join('')
    : emptyRow(4, 'No expenses yet.');
  $('exp-tx-tbody').innerHTML = d.records.length ? [...d.records].reverse().map(r =>
    `<tr><td>${esc(r.date)}</td><td><span class="tag red">${esc(r.category)}</span></td><td><b>${fmt(r.amount)}</b></td>${actions('expenditure', r.id)}</tr>`).join('')
    : emptyRow(4, 'No expenses recorded for this selection. Use “Add expense” to create one.');
}

/* ── Investments ────────────────────────────────────────────────── */
async function loadInvestments() {
  const d = await api(`/investments?year=${currentYear}${monthQ('investments')}`);
  cache.investments = d.records; const s = d.summary, types = Object.entries(s.by_type);
  $('inv-kpis').innerHTML =
    kpi('＋', 'Total invested', fmt(s.total_invested), 'Principal tracked', 'blue') +
    kpi('◈', 'Current value', fmt(s.total_current), 'What it is worth now', 'green') +
    kpi('↗', 'Total return', fmt(s.total_profit), pct(s.total_return_pct), s.total_profit >= 0 ? 'amber' : 'red') +
    kpi('#', 'Holdings', s.count, s.best ? 'Best: ' + esc(s.best.name) : 'Across your portfolio', 'purple');
  draw('inv-pie-chart', { type: 'doughnut', options: doughnutOptions(), data: { labels: types.map(t => t[0]), datasets: [{ data: types.map(t => t[1].invested), backgroundColor: PALETTE, borderWidth: 0 }] } }, types.length > 0);
  const flow = MONTHS.map(m => s.by_month[m] || 0);
  draw('inv-bar-chart', { type: 'bar', options: baseOptions(), data: { labels: SHORT, datasets: [{ label: 'Invested', data: flow, backgroundColor: 'rgba(96,165,250,.8)', borderRadius: 6 }] } }, anyValue(flow));
  $('inv-tbody').innerHTML = d.records.length ? d.records.map(r =>
    `<tr><td><b>${esc(r.name)}</b></td><td><span class="tag blue">${esc(r.type)}</span></td><td>${esc(r.invest_date)}</td><td>${fmt(r.invested_amt)}</td><td>${fmt(r.current_value)}</td>
     <td class="${r.profit_loss >= 0 ? 'positive' : 'negative'}">${r.profit_loss >= 0 ? '+' : ''}${fmt(r.profit_loss)}</td>
     <td><span class="tag ${r.return_pct >= 0 ? 'green' : 'red'}">${pct(r.return_pct)}</span></td>${actions('investments', r.id)}</tr>`).join('')
    : emptyRow(8, 'No investments for this selection. Use “Add holding” to create one.');
}

/* ── Analytics ──────────────────────────────────────────────────── */
async function loadAnalytics() {
  const d = await api(`/analytics?year=${currentYear}`), mb = d.monthly_breakdown;
  $('an-kpis').innerHTML =
    kpi('Σ', 'Income', fmt(d.total_income), 'Annual total', 'green') + kpi('−', 'Expenses', fmt(d.total_expense), 'Annual total', 'red') +
    kpi('＋', 'Invested', fmt(d.total_invested), 'Annual total', 'blue') + kpi('✦', 'Savings', fmt(d.savings), 'Available surplus', d.savings >= 0 ? 'amber' : 'red') +
    kpi('◌', 'Net worth', fmt(d.net_worth), 'Current picture', 'purple') + kpi('↗', 'Portfolio growth', pct(d.investment_growth_rate), fmt(d.investment_profit), 'green');
  const inc = series(mb, 'income'), exp = series(mb, 'expense'), inv = series(mb, 'investment');
  draw('an-line-chart', { type: 'line', options: baseOptions(fmtK, true), data: { labels: SHORT, datasets: [
    { label: 'Income', data: inc, borderColor: '#6ee7b7', tension: .35 }, { label: 'Expenses', data: exp, borderColor: '#fb7185', tension: .35 }, { label: 'Invested', data: inv, borderColor: '#60a5fa', tension: .35 }] } }, anyValue(inc, exp, inv));
  draw('an-donut-chart', { type: 'doughnut', options: doughnutOptions(), data: { labels: ['Spent', 'Invested', 'Saved'], datasets: [{ data: [d.total_expense, d.total_invested, Math.max(d.savings, 0)], backgroundColor: ['#fb7185', '#60a5fa', '#6ee7b7'], borderWidth: 0 }] } },
    d.total_expense + d.total_invested + Math.max(d.savings, 0) > 0);
  [['rat-savings', 'bar-savings', d.savings_rate], ['rat-expense', 'bar-expense', d.expense_ratio], ['rat-invest', 'bar-invest', d.investment_rate], ['rat-growth', 'bar-growth', d.investment_growth_rate]]
    .forEach(([t, b, v]) => { $(t).textContent = plain(v); setTimeout(() => $(b).style.width = Math.min(Math.max(v, 0), 100) + '%', 60); });
  $('an-tbody').innerHTML = d.active_months.length ? d.active_months.map(m => { const r = mb[m];
    return `<tr><td><b>${m}</b></td><td>${fmt(r.income)}</td><td>${fmt(r.expense)}</td><td>${fmt(r.investment)}</td><td class="${r.savings >= 0 ? 'positive' : 'negative'}">${fmt(r.savings)}</td></tr>`; }).join('')
    : emptyRow(5, 'Nothing to analyse yet — add some data first.');
}

/* ── Add / edit / delete ────────────────────────────────────────── */
const FORMS = {
  income: { noun: 'income', fields: [
    { n: 'source', l: 'Source', t: 'text', list: 'dl-sources', ph: 'Salary, freelance, bonus…', def: 'Salary' },
    { n: 'amount', l: 'Amount (₹)', t: 'number' }, { n: 'date', l: 'Date', t: 'date' }] },
  expenditure: { noun: 'expense', fields: [
    { n: 'category', l: 'Category', t: 'text', list: 'dl-cats', ph: 'Rent, groceries, travel… or type your own' },
    { n: 'amount', l: 'Amount (₹)', t: 'number' }, { n: 'date', l: 'Date', t: 'date' }] },
  investments: { noun: 'investment', fields: [
    { n: 'name', l: 'Investment name', t: 'text', ph: 'Index fund, stock, FD…' },
    { n: 'type', l: 'Type', t: 'text', list: 'dl-types', ph: 'Mutual Fund, Stock, Crypto…', def: 'Mutual Fund' },
    { n: 'invested_amt', l: 'Invested (₹)', t: 'number' },
    { n: 'current_value', l: 'Current value (₹)', t: 'number', ph: 'Leave blank = same as invested', optional: true },
    { n: 'invest_date', l: 'Date', t: 'date' }] },
};
const todayInYear = () => { const n = new Date(), m = String(n.getMonth() + 1).padStart(2, '0'), d = String(Math.min(n.getDate(), 28)).padStart(2, '0'); return `${currentYear}-${m}-${d}`; };

function openEntry(kind, id = null) {
  const cfg = FORMS[kind], rec = id ? cache[kind].find(r => r.id === id) : null;
  editing = { kind, id };
  $('entry-title').textContent = `${rec ? 'Edit' : 'Add'} ${cfg.noun}`;
  $('entry-save').textContent = rec ? 'Save changes' : `Save ${cfg.noun}`;
  $('entry-fields').innerHTML = cfg.fields.map(f => {
    const v = rec ? rec[f.n] ?? '' : (f.n.endsWith('date') ? todayInYear() : f.def ?? '');
    const extra = f.t === 'number' ? 'min="0" step="0.01" inputmode="decimal"' : '';
    return `<label>${f.l}<input name="${f.n}" type="${f.t}" value="${esc(v)}" ${f.list ? `list="${f.list}"` : ''} ${f.ph ? `placeholder="${esc(f.ph)}"` : ''} ${extra} ${f.optional ? '' : 'required'} autocomplete="off"></label>`;
  }).join('');
  $('entry-error').classList.add('hidden');
  $('entry-modal').classList.remove('hidden');
  setTimeout(() => $('entry-fields').querySelector('input')?.focus(), 30);
}
function closeEntry() { $('entry-modal').classList.add('hidden'); editing = null; }

async function saveEntry(ev) {
  ev.preventDefault();
  if (!editing) return;
  const { kind, id } = editing, data = Object.fromEntries(new FormData($('entry-form')).entries());
  const btn = $('entry-save'); btn.disabled = true;
  try {
    const res = await api(`/${kind}${id ? '/' + id : ''}`, id ? 'PUT' : 'POST', data);
    closeEntry();
    toast(id ? 'Changes saved.' : 'Saved — everything is updated.');
    loadMeta();
    const y = res.record.year;
    if (y !== currentYear) { await setYear(y); toast(`Saved. Switched to ${y} where this entry lives.`); } else { await loadYears(); }
    loadPage();
  } catch (e) { $('entry-error').textContent = e.message; $('entry-error').classList.remove('hidden'); }
  finally { btn.disabled = false; }
}

async function removeEntry(kind, id) {
  if (!confirm('Delete this entry? This cannot be undone.')) return;
  try { await api(`/${kind}/${id}`, 'DELETE'); toast('Entry deleted.'); await loadYears(); loadPage(); } catch (e) { toast(e.message, true); }
}

/* ── Import / export ────────────────────────────────────────────── */
async function doImport() {
  const file = $('import-file').files[0], box = $('import-result');
  if (!file) return toast('Choose a CSV file first.', true);
  const fd = new FormData(); fd.append('file', file); fd.append('kind', $('import-kind').value);
  box.classList.remove('hidden', 'bad'); box.textContent = 'Importing…';
  try {
    const res = await fetch(API + '/import', { method: 'POST', body: fd, credentials: 'include' });
    const d = await res.json().catch(() => ({}));
    if (!res.ok) { box.classList.add('bad'); box.innerHTML = esc(d.error || 'Import failed.') + (d.errors?.length ? '<ul>' + d.errors.slice(0, 6).map(e => `<li>${esc(e)}</li>`).join('') + '</ul>' : ''); return; }
    box.innerHTML = `<b>${esc(d.message)}</b> Income: ${d.added.income} · Expenses: ${d.added.expenditure} · Investments: ${d.added.investments}${d.skipped ? ` · Skipped: ${d.skipped}` : ''}` +
      (d.errors?.length ? '<ul>' + d.errors.slice(0, 5).map(e => `<li>${esc(e)}</li>`).join('') + '</ul>' : '');
    $('import-file').value = '';
    loadMeta(); const before = currentYear; await loadYears(); const def = Number($('year-select').lastElementChild?.value);
    toast(def && def !== before ? 'Imported! Use the year picker to view other years.' : 'Imported successfully.');
  } catch (e) { box.classList.add('bad'); box.textContent = e.message; }
}
function downloadTemplate() {
  const csv = 'type,date,name_or_category_or_source,investment_type,amount_or_invested,current_value\nincome,2025-01-01,Salary,,80000,\nexpense,2025-01-05,Groceries,,4200,\nexpense,2025-01-10,Rent,,18000,\ninvestment,2025-01-12,Nifty 50 ETF,ETF,10000,10450\n';
  const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(new Blob([csv], { type: 'text/csv' })), download: 'fintrack-template.csv' });
  a.click(); URL.revokeObjectURL(a.href);
}
async function loadSample() {
  const y = prompt('Add sample data for which year?', String(currentYear)); if (!y) return;
  try { const d = await api('/data/sample', 'POST', { year: Number(y) }); toast(d.message); await setYear(Number(d.year)); loadMeta(); } catch (e) { toast(e.message, true); }
}
async function clearData() {
  if (!confirm('Delete ALL your income, expenses and investments? This cannot be undone.')) return;
  try { toast((await api('/data/clear', 'POST')).message); await loadYears(); loadMeta(); loadPage(); } catch (e) { toast(e.message, true); }
}

/* ── AI assistant ───────────────────────────────────────────────── */
const CHIPS = ['How am I doing?', 'Where can I save more?', 'Top expenses', 'How is my portfolio?', 'add expense 500 groceries'];

async function initChat() {
  if (chatReady) return; chatReady = true;
  $('chat-messages').innerHTML = '';
  addChat(`Hi ${currentUser.full_name.split(' ')[0]}! 👋 I’m your FinTrack assistant. Ask about your spending, savings or investments — or tell me to add something, like **add expense 450 coffee yesterday**.`, 'assistant');
  $('chat-chips').innerHTML = CHIPS.map(c => `<button type="button" onclick="useChip(this.textContent)">${esc(c)}</button>`).join('');
  try { const { provider } = await api('/chat/status'); $('chat-mode').textContent = { anthropic: 'CLAUDE', openai: 'AI MODEL', local: 'BUILT-IN' }[provider] || 'READY'; } catch (_) {}
}
function openChat(prefill) { $('chat-drawer').classList.add('open'); $('chat-message').focus(); if (prefill) { $('chat-message').value = prefill; sendChat(new Event('submit')); } }
const closeChat = () => $('chat-drawer').classList.remove('open');
function useChip(text) { $('chat-message').value = text; if (text.startsWith('add ')) { $('chat-message').focus(); } else sendChat(new Event('submit')); }

function mdLite(t) {
  return esc(t).replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/\*(.+?)\*/g, '<em>$1</em>').replace(/\n/g, '<br>');
}
function addChat(html, kind) {
  const el = document.createElement('div'); el.className = 'chat-bubble ' + kind;
  if (kind.includes('user')) el.textContent = html; else el.innerHTML = kind.includes('pending') ? html : mdLite(html);
  $('chat-messages').appendChild(el); $('chat-messages').scrollTop = $('chat-messages').scrollHeight; return el;
}
async function sendChat(ev) {
  ev.preventDefault();
  const input = $('chat-message'), message = input.value.trim(); if (!message) return;
  addChat(message, 'user'); input.value = '';
  const pending = addChat('<span class="dots"><i></i><i></i><i></i></span>', 'assistant pending');
  try {
    const d = await api('/chat', 'POST', { message, year: currentYear, history: chatHistory.slice(-8) });
    pending.classList.remove('pending'); pending.innerHTML = mdLite(d.reply);
    if (d.warning) pending.insertAdjacentHTML('beforeend', `<small class="chat-warn">${esc(d.warning)}</small>`);
    chatHistory.push({ role: 'user', content: message }, { role: 'assistant', content: d.reply });
    if (d.refresh) { loadMeta(); await loadYears(); loadPage(); }
  } catch (e) { pending.classList.remove('pending'); pending.textContent = e.message; }
  $('chat-messages').scrollTop = $('chat-messages').scrollHeight;
}

/* ── Toast ──────────────────────────────────────────────────────── */
let toastTimer;
function toast(message, error = false) {
  const el = $('toast'); el.textContent = message; el.className = 'toast show ' + (error ? 'error' : '');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => el.classList.remove('show'), 3400);
}
