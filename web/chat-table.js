"use strict";
/* One result table: row numbers, ten rows a page, and bars for scores out of ten. */
window.createChatTable = ({ title, columns, rows, count, engine, open }, { el, icon }) => {
  const pageSize = 10;
  let page = 0;
  const numbered = rows.length > 1;
  const box = el("details", "chatTable" + (columns.length > 2 ? " wide" : "") + (columns.length > 4 ? " dense" : ""));
  box.open = open;
  const summary = el("summary");
  summary.append(icon("table-2"), el("span", "tableTitle", title));
  if (count > 1) summary.append(el("span", "rowCount", `${count} dòng`));
  summary.append(el("span", "rowCount debugOnly", engine), icon("chevron-down"));

  const scroll = el("div", "tableScroll");
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", title);
  const table = el("table");
  const head = el("tr");
  if (numbered) head.append(el("th", "ordinal", "STT"));
  for (const column of columns) {
    const cell = el("th", column.numeric ? "numeric" : "", column.name);
    cell.scope = "col";
    head.append(cell);
  }
  const thead = el("thead");
  thead.append(head);
  const body = el("tbody");
  table.append(thead, body);
  scroll.append(table);

  function cellNode(cell, numeric) {
    const node = el("td", numeric ? "numeric" : "");
    if (cell.percent == null) {
      node.textContent = cell.text;
      return node;
    }
    const value = el("span", "scoreValue" + (cell.low ? " low" : ""));
    const meter = el("span", "meter");
    meter.setAttribute("aria-hidden", "true");
    const bar = el("span");
    bar.style.width = cell.percent + "%";
    meter.append(bar);
    value.append(meter, el("span", "", cell.text));
    node.append(value);
    return node;
  }

  const pages = el("div", "tablePages");
  const range = el("span");
  range.setAttribute("aria-live", "polite");
  const position = el("span");
  function turn(name, label, step) {
    const button = el("button");
    button.setAttribute("aria-label", label);
    button.append(icon(name));
    button.addEventListener("click", () => { page += step; draw(); });
    return button;
  }
  const previous = turn("chevron-left", "Trang trước", -1);
  const next = turn("chevron-right", "Trang sau", 1);
  pages.append(range, previous, position, next);

  function draw() {
    const start = page * pageSize;
    const end = Math.min(rows.length, start + pageSize);
    body.replaceChildren(...rows.slice(start, end).map((row, i) => {
      const line = el("tr");
      if (numbered) line.append(el("td", "ordinal", String(start + i + 1)));
      row.forEach((cell, j) => line.append(cellNode(cell, columns[j].numeric)));
      return line;
    }));
    range.textContent = `Dòng ${start + 1}–${end} / ${rows.length}`;
    position.textContent = `${page + 1} / ${Math.ceil(rows.length / pageSize)}`;
    previous.disabled = !page;
    next.disabled = end === rows.length;
  }
  draw();
  box.append(summary, scroll);
  if (rows.length > pageSize) box.append(pages);
  return box;
};
