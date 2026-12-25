/* natfrp-autosign WebUI 入口：登录、路由、时钟与事件绑定 */
import {
  $,
  $$,
  api,
  closeModal,
  confirmDialog,
  debounce,
  handleRetry,
  initTheme,
  isModalOpen,
  registerRetry,
  setRefreshHandler,
  setUnauthorizedHandler,
  state,
  toast,
  toggleTheme,
  trapModalFocus,
  VIEW_TITLES,
} from './core.js';
import {
  loadOverview,
  registerDashboardRenderer,
  resetOverviewState,
  startDashboardTimers,
  stopDashboardTimers,
} from './dashboard.js';
import {
  loadAccounts,
  onAccountClick,
  openAccountModal,
  registerAccountsRenderer,
} from './accounts.js';
import {
  exportRecordsCsv,
  loadRecords,
  onRecordsClick,
  onRecordsKeydown,
  populateAccountFilter,
  resetRecordsState,
} from './records.js';
import {
  loadLogs,
  renderLogs,
  resetLogsState,
  startLogsPolling,
  stopLogsPolling,
} from './logs.js';
import {
  isSettingsDirty,
  loadSettings,
  onGatewayTest,
  onSettingsInput,
  onSettingsSubmit,
  resetSettingsDirty,
  resetSettingsState,
} from './settings.js';

// ── 登录 ──────────────────────────────────────────────────
function showLogin() {
  stopDashboardTimers();
  stopLogsPolling();
  $('#app-view').classList.add('hidden');
  $('#login-view').classList.remove('hidden');
  const usernameInput = $('#login-username');
  if (usernameInput) usernameInput.value = state.authUsername || 'admin';
  setTimeout(() => {
    const pw = $('#login-password');
    if (pw) pw.focus();
  }, 60);
}

async function doLogin(ev) {
  ev.preventDefault();
  const btn = $('#login-submit');
  const errEl = $('#login-error');
  errEl.classList.add('hidden');
  errEl.textContent = '';
  btn.disabled = true;
  const original = btn.textContent;
  btn.textContent = '登录中…';
  try {
    const res = await api('/auth/login', {
      method: 'POST',
      body: {
        username: $('#login-username').value.trim(),
        password: $('#login-password').value,
      },
    });
    state.authRequired = !!res.auth_required;
    state.authUsername = res.username || '';
    state.loggedIn = true;
    $('#login-password').value = '';
    enterApp();
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove('hidden');
  } finally {
    btn.disabled = false;
    btn.textContent = original;
  }
}

async function onLogout() {
  try {
    await api('/auth/logout', { method: 'POST' });
  } catch (err) {
    /* ignore */
  }
  handleUnauthorized();
  resetOverviewState();
  state.accounts = null;
  state.accountsHtml = '';
  state.accountsError = '';
  resetRecordsState();
  resetLogsState();
  resetSettingsState();
}

function handleUnauthorized() {
  state.loggedIn = false;
  state.view = 'dashboard';
  state.checkinPending.clear();
  stopDashboardTimers();
  stopLogsPolling();
  resetSettingsDirty();
  showLogin();
}

function enterApp() {
  $('#login-view').classList.add('hidden');
  $('#app-view').classList.remove('hidden');
  $('#logout-btn').classList.toggle('hidden', !state.authRequired);
  startClock();
  switchView('dashboard');
}

// ── 路由 / 视图切换 ────────────────────────────────────────
function switchView(name) {
  if (!VIEW_TITLES[name]) name = 'dashboard';
  state.view = name;
  $$('.view').forEach((section) => {
    section.classList.toggle('active', section.id === 'view-' + name);
  });
  $$('.nav-item').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.view === name);
  });
  $('#page-title').textContent = VIEW_TITLES[name];
  $('#app-view').classList.remove('sidebar-open');

  stopDashboardTimers();
  if (name !== 'logs') stopLogsPolling();

  if (name === 'dashboard') {
    startDashboardTimers();
  } else if (name === 'accounts') {
    loadAccounts();
  } else if (name === 'records') {
    syncRecordControls();
    (async () => {
      if (!state.accounts) {
        try {
          state.accounts = await api('/accounts');
        } catch (err) {
          /* 忽略：筛选器仅作辅助 */
        }
      }
      populateAccountFilter();
      await loadRecords(true);
    })();
  } else if (name === 'logs') {
    syncLogControls();
    loadLogs(true);
    startLogsPolling();
  } else if (name === 'settings') {
    loadSettings();
  }
}

function requestView(name) {
  if (name === state.view) {
    $('#app-view').classList.remove('sidebar-open');
    return;
  }
  if (state.view === 'settings' && isSettingsDirty()) {
    confirmDialog(
      '未保存的更改',
      '当前设置有未保存的修改，确定放弃并离开吗？',
      '放弃并离开',
      async () => {
        resetSettingsDirty();
        closeModal();
        switchView(name);
      }
    );
    return;
  }
  switchView(name);
}

function syncRecordControls() {
  const r = state.records;
  const statusSel = $('#records-status-filter');
  if (statusSel) statusSel.value = r.status;
  const searchInput = $('#records-search');
  if (searchInput) searchInput.value = r.q;
  $$('#records-range button').forEach((btn) => {
    const active = btn.dataset.range === r.range;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
}

function syncLogControls() {
  const l = state.logs;
  const level = $('#logs-level');
  if (level) level.value = l.level;
  const search = $('#logs-search');
  if (search) search.value = l.q;
  const issues = $('#logs-issues');
  if (issues) issues.checked = l.onlyIssues;
  const auto = $('#logs-auto');
  if (auto) auto.checked = l.auto;
  const follow = $('#logs-follow');
  if (follow) follow.checked = l.follow;
}

// ── 时钟 ──────────────────────────────────────────────────
function startClock() {
  const update = () => {
    const el = $('#clock');
    if (!el) return;
    const now = new Date();
    const pad = (n) => String(n).padStart(2, '0');
    el.textContent = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
  };
  update();
  if (!state.timers.clock) state.timers.clock = setInterval(update, 1000);
}

// ── 事件绑定 ──────────────────────────────────────────────
function bindEvents() {
  $('#login-form').addEventListener('submit', doLogin);
  const pwToggle = $('#login-password-toggle');
  if (pwToggle) {
    pwToggle.addEventListener('click', () => {
      const input = $('#login-password');
      const show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      pwToggle.textContent = show ? '隐藏' : '显示';
      pwToggle.setAttribute('aria-label', show ? '隐藏密码' : '显示密码');
      pwToggle.setAttribute('aria-pressed', show ? 'true' : 'false');
    });
  }
  $('#logout-btn').addEventListener('click', onLogout);
  $('#theme-btn').addEventListener('click', toggleTheme);
  $('#menu-btn').addEventListener('click', () => $('#app-view').classList.toggle('sidebar-open'));
  $('#sidebar-mask').addEventListener('click', () => $('#app-view').classList.remove('sidebar-open'));

  $$('.nav-item').forEach((btn) => {
    btn.addEventListener('click', () => requestView(btn.dataset.view));
  });

  document.addEventListener('click', (ev) => {
    const goto = ev.target.closest('[data-goto]');
    if (goto) {
      requestView(goto.dataset.goto);
      return;
    }
    const retry = ev.target.closest('[data-retry]');
    if (retry) handleRetry(retry.dataset.retry);
  });

  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape' && isModalOpen()) {
      closeModal();
      return;
    }
    trapModalFocus(ev);
    onRecordsKeydown(ev);
  });

  // 仪表盘
  $('#dash-refresh').addEventListener('click', () => loadOverview());
  $('#dash-accounts').addEventListener('click', onAccountClick);
  $('#dash-records').addEventListener('click', onRecordsClick);

  // 账号
  $('#accounts-table').addEventListener('click', onAccountClick);
  $('#add-account-btn').addEventListener('click', () => openAccountModal(null));

  // 签到记录
  $('#records-status-filter').addEventListener('change', (ev) => {
    state.records.status = ev.target.value;
    loadRecords(true);
  });
  $('#records-account-filter').addEventListener('change', (ev) => {
    state.records.accountId = ev.target.value;
    loadRecords(true);
  });
  $('#records-range').addEventListener('click', (ev) => {
    const btn = ev.target.closest('button[data-range]');
    if (!btn || btn.dataset.range === state.records.range) return;
    state.records.range = btn.dataset.range;
    syncRecordControls();
    loadRecords(true);
  });
  const applyRecordsSearch = () => {
    const input = $('#records-search');
    const value = input ? input.value.trim() : '';
    if (value !== state.records.q) {
      state.records.q = value;
      loadRecords(true);
    }
  };
  const recordsSearchDebounced = debounce(applyRecordsSearch, 300);
  $('#records-search').addEventListener('input', recordsSearchDebounced);
  $('#records-search').addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') {
      ev.preventDefault();
      applyRecordsSearch();
    }
  });
  $('#records-refresh').addEventListener('click', () => loadRecords(true));
  $('#records-more').addEventListener('click', () => loadRecords(false));
  $('#records-export').addEventListener('click', exportRecordsCsv);
  $('#records-list').addEventListener('click', onRecordsClick);

  // 运行日志
  $('#logs-level').addEventListener('change', (ev) => {
    state.logs.level = ev.target.value;
    loadLogs(true);
  });
  const applyLogsSearch = () => {
    const input = $('#logs-search');
    const value = input ? input.value.trim() : '';
    if (value !== state.logs.q) {
      state.logs.q = value;
      loadLogs(true);
    }
  };
  const logsSearchDebounced = debounce(applyLogsSearch, 300);
  $('#logs-search').addEventListener('input', logsSearchDebounced);
  $('#logs-search').addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') {
      ev.preventDefault();
      applyLogsSearch();
    }
  });
  $('#logs-issues').addEventListener('change', (ev) => {
    state.logs.onlyIssues = ev.target.checked;
    renderLogs();
  });
  $('#logs-auto').addEventListener('change', (ev) => {
    state.logs.auto = ev.target.checked;
    if (state.logs.auto) {
      loadLogs(false);
      startLogsPolling();
    } else {
      stopLogsPolling();
    }
  });
  $('#logs-follow').addEventListener('change', (ev) => {
    state.logs.follow = ev.target.checked;
    if (state.logs.follow) {
      const box = $('#logs-list');
      if (box) box.scrollTop = box.scrollHeight;
    }
  });
  $('#logs-refresh').addEventListener('click', () => loadLogs(true));
  $('#logs-clear').addEventListener('click', () => {
    confirmDialog('清空日志', '确定清空全部运行日志吗？该操作不可恢复。', '清空', async () => {
      await api('/logs', { method: 'DELETE' });
      closeModal();
      state.logs.items = [];
      state.logs.lastId = 0;
      renderLogs();
      toast('日志已清空', 'success');
    });
  });

  // 设置
  $('#settings-form').addEventListener('submit', onSettingsSubmit);
  $('#settings-form').addEventListener('input', onSettingsInput);
  $('#settings-form').addEventListener('change', onSettingsInput);
  $('#gateway-test').addEventListener('click', onGatewayTest);

  window.addEventListener('beforeunload', (ev) => {
    if (state.loggedIn && isSettingsDirty()) {
      ev.preventDefault();
      ev.returnValue = '';
      return '';
    }
    return undefined;
  });
}

// ── 启动 ──────────────────────────────────────────────────
async function init() {
  initTheme();
  setUnauthorizedHandler(handleUnauthorized);
  registerDashboardRenderer();
  registerAccountsRenderer();
  registerRetry('overview', () => loadOverview());
  registerRetry('accounts', () => loadAccounts());
  registerRetry('records', () => loadRecords(true));
  registerRetry('logs', () => loadLogs(true));
  registerRetry('settings', () => loadSettings());
  setRefreshHandler(async () => {
    if (state.view === 'dashboard') await loadOverview();
    else if (state.view === 'accounts') await loadAccounts();
    else if (state.view === 'records') await loadRecords(true);
  });
  bindEvents();

  if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => {
      navigator.serviceWorker.register('/sw.js').catch(() => {});
    });
  }

  try {
    const auth = await api('/auth/status');
    state.authRequired = !!auth.auth_required;
    state.loggedIn = !!auth.logged_in;
    state.authUsername = auth.username || '';
    if (state.authRequired && !state.loggedIn) {
      showLogin();
    } else {
      enterApp();
    }
  } catch (err) {
    showLogin();
    const errEl = $('#login-error');
    errEl.textContent = err.message;
    errEl.classList.remove('hidden');
  }
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}