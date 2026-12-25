/* 账号：卡片、表格、签到、编辑/删除/启停 */
import {
  $,
  api,
  clearErrorBox,
  confirmDialog,
  closeModal,
  esc,
  fmtTime,
  openModal,
  refreshAfterMutation,
  registerAccountRenderer,
  renderAccountSurfaces,
  showErrorBox,
  skeletonRows,
  state,
  toast,
} from './core.js';

export function accountBadge(acc) {
  if (state.checkinPending.has(Number(acc.id))) {
    return '<span class="badge info"><span class="spinner tiny" aria-hidden="true"></span>签到中</span>';
  }
  if (acc.signed_today) return '<span class="badge ok">今日已签到</span>';
  if (acc.last_status === 'failed') return '<span class="badge err">上次失败</span>';
  if (acc.last_status) return '<span class="badge idle">今日待签到</span>';
  return '<span class="badge idle">未运行</span>';
}

function checkinButton(acc) {
  const pending = state.checkinPending.has(Number(acc.id));
  if (pending) {
    return `<button class="btn primary small is-loading" type="button" disabled aria-busy="true"><span class="spinner" aria-hidden="true"></span>签到中…</button>`;
  }
  return `<button class="btn primary small" type="button" data-action="checkin" data-id="${acc.id}">立即签到</button>`;
}

export function renderAccountCard(acc) {
  const name = acc.remark || acc.username;
  const pending = state.checkinPending.has(Number(acc.id));
  const disabled = acc.enabled ? '' : '<span class="badge warn">已停用</span>';
  const lastLine = acc.last_run_at
    ? `上次运行 ${fmtTime(acc.last_run_at)} · ${esc(acc.last_message || '')}`
    : '还没有执行过签到';

  return `<article class="account-card${pending ? ' running' : ''}" data-account-id="${acc.id}">
    <div class="account-head">
      <div>
        <div class="account-name">${esc(name)} ${disabled}</div>
        <div class="muted small">${esc(acc.username)}</div>
      </div>
      ${accountBadge(acc)}
    </div>
    <div class="account-metrics">
      <div><span>连续签到</span><strong>${acc.last_days != null ? esc(acc.last_days) + ' 天' : '—'}</strong></div>
      <div><span>可用流量</span><strong>${acc.last_traffic ? esc(acc.last_traffic) : '—'}</strong></div>
      <div><span>上次奖励</span><strong>${acc.last_reward ? esc(acc.last_reward) : '—'}</strong></div>
    </div>
    <div class="account-last muted small">${lastLine}</div>
    <div class="account-actions">
      ${checkinButton(acc)}
      <button class="btn ghost small" type="button" data-action="edit" data-id="${acc.id}">编辑</button>
    </div>
  </article>`;
}

export async function loadAccounts() {
  if (state.accountsLoading) return;
  state.accountsLoading = true;
  const box = $('#accounts-table');
  if (!state.accounts && box) {
    state.accountsHtml = '';
    box.innerHTML = skeletonRows(4);
  }
  try {
    const list = await api('/accounts');
    state.accounts = list || [];
    state.accountsError = '';
    clearErrorBox('#accounts-error');
    renderAccountsTable();
  } catch (err) {
    if (err.status === 401) return;
    state.accountsError = err.message;
    showErrorBox('#accounts-error', '加载账号失败：' + err.message, 'accounts');
    if (!state.accounts && box) box.innerHTML = '<div class="empty">加载失败，请点击上方重试</div>';
  } finally {
    state.accountsLoading = false;
  }
}

export function renderAccountsTable() {
  const box = $('#accounts-table');
  const accounts = state.accounts || [];
  if (!accounts.length) {
    box.innerHTML = '<div class="empty">还没有添加账号，点击右上角「添加账号」开始。</div>';
    state.accountsHtml = '__empty__';
    return;
  }
  const rows = accounts
    .map((acc) => {
      const name = acc.remark || acc.username;
      let statusHtml = accountBadge(acc);
      if (!acc.enabled) statusHtml += ' <span class="badge warn">已停用</span>';
      return `<tr>
        <td data-label="备注 / 用户名"><div><div class="acct-name">${esc(name)}</div><div class="acct-user">${esc(acc.username)}</div></div></td>
        <td data-label="今日状态">${statusHtml}</td>
        <td data-label="连续签到">${acc.last_days != null ? esc(acc.last_days) + ' 天' : '—'}</td>
        <td data-label="可用流量">${acc.last_traffic ? esc(acc.last_traffic) : '—'}</td>
        <td class="nowrap" data-label="上次运行">${acc.last_run_at ? fmtTime(acc.last_run_at) : '—'}</td>
        <td data-label="定时签到"><button class="btn ghost small" type="button" data-action="toggle" data-id="${acc.id}" data-enabled="${acc.enabled ? '1' : '0'}">${acc.enabled ? '已启用' : '已停用'}</button></td>
        <td data-label="操作"><div class="actions">
          ${checkinButton(acc)}
          <button class="btn ghost small" type="button" data-action="edit" data-id="${acc.id}">编辑</button>
          <button class="btn danger small" type="button" data-action="delete" data-id="${acc.id}">删除</button>
        </div></td>
      </tr>`;
    })
    .join('');
  const html = `<table class="table">
    <thead><tr><th>备注 / 用户名</th><th>今日状态</th><th>连续签到</th><th>可用流量</th><th>上次运行</th><th>定时签到</th><th class="right">操作</th></tr></thead>
    <tbody>${rows}</tbody>
  </table>`;
  if (state.accountsHtml === html) return;
  state.accountsHtml = html;
  box.innerHTML = html;
}

function findAccount(id) {
  const pools = [state.accounts || [], (state.overview && state.overview.accounts) || []];
  for (const pool of pools) {
    const found = pool.find((item) => item.id === id);
    if (found) return found;
  }
  return null;
}

export async function onAccountClick(ev) {
  const btn = ev.target.closest('button[data-action]');
  if (!btn) return;
  const action = btn.dataset.action;
  if (action === 'add-account') {
    openAccountModal(null);
    return;
  }
  const id = Number(btn.dataset.id);
  if (action === 'checkin') {
    await runCheckin(id);
  } else if (action === 'edit') {
    const acc = findAccount(id);
    if (acc) openAccountModal(acc);
  } else if (action === 'delete') {
    const acc = findAccount(id);
    if (acc) confirmDeleteAccount(acc);
  } else if (action === 'toggle') {
    await toggleAccount(id, btn.dataset.enabled !== '1', btn);
  }
}

async function toggleAccount(id, enabled, btn) {
  if (btn) btn.disabled = true;
  try {
    await api('/accounts/' + id, { method: 'PUT', body: { enabled } });
    toast(enabled ? '已启用该账号' : '已停用该账号', 'success');
    await refreshAfterMutation();
  } catch (err) {
    toast('操作失败：' + err.message, 'error');
    if (btn) btn.disabled = false;
  }
}

export async function runCheckin(id) {
  const key = Number(id);
  if (state.checkinPending.has(key)) return;
  state.checkinPending.add(key);
  renderAccountSurfaces();
  try {
    const rec = await api(`/accounts/${key}/checkin`, { method: 'POST' });
    if (rec.status === 'success') {
      toast('签到成功：' + (rec.reward ? '获得 ' + rec.reward : rec.message), 'success');
    } else if (rec.status === 'already') {
      toast('今日已签到' + (rec.days != null ? '，连续 ' + rec.days + ' 天' : ''), 'info');
    } else {
      toast('签到失败：' + rec.message, 'error');
    }
  } catch (err) {
    if (err.status === 409) {
      toast(err.message || '该账号正在签到中，请稍候', 'info');
    } else {
      toast('签到请求失败：' + err.message, 'error');
    }
  } finally {
    try {
      await refreshAfterMutation();
    } finally {
      state.checkinPending.delete(key);
      renderAccountSurfaces();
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
      await refreshAfterMutation();
    }
  );
}

export function openAccountModal(account) {
  const editing = !!account;
  const acc = account || { remark: '', username: '', enabled: true };
  openModal(`<div class="modal-head"><h3>${editing ? '编辑账号' : '添加账号'}</h3><button class="icon-btn" data-close aria-label="关闭">✕</button></div>
    <form id="account-form" class="modal-body" autocomplete="off">
      <label class="field"><span>备注名（可选）</span><input id="acc-remark" type="text" maxlength="40" value="${esc(acc.remark)}" placeholder="例如：家里 NAS" /></label>
      <label class="field"><span>natfrp 用户名</span><input id="acc-username" type="text" required value="${esc(acc.username)}" placeholder="用户名 / 邮箱 / 手机号" /></label>
      <label class="field"><span>密码${editing ? '（留空保持不变）' : ''}</span><input id="acc-password" type="password" ${editing ? '' : 'required'} placeholder="${editing ? '不修改请留空' : 'natfrp 登录密码'}" autocomplete="new-password" /></label>
      <label class="check"><input type="checkbox" id="acc-enabled" ${acc.enabled ? 'checked' : ''} /> 启用每日定时签到</label>
      <div id="account-form-error" class="form-error hidden" role="alert"></div>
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
      state.accounts = null; // 强制重新拉取
      await refreshAfterMutation();
    } catch (err) {
      errorEl.textContent = err.message;
      errorEl.classList.remove('hidden');
      submitBtn.disabled = false;
    }
  });
}

export function registerAccountsRenderer() {
  registerAccountRenderer(() => {
    if (state.accounts) renderAccountsTable();
  });
}