(() => {
const $ = (s, r = document) => r.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const inr = n => n == null ? '—' : (n < 0 ? '-' : '') + '₹' + Math.abs(n).toLocaleString('en-IN', {maximumFractionDigits: 2});
const short = n => { const a = Math.abs(n); return '₹' + (a >= 1e7 ? (a/1e7).toFixed(2) + ' Cr' : a >= 1e5 ? (a/1e5).toFixed(2) + ' L' : a.toLocaleString('en-IN', {maximumFractionDigits: 0})); };
const CAT = {MISSING_SETTLEMENT:'Missing settlement', DUPLICATE_BANK_TRANSACTION:'Duplicate bank credit', AMOUNT_MISMATCH:'Amount mismatch',
  REFUND_MISMATCH:'Refund mismatch', ACCOUNTING_MISMATCH:'Accounting mismatch', UNRECONCILED_BANK_ENTRY:'Unreconciled bank entry', DELAYED_SETTLEMENT:'Delayed settlement'};
const LVL = {L1_EXACT:'Exact', L2_AMOUNT_DATE:'Amount + date', L3_FUZZY:'Fuzzy'};
const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;

async function api(path, opts) {
  const r = await fetch('/api' + path, opts);
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch {} throw new Error(m); }
  return r.json();
}
function toast(msg) { const t = $('#toast'); t.textContent = msg; t.classList.add('show'); clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove('show'), 3200); }
const diffCls = n => n < 0 ? 'neg' : n > 0 ? 'pos' : 'muted';
const pill = (txt, cls = '') => `<span class="pill ${cls}">${esc(txt)}</span>`;

/* ---------- KPIs ---------- */
function countUp(el, to, fmt) {
  if (reduce) { el.textContent = fmt(to); return; }
  const t0 = performance.now(), d = 900;
  const step = t => { const p = Math.min((t - t0) / d, 1), e = 1 - Math.pow(1 - p, 3); el.textContent = fmt(to * e); if (p < 1) requestAnimationFrame(step); };
  requestAnimationFrame(step);
}
let catChart, trendChart;
async function loadSummary() {
  const s = await api('/summary');
  const k = [
    ['Transactions processed', s.transactions, v => Math.round(v).toLocaleString('en-IN'), `${s.reconciled_transactions.toLocaleString('en-IN')} sit in clean settlements`],
    ['Reconciliation rate', s.reconciliation_rate, v => v.toFixed(1) + '%', `${s.settlements} settlements checked`],
    ['Open exceptions', s.open_exceptions, v => Math.round(v), `${s.critical} critical, ${s.high} high`],
    ['Amount at risk', s.mismatch_amount, short, 'unexplained or unresolved'],
    ['Settled value', s.settled_amount, short, `fees + GST ${short(s.fees + s.taxes)}`]];
  $('#kpis').innerHTML = k.map(([l,,, sub]) => `<div class="glass kpi"><small>${l}</small><b>0</b><em>${sub}</em></div>`).join('');
  [...$('#kpis').children].forEach((c, i) => countUp($('b', c), k[i][1], k[i][2]));
  drawCat(s.by_category);
}
function chartDefaults() {
  if (typeof Chart === 'undefined') return false;
  Chart.defaults.color = '#8391b5'; Chart.defaults.font.family = "'DM Sans',sans-serif";
  Chart.defaults.borderColor = 'rgba(255,255,255,.08)';
  return true;
}
const noChart = el => { el.parentElement.innerHTML = '<p class="empty">Charts need the Chart.js CDN script. Check your internet connection and reload.</p>'; };
function drawCat(rows) {
  if (!chartDefaults()) return noChart($('#catChart'));
  const colors = ['#e5e7eb','#2f6bff','#9ca3af','#ff5c7a','#ffb84d','#34d399','#6b7280'];
  catChart?.destroy();
  catChart = new Chart($('#catChart'), {type: 'doughnut',
    data: {labels: rows.map(r => CAT[r.category] || r.category), datasets: [{data: rows.map(r => r.amount), backgroundColor: colors, borderColor: '#000', borderWidth: 3}]},
    options: {maintainAspectRatio: false, cutout: '66%', plugins: {legend: {position: 'bottom', labels: {boxWidth: 10, usePointStyle: true}},
      tooltip: {callbacks: {label: c => ` ${c.label}: ${inr(c.parsed)} (${rows[c.dataIndex].count} open)`}}}}});
}
async function loadTrend() {
  const t = await api('/trend'); if (!chartDefaults()) return noChart($('#trendChart'));
  trendChart?.destroy();
  const ctx = $('#trendChart').getContext('2d');
  const g = ctx.createLinearGradient(0, 0, 0, 280); g.addColorStop(0, 'rgba(255,92,122,.65)'); g.addColorStop(1, 'rgba(255,92,122,.08)');
  trendChart = new Chart(ctx, {data: {labels: t.map(r => r.day.slice(5)), datasets: [
    {type: 'bar', label: 'Unresolved amount (₹)', data: t.map(r => r.mismatch), backgroundColor: g, borderRadius: 6, yAxisID: 'y1', order: 2},
    {type: 'line', label: 'Matched settlements (%)', data: t.map(r => r.rate), borderColor: '#f2f3f5', backgroundColor: '#f2f3f5', tension: .35, pointRadius: 3, borderWidth: 2.5, yAxisID: 'y', order: 1}]},
    options: {maintainAspectRatio: false, interaction: {mode: 'index', intersect: false},
      scales: {y: {min: 0, max: 100, position: 'left', ticks: {callback: v => v + '%'}}, y1: {position: 'right', grid: {drawOnChartArea: false}, ticks: {callback: v => short(v)}}},
      plugins: {legend: {labels: {boxWidth: 10, usePointStyle: true}}}}});
}

/* ---------- hero flow card ---------- */
async function loadFlow() {
  let r = await api('/exceptions?category=AMOUNT_MISMATCH&status=OPEN&sort=exception_amount&limit=1');
  if (!r.items.length) r = await api('/exceptions?status=OPEN&limit=1');
  if (!r.items.length) { $('#flowTitle').textContent = 'No open exceptions'; return; }
  const d = await api('/exceptions/' + r.items[0].exception_id), e = d.exception;
  $('#flowTitle').textContent = `${e.merchant_name} · ${e.settlement_id.slice(-8)}`;
  $('#flowCat').textContent = CAT[e.category] || e.category;
  $('#nGw b').textContent = short(e.expected_settlement);
  $('#nBank b').textContent = e.bank_amount == null ? 'Not found' : short(e.bank_amount);
  $('#nLed b').textContent = short(e.accounting_net);
  $('#nBank').classList.toggle('bad', e.bank_amount == null || Math.abs(e.difference) > 1);
  $('#flowDiff').innerHTML = `${inr(Math.abs(e.difference))}<span>${e.difference < 0 ? 'short at the bank' : 'extra at the bank'}</span>`;
  $('#flowWhy').textContent = e.likely_reason;
}

/* ---------- exceptions table ---------- */
let excTimer;
async function loadExceptions() {
  const p = new URLSearchParams({limit: 100});
  const m = {q: '#fQ', category: '#fCat', priority: '#fPri', status: '#fSt', min_amount: '#fMin'};
  for (const [k, sel] of Object.entries(m)) { const v = $(sel).value.trim(); if (v) p.set(k, v); }
  const r = await api('/exceptions?' + p);
  $('#excTable tbody').innerHTML = r.items.length ? r.items.map(x => `
    <tr data-id="${x.exception_id}" tabindex="0">
      <td>${pill(x.priority_label, 'p-' + x.priority_label)}</td><td class="muted">${x.exception_id}</td>
      <td>${esc(x.merchant_name)}</td><td>${CAT[x.category] || x.category}${x.status !== 'OPEN' ? ' ' + pill(x.status, 'p-RESOLVED') : ''}</td>
      <td class="muted">${x.settlement_date}</td><td class="r">${inr(x.expected_settlement)}</td><td class="r">${inr(x.bank_amount)}</td>
      <td class="r ${diffCls(x.difference)}">${inr(x.difference)}</td>
      <td><span class="bar"><i style="width:${Math.round(x.anomaly_score * 100)}%"></i></span> <span class="muted num">${x.anomaly_score.toFixed(2)}</span></td></tr>`).join('')
    : `<tr><td colspan="9" class="empty">No exceptions match these filters. Clear a filter to see more.</td></tr>`;
  $('#excFoot').textContent = `Showing ${r.items.length} of ${r.total}. Select a row for the full explanation.`;
}
function initFilters() {
  $('#fCat').insertAdjacentHTML('beforeend', Object.entries(CAT).map(([k, v]) => `<option value="${k}">${v}</option>`).join(''));
  ['#fQ', '#fCat', '#fPri', '#fSt', '#fMin'].forEach(s => $(s).addEventListener('input', () => { clearTimeout(excTimer); excTimer = setTimeout(loadExceptions, 250); }));
  $('#excTable tbody').addEventListener('click', e => { const tr = e.target.closest('tr[data-id]'); if (tr) openDrawer(tr.dataset.id); });
  $('#excTable tbody').addEventListener('keydown', e => { if (e.key === 'Enter') { const tr = e.target.closest('tr[data-id]'); if (tr) openDrawer(tr.dataset.id); } });
}

/* ---------- drawer ---------- */
async function openDrawer(id, ai = false) {
  const dr = $('#drawer'); $('#scrim').hidden = false; dr.classList.add('open'); dr.setAttribute('aria-hidden', 'false');
  if (!ai) dr.innerHTML = '<div class="skeleton" style="width:60%"></div><br><div class="skeleton"></div><br><div class="skeleton"></div>';
  let d; try { d = await api(`/exceptions/${id}?ai=${ai}`); } catch (err) { dr.innerHTML = `<p class="empty">${esc(err.message)}</p>`; return; }
  const e = d.exception, isBank = e.settlement_id.startsWith('BANK:');
  dr.innerHTML = `
    <div class="d-head"><div><h2>${e.exception_id} · ${CAT[e.category] || e.category}</h2><p class="sub">${esc(e.merchant_name)} · ${esc(e.settlement_id)}</p></div><button class="close" aria-label="Close">×</button></div>
    <div class="d-pills">${pill(e.priority_label + ' priority', 'p-' + e.priority_label)}${pill('Anomaly ' + e.anomaly_score.toFixed(2))}${pill('Score ' + e.priority_score.toFixed(2))}${e.match_level ? pill(LVL[e.match_level] || e.match_level) : ''}${e.status !== 'OPEN' ? pill(e.status, 'p-RESOLVED') : ''}</div>
    <div class="d-why">${esc(e.explanation)}</div>
    <div class="d-actions">
      <button class="btn primary" data-act="ai">${d.ai_used ? 'Regenerate with AI' : 'Explain with AI'}</button>
      ${e.status === 'OPEN' ? '<button class="btn" data-act="RESOLVED">Mark resolved</button><button class="btn" data-act="IGNORED">Ignore</button>' : '<button class="btn" data-act="OPEN">Reopen</button>'}
    </div>
    ${isBank ? '' : `<h3>Settlement maths</h3><div class="kv">
      <span>Gross captured</span><span>${inr(e.gross)}</span><span>Processing fees</span><span>-${inr(e.fees)}</span><span>GST on fees</span><span>-${inr(e.taxes)}</span>
      <span>Refunds</span><span>-${inr(e.refunds)}</span><span>Expected settlement</span><span><b>${inr(e.expected_settlement)}</b></span>
      <span>Bank credited</span><span>${inr(e.bank_amount)}</span><span>Difference</span><span class="${diffCls(e.difference)}">${inr(e.difference)}</span>
      <span>Ledger net sales</span><span>${inr(e.accounting_net)}</span><span>Gateway net sales</span><span>${inr(e.gateway_net_sales)}</span></div>`}
    ${d.bank_entries.length ? `<h3>Bank entries</h3><div class="mini"><table><thead><tr><th>ID</th><th>Date</th><th>Description</th><th class="r">Credit</th><th>Match</th></tr></thead><tbody>${d.bank_entries.map(b => `<tr><td>${b.bank_txn_id}</td><td>${b.date}</td><td>${esc(b.description)}</td><td class="r">${inr(b.credit)}</td><td>${LVL[b.match_level] || b.match_level || 'None'}</td></tr>`).join('')}</tbody></table></div>` : ''}
    ${d.transactions.length ? `<h3>Gateway transactions</h3><div class="mini"><table><thead><tr><th>Txn</th><th>Method</th><th>Status</th><th class="r">Amount</th><th class="r">Fee + GST</th><th class="r">Refund</th></tr></thead><tbody>${d.transactions.map(t => `<tr><td>${t.transaction_id}</td><td>${t.payment_method}</td><td>${t.status.replace('_', ' ').toLowerCase()}</td><td class="r">${inr(t.amount)}</td><td class="r">${inr(t.fee + t.tax)}</td><td class="r">${t.refund_amount ? inr(t.refund_amount) : '—'}</td></tr>`).join('')}</tbody></table></div>` : ''}`;
  dr.scrollTop = 0;
  $('.close', dr).onclick = closeDrawer;
  dr.querySelectorAll('[data-act]').forEach(b => b.onclick = async () => {
    const act = b.dataset.act;
    if (act === 'ai') { if (!llmOn) toast('No LLM key set — showing the rule-based explanation. Add LLM_API_KEY to enable AI wording.'); b.disabled = true; return openDrawer(id, true); }
    await api(`/exceptions/${id}/resolve`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({status: act})});
    toast(act === 'OPEN' ? 'Exception reopened' : act === 'RESOLVED' ? 'Marked resolved' : 'Exception ignored');
    closeDrawer(); refresh();
  });
}
function closeDrawer() { $('#drawer').classList.remove('open'); $('#drawer').setAttribute('aria-hidden', 'true'); $('#scrim').hidden = true; }
$('#scrim').addEventListener('click', closeDrawer);
addEventListener('keydown', e => { if (e.key === 'Escape') closeDrawer(); });

/* ---------- merchants & settlements ---------- */
async function loadMerchants() {
  const m = await api('/merchants'), max = Math.max(...m.map(x => x.exception_rate), 1);
  $('#merTable tbody').innerHTML = m.map(x => `<tr><td>${esc(x.merchant_name)}</td><td class="muted">${esc(x.category)}</td><td class="r">${x.transactions.toLocaleString('en-IN')}</td>
    <td class="r">${short(x.settled_amount)}</td><td class="r">${x.avg_delay.toFixed(2)} d</td><td class="r">${x.open_exceptions}</td><td class="r">${short(x.amount_at_risk)}</td>
    <td><div class="rate"><span class="bar"><i style="width:${x.exception_rate / max * 100}%"></i></span><span class="num">${x.exception_rate}%</span></div></td></tr>`).join('');
}
async function loadSettlements() {
  const st = $('#sSt').value, r = await api('/settlements?limit=100' + (st ? '&status=' + st : ''));
  $('#setTable tbody').innerHTML = r.items.map(x => `<tr><td class="muted">${x.settlement_id}</td><td>${esc(x.merchant_name)}</td><td class="muted">${x.settlement_date}</td><td class="r">${x.txn_count}</td>
    <td class="r">${inr(x.gross)}</td><td class="r">${inr(x.fees + x.taxes)}</td><td class="r">${inr(x.refunds)}</td><td class="r">${inr(x.expected_settlement)}</td>
    <td class="r">${inr(x.bank_amount)}</td><td class="r">${inr(x.accounting_net)}</td><td class="muted">${LVL[x.match_level] || '—'}</td>
    <td>${pill(x.status === 'MATCHED' ? 'Matched' : CAT[x.exception_category] || 'Exception', 'p-' + x.status)}</td></tr>`).join('');
  $('#setFoot').textContent = `Showing ${r.items.length} of ${r.total} settlements, newest first.`;
}
$('#sSt').addEventListener('change', loadSettlements);

/* ---------- assistant ---------- */
async function ask(q) {
  if (!q.trim()) return;
  const box = $('#answer'); box.hidden = false; box.innerHTML = '<div class="skeleton" style="width:70%"></div>';
  $('#askBtn').disabled = true;
  try {
    const r = await api('/assistant', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({question: q})});
    let tbl = '';
    if (r.table && r.table.length) {
      const cols = Object.keys(r.table[0]);
      tbl = `<div class="mini"><table><thead><tr>${cols.map(c => `<th>${c.replace(/_/g, ' ')}</th>`).join('')}</tr></thead><tbody>${r.table.map(row => `<tr>${cols.map(c => {
        const v = row[c], money = /amount|settlement$|difference|credit/.test(c) && typeof v === 'number';
        return `<td class="${money ? 'r' : ''}">${money ? inr(v) : esc(v)}</td>`; }).join('')}</tr>`).join('')}</tbody></table></div>`;
    }
    box.innerHTML = `<p>${esc(r.answer)}</p>${tbl}
      <div class="meta">${r.mode === 'rules' || r.mode === 'sql' ? 'Calculated with SQL and rules' : r.mode.includes('llm') ? 'Worded by the LLM from computed figures' : r.mode === 'rag' ? 'Retrieved from policy documents' : ''}${r.sources ? ' · ' + r.sources.map(esc).join(', ') : ''}</div>
      ${r.sql ? `<details><summary>Show query</summary><code>${esc(r.sql)}</code></details>` : ''}`;
  } catch (err) { box.innerHTML = `<p class="neg">${esc(err.message)}. Check that the server is running and try again.</p>`; }
  $('#askBtn').disabled = false;
}
$('#askForm').addEventListener('submit', e => { e.preventDefault(); ask($('#askInput').value); });
$('#chips').addEventListener('click', e => { if (e.target.tagName === 'BUTTON') { $('#askInput').value = e.target.textContent; ask(e.target.textContent); } });

/* ---------- data section ---------- */
const TABLES = ['exceptions', 'settlements', 'gateway_transactions', 'bank_statements', 'accounting_records', 'merchants', 'bank_matches'];
$('#exports').innerHTML = TABLES.map(t => `<a href="/api/export/${t}.csv" download>${t.replace(/_/g, ' ')}</a>`).join('');
async function runPipeline(source) {
  const btns = [$('#runBtn'), $('#genBtn'), $('#csvBtn')]; btns.forEach(b => b.disabled = true);
  toast('Reconciling…');
  try {
    const r = await api(`/pipeline/run?source=${source}&seed=${$('#seed').value || 42}`, {method: 'POST'});
    toast(`Done: ${r.settlements} settlements, ${r.exceptions} exceptions`); await refresh();
  } catch (err) { toast(err.message); }
  btns.forEach(b => b.disabled = false);
}
$('#runBtn').onclick = () => runPipeline('synthetic'); $('#genBtn').onclick = () => runPipeline('synthetic'); $('#csvBtn').onclick = () => runPipeline('csv');
document.querySelectorAll('input[type=file]').forEach(inp => inp.addEventListener('change', async () => {
  const f = inp.files[0]; if (!f) return;
  const fd = new FormData(); fd.append('file', f);
  try { const r = await api('/upload/' + inp.dataset.kind, {method: 'POST', body: fd}); toast(`Saved ${r.saved} (${r.rows} rows). Now click “Reconcile uploaded CSVs”.`); }
  catch (err) { toast(err.message); }
}));

/* ---------- tabs ---------- */
const TABS = [...document.querySelectorAll('section.tab')].map(s => s.id);
function show(id, push = true) {
  if (!TABS.includes(id)) id = 'overview';
  TABS.forEach(t => { $('#' + t).hidden = t !== id; });
  document.querySelectorAll('#tabs a').forEach(a => { const on = a.dataset.tab === id; a.classList.toggle('active', on); on ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'); });
  if (push && location.hash !== '#' + id) history.pushState(null, '', '#' + id);
  scrollTo({top: 0, behavior: reduce ? 'auto' : 'smooth'});
  if (id === 'overview') { trendChart?.resize(); catChart?.resize(); }
  if (id === 'assistant') setTimeout(() => $('#askInput').focus({preventScroll: true}), 50);
  document.title = (id === 'overview' ? '' : id[0].toUpperCase() + id.slice(1) + ' · ') + 'SettleSense';
}
document.addEventListener('click', e => {
  const a = e.target.closest('#tabs a, .brand'), g = e.target.closest('[data-go]');
  if (a) { e.preventDefault(); show(a.dataset.tab || 'overview'); }
  else if (g) show(g.dataset.go);
});
addEventListener('popstate', () => show(location.hash.slice(1), false));

let llmOn = false;
async function refresh() { await Promise.all([loadSummary(), loadTrend(), loadFlow(), loadExceptions(), loadMerchants(), loadSettlements()]); }
(async () => {
  initFilters(); show(location.hash.slice(1), false);
  try { const h = await api('/health'); llmOn = h.llm; $('#llmState').textContent = h.llm ? 'LLM wording is on.' : 'LLM wording is off; explanations use rules. Set LLM_API_KEY to enable it.'; } catch {}
  try { await refresh(); } catch (err) { toast('Could not load data: ' + err.message); }
})();
})();
