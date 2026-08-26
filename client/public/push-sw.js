self.addEventListener('push', event => {
  const data = event.data?.json() || { title: 'UniSync', body: 'Your source is ready.', url: '/' }
  event.waitUntil(self.registration.showNotification(data.title, {
    body: data.body, icon: '/icon.svg', badge: '/icon.svg', data: { url: data.url || '/' },
  }))
})

self.addEventListener('notificationclick', event => {
  event.notification.close()
  event.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(clients => {
    const existing = clients.find(client => 'focus' in client)
    return existing ? existing.focus().then(client => client.navigate(event.notification.data.url)) : self.clients.openWindow(event.notification.data.url)
  }))
})
