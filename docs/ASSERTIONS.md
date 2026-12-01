# dbprint assertion DSL — v1

User-facing specification for dbprint's assertion DSL. Assertions are declared in `.dbprint.yaml` and evaluated by `dbprint check`; they let producers and CI pipelines declare what MUST be true about a database's schema and data, with vocabulary that mirrors `statistics.yaml`.

Any tool that consumes this DSL MUST comply with the requirements below. Conformance MUST be mechanically verifiable.

---

## 0. Scope and terminology

### 0.1 What this spec covers

- The shape of the `assertions:` block in `.dbprint.yaml`.
- The statistic assertion (stat predicate) vocabulary and evaluation rules.
- The SQL assertion (SQL query) shape and result semantics.
- The output `Issue` shape and code catalog emitted by assertion evaluation.
- Evaluation behavior in offline vs online `check` modes.

### 0.2 What this spec does NOT cover

- The implementation of the `dbprint check` command.
- The format of `statistics.yaml` (covered by [`format/v1/SPEC.md`](format/v1/SPEC.md) §2.2).
- Assertion authoring helpers and LLM-assisted assertion drafting.
- Cross-table declarative predicates; SQL assertions cover cross-table cases.

### 0.3 Terminology

- **Assertion**: a declaration that something MUST be true about a database or its prints. Each entry under `tables.<fqn>` or `queries` is a single assertion.
- **Predicate**: an assertion clause that compares a single statistic against an expected value, range, set, or pattern.
- **Statistic assertion**: declarative predicates over the [SPEC §2.2 `statistics.yaml`](format/v1/SPEC.md#22-statisticsyaml) vocabulary.
- **SQL assertion**: an arbitrary SQL query with explicit `expect` semantics, executed against the live database.
- **Evaluation**: producing an `Issue` list by running every configured assertion against current evidence.
- **Severity**: per-assertion classification of failures — `error` (default) or `warning`.
- **Issue**: a single assertion outcome emitted with a stable code, severity, path, detail string, and spec reference.

### 0.4 Requirement levels

This document uses **MUST**, **MUST NOT**, **SHOULD**, **SHOULD NOT**, and **MAY** per RFC 2119.

---

## 1. Configuration

### 1.1 Location

Assertions are declared in `.dbprint.yaml` under each connection:

```yaml
connections:
  <connection_name>:
    adapter: postgres | mysql | duckdb | clickhouse | redshift | snowflake | databricks | bigquery | sqlite
    # ... existing connection fields ...

    assertions:
      tables:
        <fqn>: { ... }
      queries:
        - { ... }
```

The `assertions:` block is OPTIONAL. Absence is equivalent to an empty block: no assertions are evaluated.

### 1.2 Block shape

```yaml
assertions:
  tables:                                  # OPTIONAL - statistic assertion predicates per table FQN
    <fqn>:
      row_count: <predicate>               # OPTIONAL - per-table predicate
      columns:                             # OPTIONAL - per-column predicates
        <column_name>:
          <stat>: <predicate>
          ...
  queries:                                 # OPTIONAL - SQL assertions
    - name: <identifier>
      severity: error | warning            # OPTIONAL - default error
      sql: |
        <SQL query>
      expect: 0 | empty
```

Both `tables` and `queries` are OPTIONAL. An `assertions:` block with neither key is equivalent to no block at all.

A shape violating this section — `assertions:` itself not a mapping, `tables:` not a mapping, `queries:` not a list, a table or column body not a mapping, a query entry not a mapping, or a query missing `name`/`sql`/a valid `expect` — is a block-shape fault. Evaluators MUST emit `assertion.malformed-block` (error) for it. Only a fault in `assertions:` itself, the one shape nothing else can be extracted from, MAY abort evaluation of the whole connection; every other block-shape fault MUST NOT prevent evaluation of the assertions unaffected by it — the malformed table, column or query is skipped, and every sibling assertion is still evaluated, per §5.4's run-everything-then-report principle.

A key this section does not define is a fault too, wherever it sits: under `assertions:`, a table, or a query entry it is `assertion.malformed-block`; under a column, a name outside §2.4's vocabulary is `assertion.unknown-stat`; inside a range predicate, a key other than `min` and `max` is `assertion.malformed-predicate`. Each is reported with its full path and the nearest valid key, whether or not the print holds the table or column it sits under, and every recognised key beside it is still evaluated.

### 1.3 FQN matching

Each key under `tables:` is a fully-qualified table name matching the FQN convention from the adapter's namespace path (per [SPEC §1.3](format/v1/SPEC.md#13-namespace-path)). Evaluators MUST match assertion FQNs against produced table FQNs exactly: lowercase, dotted (e.g., `arboretum.seedbank.accession`).

### 1.4 Unknown FQNs and columns

If an assertion references an FQN whose committed statistics the evaluator cannot read, it MUST emit `assertion.unknown-table` as a warning and skip every predicate under that FQN. Four distinct causes reach this code: the FQN is absent from the manifest; it is present but declares no `statistics` artifact; the declared file is missing from disk; or the file does not parse as YAML. Only the first is literally "unknown table", so the detail string is a starting point rather than a diagnosis.

If a predicate references a column not present in the table's `statistics.yaml`, evaluators MUST emit `assertion.unknown-column` as a warning and skip that column's predicates. A file with an empty scanned set (`scope.rows_scanned: 0`, format spec §2.2.7) lists no column because nothing was read. Every predicate under any column of that table emits `assertion.inapplicable-stat` (warning) instead, its detail saying the scoped read scanned no row, since the file cannot tell a column the table has from one it lacks. Its `row_count` predicate is evaluated as usual.

Warnings do NOT drive non-zero exit codes; the assertion is treated as inapplicable, not failed.

### 1.5 Equivalent empty forms

The following are equivalent: no assertions to evaluate.

```yaml
# (no assertions: key)

assertions: {}

assertions:
  tables: {}
  queries: []
```

---

## 2. Statistic assertions - stat predicates

Statistic assertion predicates are declarative comparisons against the statistics vocabulary specified in [SPEC §2.2](format/v1/SPEC.md#22-statisticsyaml). They are evaluated against committed `statistics.yaml` in offline mode, and against live re-extracted statistics in online mode.

### 2.1 Predicate forms

Every predicate is `<stat>: <expected>` where `<expected>` follows one of the forms below.

| Form | YAML shape | Meaning |
|---|---|---|
| Scalar | `null_rate: 0.0` | Exact equality |
| Range | `null_rate: {max: 0.01}` | Bounds — `min`, `max`, or both |
| Enum | `classification: categorical` | Field MUST equal the value |
| Set | `accepted_values: [a, b, c]` | The column's `values` list MUST be a subset of the given set. Applies only when that list is the column's whole domain: exhaustive (`values_coverage` of `1.0`) and read over the whole table, never from a file carrying `scope`. Elements compare by type first: one of another type than the listed values (`true` against numbers, `1` against strings) is `assertion.malformed-predicate`; a temporal element matches by instant, as a range bound does; a `null` element is ignored |
| Pattern | `looks_like: email` | The `inferred.looks_like` field MUST equal the value |

Range form details:

- `{min: X}` — actual value MUST be >= X
- `{max: Y}` — actual value MUST be <= Y
- `{min: X, max: Y}` — actual value MUST be in `[X, Y]`
- A temporal value and its bounds compare as instants, never as text: `'2024-03-01 05:00:00'`, `'2024-03-01T04:00:00-01:00'` and an unquoted YAML `2024-03-01 05:00:00` name one instant. A reading without an offset is UTC, on either side; a date is its midnight UTC. A time of day compares only against a time of day, ordered by its UTC equivalent. A bound of the other kind, or with no ISO 8601 reading, is `assertion.malformed-predicate`
- The same rule decides a scalar predicate on a temporal value: instant equality, not string equality
- A range names at least one bound that is not null: `{max: null}`, an empty `max:`, and `{min: ~, max: ~}` are `assertion.malformed-predicate`; a null bound beside a real one is ignored

Evaluators MUST emit `assertion.malformed-predicate` (error) when a predicate uses an unknown form or an incompatible value type (e.g., string scalar against a numeric stat). The type check runs before equality: `nullable: 1` or `null_count: false` is malformed, never a pass because a boolean equals its integer.

### 2.2 Per-table predicates

```yaml
tables:
  <fqn>:
    row_count: <predicate>
```

The only per-table predicate is `row_count`, applied to the top-level `row_count` field from `statistics.yaml`. A file carrying `catalog_only` (SPEC §2.2.15) issued no query and has no `row_count`, so the predicate is inapplicable there (`assertion.inapplicable-stat`, warning), in both modes. `row_count:` with no value is `assertion.malformed-predicate`.

### 2.3 Per-column predicates

```yaml
tables:
  <fqn>:
    columns:
      <column_name>:
        <stat>: <predicate>
        ...
```

Multiple predicates on the same column compose with AND semantics: every predicate MUST pass for the column to pass.

A column's `parts` (SPEC 2.2.18) are not assertable in this version: a `parts` key under a column reports `assertion.unknown-stat`.

### 2.4 Assertable stats

The following stats from SPEC §2.2 are assertable:

| Stat | Predicate forms | Type |
|---|---|---|
| `sql_type` | scalar, enum | native-type string |
| `nullable` | scalar | boolean |
| `null_count` | scalar, range | integer >= 0 |
| `null_rate` | scalar, range | float in [0, 1] |
| `cardinality` | scalar, range | integer >= 0 |
| `cardinality_ratio` | scalar, range | float in [0, 1] |
| `classification` | enum | one of the SPEC §3.1 values |
| `distribution` | enum | one of `uniform`, `imbalanced`, `dominant_value`, `long_tail` |
| `accepted_values` | set | the column's `values` MUST be a subset of the asserted set; requires an exhaustive list over the whole table — never one from a file carrying `scope` (SPEC §2.2.8) |
| `looks_like` | pattern | matches `inferred.looks_like`; absent on a `categorical`/`text`/`foreign_key_candidate` column with non-null values, it reads as no pattern (SPEC §4.1.2) and fails the predicate — unless the file's `disabled` names `looks_like` (SPEC §2.2.21) |
| `candidate_key` | scalar | boolean; matches `inferred.candidate_key`; absent on a column carrying `cardinality_ratio`, it reads as `false` (SPEC §4.2, §7.2) |
| `range.min` | scalar, range | type-matched: numeric, or an ISO 8601 date, instant or time of day, quoted or YAML-native, compared by value |
| `range.max` | scalar, range | type-matched: numeric, or an ISO 8601 date, instant or time of day, quoted or YAML-native, compared by value |
| `percentiles.<key>` | scalar, range | dotted access; e.g., `percentiles.p99`; a temporal percentile compares by value as `range.*` does |
| `freshness.classification` | enum | one of `live`, `stale`, `dormant` |
| `freshness.max_age_days` | scalar, range | integer >= 0 |

Stats marked R or O in the SPEC §2.2.3 field matrix for the column's classification MAY be asserted. Stats marked "must not emit" for the column's classification (e.g., asserting `percentiles.p99` on a `boolean` column) MUST emit `assertion.inapplicable-stat` as a warning and skip the predicate. An **O** field whose absence is itself the verdict (SPEC §7.2 — `candidate_key`, `looks_like`) is evaluated against the value its absence states, not skipped. A field the column's own `unmeasured` list names was not measured this run: the predicate is skipped as `assertion.inapplicable-stat`, its detail naming the stat unmeasured. A field belonging to a measurement the file's `disabled` list names (SPEC §2.2.21) was never attempted: the predicate is skipped the same way, its detail saying the measurement is switched off for the table — including an absent verdict field, which then states nothing.

### 2.5 Evaluation source

| Mode | Source for statistic assertion evaluation |
|---|---|
| Offline (`dbprint check`) | The committed `prints/<connection>/<namespace>/<table>/statistics.yaml` |
| Online (`dbprint check --online`) | Live re-extraction via the adapter; the statistics that re-extraction would write |

The predicate form is identical in both modes. Only the source of evidence differs.

### 2.6 Edge cases

| Case | Resolution |
|---|---|
| Predicate references a stat the column doesn't expose for its classification | `assertion.inapplicable-stat` warning; skip the predicate |
| Predicate references an unknown stat name | `assertion.unknown-stat` error |
| Any column predicate on a table whose print has an empty scanned set (`scope.rows_scanned: 0`) | `assertion.inapplicable-stat` warning, one per predicate; the detail says the scoped read scanned no row. Never `assertion.unknown-column`; `assertion.unknown-stat` and `assertion.malformed-predicate` still report first |
| Empty table (`row_count == 0`) asserted with `cardinality_ratio: {min: 0.999}` | Evaluator computes `cardinality_ratio == 0`; emits `assertion.cardinality-ratio-mismatch` per the predicate |
| A nonzero `null_count`/`cardinality` asserted with `null_rate: 0` / `cardinality_ratio: 0` | FAIL — SPEC 2.2.6's floor means a nonzero numerator never publishes exactly `0.0`; use `{max: 0.000001}` for an effectively-zero tolerance |
| A nonzero non-null count asserted with `null_rate: 1` | FAIL — `null_rate: 1.0` is a defined sentinel (SPEC 2.2.7) and a nonzero non-null count never publishes it; use `{min: 0.999999}` for an effectively-all-null tolerance. |
| A cardinality short of `rows_scanned` asserted with `cardinality_ratio: 1` | FAIL — `cardinality_ratio` carries the same ceiling (SPEC 2.2.6): a column with a null or a repeated value never publishes `1.0`; use `{min: 0.999999}` for an effectively-unique tolerance |
| `accepted_values` asserts a superset of what the table contains | PASS — the set predicate requires the table's values to be a subset, not equal |
| `accepted_values` on a column whose `values` list is truncated | `assertion.inapplicable-stat` warning — a capped list is the frequent slice of a domain, not the domain, so a subset check over it would both miss real violations and invent others |
| `accepted_values` on a table whose print carries `scope` | `assertion.inapplicable-stat` warning; the detail names the scope — a list complete over the rows scanned is not the table's domain, for the same reason as a truncated one |
| `accepted_values` over a `DECIMAL`/`NUMERIC` column | The list holds numbers on every classification (SPEC §2.2.4), so the set is written as numbers: `[-20, -19.5]`, not `['-20.0', '-19.5']` |
| `accepted_values: [true, false]` on an integer column, or `[1, 2]` on a string column | `assertion.malformed-predicate`, for the same reason as `nullable: 1` |
| `accepted_values` of YAML-native dates on a categorical date column | Compared by instant: `[2024-03-01]` matches a listed `'2024-03-01'` |
| `null_count: {max: false}`, `row_count: {min: true}`, or any boolean range bound | `assertion.malformed-predicate`; a boolean has no order |
| `accepted_values` and the table has values outside the asserted set | FAIL — `assertion.accepted-values-violated`; the offending values listed in the Issue detail |
| `range.min`/`range.max` on a `numeric` column whose extreme value carries more than six decimals | Compared against the published bound, which SPEC §2.2.6 rounds outward. With a bound of six or fewer decimals, `range.min: {min: 0.5}` passes exactly when every scanned value is at least `0.5`, and `range.max: {max: 100}` exactly when none exceeds `100`. The reverse forms, `range.min: {max: X}` and `range.max: {min: X}`, can pass against a value up to one unit of the published bound's last digit past `X` |
| Numeric range bound is a string, or a string range bound is numeric | `assertion.malformed-predicate` error; a temporal bound with no ISO 8601 reading (`'next tuesday'`), or of the other kind (a date against a time of day), is malformed too |
| An offset-less value against an offset-bearing bound, or the reverse | The offset-less side is read as UTC (SPEC §2.2.4) |
| A date against a datetime bound | The date is its midnight UTC: `'2024-03-02'` fails `{min: '2024-03-02T12:00:00'}` |
| An unrepresentable temporal value (`infinity`, a BC or negative year, a year above 9999) | Ordered, not skipped: `-infinity`, BC and negative years sort before every representable instant, the rest after, so `infinity` fails `{max: '2030-01-01'}` |
| A `range`/`percentiles` reading of `.nan`, which a conforming print never carries (SPEC §2.2.4) | FAIL — a NaN orders against no bound, so `{max: 100}` fails with `actual .nan is not a number a bound can order`; an infinity is compared as a number, so `.inf` fails `{max: 100}` and passes `{min: 0}` |
| A NaN written as a range bound (`{max: .nan}`) | `assertion.malformed-predicate` error — a NaN bound orders nothing |
| `accepted_values: [.nan]` on a column listing `.nan` | PASS — two NaNs are one value, as in diff |
| A bound written with more than six fractional digits | Compared to the nanosecond, the finest SPEC §2.2.4 renders: `{max: '2026-03-04T06:00:00'}` fails against `2026-03-04T06:00:00.000000100`; digits past the ninth are dropped, whether or not the bound is quoted |
| `nullable: 1`, `candidate_key: 1`, `null_count: false` | `assertion.malformed-predicate` error — a boolean and a number are different types |
| All-null column asserted with `looks_like: <pattern>` | `assertion.inapplicable-stat` warning — `looks_like` requires sampled non-null values |
| `candidate_key: true` on a column whose `cardinality_ratio` fell below the key threshold | FAIL — `assertion.candidate-key-mismatch`; the absent verdict reads as `false` |
| `candidate_key` on a column with no `cardinality_ratio` (a `catalog_only` view, an `unsupported` column) | `assertion.inapplicable-stat` warning |
| `looks_like: <pattern>` on a `categorical`/`text`/`foreign_key_candidate` column with non-null values and no verdict | FAIL — `assertion.looks-like-mismatch`; no pattern reached the threshold |
| `looks_like: numeric_string` on a numeric SQL type | `assertion.inapplicable-stat` warning — SPEC §4.1.5 never publishes that verdict there |
| `row_count` on a `catalog_only` object | `assertion.inapplicable-stat` warning — no query was issued to count it |
| Predicate over a stat the column's `unmeasured` names | `assertion.inapplicable-stat` warning; the detail says the read failed this run |
| Predicate over a stat a measurement in the file's `disabled` covers (`looks_like` with `disabled: [looks_like]`) | `assertion.inapplicable-stat` warning; the detail says the measurement is switched off for this table |
| Predicate over cell values on a redacted column | `assertion.redacted-stat` warning; skip the predicate. The subjects are `accepted_values`, `range` with its bounds, `percentiles` with its keys, and a temporal column's `freshness.max_age_days` — a redacted column emits a placeholder or a digest for the first three under `mask` and `hash` and omits them under `drop` (SPEC §2.2.9), and floors `max_age_days` to the nearest 90 days under every primitive including `drop`, so evaluating any of them would compare the assertion against a stand-in rather than the real measurement. Every other measurement on that column stays assertable, including `freshness.classification`, which is derived from the true, uncoarsened age |

---

## 3. SQL assertions

SQL assertions are SQL strings executed against the live database. They cover assertions that cannot be expressed declaratively as statistic assertions — cross-table predicates, filtered counts, complex business rules.

SQL assertions run ONLY in online mode (`dbprint check --online`).

### 3.1 Query block shape

```yaml
queries:
  - name: <identifier>                     # REQUIRED - stable string for Issue paths
    severity: error | warning              # OPTIONAL - default error
    sql: |
      <SQL query>
    expect: 0 | empty                      # REQUIRED
```

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string | YES | Identifier-style (letters, digits, underscores); MUST be unique within the connection's `queries` list |
| `severity` | enum | NO | `error` (default) or `warning` |
| `sql` | string | YES | One or more SQL statements; the LAST statement's result is the assertion subject |
| `expect` | enum | YES | `0` or `empty`; a boolean is neither (see §3.2, §3.3) |

### 3.2 `expect: 0`

The query MUST return at least one row; the assertion subject is the value in row 0, column 0. The assertion PASSES when that value compares equal to the integer 0; otherwise FAILS with `assertion.sql-non-zero`.

Type coercion rules:

- A finite number equal to `0` PASSES, whatever numeric type the driver returned it as — `0`, `0.0` and `DECIMAL('0.00')` alike. `DECIMAL` and `NUMERIC` columns, and the `SUM` and `AVG` of them, reach a Python evaluator as `decimal.Decimal`.
- A `NULL` FAILS (treated as non-zero).
- A value no integer can be read off emits `assertion.sql-type-mismatch`, at the query's own severity: a string, a date, a boolean (`True == 1` in Python, so a query returning the wrong shape would otherwise pass), or a non-finite number — `NaN` and either infinity, in any numeric type.

If the query returns zero rows, evaluators MUST emit `assertion.sql-empty-result`, at the query's own severity — `expect: 0` requires a scalar result.

### 3.3 `expect: empty`

The query PASSES when it returns zero rows. The assertion FAILS with `assertion.sql-non-empty` when one or more rows are returned. The row contents are emitted in the Issue detail (truncated to a producer-defined limit if the row count is large).

### 3.4 Adapter dialect notes

SQL assertions are written in the adapter's native SQL dialect. Producers MUST NOT rewrite or normalize the SQL before execution. Common dialect awareness:

| Adapter | Notes |
|---|---|
| PostgreSQL | Standard SQL; identifiers case-folded to lowercase unless quoted |
| MySQL | Standard SQL; identifiers lowercase on Linux, case-insensitive on Windows/macOS depending on `lower_case_table_names`; a comment after the final `;` reaches the server as one more statement, which returns no result set, so end the SQL at its last `;` |
| duckdb | Standard SQL; identifiers resolve case-insensitively, `physical_name` carries the catalog's original spelling |
| ClickHouse | Its own SQL dialect, not standard; identifiers case-sensitive and never folded |
| Redshift | Standard SQL (Postgres-derived); identifiers case-folded to lowercase unless quoted |
| Snowflake | Standard SQL; identifiers UPPERCASE unless quoted; warehouse selection inherited from connection config |
| Databricks | Spark SQL; identifiers case-folded to lowercase unless quoted |
| BigQuery | GoogleSQL, not standard; identifiers case-sensitive, addressed through dbprint's lowercase-to-physical column map |
| SQLite | SQLite's own SQL; identifiers resolve case-insensitively, `physical_name` carries the declared spelling; a table is `main.<table>` |

Queries MUST be read-only. Evaluators MUST run them in a read-only session where the adapter supports one; the reference implementation does so on PostgreSQL (`SET TRANSACTION READ ONLY`), and SQLite's connection is read-only throughout (`mode=ro`). Every other adapter runs the query on the same session the profile used, where read-only is the operator's responsibility — a read-only role or grant; duckdb's own `read_only` connection key (see its adapter page) covers the whole session when the operator sets it, but it is opt-in rather than assertion-specific. Write operations (INSERT, UPDATE, DELETE, DDL) are out of scope for assertions, and on every adapter but PostgreSQL and SQLite nothing mechanically prevents one unless the operator's own grant does.

### 3.5 Edge cases

| Case | Resolution |
|---|---|
| Query raises a DB error at execution time | `assertion.sql-execution-error`, at the query's own severity (default `error`); Issue detail carries the DB error message |
| The last statement returns no result set — a `SET`, DDL, or any statement the database answers without rows | `assertion.sql-execution-error`, at the query's own severity; the statements before it have run |
| `expect: 0` query returns a value no integer can be read off — a string, a date, a boolean, or a non-finite number | `assertion.sql-type-mismatch`, at the query's own severity (default `error`) |
| `expect: 0` query returns a non-zero `DECIMAL` | FAIL with `assertion.sql-non-zero`; the detail carries the count without the driver's scale (`5`, not `5.00`), and a fractional value as the driver spelled it |
| `expect: 0` query returns NULL in row 0, column 0 | FAIL with `assertion.sql-non-zero`; Issue detail records `actual: null` |
| `expect: empty` query returns rows | FAIL with `assertion.sql-non-empty`; up to producer-defined N rows listed in Issue detail |
| Multi-statement SQL where intermediate statements have side-effects | Disallowed — read-only session SHOULD reject; producer behavior in non-read-only sessions is implementation-defined and out of scope |
| `name` collides with another query in the same connection | `assertion.duplicate-query-name` error at configuration parse time; the first query with that name is kept and runs, every later duplicate is skipped and faulted — every other query and every table predicate in the connection still evaluates, per §5.4 |

---

## 4. Severity model

### 4.1 Default

Every assertion defaults to severity `error`. Failed `error` assertions drive a non-zero exit code from `dbprint check`, offline or `--online` (see §6).

### 4.2 Per-assertion override

SQL assertions accept an explicit `severity:` field. `severity:` is a property of the assertion as a whole, not of one outcome kind: setting `severity: warning` downgrades every Issue that assertion can emit to warning, driving no non-zero exit code — the PASS/FAIL verdict (`assertion.sql-non-zero`, `assertion.sql-non-empty`) and every diagnostic the same query can raise instead of a verdict (`assertion.sql-execution-error`, `assertion.sql-empty-result`, `assertion.sql-type-mismatch`) alike. A query that cannot execute or cannot be coerced into a verdict has not proven the condition it was written to check, which is exactly what `severity: warning` already says the author is willing to tolerate.

Statistic assertion predicates do NOT carry per-predicate severity. Every statistic assertion failure is `error` severity. (There is no per-predicate severity; the `accepted_values` warning case in §2.4 is a structural skip, not a downgrade.)

### 4.3 Effect on exit code

See §6 for the full exit-code mapping. Summary:

- Any `error`-severity assertion failure -> exit 6
- Only `warning`-severity assertion failures (a SQL assertion with `severity: warning`) -> exit unchanged from the structural pass (typically 0)

---

## 5. Output

### 5.1 Issue shape

Assertion evaluators emit `Issue` records using the same dataclass shape as the conformance suite:

```python
@dataclass(frozen=True, order=True)
class Issue:
    path: str
    code: str
    severity: Literal["error", "warning"]
    detail: str
    spec_ref: str
```

| Field | Content for assertions |
|---|---|
| `path` | Dotted path identifying the assertion — e.g., `assertions.<connection>.tables.<fqn>.columns.<col>.<stat>` (statistic assertion) or `assertions.<connection>.queries.<name>` (SQL assertion) |
| `code` | One of the `assertion.*` or `drift.*` values in §5.2 |
| `severity` | `error` or `warning` per §4 |
| `detail` | Human-readable explanation; MUST include expected and actual values where applicable |
| `spec_ref` | The section that defines the rule. A bare `§<N>` cites [`format/v1/SPEC.md`](format/v1/SPEC.md); any other document names itself first, `ASSERTIONS.md §<N>` for everything this document specifies. `assertion.redacted-stat` carries bare `§2.2.9`, the redaction contract, which lives in the format spec |

### 5.2 Code catalog

| Code | Severity | Trigger |
|---|---|---|
| `assertion.unknown-table` | warning | FQN not in the manifest |
| `assertion.unknown-column` | warning | Column not in the table's statistics |
| `assertion.unknown-stat` | error | Stat name not in the §2.4 vocabulary |
| `assertion.inapplicable-stat` | warning | The artifact carries no measurement the predicate can be read against — forbidden for the classification, never queried, nothing scanned, or not measured this run (§1.4, §2.4, §2.6) |
| `assertion.redacted-stat` | warning | Predicate over cell values on a column whose values were redacted |
| `assertion.malformed-predicate` | error | Predicate form invalid or incompatible value type |
| `assertion.malformed-block` | error | The `assertions:` block, or one table/column/query entry within it, does not match §1.2's shape, or names a key §1.2 does not define |
| `assertion.row-count-mismatch` | error | `row_count` predicate failed |
| `assertion.null-rate-mismatch` | error | `null_rate` predicate failed |
| `assertion.null-count-mismatch` | error | `null_count` predicate failed |
| `assertion.cardinality-mismatch` | error | `cardinality` predicate failed |
| `assertion.cardinality-ratio-mismatch` | error | `cardinality_ratio` predicate failed |
| `assertion.classification-mismatch` | error | `classification` predicate failed |
| `assertion.distribution-mismatch` | error | `distribution` predicate failed |
| `assertion.accepted-values-violated` | error | `accepted_values` set predicate failed |
| `assertion.looks-like-mismatch` | error | `looks_like` predicate failed |
| `assertion.candidate-key-mismatch` | error | `candidate_key` predicate failed |
| `assertion.sql-type-mismatch` | error | a `sql_type` predicate failed, **or** an `expect: 0` query returned a first value no integer can be read off — non-numeric, boolean, or non-finite |
| `assertion.nullable-mismatch` | error | `nullable` predicate failed |
| `assertion.range-out-of-bounds` | error | `range.min` / `range.max` predicate failed |
| `assertion.percentile-mismatch` | error | `percentiles.<key>` predicate failed |
| `assertion.freshness-mismatch` | error | `freshness.classification` predicate failed |
| `assertion.freshness-age-mismatch` | error | `freshness.max_age_days` predicate failed |
| `assertion.duplicate-query-name` | error | Two queries share the same `name` |
| `assertion.sql-non-zero` | error | `expect: 0` query returned non-zero |
| `assertion.sql-non-empty` | error | `expect: empty` query returned rows |
| `assertion.sql-empty-result` | error | `expect: 0` query returned zero rows |
| `assertion.sql-execution-error` | error | DB raised an error executing the query |
| `drift.schema-changed` | error | `dbprint check --online` re-extraction found a change of shape — any diff event kind except `statistic_changed` and `table_row_count_changed` |
| `drift.statistic-changed` | error | `dbprint check --online` re-extraction found a `statistic_changed` or `table_row_count_changed` event — the committed print's data moved |
| `privacy.redaction-not-applied` | error | Offline `dbprint check` found a committed column whose `redacted` marker the current `redact` rules would set otherwise — rules added, removed or changed since the table was profiled |

Severity column shows the DEFAULT. SQL assertions may downgrade per §4.2. The two `drift.*` codes are emitted by `check --online`'s drift phase (§6.2), and `privacy.redaction-not-applied` by offline `check` reading `.dbprint.yaml` beside the committed files; neither comes from an assertion evaluator, and neither is an `assertion.*` value — `spec_ref` points here regardless.

### 5.3 Ordering

Issues are ordered by `(path, code)` lexicographic, matching the conformance ordering rule from SPEC §6.6. Deterministic across runs.

### 5.4 Run-all-then-report

Evaluators MUST evaluate every assertion before returning. A failure on one assertion MUST NOT short-circuit evaluation of subsequent assertions. Matches the conformance suite run-all-then-report principle from SPEC §6.5.

---

## 6. Evaluation modes

### 6.1 Offline mode

`dbprint check` (no flag) evaluates:

1. Structural checks — manifest presence, artifact presence, orphans, conformance, freshness.
2. Statistic assertion predicates against the committed `statistics.yaml`.

SQL assertions are NOT executed in offline mode (no live DB connection) — but the `queries:` block is still parsed and validated per §1.2, since that is a property of the configuration, not of the database. A SQL assertion whose shape is malformed (a missing `name`/`sql`, an invalid `expect`, a duplicate `name`) emits `assertion.malformed-block` or `assertion.duplicate-query-name` offline, the same as it would online; only the query's *execution* — and therefore `assertion.sql-non-zero`, `assertion.sql-non-empty`, and the diagnostic codes in §3.5 — is offline-skipped.

### 6.2 Online mode

`dbprint check --online` evaluates the offline set, then:

1. Drift detection against the live database — both a change of shape and a moved statistic; see §5.2's two `drift.*` codes.
2. Statistic assertion predicates against live re-extracted statistics.
3. SQL assertions against the live database.

A structural failure found offline — a conformance error or a stale print — means there is nothing worth comparing, and suppresses this phase; an *assertion* failure found offline does not, since the print itself is still well-formed and fresh. The two are independent questions, and §6.3's precedence decides which exit code a run reports when both are true; both findings are reported.

### 6.3 Exit code mapping

| Code | Trigger | Mode |
|---|---|---|
| 0 | All structural checks pass; all evaluated assertions pass (warnings allowed) | offline + online |
| 1 | Structural failure (manifest malformed, artifact missing, orphan, conformance error), or `privacy.redaction-not-applied` | offline + online |
| 2 | Staleness — print older than max-age threshold | offline + online |
| 3 | Drift detected — `drift.schema-changed`, `drift.statistic-changed`, or both | online only |
| 4 | Connection error (DB unreachable, auth failed) | online only |
| 5 | Partial extraction — the connection was reached but some tables could not be re-extracted; the ones that did are still compared and reported normally — or the committed manifest names a table the last `generate` run could not profile (its `failed_tables`) | offline + online |
| 6 | At least one `error`-severity assertion failed — a statistic assertion predicate, or a fault in the `assertions:` block itself — a block-shape, unknown-key or duplicate-name fault | offline + online |

When several conditions co-occur, the exit code is the first of 1, 4, 5, 6, 3, 2 that applies. SQL assertion execution errors emit `assertion.sql-execution-error` Issues, not exit code 4 — the DB connection succeeded; the QUERY failed.

---

## 7. Forward compatibility

Consumers MUST tolerate:

- **Unknown predicate forms**: a YAML structure under `<stat>:` not matching any of the forms in §2.1. Evaluators tolerant of unknown forms SHOULD skip with `assertion.malformed-predicate`; strict evaluators MAY accept a form whose semantics this document does not define.
- **Unknown SQL `expect` values**: values beyond `0` and `empty`. Evaluators MUST emit `assertion.malformed-block` and skip; additional values (`equals N`, `greater_than N`) are not defined.
- **Unknown keys** at any level of the block: reported per §1.2; every recognised sibling is still evaluated.
- **Unknown `severity` values**: treat as `warning` by default.
- **Unknown Issue codes** emitted by downstream tools: pass through unchanged.

The statistic assertion vocabulary and the SQL assertion `expect:` value set MAY grow in MINOR releases (additive only). Existing codes' semantics MUST NOT change within a MAJOR version.

---

## Cross-references

- [`format/v1/SPEC.md`](format/v1/SPEC.md) — format specification for `statistics.yaml`, `relationships.yaml`, `manifest.yaml`, `diff.yaml`
