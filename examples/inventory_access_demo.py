"""Chạy bằng Python 3. Ví dụ trong một công ty, dữ liệu chỉ nằm trong RAM."""
import sqlite3

db = sqlite3.connect(':memory:')
db.executescript('''
CREATE TABLE inventory(branch TEXT PRIMARY KEY, units INTEGER);
INSERT INTO inventory VALUES ('HN',120), ('HP',80);
CREATE TABLE members(employee INTEGER, team TEXT, PRIMARY KEY(employee,team));
INSERT INTO members VALUES (42,'north_hn'), (73,'north_hp'), (95,'managers');
CREATE TABLE stock_read(team TEXT, branch TEXT, PRIMARY KEY(team,branch));
INSERT INTO stock_read VALUES ('north_hn','HN'), ('north_hp','HP'),
                              ('managers','HN'), ('managers','HP');
''')

# Backend hiện có. employee lấy từ phiên đã xác thực phía máy chủ.
def inventory_report(employee, branch=None):
    rows = db.execute('''
        SELECT i.branch, i.units FROM inventory i
        WHERE EXISTS (
            SELECT 1 FROM members m
            JOIN stock_read r ON r.team = m.team
            WHERE m.employee = ? AND r.branch = i.branch
        ) AND (? IS NULL OR i.branch = ?)
        ORDER BY i.branch
    ''', (employee, branch, branch)).fetchall()
    if not rows:
        return {'status': 'no_visible_data'}
    return {'branches': dict(rows), 'total': sum(n for _, n in rows)}


# Mỗi yêu cầu tạo công cụ gắn với người dùng của phiên đó.
def bind_inventory_tool(employee):
    def get_inventory(*, branch=None):
        return inventory_report(employee, branch)
    return get_inventory


if __name__ == '__main__':
    # Mô phỏng backend đã biết mã nhân viên. Không gọi AI hay dịch vụ ngoài.
    for name, uid, expected in [('Minh', 42, 120), ('Lan', 73, 80), ('Mai', 95, 200)]:
        tool = bind_inventory_tool(uid)
        assert tool() == inventory_report(uid)
        assert tool()['total'] == expected
        print(name, tool())
    minh = bind_inventory_tool(42)
    assert minh(branch='HP') == {'status': 'no_visible_data'}
    print('Minh / HP', minh(branch='HP'))
    try:
        minh(employee=95)
    except TypeError:
        print('Rejected employee override')
    else:
        raise AssertionError('Unexpected employee override')
    new_employee = bind_inventory_tool(108)
    print('An / before', new_employee())
    assert new_employee() == {'status': 'no_visible_data'}
    # Quản lý xếp An vào nhóm Hà Nội trên phần mềm nhân sự.
    db.execute("INSERT INTO members VALUES (108,'north_hn')")
    print('An / after', new_employee())
    assert new_employee() == minh()
