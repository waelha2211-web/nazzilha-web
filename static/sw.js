"use strict";
/* Service worker آمن ومحافظ:
   - يخزّن هيكل الصفحة الثابت فقط (HTML/CSS/JS/أيقونات/manifest) لفتح سريع وإضافة للشاشة الرئيسية.
   - لا يلمس /api/ أبداً ولا ملفات التحميل: تمرّ مباشرة للشبكة، فلا تُخزَّن روابط أو ملفات عند المستخدم.
   - الشبكة أولاً للصفحات حتى تصل التحديثات فوراً، والكاش احتياطي عند انقطاع الاتصال. */
const CACHE = "nazzilha-shell-v10";
const SHELL = [
  "./",
  "index.html",
  "privacy.html",
  "style.css",
  "app.js",
  "manifest.webmanifest",
  "icons/icon-192.png",
  "icons/icon-512.png",
  "icons/maskable-192.png",
  "icons/maskable-512.png",
  "icons/apple-touch-icon.png",
  "icons/favicon-32.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;      // صور معاينة خارجية: شبكة فقط
  if (url.pathname.includes("/api/")) return;            // API وملفات التحميل: شبكة فقط، بلا كاش
  event.respondWith(
    fetch(req)
      .then((res) => {
        if (res.ok) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(req, copy));
        }
        return res;
      })
      .catch(() => caches.match(req, { ignoreSearch: true }))
  );
});
