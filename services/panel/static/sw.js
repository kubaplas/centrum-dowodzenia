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
    const cs = (await self.clients.matchAll({ type: 'window', includeUncontrolled: true }))
      .filter((x) => x.url.startsWith(self.location.origin));
    cs.sort((a, b) => (b.visibilityState === 'visible') - (a.visibilityState === 'visible'));
    for (const c of cs) {
      try {
        const f = await c.focus();
        if (f) { f.postMessage({ type: 'open', url }); return; }
      } catch { /* Firefox on Android often refuses focus(); try the next window, then open a new one */ }
    }
    try { await self.clients.openWindow(url); } catch (err) { console.warn('openWindow failed', err); }
  })());
});
