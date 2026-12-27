(() => {
  'use strict'
  if (window.Assistant?.version === 1) return
  const page = new URL('index.html', document.currentScript.src)
  const uid = () => crypto.randomUUID()
  let active
  function mount(opts = {}) {
    if (active) return active
    const endpoint = new URL(opts.endpoint || '/api/assistant/chat', location.href)
    if (endpoint.origin !== location.origin) throw Error('Use a same-origin host route')
    const title = String(opts.title || 'Trợ lý').slice(0, 60)
    const color = /^#[a-f0-9]{6}$/i.test(opts.color) ? opts.color : '#116554'
    const side = opts.position === 'bottom-left' ? 'left' : 'right'
    const storageKey = 'assistant:v1:' + endpoint.pathname
    let session
    try {
      session = sessionStorage.getItem(storageKey) || uid()
      sessionStorage.setItem(storageKey, session)
    } catch { session = uid() }
    let frame, focus, pending, destroyed = false, opened = false
    const mobile = matchMedia('(max-width: 600px)')
    const launcher = document.createElement('button')
    launcher.type = 'button'
    launcher.title = title
    launcher.setAttribute('aria-label', 'Mở ' + title)
    launcher.setAttribute('aria-expanded', 'false')
    launcher.style.cssText = `all:initial;box-sizing:border-box;position:fixed;${side}:22px;bottom:calc(22px + env(safe-area-inset-bottom));border-radius:50%;background:${color};color:white;cursor:pointer;width:58px;height:58px;display:grid;place-items:center;z-index:2147483645;box-shadow:0 6px 20px #102d2840`
    launcher.innerHTML = '<svg width="29" height="29" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 0 1-9 9 10 10 0 0 1-4-.9L3 21l1-5A9 9 0 1 1 21 12Z"/><path d="M8 10h8m-8 4h5"/></svg>'
    if (opts.icon) {
      const icon = new URL(opts.icon, location.href)
      if (icon.origin === location.origin) {
        const img = new Image(30,30)
        img.src = icon.href
        img.alt = ''
        launcher.replaceChildren(img)
      }
    }
    if (opts.launcher !== false) document.body.append(launcher)
    const send = data => frame?.contentWindow.postMessage({channel:'assistant:1', ...data}, page.origin)
    function resize() {
      if (!frame) return
      const vv = window.visualViewport
      const height = vv?.height || innerHeight
      const width = vv?.width || innerWidth
      const gap = mobile.matches ? 0 : 20
      const h = mobile.matches ? height : Math.min(700, height - gap * 2)
      const w = mobile.matches ? width : Math.min(424, width - gap * 2)
      Object.assign(frame.style, {width:w+'px',height:h+'px',left:((vv?.offsetLeft || 0) +
        (side === 'left' ? gap : width - w - gap))+'px',top:((vv?.offsetTop || 0)+height-h-gap)+'px',
        borderRadius:mobile.matches?'0':'22px'})
    }
    function open() {
      if (destroyed || opened) return
      focus = document.activeElement
      opened = true
      if (!frame) {
        frame = document.createElement('iframe')
        frame.title = title
        frame.style.cssText = 'position:fixed;border:none;z-index:2147483646;background:white;box-shadow:0 16px 64px #0b292836,0 0 0 1px #102c2414;color-scheme:light'
        frame.src = page.href + '#origin=' + encodeURIComponent(location.origin)
        document.body.append(frame)
      }
      frame.style.display = 'block'
      launcher.style.display = 'none'
      launcher.setAttribute('aria-expanded', 'true')
      resize()
      frame.focus()
      send({type:'focus'})
    }
    function close() {
      if (!opened) return
      opened = false
      frame.style.display = 'none'
      launcher.style.display = 'grid'
      launcher.setAttribute('aria-expanded','false')
      if (focus?.isConnected) focus.focus()
    }
    async function transport(data) {
      const job = {id:data.request_id, controller:new AbortController()}
      pending = job
      const emit = (type, payload = {}) => {
        if (pending === job && !destroyed) send({request_id:job.id,type,payload})
      }
      try {
        const history = data.type === 'history'
        const body = history ? {history:true} : {message:data.message, stream:opts.stream !== false}
        const csrf = typeof opts.csrf === 'function' ? opts.csrf() : opts.csrf
        const response = await fetch(endpoint, {method:'POST',credentials:'same-origin',redirect:'error',
          signal:job.controller.signal, headers:{'Content-Type':'application/json',...(csrf?{'X-CSRF-Token':csrf}:{})},
          body:JSON.stringify({...body,session_id:session})})
        if (!response.ok) {
          const denied = [401,403].includes(response.status)
          emit('error',{denied,message:denied?'Bạn cần đăng nhập lại hoặc kiểm tra quyền.':'Chưa thể kết nối. Hãy thử lại.'})
          return
        }
        if (history) return emit('history',await response.json())
        if (!response.headers.get('content-type')?.includes('text/event-stream')) {
          const value = await response.json()
          emit('start',{context:value.context})
          emit('delta',{text:value.answer})
          if (value.table) emit('table',value.table)
          return emit('done')
        }
        const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
        let buffer = ''
        for (;;) {
          const chunk = await reader.read()
          if (chunk.done) throw Error('Incomplete response')
          buffer = (buffer + chunk.value).replace(/\r\n/g,'\n')
          let idx
          while ((idx = buffer.indexOf('\n\n')) >= 0) {
            const lines = buffer.slice(0,idx).split('\n')
            buffer = buffer.slice(idx+2)
            const type = lines.find(x=>x.startsWith('event:'))?.slice(6).trim()
            if (!['start','delta','table','done','error'].includes(type)) continue
            emit(type, JSON.parse(lines.filter(x=>x.startsWith('data:')).map(x=>x.slice(5)).join('\n')))
            if (type === 'done' || type === 'error') { await reader.cancel(); return }
          }
        }
      } catch { emit('error',{message:'Kết nối bị gián đoạn. Bạn có thể thử lại.'}) }
      finally { if (pending === job) pending = null }
    }
    function receive(event) {
      const data = event.data
      if (!frame || event.source !== frame.contentWindow || event.origin !== page.origin ||
          data?.channel !== 'assistant:1' || destroyed) return
      if (data.type === 'ready') {
        send({type:'init',title,color,suggestions:opts.suggestions || []})
        return
      }
      if (data.type === 'close') return close()
      if (typeof data.request_id !== 'string' || data.request_id.length > 96) return
      if (data.type === 'cancel' && pending?.id === data.request_id) {
        pending.controller.abort()
        pending = null
      } else if (!pending && (data.type === 'history' || (data.type === 'send' &&
          typeof data.message === 'string' && data.message.trim() && data.message.length <= 4000))) {
        transport(data)
      }
    }
    const escape = e => { if (e.key === 'Escape') close() }
    const listeners = [[window,'message',receive],[window,'resize',resize],[window,'keydown',escape],
      [window.visualViewport,'scroll',resize],[window.visualViewport,'resize',resize],[launcher,'click',open]]
    listeners.forEach(([el,name,fn])=>el?.addEventListener(name,fn))
    function destroy() {
      if (destroyed) return
      destroyed = true
      pending?.controller.abort()
      listeners.forEach(([el,name,fn])=>el?.removeEventListener(name,fn))
      frame?.remove()
      frame = null
      launcher.remove()
      try { sessionStorage.removeItem(storageKey) } catch {}
      active = null
    }
    return active = {open,close,destroy}
  }
  window.Assistant = {version:1,mount}
})()
