/* 仪表盘：概览、下次定时、倒计时、账号卡片与最近记录 */
import {
  $,
  api,
  clearErrorBox,
  fmtNextRun,
  fmtTime,
  pad2,
  registerAccountRenderer,
  showErrorBox,
  skeletonCards,
  skeletonRows,
  state,
} from './core.js';
import { renderAccountCard } from './accounts.js';
import { renderRecordsTable } from './records.js';

function setStatValue(id, text) {
  const el = $(id);
  if (el) el.textContent = text;
}

function renderDashboardSkeleton() {
  for (const [valueId, subId] of [
    ['#stat-accounts', '#stat-accounts-sub'],
    ['#stat-signed', '#stat-signed-sub'],
    ['#stat-next-time', '#stat-countdown'],
    ['#stat-gateway', '#stat-gateway-sub'],
  ]) {
    const value = $(valueId);
    if (value) value.innerHTML = '<span class="skeleton skeleton-text"></span>';
    const sub = $(subId);
    if (sub) sub.textContent = '加载中…';
  }
  const note = $('#stat-next-note');
  if (note) note.textContent = '';
  const accountsBox = $('#dash-accounts');
  if (accountsBox) accountsBox.innerHTML = skeletonCards(2);
  const recordsBox = $('#dash-records');
  if (recordsBox) recordsBox.innerHTML = skeletonRows(3);
  state.overviewHtml.accounts = '';
  state.overviewHtml.records = '';
}

function renderOverviewError(message) {
  showErrorBox('#dash-error', '加载仪表盘失败：' + message, 'overview');
  if (state.overview) return;
  for (const [valueId, subId, subText] of [
    ['#stat-accounts', '#stat-accounts-sub', '加载失败'],
    ['#stat-signed', '#stat-signed-sub', '加载失败'],
    ['#stat-next-time', '#stat-countdown', '—'],
    ['#stat-gateway', '#stat-gateway-sub', '加载失败'],
  ]) {
    setStatValue(valueId, '—');
    setStatValue(subId, subText);
  }
  const note = $('#stat-next-note');
  if (note) note.textContent = '';
  const accountsBox = $('#dash-accounts');
  if (accountsBox) {
    accountsBox.innerHTML = '<div class="empty card" style="grid-column:1/-1">数据加载失败，请点击上方「重试」</div>';
  }
  const recordsBox = $('#dash-records');
  if (recordsBox) recordsBox.innerHTML = '<div class="empty">数据加载失败，请点击上方「重试」</div>';
  state.overviewHtml.accounts = '';
  state.overviewHtml.records = '';
}

export async function loadOverview() {
  if (state.overviewLoading) return;
  state.overviewLoading = true;
  if (!state.overview) renderDashboardSkeleton();
  try {
    const data = await api('/overview');
    state.overview = data;
    state.overviewError = '';
    renderOverview();
  } catch (err) {
    if (err.status === 401) return;
    state.overviewError = err.message;
    renderOverviewError(err.message);
  } finally {
    state.overviewLoading = false;
  }
}

export function renderOverview() {
  const overview = state.overview;
  if (!overview) return;
  clearErrorBox('#dash-error');

  $('#open-mode-banner').classList.toggle('hidden', !!overview.auth_required);
  $('#setup-banner').classList.toggle('hidden', !!overview.gateway_configured);

  const summary = overview.summary || {};
  setStatValue('#stat-accounts', summary.accounts != null ? summary.accounts : '—');
  setStatValue(
    '#stat-accounts-sub',
    `已启用 ${summary.enabled != null ? summary.enabled : 0} 个`
  );
  setStatValue(
    '#stat-signed',
    `${summary.signed_today != null ? summary.signed_today : 0} / ${summary.accounts != null ? summary.accounts : 0}`
  );
  setStatValue('#stat-signed-sub', summary.today ? `日期 ${summary.today}` : '');

  const schedule = overview.schedule || {};
  const jitter = Number(schedule.jitter_minutes || 0);
  const nextText = schedule.next_run_at
    ? fmtNextRun(schedule.next_run_at)
    : schedule.time
      ? `每天 ${schedule.time}`
      : '—';
  setStatValue('#stat-next-time', nextText);
  const nextEl = $('#stat-next-time');
  if (nextEl) {
    nextEl.title = schedule.next_run_at
      ? `实际触发时间：${fmtTime(schedule.next_run_at)}${jitter > 0 ? `（基准 ${schedule.time}，随机波动 ±${jitter} 分钟）` : ''}`
      : '';
  }
  const noteEl = $('#stat-next-note');
  if (noteEl) {
    noteEl.textContent = schedule.time
      ? `每天 ${schedule.time}${jitter > 0 ? ` · 随机 ±${jitter} 分钟` : ' · 准点触发'}`
      : '';
  }
  setStatValue('#stat-gateway', overview.gateway_configured ? '已配置' : '未配置');
  setStatValue(
    '#stat-gateway-sub',
    overview.gateway_configured ? '打码服务地址已保存' : '请前往设置填写地址'
  );
  updateCountdown();

  const accounts = overview.accounts || [];
  const accountsBox = $('#dash-accounts');
  let accountsHtml;
  if (!accounts.length) {
    accountsHtml = `<div class="empty card" style="grid-column:1/-1">
      还没有添加账号，添加后即可开始每日自动签到。
      <div style="margin-top:14px"><button class="btn primary" type="button" data-action="add-account">＋ 添加账号</button></div>
    </div>`;
  } else {
    accountsHtml = accounts.map(renderAccountCard).join('');
  }
  if (state.overviewHtml.accounts !== accountsHtml) {
    state.overviewHtml.accounts = accountsHtml;
    accountsBox.innerHTML = accountsHtml;
  }

  const recordsHtml = renderRecordsTable(
    overview.recent_records || [],
    '还没有签到记录'
  );
  if (state.overviewHtml.records !== recordsHtml) {
    state.overviewHtml.records = recordsHtml;
    $('#dash-records').innerHTML = recordsHtml;
  }
}

export function updateCountdown() {
  const el = $('#stat-countdown');
  if (!el) return;
  const overview = state.overview;
  const schedule = overview && overview.schedule;
  if (!schedule || !schedule.next_run_at) {
    el.textContent = '—';
    return;
  }
  const target = new Date(schedule.next_run_at).getTime();
  if (isNaN(target)) {
    el.textContent = '—';
    return;
  }
  const jitter = Number(schedule.jitter_minutes || 0);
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
  el.textContent =
    (days > 0 ? `${days} 天 ` : '') +
    `${pad2(hours)}:${pad2(minutes)}:${pad2(seconds)} 后` +
    (jitter > 0 ? ` · ±${jitter} 分钟` : '');
}

export function stopDashboardTimers() {
  if (state.timers.dash) {
    clearInterval(state.timers.dash);
    state.timers.dash = null;
  }
  if (state.timers.countdown) {
    clearInterval(state.timers.countdown);
    state.timers.countdown = null;
  }
}

export function startDashboardTimers() {
  stopDashboardTimers();
  loadOverview();
  state.timers.dash = setInterval(loadOverview, 20000);
  state.timers.countdown = setInterval(updateCountdown, 1000);
}

export function registerDashboardRenderer() {
  registerAccountRenderer(() => {
    if (state.overview) renderOverview();
  });
}

export function resetOverviewState() {
  state.overview = null;
  state.overviewError = '';
  state.overviewHtml = { accounts: '', records: '' };
  clearErrorBox('#dash-error');
}