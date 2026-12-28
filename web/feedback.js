"use strict";
/* What sits under an answer: where its figures come from, choices, and the wrong-answer report. */
window.createFeedback = ({ $, getPersona, send, toast }) => {
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    if (tag === "button") node.type = "button";
    return node;
  }

  async function call(path, options = {}) {
    const response = await fetch("/api/feedback" + path, {
      mode: "same-origin", credentials: "same-origin", cache: "no-store",
      ...(options.body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(options.body) }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Không thực hiện được. Thử lại sau.");
    return data;
  }

  function when(text) {
    const time = new Date(text);
    return Number.isNaN(time.getTime()) ? "" : time.toLocaleString("vi-VN", { dateStyle: "short", timeStyle: "short" });
  }

  function sourceBox(source) {
    const box = el("div", "answer-source");
    if (!source?.lines?.length) return null;
    const line = el("div");
    line.append(el("strong", "", "Số liệu"), " · " + source.lines.join("; "));
    const updated = source.updated_at && when(source.updated_at);
    if (updated) line.append(` · cập nhật ${updated}`);
    box.append(line);
    if (source.formulas?.length) {
      const details = el("details");
      details.append(el("summary", "", "Cách tính · " + source.formulas.map(f => f.label).join(", ")));
      for (const rule of source.formulas) {
        details.append(el("div", "", `${rule.label}: ${rule.formula}${rule.provisional ? " Ngưỡng tạm, chờ nhà trường chốt." : ""}`));
      }
      box.append(details);
    }
    return box;
  }

  function choiceButtons(choices) {
    const box = el("div", "answer-choices");
    for (const text of choices) {
      const button = el("button", "q-chip", text);
      button.addEventListener("click", () => send(text));
      box.append(button);
    }
    return box;
  }

  function reportBox(answerId) {
    const persona = getPersona();
    const box = el("div", "answer-report");
    const open = el("button", "link-btn", "Báo sai");
    open.addEventListener("click", () => {
      const form = el("form");
      const note = el("textarea", "ctrl-input");
      note.maxLength = 1000;
      note.rows = 2;
      note.placeholder = "Sai ở đâu? Đáp án đúng là gì? (không bắt buộc)";
      note.setAttribute("aria-label", "Mô tả chỗ sai");
      const submit = el("button", "btn btn-primary btn-sm", "Gửi");
      submit.type = "submit";
      const cancel = el("button", "btn btn-outline btn-sm", "Hủy");
      cancel.addEventListener("click", () => { form.replaceWith(open); open.focus(); });
      form.append(note, el("div", "muted-note", "Ban giám hiệu sẽ thấy câu hỏi, các câu hỏi trước, câu trả lời và ghi chú này."), submit, cancel);
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        submit.disabled = true;
        try {
          await call("", { body: { persona, answer_id: answerId, note: note.value } });
          box.replaceChildren(el("span", "muted-note", "Đã gửi báo sai. Cảm ơn bạn."));
        } catch (error) {
          submit.disabled = false;
          toast(error.message);
        }
      });
      open.replaceWith(form);
      note.focus();
    });
    box.append(open);
    return box;
  }

  function show(row, data) {
    const slot = row.querySelector(".msg-extra");
    // Old choices no longer fit once a new answer has arrived.
    document.querySelectorAll(".answer-choices").forEach(old => old.remove());
    const parts = [
      data.choices?.length ? choiceButtons(data.choices) : null,
      sourceBox(data.source_line),
    ];
    slot.replaceChildren(...parts.filter(Boolean));
    if (data.answer_id && !data.usage?.finish_failed) row.querySelector(".answerActions").append(reportBox(data.answer_id));
  }

  function card(item) {
    const box = el("article", "review-card");
    if (item.earlier.length) box.append(el("div", "muted-note", "Các câu hỏi trước: " + item.earlier.join(" → ")));
    box.append(el("h3", "", item.question), el("div", "review-answer", item.answer.replaceAll("**", "")));
    const source = sourceBox(item.source);
    if (source) box.append(source);
    if (item.note) box.append(el("div", "review-note", `${item.reporter}: ${item.note}`));
    else box.append(el("div", "muted-note", `Người báo: ${item.reporter}`));
    if (item.queries.length) {
      const details = el("details");
      details.append(el("summary", "", "Truy vấn đã chạy"));
      for (const sql of item.queries) details.append(el("pre", "", sql));
      box.append(details);
    }
    const expected = el("input", "ctrl-input");
    expected.maxLength = 1000;
    expected.placeholder = "Đáp án đúng, ví dụ: 7,25 hoặc tên học sinh";
    expected.setAttribute("aria-label", "Đáp án đúng");
    const accept = el("button", "btn btn-primary btn-sm", "Thêm vào bộ kiểm tra");
    const dismiss = el("button", "btn btn-outline btn-sm", "Bỏ qua");
    const persona = getPersona();
    async function decide(isWrong) {
      if (isWrong && !expected.value.trim()) { toast("Nhập đáp án đúng trước."); expected.focus(); return; }
      accept.disabled = dismiss.disabled = true;
      try {
        await call(`/${item.id}/review`, { body: { persona, accept: isWrong, expected: expected.value } });
        await load();
      } catch (error) {
        accept.disabled = dismiss.disabled = false;
        toast(error.message);
      }
    }
    accept.addEventListener("click", () => decide(true));
    dismiss.addEventListener("click", () => decide(false));
    const actions = el("div", "review-actions");
    actions.append(expected, accept, dismiss);
    box.append(actions);
    return box;
  }

  async function load() {
    const persona = getPersona();
    const list = $("review-list");
    list.replaceChildren(el("div", "muted-note", "Đang tải..."));
    let content, status = "";
    try {
      const data = await call("?persona=" + encodeURIComponent(persona));
      status = `${data.reports.length} câu chờ xử lý · ${data.accepted} câu đã vào bộ kiểm tra`;
      content = data.reports.length ? data.reports.map(card) : [el("div", "muted-note", "Không có câu nào đang chờ.")];
    } catch (error) {
      content = [el("div", "muted-note", error.message)];
    }
    // The role may have changed while this was loading.
    if (persona !== getPersona()) return;
    $("review-status").textContent = status;
    list.replaceChildren(...content);
  }

  return { show, load };
};
