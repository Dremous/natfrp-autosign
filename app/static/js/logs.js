/* 运行日志：筛选、搜索、只看异常、自动刷新与跟随最新 */
import {
  $,
  api,
  clearErrorBox,
  esc,
  fmtTime,
  showErrorBox,
  skeletonRows,
  state,
} from './core.js';

let renderSignature = '';
let loadSeq = 0;

export async function loadLogs(reset) {
  const l = state.logs;
  if (!reset && l.fetching) return;
  const mySeq = ++loadSeq;
  l.fetching = true;
  const box = $('#logs-list');
  if (reset) {
    l.items = [];
    l.lastId = 0;
    renderSignature = '';
    if (box) box.innerHTML = skeletonRows(4);
  }
  const params = new URLSearchParams();
  params.set('limit', '200');
  if (l.level) params.set('level', l.level);
  if (l.q) params.set('q', l.q);
  if (!reset && l.lastId) params.set('after_id', String(l.lastId));
  try {
    const data = await api('/logs?' + params.toString());
    if (mySeq !== loadSeq) return;
    const items = data.items || [];
    clearErrorBox('#logs-error');
    if (reset) {
      l.items = items;
    } else if (items.length) {
      l.items = l.items.concat(items);
      if (l.items.length > 800) l.items = l.items.slice(-800);
    }
    if (items.length) l.lastId = items[items.length - 1].id;
    if (reset || items.length) renderLogs();
  } catch (err) {
    if (err.status === 401 || mySeq !== loadSeq) return;
    showErrorBox('#logs-error', '加载日志失败：' + err.message, 'logs');
    if (reset && box) box.innerHTML = '<div class="log-empty">加载失败，请点击上方重试</div>';
  } finally {
    if (mySeq === loadSeq) l.fetching = false;
  }
}

export function renderLogs() {
  const box = $('#logs-list');
  const l = state.logs;
  if (!box) return;
  const list = l.onlyIssues
    ? l.items.filter((row) => ['WARN', 'ERROR'].includes(String(row.level || '').toUpperCase()))
    : l.items;
  const emptyText =
    l.q || l.level || l.onlyIssues ? '没有匹配的日志' : '暂无日志';
  const html = list.length
    ? list
        .map((row) => {
          const level = String(row.level || 'info').toLowerCase();
          return `<div class="log-row level-${esc(level)}">
            <span class="log-ts">${esc(fmtTime(row.ts))}</span>
            <span class="log-level">${esc(row.level || '')}</span>
            <span class="log-msg">${esc(row.message || '')}</span>
          </div>`;
        })
        .join('')
    : `<div class="log-empty">${esc(emptyText)}</div>`;

  if (html === renderSignature) return;
  renderSignature = html;
  const prevTop = box.scrollTop;
  box.innerHTML = html;
  if (l.follow) {
    box.scrollTop = box.scrollHeight;
  } else {
    box.scrollTop = prevTop;
  }
}

export function resetLogsState() {
  renderSignature = '';
  loadSeq += 1;
  stopLogsPolling();
  Object.assign(state.logs, {
    items: [],
    level: '',
    q: '',
    auto: true,
    follow: true,
    onlyIssues: false,
    lastId: 0,
    error: '',
    fetching: false,
  });
}

export function stopLogsPolling() {
  if (state.logs.timer) {
    clearInterval(state.logs.timer);
    state.logs.timer = null;
  }
}

export function startLogsPolling() {
  stopLogsPolling();
  if (!state.logs.auto) return;
  state.logs.timer = setInterval(async () => {
    if (state.view === 'logs' && state.logs.auto) await loadLogs(false);
  }, 2000);
}