export async function offlineShellReady() {
  if (!("serviceWorker" in navigator)) return false;
  return Boolean((await navigator.serviceWorker.getRegistration("/site"))?.active);
}

export async function saveOfflineShell() {
  if (!import.meta.env.PROD || !("serviceWorker" in navigator)) {
    throw new Error("Offline app caching requires the production web build over a secure origin");
  }

  const registration = await navigator.serviceWorker.register("/site-sw.js");
  const worker = registration.installing ?? registration.waiting;
  if (registration.active) return;
  if (!worker) throw new Error("The offline worker was not installed");

  await new Promise<void>((resolve, reject) => {
    const check = () => {
      if (worker.state === "activated") resolve();
      else if (worker.state === "redundant") reject(new Error("The offline app cache could not be saved"));
      else return;
      worker.removeEventListener("statechange", check);
    };
    worker.addEventListener("statechange", check);
    check();
  });
}
