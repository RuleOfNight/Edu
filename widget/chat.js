(() => {
  'use strict'
  const $ = id => document.getElementById(id)
  const params = new URLSearchParams(location.hash.slice(1))
  const native = window.parent === window && params.get('native') === '1'
  const origin = params.get('origin')
  const input = $('input')
  const main = document.querySelector('main')
  let pending, reply, question, context, initialized = false
  function post(data) {
    const value = {channel:'assistant:1',...data}
    if (!native) {
      if (origin && window.parent !== window) parent.postMessage(value,origin)
    } else if (window.webkit?.messageHandlers?.assistant) {
      window.webkit.messageHandlers.assistant.postMessage(value)
    } else {
      window.assistant?.postMessage(JSON.stringify(value))
    }
  }
  function node(tag, text, cls, owner) {
    const el = document.createElement(tag)
    if (cls) el.className = cls
    if (text) el.textContent = text
    owner.append(el)
    return el
  }
  const bubble = (msg, user = false) => node('div',msg,'msg'+(user?' user':''),$('log'))
  function table(owner, result) {
    const scroll = node('div','','scroll',owner)
    scroll.tabIndex = 0
    const grid = node('table','','',scroll)
    const head = node('tr','','',node('thead','','',grid))
    for (const label of result.columns) node('th',label,'',head)
    const tbody = node('tbody','','',grid)
    for (const row of result.rows) {
      const tr = node('tr','','',tbody)
      for (const value of row) node('td',String(value ?? ''),'',tr)
    }
  }
  function scrollDown() { main.scrollTop = main.scrollHeight }
  function controls() {
    input.disabled = !initialized || pending?.type === 'history'
    $('send').disabled = !input.value.trim() || !!pending
    $('send').hidden = pending?.type === 'send'
    $('stop').hidden = !$('send').hidden
    $('status').textContent = pending ? 'Đang xử lý…' : 'Sẵn sàng'
    input.style.height = 'auto'
    input.style.height = Math.min(110,input.scrollHeight) + 'px'
  }
  function request(type,message) {
    if (pending) return
    pending = {type,request_id:crypto.randomUUID(),message}
    controls()
    post(pending)
  }
  function submit(text) {
    if (pending || !text.trim()) return
    question = text.trim()
    $('intro').hidden = true
    bubble(question,true)
    reply = bubble('Đang xử lý…')
    input.value = ''
    request('send',question)
    scrollDown()
  }
  function finish(error) {
    const old = pending
    pending = null
    controls()
    if (error) {
      const el = reply || bubble('')
      el.classList.add('error')
      if (!el.dataset.started) el.textContent = ''
      node('div',error,'',el)
      const again = node('button','Thử lại','retry',el)
      again.onclick = () => {
        if (pending) return
        el.remove()
        if (old.type === 'history') request('history')
        else { reply = bubble('Đang xử lý…'); request('send',old.message) }
      }
    }
    reply = null
    scrollDown()
  }
  function receive(data) {
    if (data?.channel !== 'assistant:1') return
    if (data.type === 'focus') { input.focus(); controls(); scrollDown(); return }
    if (data.type === 'init' && !initialized) {
      initialized = true
      if (data.title) $('title').textContent = data.title
      if (/^#[a-f0-9]{6}$/i.test(data.color)) document.documentElement.style.setProperty('--accent',data.color)
      for (const text of (data.suggestions || []).slice(0,5)) {
        node('button',text,'',$('choices')).onclick = () => submit(text)
      }
      request('history')
      return
    }
    if (!pending || data.request_id !== pending.request_id) return
    const payload = data.payload || {}
    if (data.type === 'start' || data.type === 'history') {
      if (context && context !== payload.context) {
        $('log').replaceChildren()
        if (pending.type === 'send') {
          bubble(pending.message,true)
          reply = bubble('Đang xử lý…')
        }
      }
      context = payload.context
    }
    if (data.type === 'history') {
      for (const turn of payload.turns) {
        bubble(turn.message,true)
        const el = bubble(turn.answer)
        if (turn.table) table(el,turn.table)
      }
      $('intro').hidden = !!payload.turns.length
      finish()
      if (matchMedia('(pointer:fine)').matches) input.focus()
    } else if (data.type === 'error') {
      if (payload.denied) {
        $('log').replaceChildren()
        reply = null
        question = null
        pending = null
        initialized = false
        controls()
        $('status').textContent = 'Chưa xác nhận quyền'
        bubble(payload.message)
        return
      }
      finish(payload.message || 'Không thể hoàn tất.')
    } else if (data.type === 'delta') {
      if (!reply.dataset.started) reply.textContent = ''
      reply.dataset.started = '1'
      reply.append(document.createTextNode(payload.text))
      scrollDown()
    } else if (data.type === 'table') {
      table(reply,payload)
      scrollDown()
    } else if (data.type === 'done') finish()
  }
  if (native) window.assistantReceive = receive
  else addEventListener('message', event => {
    if (parent !== window && event.source === parent && event.origin === origin) receive(event.data)
  })
  const close = () => post({type:'close'})
  $('close').onclick = close
  $('stop').onclick = () => {
    post({type:'cancel',request_id:pending.request_id})
    finish('Đã dừng nhận câu trả lời.')
  }
  document.querySelector('form').onsubmit = e => { e.preventDefault(); submit(input.value) }
  input.oninput = controls
  addEventListener('keydown',e => {
    if (e.key === 'Escape') close()
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.target === input) {
      e.preventDefault()
      submit(input.value)
    }
  })
  if (native) {
    window.visualViewport?.addEventListener('resize',() => {
      document.body.style.height = visualViewport.height + 'px'
      scrollDown()
    })
  }
  post({type:'ready'})
})()
