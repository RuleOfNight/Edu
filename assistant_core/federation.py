"""Combine bounded, already aggregated results without joining raw facts across sources."""
from fastapi import HTTPException


PERIOD_LABELS = {"previous": " kỳ trước", "current": " kỳ này", "all": " · toàn kỳ"}
NO_DATA = "Chưa có dữ liệu phù hợp trong phạm vi được cấp."
MISSING = "—"
MAX_GROUPS = 100
OVERFLOW = f"Vượt quá {MAX_GROUPS} nhóm. Hãy thu hẹp phạm vi báo cáo."


def metric_label(resource):
    return resource.label + (f" ({resource.unit})" if resource.unit else "")


def filter_label(resource, filters):
    return "".join(f" · {resource.dimension_labels.get(key, key)} {value}" for key, value in filters.items())


def _validate(cfg, ctx, items):
    if len({item.resource for item in items}) != len(items):
        raise HTTPException(422, "Chỉ tiêu bị lặp.")
    domain = None
    first = items[0]
    for item in items:
        res = cfg.resources.get(item.resource)
        scopes = ctx.scopes(item.resource)
        if res is None or not scopes or not any(
            all(k not in scope or v in scope[k] for k, v in item.filters.items()) for scope in scopes
        ):
            raise HTTPException(403)
        if res.source_id not in cfg.sources:
            raise HTTPException(503, "Thiếu nguồn dữ liệu.")
        if item.clarify or res.metric == "document":
            raise HTTPException(422, "Cần chọn các chỉ tiêu tổng hợp.")
        if item.when != first.when or (item.when != "all" and not res.date_column):
            raise HTTPException(422, "Các chỉ tiêu cần cùng kỳ báo cáo.")
        if (item.by is None) != (first.by is None):
            raise HTTPException(422, "Các chỉ tiêu cần cùng cách phân nhóm.")
        if item.by is not None:
            key = res.dimension_domains.get(item.by), res.dimensions.get(item.by)
            if not all(key) or item.by not in res.columns or (domain is not None and key != domain):
                raise HTTPException(422, "Các chỉ tiêu chưa có khóa nhóm chung được duyệt.")
            domain = key
    if domain:
        return {"integer": int, "string": str}[domain[1]]


def federation_report(cfg, source, verify, items):
    """Run in one worker. Never emit a truncated or partially successful report."""
    key_type = _validate(cfg, verify(), items)
    first = items[0]
    res = cfg.resources[first.resource]
    columns = [res.dimension_labels.get(first.by, first.by)] if key_type else []
    merged = {}
    for index, item in enumerate(items):
        res = cfg.resources[item.resource]
        columns.append(metric_label(res) + filter_label(res, item.filters))
        ctx = verify()
        if not ctx.scopes(item.resource):
            raise HTTPException(403)
        try:
            result = source.read(ctx, item.resource, item.by, item.filters, item.when)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(503, "Không thể đọc đủ các nguồn dữ liệu.") from exc
        if result["more"]:
            raise HTTPException(422, OVERFLOW)
        seen = set()
        for row in result["rows"]:
            if len(row) != (2 if key_type else 1):
                raise HTTPException(409, "Kết quả không đúng số cột.")
            key = row[0] if key_type else None
            if ((key_type and type(key) is not key_type) or key in seen
                    or (isinstance(key, str) and (not key.strip() or len(key) > 3000))):
                raise HTTPException(409, "Khóa nhóm không hợp lệ hoặc bị trùng.")
            seen.add(key)
            if key not in merged:
                if len(merged) >= MAX_GROUPS:
                    raise HTTPException(422, OVERFLOW)
                merged[key] = [MISSING] * len(items)
            if row[-1] is not None:
                merged[key][index] = str(row[-1])
    if not merged:
        return {"answer": NO_DATA, "table": None}
    rows = [[str(key), *merged[key]] for key in sorted(merged)] if key_type else [merged[None]]
    title = ", ".join(cfg.resources[item.resource].label for item in items) + PERIOD_LABELS[first.when]
    return {"answer": title, "table": {"columns": columns, "rows": rows}}
