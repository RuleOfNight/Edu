CREATE TABLE stores (
    org TEXT NOT NULL,
    code TEXT NOT NULL,
    zone TEXT NOT NULL,
    PRIMARY KEY (org, code)
);

CREATE TABLE orders (
    org TEXT NOT NULL,
    id INTEGER NOT NULL,
    store_code TEXT NOT NULL,
    amount INTEGER NOT NULL,
    paid_at TEXT NOT NULL,
    PRIMARY KEY (org, id),
    FOREIGN KEY (org, store_code) REFERENCES stores (org, code)
);
