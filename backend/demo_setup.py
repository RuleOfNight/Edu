"""One-time setup for the demo: sample data, then tables, views and accounts in ClickHouse.

It needs the owner password, so it runs on its own and exits. The chat never gets that password.
Never point it at a real company database. It replaces the tables it fills.
"""
from backend.analytics_engine import engine
from backend.sync_worker import run_one_way_sync


def main():
    if engine.is_populated():
        print('Đã có dữ liệu mẫu, bỏ qua bước nạp.')
        return
    from db.seed_postgres import main as seed
    seed()
    run_one_way_sync(engine)
    print('Đã nạp dữ liệu mẫu vào ClickHouse.')


if __name__ == '__main__':
    main()
