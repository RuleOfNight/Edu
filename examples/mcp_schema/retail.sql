CREATE TABLE branches (
    tenant_id INTEGER NOT NULL,
    branch_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (tenant_id, branch_id)
);
CREATE TABLE orders (
    tenant_id INTEGER NOT NULL,
    order_id INTEGER NOT NULL,
    branch_id INTEGER NOT NULL,
    amount INTEGER NOT NULL,
    status TEXT NOT NULL,
    PRIMARY KEY (tenant_id, order_id),
    FOREIGN KEY (tenant_id, branch_id) REFERENCES branches(tenant_id, branch_id)
);
