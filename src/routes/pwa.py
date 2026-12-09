"""pwa — routes PWA (manifest, service worker). Extrait de src/app.py (étape 1, refactor P3b). Code déplacé à l'identique ( decorators @app.get -> @router.get )."""
from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse

from src.config import VERSION

router = APIRouter()


@router.get("/manifest.webmanifest")
async def manifest_pwa():
    return JSONResponse(
        {
            "name": "Patrimony — Data Sovereignty",
            "short_name": "Patrimony",
            "description": "Self-hosted wealth dashboard — your data stays on your network.",
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "background_color": "#0d1117",
            "theme_color": "#0d1117",
            "lang": "fr",
            "icons": [
                {"src": "/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
                {"src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
                {"src": "/icons/maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
            ],
        }
    )


@router.get("/sw.js")
async def sw_js():
    """Service worker — nom de cache versionné par VERSION (invalidation au déploiement)."""
    return Response(
        SW_TEMPLATE.replace("__CACHE__", f"patrimony-{VERSION}").replace("__VERSION__", VERSION),
        media_type="text/javascript",
    )


SW_TEMPLATE = """'use strict';
const CACHE = '__CACHE__';
const PRECACHE = ['/', '/index.html', '/manifest.webmanifest', '/logo.png', '/logo-mark.png',
  '/favicon.png', '/icons/icon-192.png', '/icons/icon-512.png', '/icons/maskable-512.png'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(PRECACHE)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET' || !req.url.startsWith(self.location.origin)) return;
  const u = new URL(req.url);
  // API : jamais en cache (fraîcheur + données personnelles au repos)
  if (u.pathname.startsWith('/api/')) return;
  // Navigation : réseau d'abord, repli sur le shell cache (hors ligne)
  if (req.mode === 'navigate') {
    e.respondWith(fetch(req).then(r => {
      const cp = r.clone();
      caches.open(CACHE).then(c => c.put('/', cp));
      return r;
    }).catch(() => caches.match('/')));
    return;
  }
  // Statique : cache d'abord, rafraîchi en arrière-plan
  e.respondWith(caches.match(req).then(hit => {
    const upd = fetch(req).then(r => {
      if (r.ok) caches.open(CACHE).then(c => c.put(req, r.clone()));
      return r;
    }).catch(() => hit);
    return hit || upd;
  }));
});
"""

