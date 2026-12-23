// Only alerts: no fetch handler and no cache, so the app always loads fresh from the server.
self.addEventListener("push", (event) => {
  let body = event.data ? event.data.text() : "";
  try { body = JSON.parse(body).body || ""; } catch { /* Plain words. */ }
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((windows) => {
    if (windows.some((open) => open.focused)) return undefined;
    return self.registration.showNotification("wegotchu", { body, icon: "/icons/logo-dark-512.png" });
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((windows) => {
    const open = windows.find((each) => new URL(each.url).pathname.startsWith("/app"));
    return open ? open.focus() : self.clients.openWindow("/app");
  }));
});
