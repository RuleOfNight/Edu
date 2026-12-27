PRAGMA foreign_keys = ON;
BEGIN;
CREATE TABLE customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    city TEXT NOT NULL
);
CREATE TABLE products (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    price INTEGER NOT NULL CHECK (price >= 0)
);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    ordered_at DATE NOT NULL,
    status TEXT NOT NULL,
    total INTEGER NOT NULL CHECK (total >= 0)
);
CREATE TABLE order_items (
    order_id INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price INTEGER NOT NULL CHECK (unit_price >= 0),
    PRIMARY KEY (order_id, product_id)
);
INSERT INTO customers VALUES
    (1, 'An', 'Hà Nội'), (2, 'Bình', 'Đà Nẵng'), (3, 'Chi', 'Cần Thơ');
INSERT INTO products VALUES
    (1, 'Sổ tay', 50000), (2, 'Bình nước', 100000), (3, 'Ba lô', 250000);
INSERT INTO orders VALUES
    (101, 1, '2026-04-02', 'Đã giao', 150000),
    (102, 2, '2026-04-04', 'Đã giao', 250000),
    (103, 1, '2026-04-06', 'Đang giao', 200000),
    (104, 3, '2026-04-09', 'Đã giao', 300000);
INSERT INTO order_items VALUES
    (101, 1, 1, 50000), (101, 2, 1, 100000), (102, 3, 1, 250000),
    (103, 2, 2, 100000), (104, 1, 1, 50000), (104, 3, 1, 250000);
COMMIT;
