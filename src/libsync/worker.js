// Only the data-free application shell is eligible for offline use.
const cacheName='libsync-shell-1';
self.addEventListener('install',event=>event.waitUntil((async()=>{
  const response=await fetch('/',{cache:'no-store'});
  if(response.ok && response.headers.has('X-Libsync-Release')){
    await (await caches.open(cacheName)).put('/',response);
  }
  await self.skipWaiting();
})()));
self.addEventListener('activate',event=>event.waitUntil(self.clients.claim()));
self.addEventListener('fetch',event=>{
  const req=event.request;
  if(req.method!=='GET'||req.mode!=='navigate'||req.url!==self.location.origin+'/')return;
  const network=fetch(req,{cache:'no-store'}).then(async response=>{
    if(response.ok && response.headers.has('X-Libsync-Release')){
      const copy=response.clone();
      try {await (await caches.open(cacheName)).put('/',copy);} catch {}
    }
    return response;
  });
  event.waitUntil(network.catch(()=>{}));
  event.respondWith((async()=>{
    const saved=await caches.match('/',{cacheName});
    if(!saved)return network;
    return Promise.race([network.catch(()=>saved),new Promise(resolve=>setTimeout(()=>resolve(saved),1800))]);
  })());
});
