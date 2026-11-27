self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));
self.addEventListener('push', (e) => {
  let d = {};
  try { d = e.data.json(); } catch { d = { title: 'Centrum Dowodzenia', body: e.data ? e.data.text() : '' }; }
  e.waitUntil(self.registration.showNotification(d.title || 'Centrum Dowodzenia', { body: d.body || '', icon: '/icon-192.png', badge: '/icon-192.png', data: { url: d.url || '/' } }));
});
// Click: bring an open panel window to the front and make it reload at the card the notification is about;
// with no window open, open one (inside the manifest scope, so an installed app opens rather than a browser tab).
self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || '/', self.location.origin).href;
  e.waitUntil((async () => {
    const cs = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const c = cs.find((x) => x.url.startsWith(self.location.origin));
    if (c) {
      try { await c.focus(); } catch { /* some browsers refuse; the reload below still happens */ }
      c.postMessage({ type: 'open', url });
      return;
    }
    await self.clients.openWindow(url);
  })());
});
