'use strict'

const byId = id => document.getElementById(id)
const message = byId('message')
const choices = byId('scenarios')
const suggestions = byId('suggestions')
const output = byId('output')
const stats = byId('stats')
const run = byId('run')
let csrf, scenario, sessionId

function element(tag, text) {
  const el = document.createElement(tag)
  el.textContent = text
  return el
}

function action(label, handle) {
  const button = element('button', label)
  button.type = 'button'
  button.addEventListener('click', handle)
  return button
}

async function request(url, options) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 25000)
  try {
    const response = await fetch(url, { ...options, cache: 'no-store', signal: controller.signal })
    const data = await response.json().catch(() => null)
    if ([401, 403].includes(response.status)) throw new Error('Phiên thử đã hết hạn. Hãy tải lại trang.')
    if (!response.ok || !data) {
      throw new Error(typeof data?.detail === 'string' ? data.detail : 'Máy chủ chưa trả được kết quả. Hãy thử lại.')
    }
    return data
  } finally {
    clearTimeout(timer)
  }
}

function showError(error) {
  output.className = 'error'
  if (error.name === 'AbortError') output.textContent = 'Máy chủ phản hồi quá lâu. Hãy thử lại.'
  else if (error instanceof TypeError) output.textContent = 'Không nhận được dữ liệu hợp lệ từ máy chủ.'
  else output.textContent = error.message
}

// The SDK returns text cells. Keep missing values and identifiers such as 06A intact.
function resultTable({ columns, rows }) {
  const scroll = document.createElement('div')
  scroll.className = 'grid'
  scroll.tabIndex = 0
  scroll.setAttribute('role', 'region')
  scroll.setAttribute('aria-label', 'Bảng dữ liệu')
  const table = document.createElement('table')
  const header = table.createTHead().insertRow()
  const body = table.createTBody()
  const numeric = columns.map((label, index) => {
    const values = rows.map(row => row[index]).filter(v => v != null && v !== '' && v !== '—')
    return !/^(mã|id|lớp|năm)\b/iu.test(label) && values.length > 0 &&
      values.every(v => /^-?(0|[1-9]\d*)(\.\d+)?$/.test(v))
  })
  columns.forEach((label, i) => {
    const th = element('th', label)
    th.scope = 'col'
    if (numeric[i]) th.className = 'number'
    header.append(th)
  })
  const format = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 20 })
  for (const row of rows) {
    const tr = body.insertRow()
    columns.forEach((_, i) => {
      const td = tr.insertCell()
      const value = row[i] ?? '—'
      if (numeric[i]) td.className = 'number'
      td.textContent = numeric[i] && value !== '' && value !== '—' ? format.format(value) : value
    })
  }
  scroll.append(table)
  return scroll
}
function busy(value) {
  output.setAttribute('aria-busy', String(value))
  for (const control of byId('ask').elements) control.disabled = value
  run.disabled = value || !message.value.trim()
}

async function submit(question) {
  if (!question || !scenario || message.disabled) return
  message.value = question
  for (const button of suggestions.children) button.classList.toggle('selected', button.textContent === question)
  busy(true)
  stats.textContent = ''
  output.className = ''
  output.textContent = 'Đang truy vấn…'
  const start = performance.now()
  try {
    const data = await request('/api/assistant/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: JSON.stringify({ scenario: scenario.id, session_id: sessionId, message: question, stream: false })
    })
    const time = Math.round(performance.now() - start) + ' ms'
    output.textContent = data.answer
    if (data.table) output.append(resultTable(data.table))
    stats.textContent = data.table ? `${data.table.rows.length} dòng · ${time}` : time
  } catch (error) {
    showError(error)
  } finally {
    busy(false)
  }
}

function choose(item) {
  if (scenario === item) return
  scenario = item
  sessionId = crypto.randomUUID()
  for (const button of choices.children) button.setAttribute('aria-pressed', String(button.value === item.id))
  byId('description').textContent = item.description
  byId('sources').replaceChildren(...item.sources.map(source => element('li', source)))
  suggestions.replaceChildren(...item.questions.map(q => action(q, () => submit(q))))
  message.disabled = false
  submit(item.questions[0])
}

async function load() {
  output.textContent = 'Đang tải bộ dữ liệu…'
  try {
    const data = await request('/api/demo')
    csrf = data.csrf
    for (const item of data.scenarios) {
      const button = action(item.title, () => choose(item))
      button.value = item.id
      choices.append(button)
    }
    choose(data.scenarios[0])
  } catch (error) {
    showError(error)
    output.append(document.createElement('br'), action('Tải lại trang', () => location.reload()))
  }
}

byId('ask').addEventListener('submit', event => {
  event.preventDefault()
  submit(message.value.trim())
})
message.addEventListener('input', () => {
  run.disabled = !message.value.trim()
  for (const button of suggestions.children) button.classList.remove('selected')
})
message.addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    byId('ask').requestSubmit()
  }
})
load()
