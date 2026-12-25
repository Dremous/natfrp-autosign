/* 设置：加载、保存、脏检测、下次触发预览、网关连通性测试 */
import {
  $,
  api,
  clearErrorBox,
  debounce,
  fmtNextRun,
  showErrorBox,
  state,
  toast,
} from './core.js';

function serializeSettingsForm() {
  return JSON.stringify({
    gateway_url: $('#set-gateway-url').value.trim(),
    gateway_key: $('#set-gateway-key').value,
    clear_key: $('#set-gateway-clear').checked,
    schedule_time: $('#set-schedule').value.trim(),
    schedule_jitter_minutes: $('#set-jitter').value.trim(),
    timezone: $('#set-timezone').value.trim(),
    max_attempts: $('#set-attempts').value.trim(),
    retry_delay_sec: $('#set-delay').value.trim(),
    gateway_timeout: $('#set-timeout').value.trim(),
    catch_up: $('#set-catchup').checked,
  });
}

function setDirtyState(dirty) {
  state.settingsDirty = dirty;
  const badge = $('#settings-dirty');
  if (badge) badge.classList.toggle('hidden', !dirty);
  if (dirty) {
    const saved = $('#settings-saved');
    if (saved) saved.textContent = '';
  }
}

export function isSettingsDirty() {
  return !!state.settingsDirty;
}

export function resetSettingsDirty() {
  state.settingsInitial = null;
  setDirtyState(false);
}

let previewSeq = 0;

async function refreshPreview() {
  const out = $('#schedule-preview');
  if (!out) return;
  const time = $('#set-schedule').value.trim();
  const jitterRaw = $('#set-jitter').value.trim();
  const tz = $('#set-timezone').value.trim();
  const jitter = Number(jitterRaw);
  if (
    !time ||
    jitterRaw === '' ||
    !Number.isInteger(jitter) ||
    jitter < 0 ||
    jitter > 60 ||
    !tz
  ) {
    previewSeq += 1;
    out.textContent = '按当前设置，下次实际触发：填写完整的签到时间、波动与时区后预览';
    out.classList.remove('preview-error');
    return;
  }
  const mySeq = ++previewSeq;
  out.textContent = '正在计算下次实际触发时间…';
  out.classList.remove('preview-error');
  try {
    const params = new URLSearchParams({
      schedule_time: time,
      jitter_minutes: String(jitter),
      timezone: tz,
    });
    const res = await api('/schedule/preview?' + params.toString());
    if (mySeq !== previewSeq) return;
    const detail =
      res.jitter_minutes > 0
        ? `每天 ${res.time} · 随机 ±${res.jitter_minutes} 分钟`
        : `每天 ${res.time} · 准点触发`;
    out.textContent = `按当前设置，下次实际触发：${fmtNextRun(res.next_run_at)}（${detail} · ${res.timezone}）`;
  } catch (err) {
    if (mySeq !== previewSeq || err.status === 401) return;
    out.textContent = '预览失败：' + err.message;
    out.classList.add('preview-error');
  }
}

export const updateSettingsPreview = debounce(refreshPreview, 250);

export async function loadSettings() {
  state.settingsError = '';
  if (!state.settings) {
    const saved = $('#settings-saved');
    if (saved) saved.textContent = '';
  }
  try {
    const data = await api('/settings');
    state.settings = data;
    state.settingsError = '';
    clearErrorBox('#settings-error');
    fillSettings(data);
  } catch (err) {
    if (err.status === 401) return;
    state.settingsError = err.message;
    showErrorBox('#settings-error', '加载设置失败：' + err.message, 'settings');
  }
}

export function fillSettings(s) {
  $('#set-gateway-url').value = s.gateway_url || '';
  $('#set-gateway-key').value = '';
  $('#set-gateway-key').placeholder = s.gateway_api_key_set
    ? '已保存 API Key；留空保持不变'
    : '未设置 API Key（可留空）';
  $('#gateway-key-state').textContent = s.gateway_api_key_set
    ? '当前已保存 API Key（不会回显）'
    : '当前未保存 API Key';
  $('#set-gateway-clear').checked = false;
  $('#set-schedule').value = s.schedule_time || '08:30';
  $('#set-jitter').value =
    s.schedule_jitter_minutes != null ? s.schedule_jitter_minutes : 10;
  $('#set-timezone').value = s.timezone || 'Asia/Shanghai';
  $('#set-catchup').checked = !!s.catch_up;
  $('#set-attempts').value = s.max_attempts != null ? s.max_attempts : 3;
  $('#set-delay').value = s.retry_delay_sec != null ? s.retry_delay_sec : 10;
  $('#set-timeout').value = s.gateway_timeout != null ? s.gateway_timeout : 120;
  const testResult = $('#gateway-test-result');
  if (testResult) {
    testResult.textContent = '';
    testResult.className = 'muted small';
  }
  state.settingsInitial = serializeSettingsForm();
  setDirtyState(false);
  const out = $('#schedule-preview');
  if (out) out.classList.remove('preview-error');
  refreshPreview();
}

export function onSettingsInput() {
  if (state.settingsInitial == null) return;
  const dirty = serializeSettingsForm() !== state.settingsInitial;
  setDirtyState(dirty);
  updateSettingsPreview();
}

export async function onSettingsSubmit(ev) {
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
    state.settingsError = '';
    clearErrorBox('#settings-error');
    fillSettings(saved);
    $('#settings-saved').textContent =
      '已保存 ' +
      new Date().toLocaleTimeString('zh-CN', { hour12: false });
    toast('设置已保存', 'success');
  } catch (err) {
    toast('保存失败：' + err.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = original;
  }
}

export async function onGatewayTest() {
  const btn = $('#gateway-test');
  const out = $('#gateway-test-result');
  btn.disabled = true;
  out.textContent = '测试中…';
  out.className = 'muted small';
  try {
    const res = await api('/gateway/test', { method: 'POST' });
    const latency =
      res.latency_ms != null && !String(res.message || '').includes('ms')
        ? `（${res.latency_ms} ms）`
        : '';
    out.textContent = (res.message || (res.ok ? '连接成功' : '连接失败')) + latency;
    out.className = res.ok ? 'small ok-text' : 'small err-text';
  } catch (err) {
    out.textContent = err.message;
    out.className = 'small err-text';
  } finally {
    btn.disabled = false;
  }
}

export function resetSettingsState() {
  state.settings = null;
  state.settingsInitial = null;
  state.settingsDirty = false;
  state.settingsError = '';
  const badge = $('#settings-dirty');
  if (badge) badge.classList.add('hidden');
  const saved = $('#settings-saved');
  if (saved) saved.textContent = '';
  clearErrorBox('#settings-error');
}