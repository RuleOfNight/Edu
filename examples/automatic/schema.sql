CREATE TABLE factories (
    org TEXT NOT NULL,
    factory_id INTEGER NOT NULL,
    factory_name TEXT NOT NULL,
    PRIMARY KEY (org, factory_id)
);

CREATE TABLE production_runs (
    org TEXT NOT NULL,
    run_id INTEGER NOT NULL,
    factory_id INTEGER NOT NULL,
    completed_on DATE NOT NULL,
    actual_units INTEGER NOT NULL,
    gross_cost_vnd INTEGER NOT NULL,
    net_cost_vnd INTEGER NOT NULL,
    PRIMARY KEY (org, run_id),
    FOREIGN KEY (org, factory_id) REFERENCES factories (org, factory_id)
);
