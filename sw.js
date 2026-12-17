// Service worker voor de AI Nieuws-webapp.
// - App-schil (HTML, iconen) wordt bewaard, zodat de app ook zonder netwerk opent.
// - index.html, episodes.json en status.json: eerst netwerk (altijd vers), anders de bewaarde versie.
// - mp3's: gedownloade afleveringen (cache 'ainieuws-audio', gevuld door index.html) spelen we
//   uit de cache af, inclusief range-requests. De rest streamt de browser gewoon zelf.
const VERSION = 'ainieuws-v3';
const AUDIO_CACHE = 'ainieuws-audio';
const SHELL = [
  './',
  'index.html',
  'manifest.webmanifest',
  'icons/icon-180.png',
  'icons/icon-192.png',
  'icons/icon-512.png',
  'icons/cover-512.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== VERSION && k !== AUDIO_CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  // Alleen mp3's die de app als gedownload markeert (?offline) lopen via de SW; de rest
  // streamt de browser rechtstreeks, zoals voorheen.
  if (url.pathname.endsWith('.mp3')) {
    if (url.searchParams.has('offline')) event.respondWith(fromAudioCache(req, url));
    return;
  }
  if (url.pathname.endsWith('.xml')) return;

  const networkFirst = req.mode === 'navigate' || url.pathname.endsWith('/') ||
    url.pathname.endsWith('index.html') || url.pathname.endsWith('episodes.json') || url.pathname.endsWith('status.json');

  if (networkFirst) {
    const file = url.pathname.split('/').pop();
    const cacheKey = file === 'episodes.json' || file === 'status.json' ? file : 'index.html';
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(VERSION).then((c) => c.put(cacheKey, copy));
          }
          return res;
        })
        .catch(() => caches.match(cacheKey).then((r) => r || caches.match('./')))
    );
    return;
  }

  event.respondWith(caches.match(req).then((hit) => hit || fetch(req)));
});

// Speel een gedownloade mp3 uit de cache af; zonder download gewoon via het netwerk.
async function fromAudioCache(req, url) {
  const cache = await caches.open(AUDIO_CACHE);
  const hit = await cache.match(url.origin + url.pathname);
  if (!hit) return fetch(url.origin + url.pathname, { headers: req.headers });
  const range = req.headers.get('range');
  if (!range) return hit;
  const blob = await hit.blob();
  const size = blob.size;
  const m = /bytes=(\d*)-(\d*)/.exec(range);
  let start = m && m[1] ? Number(m[1]) : NaN, end = m && m[2] ? Number(m[2]) : size - 1;
  if (Number.isNaN(start)) { start = Math.max(0, size - end); end = size - 1; } // bytes=-N
  end = Math.min(end, size - 1);
  if (start >= size || start > end) {
    return new Response(null, { status: 416, headers: { 'Content-Range': `bytes */${size}` } });
  }
  return new Response(blob.slice(start, end + 1), {
    status: 206,
    headers: {
      'Content-Type': 'audio/mpeg',
      'Content-Length': String(end - start + 1),
      'Content-Range': `bytes ${start}-${end}/${size}`,
      'Accept-Ranges': 'bytes',
    },
  });
}
