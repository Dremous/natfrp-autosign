/* 公共基础：状态、工具、API、主题、Toast、弹窗、重试入口 */

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

export const VIEW_TITLES = {
  dashboard: '仪表盘',
  accounts: '账号',
  records: '签到记录',
  logs: '运行日志',
  settings: '设置',
};

export const STATUS_TEXT = { success: '签到成功', already: '今日已签', failed: '失败' };
export const STATUS_CLASS = { success: 'ok', already: 'ok', failed: 'err' };
export const TRIGGER_TEXT = { manual: '手动', schedule: '定时', catchup: '补签', retry: '重试' };

export const state = {
  authRequired: false,
  loggedIn: false,
  authUsername: '',
  view: 'dashboard',
  overview: null,
  overviewLoading: false,
  overviewError: '',
  overviewHtml: { accounts: '', records: '' },
  accounts: null,
  accountsLoading: false,
  accountsError: '',
  accountsHtml: '',
  settings: null,
  settingsInitial: null,
  settingsDirty: false,
  settingsError: '',
  checkinPending: new Set(),
  records: {
    items: [],
    total: 0,
    offset: 0,
    loading: false,
    status: '',
    accountId: '',
    range: '',
    q: '',
    error: '',
  },
  logs: {
    items: [],
    level: '',
    q: '',
    auto: true,
    follow: true,
    onlyIssues: false,
    lastId: 0,
    timer: null,
    fetching: false,
    error: '',
  },
  timers: { clock: null, dash: null, countdown: null },
};

// ── 基础工具 ──────────────────────────────────────────────
export function esc(value) {
  return String(value === null || value === undefined ? '' : value).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[ch]));
}

export function pad2(num) {
  return String(num).padStart(2, '0');
}

export function fmtTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (isNaN(d.getTime())) return String(iso);
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
}

/** 把 ISO 时间格式化为「今天 / 明天 / 12月27日 HH:MM」 */
export function fmtNextRun(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (isNaN(d.getTime())) return String(iso);
  const now = new Date();
  const startOfDay = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const dayDiff = Math.round((startOfDay(d) - startOfDay(now)) / 86400000);
  let dayText;
  if (dayDiff === 0) dayText = '今天';
  else if (dayDiff === 1) dayText = '明天';
  else if (dayDiff === 2) dayText = '后天';
  else if (dayDiff === -1) dayText = '昨天';
  else if (d.getFullYear() === now.getFullYear()) dayText = `${d.getMonth() + 1}月${d.getDate()}日`;
  else dayText = `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
  return `${dayText} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

export function statusBadge(status) {
  if (!status) return '<span class="badge idle">—</span>';
  const text = STATUS_TEXT[status] || status;
  const cls = STATUS_CLASS[status] || 'idle';
  return `<span class="badge ${cls}">${esc(text)}</span>`;
}

export function debounce(fn, wait = 250) {
  let timer = null;
  return (...args) => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      timer = null;
      fn(...args);
    }, wait);
  };
}

export function toast(message, type = 'info') {
  const root = $('#toast-root');
  if (!root) return;
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = message;
  root.appendChild(el);
  setTimeout(() => {
    el.classList.add('hide');
    setTimeout(() => el.remove(), 320);
  }, 4500);
}

// ── 骨架屏 / 错误条 ────────────────────────────────────────
export function skeletonCards(count = 2) {
  return Array.from({ length: count })
    .map(
      () => `<div class="skeleton-card" aria-hidden="true">
        <div class="skeleton sk-line w40"></div>
        <div class="skeleton sk-line w70"></div>
        <div class="skeleton sk-block"></div>
        <div class="skeleton sk-line w60"></div>
      </div>`
    )
    .join('');
}

export function skeletonRows(count = 4) {
  return `<div class="skeleton-table" aria-hidden="true">${Array.from({ length: count })
    .map(
      (_, i) => `<div class="skeleton-table-row">
        <div class="skeleton sk-line ${i % 2 ? 'w70' : 'w40'}"></div>
        <div class="skeleton sk-line w60"></div>
        <div class="skeleton sk-line w40"></div>
      </div>`
    )
    .join('')}</div>`;
}

export function errorBar(message, retryKey) {
  return `<div class="load-error" role="alert">
    <span class="load-error-text">${esc(message)}</span>
    <button type="button" class="btn ghost small" data-retry="${esc(retryKey)}">重试</button>
  </div>`;
}

export function showErrorBox(selector, message, retryKey) {
  const box = $(selector);
  if (!box) return;
  box.innerHTML = errorBar(message, retryKey);
  box.classList.remove('hidden');
}

export function clearErrorBox(selector) {
  const box = $(selector);
  if (!box) return;
  box.innerHTML = '';
  box.classList.add('hidden');
}

const retryHandlers = new Map();
export function registerRetry(key, fn) {
  retryHandlers.set(key, fn);
}
export function handleRetry(key) {
  const fn = retryHandlers.get(key);
  if (fn) fn();
}

const accountRenderers = new Set();
export function registerAccountRenderer(fn) {
  accountRenderers.add(fn);
}
export function renderAccountSurfaces() {
  accountRenderers.forEach((fn) => {
    try {
      fn();
    } catch (err) {
      console.error(err);
    }
  });
}

let refreshHandler = null;
export function setRefreshHandler(fn) {
  refreshHandler = fn;
}
export async function refreshAfterMutation() {
  if (refreshHandler) await refreshHandler();
}

let unauthorizedHandler = null;
export function setUnauthorizedHandler(fn) {
  unauthorizedHandler = fn;
}

// ── 主题（跟随系统，可手动切换并记住）─────────────────────
const THEME_KEY = 'natfrp-autosign-theme';

function systemTheme() {
  return window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches
    ? 'light'
    : 'dark';
}

function savedTheme() {
  try {
    const value = localStorage.getItem(THEME_KEY);
    return value === 'light' || value === 'dark' ? value : null;
  } catch (err) {
    return null;
  }
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const meta = $('#meta-theme-color');
  if (meta) meta.setAttribute('content', theme === 'light' ? '#f3f6fc' : '#0a0f1e');
}

export function initTheme() {
  applyTheme(savedTheme() || systemTheme());
  if (window.matchMedia) {
    const mq = window.matchMedia('(prefers-color-scheme: light)');
    const onSystemChange = () => {
      if (!savedTheme()) applyTheme(systemTheme());
    };
    if (mq.addEventListener) mq.addEventListener('change', onSystemChange);
    else if (mq.addListener) mq.addListener(onSystemChange);
  }
}

export function toggleTheme() {
  const next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
  applyTheme(next);
  try {
    localStorage.setItem(THEME_KEY, next);
  } catch (err) {
    /* ignore */
  }
}

// ── API ───────────────────────────────────────────────────
export async function api(path, options = {}) {
  const opts = Object.assign({ credentials: 'same-origin' }, options);
  const headers = Object.assign({ Accept: 'application/json' }, opts.headers || {});
  if (opts.body !== undefined && typeof opts.body !== 'string') {
    headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(opts.body);
  }
  opts.headers = headers;

  let res;
  try {
    res = await fetch('/api' + path, opts);
  } catch (err) {
    throw new Error('无法连接服务：' + err.message);
  }

  let data = null;
  try {
    data = await res.json();
  } catch (err) {
    data = null;
  }

  if (!res.ok) {
    if (res.status === 401 && !path.startsWith('/auth/')) {
      if (unauthorizedHandler) unauthorizedHandler();
    }
    let message = (data && (data.detail || data.message)) || `请求失败（HTTP ${res.status}）`;
    if (typeof message !== 'string') message = JSON.stringify(message);
    const error = new Error(message);
    error.status = res.status;
    throw error;
  }
  return data;
}

// ── 弹窗（焦点管理 + Tab 陷阱 + Esc 关闭）───────────────────
let modalPreviousFocus = null;

export function openModal(html) {
  const root = $('#modal-root');
  modalPreviousFocus = document.activeElement;
  root.innerHTML = `<div class="modal-mask" data-close></div><div class="modal" role="dialog" aria-modal="true" tabindex="-1">${html}</div>`;
  root.classList.add('open');
  document.body.classList.add('modal-open');
  $$('[data-close]', root).forEach((el) => el.addEventListener('click', closeModal));
  const first = root.querySelector('input:not([type="hidden"]), select, textarea, button');
  if (first) setTimeout(() => first.focus(), 60);
}

export function closeModal() {
  const root = $('#modal-root');
  if (!root.classList.contains('open')) return;
  root.classList.remove('open');
  root.innerHTML = '';
  document.body.classList.remove('modal-open');
  if (modalPreviousFocus && typeof modalPreviousFocus.focus === 'function') {
    try {
      modalPreviousFocus.focus({ preventScroll: true });
    } catch (err) {
      /* ignore */
    }
  }
  modalPreviousFocus = null;
}

export function isModalOpen() {
  return $('#modal-root').classList.contains('open');
}

export function trapModalFocus(ev) {
  if (ev.key !== 'Tab' || !isModalOpen()) return;
  const root = $('#modal-root');
  const focusables = $$(
    'button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])',
    root
  ).filter((el) => el.offsetParent !== null);
  if (!focusables.length) return;
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  if (ev.shiftKey && document.activeElement === first) {
    ev.preventDefault();
    last.focus();
  } else if (!ev.shiftKey && document.activeElement === last) {
    ev.preventDefault();
    first.focus();
  }
}

export function confirmDialog(title, message, confirmText, onConfirm, confirmClass = 'danger') {
  openModal(`<div class="modal-head"><h3>${esc(title)}</h3><button class="icon-btn" data-close aria-label="关闭">✕</button></div>
    <div class="modal-body"><p>${esc(message)}</p></div>
    <div class="modal-foot">
      <button class="btn ghost" data-close>取消</button>
      <button class="btn ${esc(confirmClass)}" id="modal-confirm">${esc(confirmText)}</button>
    </div>`);
  const btn = $('#modal-confirm');
  btn.addEventListener('click', async () => {
    btn.disabled = true;
    try {
      await onConfirm();
    } catch (err) {
      toast('操作失败：' + err.message, 'error');
      btn.disabled = false;
    }
  });
}