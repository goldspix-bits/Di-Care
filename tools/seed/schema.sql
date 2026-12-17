-- Fixture schema deliberately independent of product migrations.
CREATE SCHEMA IF NOT EXISTS demo;
CREATE TABLE IF NOT EXISTS demo.operator (
    id text PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS demo.actor (
    subject uuid PRIMARY KEY,
    operator_id text NOT NULL REFERENCES demo.operator
);
CREATE TABLE IF NOT EXISTS demo.site (
    operator_id text REFERENCES demo.operator,
    local_key text,
    PRIMARY KEY (operator_id, local_key)
);
CREATE TABLE IF NOT EXISTS demo.patient (
    operator_id text,
    local_key text,
    site_key text NOT NULL,
    PRIMARY KEY (operator_id, local_key),
    FOREIGN KEY (operator_id, site_key) REFERENCES demo.site
);
CREATE TABLE IF NOT EXISTS demo.entity (
    operator_id text,
    local_key text,
    site_key text NOT NULL,
    PRIMARY KEY (operator_id, local_key),
    FOREIGN KEY (operator_id, site_key) REFERENCES demo.site
);
