'use strict'

const byId = id => document.getElementById(id)
const sql = byId('sql')
const file = byId('file')
const dialect = byId('dialect')
const search = byId('search')
const statusLine = byId('status')
const maxBytes = 512 * 1024
const systems = Object.fromEntries([...dialect.options].map(option => [option.value, option.textContent]))
let tables = []
let selected

function element(tag, text) {
  const node = document.createElement(tag)
  node.textContent = text
  return node
}

function action(label, handle) {
  const button = element('button', label)
  button.type = 'button'
  button.addEventListener('click', handle)
  return button
}

function tableName(table) {
  return [table.schema_name, table.name].filter(Boolean).join('.')
}

function relation(key) {
  const line = document.createElement('div')
  const matches = tables.filter(t => t.name === key.table && (!key.schema_name || t.schema_name === key.schema_name))
  const parent = matches.length === 1 ? matches[0] : null
  const label = tableName(parent || { schema_name: key.schema_name, name: key.table })
  const refs = key.references.length ? key.references : parent?.primary_key
  const reference = refs?.length ? ` (${refs.join(', ')})` : ''
  line.append(key.columns.join(', ') + ' → ')
  if (parent) {
    line.append(action(label + reference, () => {
      search.value = ''
      selectTable(parent)
      byId('tables').querySelector('[aria-pressed=true]').scrollIntoView({ block: 'nearest' })
      byId('name').focus()
    }))
  } else {
    const reason = matches.length ? 'trùng tên ở nhiều schema' : 'thiếu bảng đích trong DDL'
    line.append(`${label}${reference} (${reason})`)
  }
  return line
}

function selectTable(table, navigate = false) {
  selected = table
  listTables()
  byId('name').textContent = tableName(table)
  byId('size').textContent = `${table.columns.length} cột · ${table.foreign_keys.length} khóa ngoại`
  const keys = byId('keys')
  keys.replaceChildren()
  function keyRow(title, values) {
    const value = document.createElement('dd')
    value.append(...(values.length ? values : ['Không khai báo']))
    keys.append(element('dt', title), value)
  }
  keyRow('Khóa chính', [table.primary_key.join(', ')].filter(Boolean))
  keyRow('Duy nhất', table.unique_keys.map(columns => element('div', columns.join(', '))))
  keyRow('Khóa ngoại', table.foreign_keys.map(relation))
  byId('columns').replaceChildren(...table.columns.map(column => {
    const row = document.createElement('tr')
    row.append(element('td', column.name), element('td', column.type), element('td', column.nullable ? 'Có' : 'Không'))
    return row
  }))
  document.querySelector('.grid').scrollTo(0, 0)
  if (navigate) byId('name').focus()
}

function listTables() {
  const query = search.value.trim().toLowerCase()
  const matches = tables.filter(table => tableName(table).toLowerCase().includes(query)
    || table.columns.some(column => column.name.toLowerCase().includes(query)))
  byId('count').textContent = `${matches.length} / ${tables.length}`
  const list = byId('tables')
  list.replaceChildren(...matches.map(table => {
    const button = action(tableName(table), () => selectTable(table, true))
    button.setAttribute('aria-pressed', table === selected)
    button.append(element('span', `${table.columns.length} cột`))
    return button
  }))
  if (!matches.length) list.append(element('p', 'Không có bảng hoặc cột phù hợp.'))
}

function showCatalog(data, sample) {
  tables = data.tables
  byId('source').textContent = sample ? 'db/postgres_oltp_schema.sql' : file.files[0]?.name || 'DDL đã nhập'
  const system = systems[data.resolved] || (data.dialect === 'generic' ? 'Cấu trúc chung' : 'Chưa xác định hệ')
  const totals = byId('totals')
  totals.replaceChildren(element('strong', system))
  if (tables.length) {
    const count = key => tables.reduce((sum, table) => sum + table[key].length, 0)
    totals.append(element('span', `${tables.length} bảng`), element('span', `${count('columns')} cột`),
      element('span', `${count('foreign_keys')} khóa ngoại`))
    search.value = ''
    byId('tables').scrollTop = 0
    selectTable((sample && tables.find(t => t.name === 'org_schools')) || tables[0])
  }
  byId('browser').hidden = !tables.length
  byId('overview').hidden = false
  byId('clarify').hidden = Boolean(data.resolved)
  byId('reason').textContent = `DDL được xuất từ hệ nào? ${data.reason}`
  byId('choices').replaceChildren(...data.candidates.map(name => action(systems[name], () => {
    dialect.value = name
    byId('editor').requestSubmit()
  })))
}

async function request(url, options) {
  const response = await fetch(url, { ...options, mode: 'same-origin', cache: 'no-store', signal: AbortSignal.timeout(25000) })
  const data = await response.json().catch(() => null)
  if (!response.ok || !data) {
    throw new Error(typeof data?.detail === 'string' ? data.detail : 'Máy chủ chưa trả được kết quả. Hãy thử lại.')
  }
  return data
}

async function run(message, task) {
  statusLine.className = ''
  statusLine.textContent = message
  byId('inputs').disabled = byId('sample').disabled = byId('toggle').disabled = true
  byId('clarify').hidden = true
  try {
    await task()
    statusLine.textContent = ''
  } catch (error) {
    statusLine.className = 'error'
    statusLine.textContent = error.name === 'TimeoutError' ? 'Máy chủ phản hồi quá lâu. Hãy thử lại.'
      : error instanceof TypeError ? 'Không nhận được dữ liệu hợp lệ từ máy chủ cục bộ.' : error.message
  } finally {
    byId('inputs').disabled = byId('sample').disabled = byId('toggle').disabled = false
  }
}

function loadSample() {
  run('Đang đọc schema mẫu…', async () => {
    showCatalog(await request('/api/schema/sample'), true)
    setEditor(false)
  })
}

function setEditor(open) {
  byId('editor').hidden = !open
  byId('toggle').setAttribute('aria-expanded', open)
  byId('toggle').textContent = open ? 'Ẩn ô nhập DDL' : 'Nhập DDL (.sql)'
}

byId('toggle').addEventListener('click', () => setEditor(byId('editor').hidden))
byId('sample').addEventListener('click', loadSample)
search.addEventListener('input', listTables)
sql.addEventListener('input', () => {
  file.value = ''
  byId('clarify').hidden = true
})
file.addEventListener('change', () => {
  const source = file.files[0]
  if (!source) return
  run('Đang đọc tệp…', async () => {
    sql.value = ''
    if (!/\.sql$/i.test(source.name)) throw new Error('Hãy chọn tệp có đuôi .sql.')
    if (source.size > maxBytes) throw new Error('Tệp vượt quá 512 KiB. Hãy rút gọn DDL.')
    try {
      sql.value = new TextDecoder('utf-8', { fatal: true }).decode(await source.arrayBuffer())
    } catch {
      throw new Error('Không đọc được tệp. Hãy lưu DDL dạng UTF-8.')
    }
  })
})
byId('editor').addEventListener('submit', event => {
  event.preventDefault()
  run('Đang phân tích DDL…', async () => {
    byId('browser').hidden = byId('overview').hidden = true
    if (!sql.value.trim()) throw new Error('Hãy nhập DDL chứa CREATE TABLE.')
    const body = JSON.stringify({ sql: sql.value, dialect: dialect.value || undefined })
    if (new TextEncoder().encode(body).length > maxBytes) {
      throw new Error('Yêu cầu vượt quá 512 KiB sau khi đóng gói JSON. Hãy rút gọn DDL.')
    }
    const { csrf } = await request('/api/demo')
    const result = await request('/api/schema/inspect', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf }, body,
    })
    showCatalog(result, false)
  })
})
loadSample()
