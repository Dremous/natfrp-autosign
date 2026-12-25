/* 签到记录：筛选、搜索、展开详情、导出 CSV */
import {
  $,
  api,
  clearErrorBox,
  esc,
  fmtTime,
  pad2,
  showErrorBox,
  skeletonRows,
  state,
  STATUS_TEXT,
  toast,
  TRIGGER_TEXT,
  statusBadge,
} from './core.js';

let loadSeq = 0;

function toApiIso(date) {
  return date.toISOString().slice(0, 19) + '+00:00';
}

function rangeSince(range) {
  const now = new Date();
  if (range === 'today') {
    return toApiIso(new Date(now.getFullYear(), now.getMonth(), now.getDate()));
  }
  if (range === '7d') return toApiIso(new Date(now.getTime() - 7 * 86400000));
  if (range === '30d') return toApiIso(new Date(now.getTime() - 30 * 86400000));
  return '';
}

function buildRecordParams(limit, offset, r) {
  const params = new URLSearchParams();
  params.set('limit', String(limit));
  params.set('offset', String(offset));
  if (r.status) params.set('status', r.status);
  if (r.accountId) params.set('account_id', r.accountId);
  const since = rangeSince(r.range);
  if (since) params.set('since', since);
  if (r.q) params.set('q', r.q);
  return params;
}

export function renderRecordsTable(items, emptyText) {
  if (!items || !items.length) {
    return `<div class="empty">${esc(emptyText || '暂无记录')}</div>`;
  }
  const rows = items
    .map((row) => {
      const duration = `${(Number(row.duration_ms || 0) / 1000).toFixed(1)}s`;
      const detail = `<tr class="record-detail hidden">
        <td colspan="8">
          <div class="record-detail-body">
            <div class="record-detail-msg"><span>完整说明</span>${esc(row.message || '—')}</div>
            <div class="record-detail-grid">
              <div><span>记录编号</span><b>#${esc(row.id)}</b></div>
              <div><span>触发方式</span><b>${esc(TRIGGER_TEXT[row.trigger] || row.trigger || '—')}</b></div>
              <div><span>耗时</span><b>${duration}</b></div>
              <div><span>奖励</span><b>${esc(row.reward || '—')}</b></div>
              <div><span>连续签到</span><b>${row.days != null ? esc(row.days) + ' 天' : '—'}</b></div>
              <div><span>可用流量</span><b>${esc(row.traffic || '—')}</b></div>
              <div><span>累计签到</span><b>${esc(row.sign_total || '—')}</b></div>
              <div><span>开始时间</span><b>${fmtTime(row.started_at)}</b></div>
              <div><span>完成时间</span><b>${fmtTime(row.finished_at)}</b></div>
            </div>
          </div>
        </td>
      </tr>`;
      return `<tr class="record-row" tabindex="0" role="button" aria-expanded="false">
        <td class="nowrap" data-label="时间">${fmtTime(row.finished_at || row.started_at)}</td>
        <td data-label="账号">${esc(row.account_name)}</td>
        <td data-label="触发">${esc(TRIGGER_TEXT[row.trigger] || row.trigger || '—')}</td>
        <td data-label="状态">${statusBadge(row.status)}</td>
        <td class="nowrap" data-label="奖励">${row.reward ? esc(row.reward) : '—'}</td>
        <td class="nowrap" data-label="连续">${row.days != null ? esc(row.days) + ' 天' : '—'}</td>
        <td class="nowrap" data-label="耗时">${duration}</td>
        <td class="msg-cell" data-label="说明"><span class="msg-text">${esc(row.message || '')}</span><span class="row-caret" aria-hidden="true">▾</span></td>
      </tr>${detail}`;
    })
    .join('');
  return `<table class="table records-table">
    <thead><tr><th>时间</th><th>账号</th><th>触发</th><th>状态</th><th>奖励</th><th>连续</th><th>耗时</th><th>说明</th></tr></thead>
    <tbody>${rows}</tbody>
  </table>`;
}

function toggleRecordRow(row) {
  const detail = row.nextElementSibling;
  if (!detail || !detail.classList.contains('record-detail')) return;
  const open = !detail.classList.toggle('hidden');
  row.setAttribute('aria-expanded', open ? 'true' : 'false');
}

export function onRecordsClick(ev) {
  const row = ev.target.closest('tr.record-row');
  if (!row) return;
  toggleRecordRow(row);
}

export function onRecordsKeydown(ev) {
  if (ev.key !== 'Enter' && ev.key !== ' ') return;
  const target = ev.target;
  const row = target && target.closest ? target.closest('tr.record-row') : null;
  if (!row) return;
  ev.preventDefault();
  toggleRecordRow(row);
}

export async function loadRecords(reset) {
  const r = state.records;
  const mySeq = ++loadSeq;
  if (reset) {
    r.error = '';
    clearErrorBox('#records-error');
    r.offset = 0;
    const list = $('#records-list');
    if (list) list.innerHTML = skeletonRows(4);
  }
  r.loading = true;
  renderMoreButton();
  const offset = reset ? 0 : r.items.length;
  const params = buildRecordParams(20, offset, r);
  try {
    const data = await api('/records?' + params.toString());
    if (mySeq !== loadSeq) return;
    r.total = data.total || 0;
    r.items = reset ? data.items || [] : r.items.concat(data.items || []);
    r.offset = r.items.length;
    r.error = '';
    clearErrorBox('#records-error');
    renderRecordsView();
  } catch (err) {
    if (err.status === 401 || mySeq !== loadSeq) return;
    r.error = err.message;
    showErrorBox('#records-error', '加载签到记录失败：' + err.message, 'records');
    if (reset) {
      const list = $('#records-list');
      if (list && !r.items.length) list.innerHTML = '<div class="empty">加载失败，请点击上方重试</div>';
    }
  } finally {
    if (mySeq === loadSeq) {
      r.loading = false;
      renderMoreButton();
    }
  }
}

function renderMoreButton() {
  const r = state.records;
  const more = $('#records-more');
  if (!more) return;
  more.classList.toggle('hidden', r.items.length >= r.total && !r.loading && r.total > 0);
  more.disabled = r.loading;
  more.textContent = r.loading
    ? '加载中…'
    : `加载更多（已显示 ${r.items.length} / ${r.total}）`;
  if (r.total === 0) more.classList.add('hidden');
}

export function renderRecordsView() {
  const r = state.records;
  const list = $('#records-list');
  if (list) list.innerHTML = renderRecordsTable(r.items, '暂无符合条件的签到记录');
  renderMoreButton();
}

export function populateAccountFilter() {
  const sel = $('#records-account-filter');
  if (!sel) return;
  const current = state.records.accountId;
  const accounts = state.accounts || (state.overview && state.overview.accounts) || [];
  sel.innerHTML =
    '<option value="">全部账号</option>' +
    accounts
      .map((acc) => `<option value="${acc.id}">${esc(acc.remark || acc.username)}</option>`)
      .join('');
  sel.value = current;
  if (sel.value !== current) {
    sel.value = '';
    state.records.accountId = '';
  }
}

export function resetRecordsState() {
  loadSeq += 1;
  Object.assign(state.records, {
    items: [],
    total: 0,
    offset: 0,
    loading: false,
    status: '',
    accountId: '',
    range: '',
    q: '',
    error: '',
  });
}

function csvCell(value) {
  const text = value === null || value === undefined ? '' : String(value);
  return '"' + text.replace(/"/g, '""') + '"';
}

export async function exportRecordsCsv() {
  const btn = $('#records-export');
  if (!btn || btn.disabled) return;
  const original = btn.textContent;
  btn.disabled = true;
  btn.textContent = '导出中…';
  try {
    const r = state.records;
    const all = [];
    let offset = 0;
    const limit = 200;
    for (;;) {
      const params = buildRecordParams(limit, offset, r);
      const data = await api('/records?' + params.toString());
      const items = data.items || [];
      all.push(...items);
      offset += items.length;
      if (!items.length || offset >= (data.total || 0) || all.length >= 5000) break;
    }
    if (!all.length) {
      toast('当前筛选条件下没有可导出的记录', 'info');
      return;
    }
    const headers = [
      '时间',
      '账号',
      '触发方式',
      '状态',
      '奖励',
      '连续签到(天)',
      '可用流量',
      '累计签到流量',
      '耗时(ms)',
      '说明',
    ];
    const rows = all.map((row) => [
      fmtTime(row.finished_at || row.started_at),
      row.account_name || '',
      TRIGGER_TEXT[row.trigger] || row.trigger || '',
      STATUS_TEXT[row.status] || row.status || '',
      row.reward || '',
      row.days != null ? row.days : '',
      row.traffic || '',
      row.sign_total || '',
      row.duration_ms != null ? row.duration_ms : '',
      row.message || '',
    ]);
    const csv =
      '\ufeff' +
      [headers, ...rows].map((cols) => cols.map(csvCell).join(',')).join('\r\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    const now = new Date();
    a.href = url;
    a.download = `natfrp-records-${now.getFullYear()}${pad2(now.getMonth() + 1)}${pad2(now.getDate())}-${pad2(now.getHours())}${pad2(now.getMinutes())}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast(`已导出 ${all.length} 条记录`, 'success');
  } catch (err) {
    toast('导出失败：' + err.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = original;
  }
}