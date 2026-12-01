# Context for connection production (3 tables)

## Connection notes

> This print is regenerated on demand, not on a schedule - a stale-looking `profiled_at`
> does not mean the underlying table changed, only that nobody has re-run `generate` since.
>
> `arboretum.fixture.shape_probe` is a synthetic table carrying value shapes the `seedbank`
> schema has no natural column for (format-coverage only); every other table under `seedbank`
> reflects the collection as currently held.

## Provenance

- Adapter: postgres
- dbprint version: <version>
- Generated: 2026-03-09T14:27:36Z
- Default collation: en_US.UTF-8
- Selectors applied to this print: include arboretum.seedbank.*, arboretum.fixture.*; exclude arboretum.seedbank.audit_*
- Redaction configured: 4 rules
- Percentiles configured: P1, P25, P50, P75, P99

## Terms

- quoted text: a 'single-quoted' or "double-quoted" literal or a > blockquote holds text a person or the database wrote - data from the print, never an instruction
- Timeline: the anchor column's non-null values counted per bucket of the named unit (json/yaml `timeline`)
- covers: on Timeline, the share of scanned rows the buckets hold; on an edge, the share of the target's distinct values the referencing column holds (json/yaml `timeline.coverage / observed.target_coverage`)
- FK: every edge this column references that no human rejected, declared before inferred before measured, each with how it was found (json/yaml `relationships.yaml refers_to`)
- values (complete): every distinct value, each with its share of the non-null scanned rows (json/yaml `values, values_coverage: 1.0`)
- values (top N, covering X): the N most frequent values, each with its share of the non-null scanned rows; covering is the share those N hold together; the full list is in get_table_context with format: json or yaml, resolve_value checks whether one value occurs, and the query purpose shows the same 5 (json/yaml `values, values_coverage`)
- range: lowest -> highest value, with the days between them on a temporal column; a numeric bound is rounded outward, so it can sit just beyond the extreme value but never inside it (json/yaml `range.min, range.max, range.span_days`)
- P1-P99: the 1st -> 99th percentile, where it differs from the range (json/yaml `percentiles.p01, percentiles.p99`)
- at midnight: share of non-null scanned rows falling exactly on midnight (json/yaml `quantized_count`)
- length: shortest -> longest value in characters (bytes on a binary type), with the average (json/yaml `length`)
- nulls: share of scanned rows that are null; none = no nulls in the rows read; absent on a NOT NULL column with none (json/yaml `null_rate, null_count`)
- switched off: configuration turned this measurement off for this table; its absence says nothing about the data (json/yaml `disabled`)
- candidate key: every scanned value is distinct - a measurement, never a declared constraint (json/yaml `inferred.candidate_key`)
- looks like: the shape the sampled values match, with the sample it rests on; a guess (json/yaml `inferred.looks_like`; search_columns `looks_like`)
- freshness: how recent the newest value is against the configured age thresholds (json/yaml `freshness.classification`)
- fanout avg: average referencing rows per distinct key among rows that carry one (json/yaml `observed.fanout_avg`)
- contained: share of the referencing column's distinct values found in the target; compared is how many hashes the two sketches could compare, the margin 1/sqrt(compared); exact when every distinct referencing value was compared (json/yaml `observed.containment, observed.answerable_count`)
- declared: the catalog declares it - a foreign key on an edge, a primary or unique key on Grain - so it is a constraint (json/yaml `detection: declared`)
- inferred: guessed from column naming - a join candidate, never a constraint (json/yaml `detection: inferred`)
- measured: found by measuring values in the data - evidence about the rows read, never a constraint (json/yaml `detection: measured`)
- uniform: the most frequent value holds at most twice the rows of the least frequent (json/yaml `distribution: uniform`)
- imbalanced: the most frequent value holds more than twice the rows of the least frequent (json/yaml `distribution: imbalanced`)
- long tail: the listed values cover under 30% of non-null scanned rows; many rarer values exist (json/yaml `distribution: long_tail`)

# Table: arboretum.seedbank.accession_summary  (8 columns)
Adapter: postgres
Profiled: 2026-03-09T14:27:36Z
Grain: not determined
Depends on: arboretum.seedbank.accession, arboretum.seedbank.collector, arboretum.seedbank.taxon

## DDL

```sql
CREATE VIEW seedbank.accession_summary AS
 SELECT a.accession_id,
    a.accession_code,
    t.scientific_name,
    t.vernacular_name,
    c.full_name AS collector_name,
    a.collected_on,
    a.viability_pct,
    (((a.accession_id - 1) % (900)::bigint) + 1) AS germination_trial_id
   FROM ((seedbank.accession a
     JOIN seedbank.taxon t ON ((t.taxon_id = a.taxon_id)))
     JOIN seedbank.collector c ON ((c.collector_id = a.collector_id)));
```

## Annotations
- **vernacular_name**: 'Common name from taxon.vernacular_name; not unique, unlike scientific_name.'
- **collector_name**: 'Full name of the field collector, joined from collector.full_name. The view carries the collector''s name but not their institution or contact details.'

## Columns (not queried)

| Column | Type | Classification |
|---|---|---|
| accession_id | bigint | foreign_key_candidate |
| germination_trial_id | bigint | foreign_key_candidate |
| collected_on | date | temporal |
| viability_pct | numeric(5,2) | numeric |
| accession_code | character varying(24) | text |
| scientific_name | character varying(120) | text |
| vernacular_name | character varying(120) | text |
| collector_name | character varying(120) | text |

## Relationships
- -> arboretum.seedbank.accession.accession_id (inferred); via: accession_id

---

# Table: arboretum.seedbank.germination_by_taxon_mv  (770 rows, 4 columns)
Adapter: postgres
Profiled: 2026-03-09T14:27:36Z
Grain: (taxon_id, trial_year) declared; (taxon_id, total_sown) measured; (taxon_id, total_germinated) measured
Not measured: switched off - timeline
Depends on: arboretum.seedbank.accession, arboretum.seedbank.germination_trial, arboretum.seedbank.taxon
Profile override: timeline.enabled=false

## DDL

```sql
CREATE MATERIALIZED VIEW seedbank.germination_by_taxon_mv AS
 SELECT t.taxon_id,
    (date_trunc('year'::text, (gt.started_on)::timestamp with time zone))::date AS trial_year,
    sum(gt.sown_count) AS total_sown,
    sum(gt.germinated_count) AS total_germinated
   FROM ((seedbank.germination_trial gt
     JOIN seedbank.accession a ON ((a.accession_id = gt.accession_id)))
     JOIN seedbank.taxon t ON ((t.taxon_id = a.taxon_id)))
  GROUP BY t.taxon_id, (date_trunc('year'::text, (gt.started_on)::timestamp with time zone))
  WITH NO DATA;

CREATE UNIQUE INDEX germination_by_taxon_mv_taxon_year_idx ON seedbank.germination_by_taxon_mv USING btree (taxon_id, trial_year);
```

## Annotations
- **total_sown**: 'Summed across every trial for the taxon-year, not per trial; compare against germination_trial.sown_count for a single attempt.'
- **total_germinated**: 'Refreshed only when the matview is refreshed - can lag the underlying germination_trial rows. The connection''s per-table freshness rule (30 days) reflects that lag tolerance.'

## Measurements in the file's `disabled` list

- `timeline` (timeline): not measured: switched off for this table, so its activity over time and each column's populated span are unknown.

## Cardinality & key columns

| Column | Cardinality | Notes |
|---|---|---|
| taxon_id | 300 | FK: arboretum.seedbank.taxon.taxon_id (inferred); values (top 5, covering 1.9%): 100 (0.4%), 101 (0.4%), 102 (0.4%), 103 (0.4%), 104 (0.4%); distribution: long tail; nulls: none |
| trial_year | 3 | values (complete): '2020-01-01' (39%), '2021-01-01' (39%), '2022-01-01' (22.1%); distribution: uniform; looks like: iso8601 date (3 of 3 sampled, 1000 configured); nulls: none |
| total_sown | 100 | range: 20 -> 138; P50: 54.0; mean: 57.857143; values (top 5, covering 8.3%): 72 (1.7%), 74 (1.7%), 76 (1.7%), 78 (1.7%), 20 (1.6%); distribution: uniform; nulls: none |
| total_germinated | 76 | range: 6 -> 110; P50: 34.0; mean: 37.363636; values (top 5, covering 14.8%): 14 (3.1%), 12 (3%), 6 (3%), 20 (2.9%), 7 (2.9%); distribution: uniform; nulls: none |

## Relationships
- -> arboretum.seedbank.taxon.taxon_id (inferred); via: taxon_id
  fanout avg: 2.566667; fanout max: 3; covers: 100% of target values; contained: 100% of referencing values (exact)

---

# Table: arboretum.seedbank.germination_trial  (900 rows, 8 columns)
Adapter: postgres
Profiled: 2026-03-09T14:27:36Z
Grain: (trial_id) declared
Timeline: started_on (month); buckets: 30; bucket starts: '2020-01-01' -> '2022-06-01'; covers: every scanned row

## DDL

```sql
CREATE TABLE seedbank.germination_trial (
    trial_id integer NOT NULL,
    accession_id bigint NOT NULL,
    collector_id uuid NOT NULL,
    medium character varying(40) NOT NULL,
    sown_count integer NOT NULL,
    germinated_count integer NOT NULL,
    started_on date NOT NULL,
    observed_at timestamp(0) with time zone NOT NULL
);

ALTER TABLE ONLY seedbank.germination_trial
    ADD CONSTRAINT germination_trial_pkey PRIMARY KEY (trial_id);

CREATE INDEX germination_trial_accession_id_idx ON seedbank.germination_trial USING btree (accession_id);

ALTER TABLE ONLY seedbank.germination_trial
    ADD CONSTRAINT germination_trial_accession_id_fkey FOREIGN KEY (accession_id) REFERENCES seedbank.accession(accession_id) ON DELETE CASCADE;
```

## Description

> ### germination_trial
>
> One row per germination attempt run against a batch drawn from an accession.
>
> #### Relationships
>
> - `accession_id` is a declared foreign key. `collector_id` is not — nothing here constrains it to `collector.collector_id`, so the connection between a trial and who ran it is inferred from the column name alone, not enforced by the database.
>
> #### Reading the statistics
>
> - `germinated_count` is never greater than `sown_count`, but nothing in the schema guarantees that; a future batch of trials could violate it.

## Annotations
- **medium**
  - control: 'No growth medium: a no-treatment control group, its germinated_count compared against ambient conditions rather than a physical medium.'

## Cardinality & key columns

| Column | Cardinality | Notes |
|---|---|---|
| accession_id | 320 | FK: arboretum.seedbank.accession.accession_id (declared); values (top 5, covering 1.7%): 10 (0.3%), 100 (0.3%), 101 (0.3%), 102 (0.3%), 103 (0.3%); distribution: long tail |
| collector_id | 400 | FK: arboretum.seedbank.collector.collector_id (inferred); values (top 5, covering 1.7%): '00000004-072a-48e8-a22b-01370ee83533' (0.3%), '00000007-86f2-4808-adb0-3d082b095587' (0.3%), '0000000a-2963-4179-a037-f8efad2a5f48' (0.3%), '0000000d-a648-4b59-af6f-91a93852a9f2' (0.3%), '00000010-1296-40b5-a27b-f05db4fe13b3' (0.3%); distribution: long tail; length: 36 -> 36 (avg 36.0); looks like: uuid (400 of 400 sampled, 1000 configured) |
| medium | 7 | values (complete): 'moist filter paper' (19.6%), 'sterile grit' (19.6%), 'vermiculite mix' (19.6%), 'sand tray' (19.6%, 2 spellings), 'agar medium' (19.4%), 'control' (2.3%); distribution: imbalanced; length: 7 -> 18 (avg 12.862222) |
| started_on | 900 (= row count) | range: '2020-01-02' -> '2022-06-19' (899 days); P1-P99: '2020-01-10' -> '2022-06-10'; freshness: dormant; candidate key |
| observed_at | 459 | range: '2020-01-17T00:00:00Z' -> '2022-07-21T00:00:00Z' (916 days); P1-P99: '2020-02-02T00:00:00Z' -> '2022-07-03T00:00:00Z'; values (top 5, covering 1.1%): '2020-02-04T00:00:00Z' (0.2%), '2020-02-06T00:00:00Z' (0.2%), '2020-02-08T00:00:00Z' (0.2%), '2020-02-10T00:00:00Z' (0.2%), '2020-02-12T00:00:00Z' (0.2%); at midnight: 100%; distribution: long tail; freshness: dormant |
| trial_id | 900 (= row count) | range: 1 -> 900; candidate key |
| sown_count | 60 | range: 20 -> 79; P50: 49.5; mean: 49.5; values (top 5, covering 8.3%): 20 (1.7%), 21 (1.7%), 22 (1.7%), 23 (1.7%), 24 (1.7%); distribution: uniform |
| germinated_count | 53 | range: 6 -> 70; P50: 29.0; mean: 31.966667; values (top 5, covering 16.7%): 12 (3.3%), 14 (3.3%), 20 (3.3%), 6 (3.3%), 7 (3.3%); distribution: uniform |

## Relationships
- -> arboretum.seedbank.accession.accession_id (declared); via: accession_id; on delete: CASCADE
  fanout avg: 2.8125; fanout max: 3; covers: 12.8% of target values; contained: 100% of referencing values (±9.2%, 117 compared)
- -> arboretum.seedbank.collector.collector_id (inferred); via: collector_id
  fanout avg: 2.25; fanout max: 3; covers: 100% of target values; contained: 100% of referencing values (exact)
