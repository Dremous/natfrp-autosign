/* natfrp-autosign Service Worker
 * 只提供离线兜底页，不缓存静态资源和 API，避免发版后拿到旧文件。
 */
self.addEventListener('install', () => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener('fetch', (event) => {
  if (event.request.mode !== 'navigate') return;
  event.respondWith(
    fetch(event.request).catch(
      () =>
        new Response(
          '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">' +
            '<title>当前离线</title>' +
            '<body style="font-family:system-ui,sans-serif;padding:32px;background:#0a0f1e;color:#e9effc">' +
            '<h3>当前处于离线状态</h3><p>请检查网络连接后重试。</p></body>',
          { headers: { 'Content-Type': 'text/html; charset=utf-8' } }
        )
    )
  );
});