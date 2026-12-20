# Synthetic service pricing

Call `PostgresPrices.lookup` with a verified subject, its server-selected billing assignment, a complete `RateKey`, and the service date. Access requires the `finance.rate.read` authorizer decision and a dedicated row-scoped PostgreSQL login with SELECT on `public.service_rate`.

The lookup matches operator, site, billing entity, setting, payer, contract, package, and service. The effective start is inclusive and the end is exclusive. A null end leaves the rate open-ended. A missing exact rate raises `RateUnavailable` for review. A result carries the integer minor-unit amount, currency, rate and mapping revision IDs, package version, and FIRST, REPEAT, or BYO disposition.

`import_fixture_rates` loads a JSON array of `FixtureRate` records on a connection owned by the synthetic seed coordinator. It requires explicit scope, codes, versions, and dates on every row. PostgreSQL rejects overlapping windows for the same full key, including concurrent imports. The fixture adapter is the sole source for rates, service mappings and invoice observations in the source registry. Care owns billing review state. Neither routine connects to an external billing or payment destination.
