// Mizan Smart Business: lets phones install the app on the home screen.
// Online only: nothing is stored on the phone. Without a connection, a short message shows instead of
// the browser's error page.
//
// Speed: a browser stops an idle service worker after about 30 seconds and must start it again before a page
// it handles can even be asked for. With navigation preload the page request goes out at once, while the
// worker starts, so the worker adds no waiting.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil((async () => {
  if (self.registration.navigationPreload) await self.registration.navigationPreload.enable();
  await self.clients.claim();
})()));

const OFFLINE = '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">' +
  '<title>Mizan</title><body style="font-family:sans-serif;text-align:center;padding:3em 1em;color:#1f354c">' +
  '<h2>No connection</h2><p>Mizan needs the internet or the shop Wi-Fi.</p>' +
  '<p>ግንኙነት የለም። ሚዛን ኢንተርኔት ወይም የሱቁን Wi-Fi ይፈልጋል።</p>' +
  '<p><button onclick="location.reload()" style="font-size:1.1em;padding:.5em 1.5em">Try again / እንደገና</button></p>';

self.addEventListener('fetch', e => {
  if (e.request.mode !== 'navigate') return;  // CSS, scripts, pictures: straight to the browser's own cache
  e.respondWith((async () => {
    try {
      return (await e.preloadResponse) || await fetch(e.request);
    } catch (err) {
      return new Response(OFFLINE, {headers: {'Content-Type': 'text/html; charset=utf-8'}});
    }
  })());
});
