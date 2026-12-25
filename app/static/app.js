/* natfrp-autosign WebUI */
(function () {
  'use strict';

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  const VIEW_TITLES = {
    dashboard: '仪表盘',
    accounts: '账号',
    records: '签到记录',
    logs: '运行日志',
    settings: '设置',
  };
  const STATUS_TEXT = { success: '签到成功', already: '今日已签', failed: '失败' };
  const STATUS_CLASS = { success: 'ok', already: 'ok', failed: 'err' };
  const TRIGGER_TEXT = { manual: '手动', schedule: '定时', catchup: '补签', retry: '重试' };

  const state = {
    authRequired: false,
    loggedIn: false,
    authUsername: '',
    view: 'dashboard',
    overview: null,
    accounts: null,
    settings: null,
    records: { items: [], total: 0, offset: 0, loading: false, status: '', accountId: '' },
    logs: { items: [], level: '', auto: false, lastId: 0, timer: null },
    timers: { clock: null, dash: null, countdown: null },
  };

  // ── 基础工具 ──────────────────────────────────────────────
  function esc(value) {
    return String(value === null || value === undefined ? '' : value).replace(/[&<>"']/g, (ch) => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    }[ch]));
  }

  function pad2(num) {
    return String(num).padStart(2, '0');
  }

  function fmtTime(iso) {
    if (!iso) return '—';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return esc(iso);
    return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
  }

  function statusBadge(status) {
    if (!status) return '<span class="badge idle">—</span>';
    const text = STATUS_TEXT[status] || status;
    const cls = STATUS_CLASS[status] || 'idle';
    return `<span class="badge ${cls}">${esc(text)}</span>`;
  }

  function toast(message, type = 'info') {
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

  function initTheme() {
    let saved = null;
    try {
      saved = localStorage.getItem('natfrp-autosign-theme');
    } catch (e) {
      saved = null;
    }
    document.documentElement.dataset.theme = saved === 'light' ? 'light' : 'dark';
  }

  function toggleTheme() {
    const next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem('natfrp-autosign-theme', next);
    } catch (e) {
      /* ignore */
    }
  }

  async function api(path, options = {}) {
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
        showLogin();
      }
      let message = (data && (data.detail || data.message)) || `请求失败（HTTP ${res.status}）`;
      if (typeof message !== 'string') message = JSON.stringify(message);
      const error = new Error(message);
      error.status = res.status;
      throw error;
    }
    return data;
  }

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
    state.loggedIn = false;
    state.overview = null;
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
      loadOverview();
      state.timers.dash = setInterval(loadOverview, 20000);
      startCountdownTicker();
    } else if (name === 'accounts') {
      loadAccounts();
    } else if (name === 'records') {
      state.records.offset = 0;
      (async () => {
        try {
          state.accounts = await api('/accounts');
        } catch (err) {
          /* 忽略：筛选器仅作辅助 */
        }
        populateAccountFilter();
        await loadRecords(true);
      })();
    } else if (name === 'logs') {
      loadLogs(true);
    } else if (name === 'settings') {
      loadSettings();
    }
  }

  // ── 时钟 / 倒计时 ──────────────────────────────────────────
  function startClock() {
    const update = () => {
      const el = $('#clock');
      if (!el) return;
      const now = new Date();
      el.textContent = `${now.getFullYear()}-${pad2(now.getMonth() + 1)}-${pad2(now.getDate())} ${pad2(now.getHours())}:${pad2(now.getMinutes())}:${pad2(now.getSeconds())}`;
    };
    update();
    if (!state.timers.clock) state.timers.clock = setInterval(update, 1000);
  }

  function stopDashboardTimers() {
    if (state.timers.dash) {
      clearInterval(state.timers.dash);
      state.timers.dash = null;
    }
    if (state.timers.countdown) {
      clearInterval(state.timers.countdown);
      state.timers.countdown = null;
    }
  }

  function startCountdownTicker() {
    if (state.timers.countdown) clearInterval(state.timers.countdown);
    updateCountdown();
    state.timers.countdown = setInterval(updateCountdown, 1000);
  }

  function updateCountdown() {
    const el = $('#stat-countdown');
    if (!el) return;
    const overview = state.overview;
    if (!overview || !overview.schedule || !overview.schedule.next_run_at) {
      el.textContent = '–';
      return;
    }
    const target = new Date(overview.schedule.next_run_at).getTime();
    if (isNaN(target)) {
      el.textContent = '–';
      return;
    }
    const diff = target - Date.now();
    if (diff <= 0) {
      el.textContent = '即将执行…';
      return;
    }
    const total = Math.floor(diff / 1000);
    const days = Math.floor(total / 86400);
    const hours = Math.floor((total % 86400) / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const seconds = total % 60;
    el.textContent = (days > 0 ? `${days} 天 ` : '') + `${pad2(hours)}:${pad2(minutes)}:${pad2(seconds)} 后`;
  }

  // ── 仪表盘 ────────────────────────────────────────────────
  async function loadOverview() {
    try {
      const data = await api('/overview');
      state.overview = data;
      renderOverview();
    } catch (err) {
      if (err.status !== 401) toast('加载仪表盘失败：' + err.message, 'error');
    }
  }

  function renderOverview() {
    const overview = state.overview;
    if (!overview) return;

    $('#open-mode-banner').classList.toggle('hidden', !!overview.auth_required);
    $('#setup-banner').classList.toggle('hidden', !!overview.gateway_configured);

    const summary = overview.summary || {};
    $('#stat-accounts').textContent = summary.accounts != null ? summary.accounts : '–';
    $('#stat-accounts-sub').textContent = `已启用 ${summary.enabled != null ? summary.enabled : 0} 个`;
    $('#stat-signed').textContent = `${summary.signed_today != null ? summary.signed_today : 0} / ${summary.accounts != null ? summary.accounts : 0}`;
    $('#stat-signed-sub').textContent = summary.today ? `日期 ${summary.today}` : '';

    const schedule = overview.schedule || {};
    const jitter = Number(schedule.jitter_minutes || 0);
    $('#stat-next-time').textContent = schedule.time
      ? (jitter > 0 ? `每天 ${schedule.time}（±${jitter} 分钟）` : `每天 ${schedule.time}`)
      : '–';
    $('#stat-gateway').textContent = overview.gateway_configured ? '已配置' : '未配置';
    $('#stat-gateway-sub').textContent = overview.gateway_configured ? '打码服务地址已保存' : '请前往设置填写地址';
    updateCountdown();

    const accounts = overview.accounts || [];
    const accountsBox = $('#dash-accounts');
    if (!accounts.length) {
      accountsBox.innerHTML = `<div class="empty card" style="grid-column:1/-1">
        还没有添加账号，添加后即可开始每日自动签到。
        <div style="margin-top:14px"><button class="btn primary" id="dash-add-account">＋ 添加账号</button></div>
      </div>`;
      const addBtn = $('#dash-add-account');
      if (addBtn) addBtn.addEventListener('click', () => openAccountModal(null));
    } else {
      accountsBox.innerHTML = accounts.map(renderAccountCard).join('');
    }

    $('#dash-records').innerHTML = renderRecordsTable(overview.recent_records || [], '还没有签到记录');
  }

  function renderAccountCard(acc) {
    const name = acc.remark || acc.username;
    let badge = '<span class="badge idle">未运行</span>';
    if (acc.signed_today) badge = '<span class="badge ok">今日已签到</span>';
    else if (acc.last_status === 'failed') badge = '<span class="badge err">上次失败</span>';
    else if (acc.last_status) badge = '<span class="badge idle">今日待签到</span>';
    const disabled = acc.enabled ? '' : '<span class="badge warn">已停用</span>';
    const lastLine = acc.last_run_at
      ? `上次运行 ${fmtTime(acc.last_run_at)} · ${esc(acc.last_message || '')}`
      : '还没有执行过签到';

    return `<article class="account-card">
      <div class="account-head">
        <div>
          <div class="account-name">${esc(name)} ${disabled}</div>
          <div class="muted small">${esc(acc.username)}</div>
        </div>
        ${badge}
      </div>
      <div class="account-metrics">
        <div><span>连续签到</span><strong>${acc.last_days != null ? esc(acc.last_days) + ' 天' : '—'}</strong></div>
        <div><span>可用流量</span><strong>${acc.last_traffic ? esc(acc.last_traffic) : '—'}</strong></div>
        <div><span>上次奖励</span><strong>${acc.last_reward ? esc(acc.last_reward) : '—'}</strong></div>
      </div>
      <div class="account-last muted small">${lastLine}</div>
      <div class="account-actions">
        <button class="btn primary small" data-action="checkin" data-id="${acc.id}">立即签到</button>
        <button class="btn ghost small" data-action="edit" data-id="${acc.id}">编辑</button>
      </div>
    </article>`;
  }

  // ── 账号 ──────────────────────────────────────────────────
  async function loadAccounts() {
    try {
      const list = await api('/accounts');
      state.accounts = list || [];
      renderAccountsTable();
    } catch (err) {
      if (err.status !== 401) toast('加载账号失败：' + err.message, 'error');
    }
  }

  function renderAccountsTable() {
    const box = $('#accounts-table');
    const accounts = state.accounts || [];
    if (!accounts.length) {
      box.innerHTML = '<div class="empty">还没有添加账号，点击右上角「添加账号」开始。</div>';
      return;
    }
    const rows = accounts.map((acc) => {
      const name = acc.remark || acc.username;
      let statusHtml = '<span class="badge idle">未运行</span>';
      if (acc.signed_today) statusHtml = '<span class="badge ok">今日已签到</span>';
      else if (acc.last_status === 'failed') statusHtml = '<span class="badge err">上次失败</span>';
      else if (acc.last_status) statusHtml = '<span class="badge idle">今日待签到</span>';
      if (!acc.enabled) statusHtml += ' <span class="badge warn">已停用</span>';
      return `<tr>
        <td><div class="acct-name">${esc(name)}</div><div class="acct-user">${esc(acc.username)}</div></td>
        <td>${statusHtml}</td>
        <td>${acc.last_days != null ? esc(acc.last_days) + ' 天' : '—'}</td>
        <td>${acc.last_traffic ? esc(acc.last_traffic) : '—'}</td>
        <td class="nowrap">${acc.last_run_at ? fmtTime(acc.last_run_at) : '—'}</td>
        <td><button class="btn ghost small" data-action="toggle" data-id="${acc.id}" data-enabled="${acc.enabled ? '1' : '0'}">${acc.enabled ? '已启用' : '已停用'}</button></td>
        <td><div class="actions">
          <button class="btn primary small" data-action="checkin" data-id="${acc.id}">立即签到</button>
          <button class="btn ghost small" data-action="edit" data-id="${acc.id}">编辑</button>
          <button class="btn danger small" data-action="delete" data-id="${acc.id}">删除</button>
        </div></td>
      </tr>`;
    }).join('');
    box.innerHTML = `<table class="table">
      <thead><tr><th>备注 / 用户名</th><th>今日状态</th><th>连续签到</th><th>可用流量</th><th>上次运行</th><th>定时签到</th><th class="right">操作</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
  }

  function findAccount(id) {
    const pools = [state.accounts || [], (state.overview && state.overview.accounts) || []];
    for (const pool of pools) {
      const found = pool.find((item) => item.id === id);
      if (found) return found;
    }
    return null;
  }

  async function onAccountClick(ev) {
    const btn = ev.target.closest('button[data-action]');
    if (!btn) return;
    const id = Number(btn.dataset.id);
    const action = btn.dataset.action;
    if (action === 'checkin') {
      await runCheckin(id, btn);
    } else if (action === 'edit') {
      const acc = findAccount(id);
      if (acc) openAccountModal(acc);
    } else if (action === 'delete') {
      const acc = findAccount(id);
      if (acc) confirmDeleteAccount(acc);
    } else if (action === 'toggle') {
      await toggleAccount(id, btn.dataset.enabled !== '1');
    }
  }

  async function toggleAccount(id, enabled) {
    try {
      await api('/accounts/' + id, { method: 'PUT', body: { enabled } });
      toast(enabled ? '已启用该账号' : '已停用该账号', 'success');
      if (state.view === 'accounts') await loadAccounts();
      else if (state.view === 'dashboard') await loadOverview();
    } catch (err) {
      toast('操作失败：' + err.message, 'error');
    }
  }

  async function runCheckin(id, btn) {
    let original = '立即签到';
    if (btn) {
      original = btn.textContent;
      btn.disabled = true;
      btn.textContent = '签到中…';
    }
    try {
      const rec = await api(`/accounts/${id}/checkin`, { method: 'POST' });
      if (rec.status === 'success') {
        toast('签到成功：' + (rec.reward ? '获得 ' + rec.reward : rec.message), 'success');
      } else if (rec.status === 'already') {
        toast('今日已签到' + (rec.days != null ? '，连续 ' + rec.days + ' 天' : ''), 'info');
      } else {
        toast('签到失败：' + rec.message, 'error');
      }
    } catch (err) {
      toast('签到请求失败：' + err.message, 'error');
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = original;
      }
      if (state.view === 'dashboard') await loadOverview();
      else if (state.view === 'accounts') await loadAccounts();
      else if (state.view === 'records') {
        state.records.offset = 0;
        await loadRecords(true);
      }
    }
  }

  function confirmDeleteAccount(acc) {
    const name = acc.remark || acc.username;
    confirmDialog(
      '删除账号',
      `确定删除账号「${name}」吗？历史签到记录会保留，但账号密码会从数据库中移除。`,
      '删除',
      async () => {
        await api('/accounts/' + acc.id, { method: 'DELETE' });
        closeModal();
        toast('账号已删除', 'success');
        if (state.view === 'accounts') await loadAccounts();
        else if (state.view === 'dashboard') await loadOverview();
      }
    );
  }

  function openAccountModal(account) {
    const editing = !!account;
    const acc = account || { remark: '', username: '', enabled: true };
    openModal(`<div class="modal-head"><h3>${editing ? '编辑账号' : '添加账号'}</h3><button class="icon-btn" data-close aria-label="关闭">✕</button></div>
      <form id="account-form" class="modal-body" autocomplete="off">
        <label class="field"><span>备注名（可选）</span><input id="acc-remark" type="text" maxlength="40" value="${esc(acc.remark)}" placeholder="例如：家里 NAS" /></label>
        <label class="field"><span>natfrp 用户名</span><input id="acc-username" type="text" required value="${esc(acc.username)}" placeholder="用户名 / 邮箱 / 手机号" /></label>
        <label class="field"><span>密码${editing ? '（留空保持不变）' : ''}</span><input id="acc-password" type="password" ${editing ? '' : 'required'} placeholder="${editing ? '不修改请留空' : 'natfrp 登录密码'}" autocomplete="new-password" /></label>
        <label class="check"><input type="checkbox" id="acc-enabled" ${acc.enabled ? 'checked' : ''} /> 启用每日定时签到</label>
        <div id="account-form-error" class="form-error hidden"></div>
        <div class="modal-foot">
          <button type="button" class="btn ghost" data-close>取消</button>
          <button type="submit" class="btn primary" id="account-form-submit">${editing ? '保存' : '添加'}</button>
        </div>
      </form>`);

    const form = $('#account-form');
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const errorEl = $('#account-form-error');
      errorEl.classList.add('hidden');
      const submitBtn = $('#account-form-submit');
      submitBtn.disabled = true;
      const payload = {
        remark: $('#acc-remark').value.trim(),
        username: $('#acc-username').value.trim(),
        enabled: $('#acc-enabled').checked,
      };
      const password = $('#acc-password').value;
      if (password) payload.password = password;
      try {
        if (editing) {
          await api('/accounts/' + acc.id, { method: 'PUT', body: payload });
        } else {
          await api('/accounts', { method: 'POST', body: payload });
        }
        closeModal();
        toast(editing ? '账号已更新' : '账号已添加', 'success');
        if (state.view === 'accounts') await loadAccounts();
        else if (state.view === 'dashboard') await loadOverview();
      } catch (err) {
        errorEl.textContent = err.message;
        errorEl.classList.remove('hidden');
        submitBtn.disabled = false;
      }
    });
  }

  // ── 签到记录 ──────────────────────────────────────────────
  function renderRecordsTable(items, emptyText) {
    if (!items || !items.length) {
      return `<div class="empty">${esc(emptyText || '暂无记录')}</div>`;
    }
    const rows = items.map((row) => `<tr>
      <td class="nowrap">${fmtTime(row.finished_at || row.started_at)}</td>
      <td>${esc(row.account_name)}</td>
      <td>${esc(TRIGGER_TEXT[row.trigger] || row.trigger || '—')}</td>
      <td>${statusBadge(row.status)}</td>
      <td class="nowrap">${row.reward ? esc(row.reward) : '—'}</td>
      <td class="nowrap">${row.days != null ? esc(row.days) + ' 天' : '—'}</td>
      <td class="nowrap">${(Number(row.duration_ms || 0) / 1000).toFixed(1)}s</td>
      <td class="msg-cell" title="${esc(row.message || '')}">${esc(row.message || '')}</td>
    </tr>`).join('');
    return `<table class="table">
      <thead><tr><th>时间</th><th>账号</th><th>触发</th><th>状态</th><th>奖励</th><th>连续</th><th>耗时</th><th>说明</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
  }

  async function loadRecords(reset) {
    const r = state.records;
    if (r.loading) return;
    r.loading = true;
    if (reset) r.offset = 0;
    const params = new URLSearchParams();
    params.set('limit', '20');
    params.set('offset', String(r.offset));
    if (r.status) params.set('status', r.status);
    if (r.accountId) params.set('account_id', r.accountId);
    try {
      const data = await api('/records?' + params.toString());
      r.total = data.total || 0;
      r.items = reset ? data.items || [] : r.items.concat(data.items || []);
      r.offset = r.items.length;
      renderRecordsView();
    } catch (err) {
      if (err.status !== 401) toast('加载签到记录失败：' + err.message, 'error');
    } finally {
      r.loading = false;
    }
  }

  function renderRecordsView() {
    const r = state.records;
    $('#records-list').innerHTML = renderRecordsTable(r.items, '暂无符合条件的签到记录');
    const more = $('#records-more');
    more.classList.toggle('hidden', r.items.length >= r.total);
    more.textContent = `加载更多（已显示 ${r.items.length} / ${r.total}）`;
  }

  function populateAccountFilter() {
    const sel = $('#records-account-filter');
    const current = state.records.accountId;
    const accounts = state.accounts || (state.overview && state.overview.accounts) || [];
    sel.innerHTML = '<option value="">全部账号</option>' + accounts
      .map((acc) => `<option value="${acc.id}">${esc(acc.remark || acc.username)}</option>`)
      .join('');
    sel.value = current;
    if (sel.value !== current) {
      sel.value = '';
      state.records.accountId = '';
    }
  }

  // ── 运行日志 ──────────────────────────────────────────────
  async function loadLogs(reset) {
    const l = state.logs;
    if (reset) {
      l.items = [];
      l.lastId = 0;
    }
    const params = new URLSearchParams();
    params.set('limit', '200');
    if (l.level) params.set('level', l.level);
    if (!reset && l.lastId) params.set('after_id', String(l.lastId));
    try {
      const data = await api('/logs?' + params.toString());
      const items = data.items || [];
      if (reset) l.items = items;
      else if (items.length) l.items = l.items.concat(items);
      if (l.items.length > 800) l.items = l.items.slice(-800);
      if (items.length) l.lastId = items[items.length - 1].id;
      renderLogs();
    } catch (err) {
      if (err.status !== 401) toast('加载日志失败：' + err.message, 'error');
    }
  }

  function renderLogs() {
    const box = $('#logs-list');
    const l = state.logs;
    if (!l.items.length) {
      box.innerHTML = '<div class="log-empty">暂无日志</div>';
      return;
    }
    box.innerHTML = l.items.map((row) => {
      const level = String(row.level || 'info').toLowerCase();
      return `<div class="log-row level-${esc(level)}">
        <span class="log-ts">${esc(fmtTime(row.ts))}</span>
        <span class="log-level">${esc(row.level || '')}</span>
        <span class="log-msg">${esc(row.message || '')}</span>
      </div>`;
    }).join('');
    box.scrollTop = box.scrollHeight;
  }

  function stopLogsPolling() {
    if (state.logs.timer) {
      clearInterval(state.logs.timer);
      state.logs.timer = null;
    }
  }

  function startLogsPolling() {
    stopLogsPolling();
    if (!state.logs.auto) return;
    state.logs.timer = setInterval(async () => {
      if (state.view === 'logs' && state.logs.auto) await loadLogs(false);
    }, 3000);
  }

  // ── 设置 ──────────────────────────────────────────────────
  async function loadSettings() {
    try {
      const data = await api('/settings');
      state.settings = data;
      fillSettings(data);
    } catch (err) {
      if (err.status !== 401) toast('加载设置失败：' + err.message, 'error');
    }
  }

  function fillSettings(s) {
    $('#set-gateway-url').value = s.gateway_url || '';
    $('#set-gateway-key').value = '';
    $('#set-gateway-key').placeholder = s.gateway_api_key_set ? '已保存 API Key；留空保持不变' : '未设置 API Key（可留空）';
    $('#gateway-key-state').textContent = s.gateway_api_key_set ? '当前已保存 API Key（不会回显）' : '当前未保存 API Key';
    $('#set-gateway-clear').checked = false;
    $('#set-schedule').value = s.schedule_time || '08:30';
    $('#set-jitter').value = s.schedule_jitter_minutes != null ? s.schedule_jitter_minutes : 10;
    $('#set-timezone').value = s.timezone || 'Asia/Shanghai';
    $('#set-catchup').checked = !!s.catch_up;
    $('#set-attempts').value = s.max_attempts != null ? s.max_attempts : 3;
    $('#set-delay').value = s.retry_delay_sec != null ? s.retry_delay_sec : 10;
    $('#set-timeout').value = s.gateway_timeout != null ? s.gateway_timeout : 120;
    $('#gateway-test-result').textContent = '';
    $('#gateway-test-result').className = 'muted small';
  }

  async function onSettingsSubmit(ev) {
    ev.preventDefault();
    const btn = $('#settings-save');
    const payload = {
      gateway_url: $('#set-gateway-url').value.trim(),
      schedule_time: $('#set-schedule').value.trim(),
      schedule_jitter_minutes: Number($('#set-jitter').value),
      timezone: $('#set-timezone').value.trim(),
      max_attempts: Number($('#set-attempts').value),
      retry_delay_sec: Number($('#set-delay').value),
      gateway_timeout: Number($('#set-timeout').value),
      catch_up: $('#set-catchup').checked,
    };
    const key = $('#set-gateway-key').value.trim();
    if (key) payload.gateway_api_key = key;
    if ($('#set-gateway-clear').checked) payload.clear_gateway_api_key = true;

    btn.disabled = true;
    const original = btn.textContent;
    btn.textContent = '保存中…';
    try {
      const saved = await api('/settings', { method: 'PUT', body: payload });
      state.settings = saved;
      fillSettings(saved);
      $('#settings-saved').textContent = '已保存 ' + new Date().toLocaleTimeString('zh-CN', { hour12: false });
      toast('设置已保存', 'success');
    } catch (err) {
      toast('保存失败：' + err.message, 'error');
    } finally {
      btn.disabled = false;
      btn.textContent = original;
    }
  }

  async function onGatewayTest() {
    const btn = $('#gateway-test');
    const out = $('#gateway-test-result');
    btn.disabled = true;
    out.textContent = '测试中…';
    out.className = 'muted small';
    try {
      const res = await api('/gateway/test', { method: 'POST' });
      out.textContent = res.message || (res.ok ? '连接成功' : '连接失败');
      out.className = res.ok ? 'small ok-text' : 'small err-text';
    } catch (err) {
      out.textContent = err.message;
      out.className = 'small err-text';
    } finally {
      btn.disabled = false;
    }
  }

  // ── 弹窗 ──────────────────────────────────────────────────
  function openModal(html) {
    const root = $('#modal-root');
    root.innerHTML = `<div class="modal-mask" data-close></div><div class="modal" role="dialog" aria-modal="true">${html}</div>`;
    root.classList.add('open');
    document.body.classList.add('modal-open');
    $$('[data-close]', root).forEach((el) => el.addEventListener('click', closeModal));
    const first = root.querySelector('input, select, button.btn.primary');
    if (first) setTimeout(() => first.focus(), 60);
  }

  function closeModal() {
    const root = $('#modal-root');
    root.classList.remove('open');
    root.innerHTML = '';
    document.body.classList.remove('modal-open');
  }

  function confirmDialog(title, message, confirmText, onConfirm) {
    openModal(`<div class="modal-head"><h3>${esc(title)}</h3><button class="icon-btn" data-close aria-label="关闭">✕</button></div>
      <div class="modal-body"><p>${esc(message)}</p></div>
      <div class="modal-foot">
        <button class="btn ghost" data-close>取消</button>
        <button class="btn danger" id="modal-confirm">${esc(confirmText)}</button>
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

  // ── 事件绑定 ──────────────────────────────────────────────
  function bindEvents() {
    $('#login-form').addEventListener('submit', doLogin);
    $('#logout-btn').addEventListener('click', onLogout);
    $('#theme-btn').addEventListener('click', toggleTheme);
    $('#menu-btn').addEventListener('click', () => $('#app-view').classList.toggle('sidebar-open'));
    $('#sidebar-mask').addEventListener('click', () => $('#app-view').classList.remove('sidebar-open'));

    $$('.nav-item').forEach((btn) => {
      btn.addEventListener('click', () => switchView(btn.dataset.view));
    });

    document.addEventListener('click', (ev) => {
      const goto = ev.target.closest('[data-goto]');
      if (goto) switchView(goto.dataset.goto);
    });

    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape') closeModal();
    });

    $('#dash-refresh').addEventListener('click', loadOverview);
    $('#dash-accounts').addEventListener('click', onAccountClick);
    $('#accounts-table').addEventListener('click', onAccountClick);
    $('#add-account-btn').addEventListener('click', () => openAccountModal(null));

    $('#records-status-filter').addEventListener('change', (ev) => {
      state.records.status = ev.target.value;
      loadRecords(true);
    });
    $('#records-account-filter').addEventListener('change', (ev) => {
      state.records.accountId = ev.target.value;
      loadRecords(true);
    });
    $('#records-refresh').addEventListener('click', () => loadRecords(true));
    $('#records-more').addEventListener('click', () => loadRecords(false));

    $('#logs-level').addEventListener('change', (ev) => {
      state.logs.level = ev.target.value;
      loadLogs(true);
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

    $('#settings-form').addEventListener('submit', onSettingsSubmit);
    $('#gateway-test').addEventListener('click', onGatewayTest);
  }

  // ── 启动 ──────────────────────────────────────────────────
  async function init() {
    initTheme();
    bindEvents();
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
})();