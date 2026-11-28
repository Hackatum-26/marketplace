import type { Plugin } from "vite";

// This runs as plain JavaScript after Vite supplies the hashed asset filenames.
function siteWorker(assets: string[]) {
  const worker = globalThis as unknown as {
    addEventListener(type: string, callback: (event: {
      request: Request;
      waitUntil(promise: Promise<unknown>): void;
      respondWith(promise: Promise<Response>): void;
    }) => void): void;
    clients: { claim(): Promise<void> };
  };
  const prefix = "doel-site-shell-";
  const cacheName = prefix + assets.join("|");
  const paths = new Set(assets);

  worker.addEventListener("install", (event) => {
    event.waitUntil(caches.open(cacheName).then((cache) =>
      cache.addAll(assets.map((path) => new Request(path, { cache: "reload" }))),
    ));
  });

  worker.addEventListener("activate", (event) => {
    event.waitUntil((async () => {
      const keys = await caches.keys();
      await Promise.all(keys.filter((key) => key.startsWith(prefix) && key !== cacheName)
        .map((key) => caches.delete(key)));
      await worker.clients.claim();
    })());
  });

  worker.addEventListener("fetch", (event) => {
    const request = event.request;
    const url = new URL(request.url);
    if (request.method !== "GET" || url.origin !== location.origin) return;

    const siteNavigation = request.mode === "navigate" && ["/site", "/site/"].includes(url.pathname);
    const shellAsset = url.pathname !== "/index.html" && paths.has(url.pathname);
    if (!siteNavigation && !shellAsset) return;

    const path = siteNavigation ? "/index.html" : url.pathname;
    event.respondWith((async () => {
      const cache = await caches.open(cacheName);
      return (await cache.match(path)) ?? fetch(request);
    })());
  });
}

export function buildSiteWorker(): Plugin {
  return {
    name: "doel-site-offline-shell",
    apply: "build",
    enforce: "post",
    generateBundle(_options, bundle) {
      const assets = Object.keys(bundle)
        .filter((name) => name.startsWith("assets/") && !name.endsWith(".map"))
        .map((name) => `/${name}`)
        .sort();
      this.emitFile({
        type: "asset",
        fileName: "site-sw.js",
        source: `(${siteWorker.toString()})(${JSON.stringify(["/index.html", ...assets])});\n`,
      });
    },
  };
}
