CREATE TABLE hubs (
    org TEXT NOT NULL,
    id INTEGER NOT NULL,
    zone TEXT NOT NULL,
    PRIMARY KEY (org, id)
);

CREATE TABLE parcels (
    org TEXT NOT NULL,
    id INTEGER NOT NULL,
    hub_id INTEGER NOT NULL,
    fee INTEGER NOT NULL,
    paid_at TEXT NOT NULL,
    PRIMARY KEY (org, id),
    FOREIGN KEY (org, hub_id) REFERENCES hubs (org, id)
);
