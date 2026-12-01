# dbprint — internal architecture

Internal design reference for the dbprint reference implementation. Describes how the source tree is organized, how the pieces fit together at runtime, and the patterns each subsystem follows.

The format itself — the externally normative artifact this implementation produces — is specified in [`format/v1/SPEC.md`](format/v1/SPEC.md). The spec governs the on-disk contract; this document governs the code that produces and validates conformant output. Where this document and the spec appear to overlap, the spec is authoritative.

Audience: engineers working on this codebase. Not end users (they read the package README and the CLI help). Not other format producers (they read the spec).

---

## 1. Module map

This map is maintained by hand. It is not generated from the tree and nothing checks it, so when a package is added the map has to be updated in the same change. Treat a mismatch as a bug in this document, not in the code. The layering rule below is different: `just lint` runs `lint-imports` over one contract per rule (`[tool.importlinter]` in `pyproject.toml`), so an import that breaks it fails.

```
.
├── src/dbprint/
│   ├── cli/                                # Click + rich-click CLI surface
│   │   ├── main.py                         #   root command + subcommand wiring
│   │   ├── commands/                       #   one module per subcommand
│   │   ├── rendering/                      #   TTY (Rich panels) vs piped (plain lines)
│   │   ├── adapter_registry.py             #   adapter-name -> adapter class lookup
│   │   ├── engine_setup.py                 #   credentials -> adapter -> Engine, for one connection
│   │   ├── options.py                      #   the shared --project locator + remote helpers
│   │   ├── run_log.py                      #   per-run log under ~/.dbprint/logs/, 3 kept
│   │   └── selection.py                    #   one table's selection against committed manifests
│   ├── config/                             # On-disk configuration loaders
│   │   ├── project.py                      #   .dbprint.yaml dataclasses + discovery
│   │   ├── project.schema.json             #   the packaged .dbprint.yaml JSON Schema
│   │   ├── validation.py                   #   strict validation against it, every problem at once
│   │   ├── merge.py                        #   the one merge rule: maps by key, later wins, lists replace
│   │   ├── read.py                         #   profile.read resolution: one mode per object type
│   │   ├── connections.py                  #   ~/.dbprint/connections.yaml + env + .env
│   │   ├── duration.py                     #   the single-unit Nd/Nh/Nm/Ns grammar every duration setting reads
│   │   ├── remote.py                       #   git-address --project: parse, then clone into a cache
│   │   ├── resolution.py                   #   implicit connection resolution
│   │   └── selectors.py                    #   fnmatch-based include/exclude matching
│   ├── adapters/                           # Database adapters
│   │   ├── base.py                         #   Adapter ABC, SqlAdapter, intermediate dataclass types
│   │   ├── errors.py                       #   QueryFailed - statement + params on failure
│   │   ├── dialect.py                      #   per-adapter SQL dialect: what it accepts, how it spells it
│   │   ├── statements.py                   #   statistics statements shared by the SQL adapters
│   │   ├── identifiers.py                  #   fold, quote and select tables; the physical-identity registry
│   │   ├── driver.py                       #   sessions, server credentials, install hints, connect failures
│   │   ├── interrupt.py                    #   Ctrl-C as run state, read by the statement seam and the commit
│   │   ├── sql_layout.py                   #   SQL assembly, layout-key splitting, DDL line trimming
│   │   ├── pg_catalog.py                   #   catalog reads Postgres and Redshift share: the FK read
│   │   ├── trace_context.py                #   per-statement SQL tracing into the run log
│   │   ├── mock.py                         #   deterministic in-memory adapter (for tests)
│   │   ├── postgres/                       #   concrete adapter package
│   │   ├── mysql/                          #   concrete adapter package
│   │   ├── snowflake/                      #   concrete adapter package
│   │   ├── duckdb/                         #   concrete adapter package - in-process, no server
│   │   ├── clickhouse/                     #   concrete adapter package - refuses an unmaterialized sample
│   │   ├── redshift/                       #   concrete adapter package - refuses an unmaterialized sample
│   │   ├── databricks/                     #   concrete adapter package - degrades to an unmaterialized sample
│   │   ├── bigquery/                       #   concrete adapter package - refuses an unmaterialized sample
│   │   └── sqlite/                         #   concrete adapter package - in-process, file opened read-only
│   │       (each package: rendering.py      #   the vendor's one per-type SQL rendering)
│   ├── engine/                             # Orchestration layer
│   │   ├── orchestrator.py                 #   Engine.generate() top-level flow
│   │   ├── pool.py                         #   per-session worker threads for one connection's tables
│   │   ├── staging.py                      #   a run's writes, staged beside the print and committed together
│   │   ├── writer.py                       #   atomic per-table writes
│   │   ├── relationship_graph.py           # two-pass refers_to -> referenced_by
│   │   ├── inference.py                    #   joins inferred from column naming and measured from sketches
│   │   ├── diff.py                         #   baseline-vs-target change-event computation
│   │   ├── carried.py                      #   the committed print a run starts from, and what it carries
│   │   ├── catalog_only.py                 #   whether an object is described from the catalog alone
│   │   ├── baseline.py                     #   readers of a manifest's shape; PrintReader parses each file once
│   │   ├── manifest_builder.py             #   assemble manifest.yaml from per-table state
│   │   ├── freshness.py                    #   max-age parsing + staleness evaluation
│   │   ├── thresholds.py                   #   per-table freshness thresholds without a database
│   │   ├── context_assembler.py            # per-table fragment builder for `dbprint context`
│   │   ├── table_readings.py               #   table-level facts every consumer surface states one way
│   │   ├── value_list.py                   #   a column's value list as every surface reads it
│   │   ├── value_resolution.py             #   a phrase resolved against one column's values (MCP.md 4.7)
│   │   ├── token_budget.py                 #   char/4 token approximation + section-priority selector
│   │   ├── context_terms.py                #   the labels a Markdown reply prints, and its Terms legend
│   │   ├── explain.py                      #   what one table resolves to, for `dbprint config explain`
│   │   ├── annotate_skill.py               #   the packaged annotation skill's steps, for `dbprint annotate`
│   │   ├── lineage.py                      #   derived_from traced from a dbt manifest (the [dbt] extra)
│   │   ├── notes_synthesis.py              #   per-classification Notes templates
│   │   ├── reading_guide.py                #   the reading.md written into every print
│   │   ├── yaml_dumper.py                  #   deterministic YAML emission
│   │   └── result.py                       #   request/result dataclasses + exit-code vocabulary
│   ├── assertions/                         # `dbprint check` assertion DSL
│   │   ├── parser.py                       #   assertion block -> AssertionSet
│   │   ├── statistic.py                    #   stat predicates against statistics.yaml
│   │   ├── sql.py                          #   SQL queries via Adapter.execute_query
│   │   └── issue.py                        #   assertion issue codes
│   ├── conformance/                        # Format validator (consumed by tests + CI)
│   │   ├── __init__.py                     #   validate_print() entry + Issue export
│   │   ├── issue.py                        #   Issue dataclass
│   │   ├── yaml_utils.py                   #   YAML load + datetime normalization
│   │   ├── layout.py                       #   directory layout checks
│   │   ├── schema_validation.py            #   JSON Schema dispatcher
│   │   ├── format_version.py               #   format_version field checks
│   │   ├── manifest.py                     #   manifest cross-checks
│   │   ├── statistics.py                   #   per-classification invariants
│   │   ├── relationships.py                #   array-length, reciprocity + mirror agreement
│   │   ├── diff.py                         #   diff invariants + summary counts
│   │   ├── ddl.py                          #   ddl.sql sanity checks
│   │   ├── column_annotations.py           # statistics.annotations.yaml invariants + stale-key check
│   │   ├── relationship_annotations.py     # relationships.annotations.yaml invariants
│   │   └── progress.py                     #   per-pass validation progress events
│   ├── mcp/                                # MCP server (gated on the [mcp] extra)
│   │   ├── state.py                        #   served-connection resolution
│   │   ├── parse_cache.py                  #   parsed files kept across calls, re-checked against disk
│   │   ├── resources.py                    #   resource URI handlers (pure)
│   │   ├── reference.py                    #   packaged spec and guide lookup, backing get_reference
│   │   ├── paging.py                       #   cursor paging under a character bound (MCP.md 4.8)
│   │   ├── tools.py                        #   tool handlers (pure)
│   │   ├── instructions.py                 #   the connect-time instructions, naming what is served
│   │   ├── server.py                       #   the only module importing the MCP SDK
│   │   └── errors.py                       #   McpError + JSON-RPC code mapping
│   ├── spec/                               # Normative helpers + packaged schemas
│   │   ├── classification.py               #   the SPEC classification priority chain
│   │   ├── looks_like.py                   #   the SPEC looks_like detectors
│   │   ├── sensitivity.py                  #   the SPEC must-not-leave-the-database category detector
│   │   ├── secret_formats.py               #   the recognised secret formats the credential detector reads
│   │   ├── catalog_secrets.py              #   credential masks for catalog text a print publishes
│   │   ├── redaction.py                    #   the SPEC cell-value redaction primitives
│   │   ├── statistics_matrix.py            #   required/forbidden fields per classification
│   │   ├── artifacts.py                    #   a print's filenames and the manifest entries a reader follows
│   │   ├── links.py                        #   links a print's files hold that lead outside the print
│   │   ├── authored.py                     #   an annotation file is read only when it matches its schema
│   │   ├── profile.py                      #   the manifest's recorded profile and the measurements it disables
│   │   ├── absence.py                      #   what an absent field means, read by every consumer
│   │   ├── scope.py                        #   what a scoped file's statistics cover, read by every consumer
│   │   ├── coverage.py                     #   values_coverage arithmetic + its markers
│   │   ├── normalization.py                #   the key normalized_cardinality and spelling groups fold with
│   │   ├── parts.py                        #   part paths: parse, canonical spelling, parent, which to keep
│   │   ├── spatial.py                      #   a spatial column's geometry and extent, folded from groups
│   │   ├── distribution.py                 #   the SPEC distribution verdicts
│   │   ├── temporal_range.py               #   temporal range bounds + span
│   │   ├── temporal_age.py                 #   freshness age against the artifact's own clock
│   │   ├── drift.py                        #   every recorded field's drift family, and the diff's summary counters
│   │   ├── fqn.py                          #   the FQN syntax: its one join and split, and a table's directory
│   │   ├── edges.py                        #   an edge's detection and address, and which verdicts bind
│   │   ├── rejection.py                    #   the inferred fields a human rejected, and what a reader withholds
│   │   ├── epoch.py                        #   epoch-encoded integer detection + unit
│   │   ├── sketch.py                       #   KMV sketch construction + containment
│   │   ├── percentiles.py                  #   percentile/bound coherence past float64's exact range
│   │   ├── rounding.py                     #   SPEC 2.2.6 rounding and the positional number text
│   │   ├── value_text.py                   #   the published scalar text of a value + the SPEC 2.2.4 order key
│   │   ├── predicate.py                    #   assertion predicate AST + evaluation (ASSERTIONS.md 2.1)
│   │   ├── artifact_yaml.py                #   the one YAML parser every artifact read goes through (libyaml)
│   │   └── v1/                             #   Packaged JSON Schemas (shipped with the wheel)
│   │       ├── statistics.schema.json
│   │       ├── relationships.schema.json
│   │       ├── manifest.schema.json
│   │       ├── diff.schema.json
│   │       ├── statistics_annotations.schema.json
│   │       ├── relationships_annotations.schema.json
│   │       └── manifest_annotations.schema.json
│   └── docs/                               # Browsable HTML site (gated on the [docs] extra)
│       ├── catalogue.py                    #   pure reader: connections, tables, artifacts off disk
│       ├── view.py                         #   pure presentation: view models for every page
│       ├── diagram.py                      #   pure Mermaid flowchart source for one table
│       ├── web.py                          #   the only Flask importer: app factory, routes, filters
│       ├── build.py                        #   static site crawler (Flask test client, no port)
│       ├── templates/                      #   Jinja templates (base, index, schema, table)
│       └── static/                         #   app.css, app.js, vendor/mermaid.min.js
└── tests/                                  # Pytest tree mirroring src layout
    ├── conformance/
    ├── adapters/
    ├── assertions/
    ├── config/
    ├── engine/
    ├── cli/
    ├── mcp/
    ├── spec/
    ├── docs/
    ├── consumer/                           # what each consumer surface (context, MCP, docs site) states of a print
    ├── fixtures/                           # shared print fixtures
    ├── integration/                        # end-to-end against an ephemeral local cluster
    └── live/                               # environment-gated; skipped without live credentials
```

### Package responsibilities

| Package | Owns |
|---|---|
| `cli` | Argument parsing, TTY detection, progress rendering, exit-code translation. Calls into `engine` (`generate` consumes `Engine.generate()`; `diff` consumes `Engine.compute_diff()`). Knows nothing about SQL or `psycopg`. |
| `config` | Loading `.dbprint.yaml`, merging connection credentials, selector matching. Pure data — no I/O against databases. |
| `adapters` | Talking to one specific database. Returns intermediate Python objects (`TableMeta`, `ColumnStats`, …). Does not write to disk. Each vendor package renders a column type into SQL text only through its `rendering.py` — the type's `TemporalShape` on that engine, SPEC 2.2.4's domain rendering, a string-like column's engine text (`render_text`, the text `length` is measured over and the value it publishes) and SPEC 2.2.14's canonical sketch bytes — so the statistics pass and every statement after it render one type one way. |
| `engine` | Orchestrates: pulls from an adapter, classifies, computes the relationship graph, writes artifacts atomically, computes the diff. Knows the on-disk layout; does not know about Click. |
| `conformance` | Reads a print directory and emits a list of `Issue`s. Consumed by the test suite, optionally by external CI gates. Read-only against the filesystem. |
| `assertions` | Parses the `assertions:` config block and evaluates it. Statistic assertions compare stat predicates against `statistics.yaml`; SQL assertions run user SQL through the adapter. Returns `Issue`s (borrowed from `conformance`) — never raises for a failed assertion. Reaches the database only through a structural protocol, so it imports no adapter. |
| `mcp` | Serves committed prints to MCP clients. `resources.py` / `tools.py` / `state.py` are pure functions over on-disk state; `server.py` is the only module that imports the MCP SDK. Read-only, no database connection; keeps parsed files between calls and re-checks each against disk per call (MCP.md §7.1). |
| `docs` | Renders committed prints as a browsable HTML site (`dbprint docs serve` / `docs build`). `catalogue.py` / `view.py` / `diagram.py` are pure functions over on-disk state, the same split `mcp` uses; `web.py` is the only module that imports Flask. Read-only, no database connection; `docs serve` re-reads from disk per request, while `docs build` serves every page from one load of the print, and what renders in worker processes reads it afresh. |
| `spec` | The normative helpers every producer must agree on: the classification priority chain, the `looks_like` detectors, the must-not-leave-the-database category detector, the cell-value redaction primitives, `absence.py` — what each absent `statistics.yaml` field means (SPEC §7) — and `scope.py` — what a file read over part of its table covers (SPEC §2.2.8); each is the one reading every consumer asks instead of deciding at its own read site. Pure, no I/O — the branch order **is** the spec. The two detectors carry opposite error budgets deliberately: `looks_like` states a shape and is precision-biased, `sensitivity` flags data that must not leave the database and is recall-biased, so a column can carry both and neither is a fallback for the other. |
| `spec/v1` | The JSON Schemas the validator dispatches to. Shipped inside the wheel so external producers can validate without a network fetch. |

### Layering rule

Dependencies flow downward only:

Every arrow below is a Python import. `cli` is the only package that depends on more than two others, because it is the only one that composes a whole command.

```
cli  ->  engine      ->  adapters  ->  (database)
                                   ->  config    (the statistics settings a statement reads)
                                   ->  spec (classification, coverage, distribution, temporal range)
                     ->  config    ->  spec (the redact vocabularies)
                     ->  spec, spec/v1
     ->  adapters    (registry only: name -> adapter class)
     ->  config
     ->  conformance ->  spec (the field matrix, the `values_coverage` bound, the predicates annotations carry), spec/v1
     ->  assertions  ->  conformance (borrows the Issue type), spec (absence, the scope reading, predicates)
     ->  mcp         ->  engine, config, spec
     ->  docs        ->  engine, config, spec (absence, scope)

spec        (normative helpers; imported by every package above it, and by the test suite)
spec/v1     (packaged schema data; imported by conformance and engine)
```

`adapters`, `config` and `conformance` never import from `engine` or `cli`. `conformance` is a leaf: the only code it imports outside itself is `spec` (the pure, stateless helpers every producer already calls) and `spec/v1`'s schema data, read through `importlib.resources`.

Note that `engine` does **not** call the validator — nothing under `engine/` imports `conformance`. Validation is a separate step that `check` runs over an already-written print, which is why `conformance` can stay a leaf and be consumed by external CI without dragging the engine in.

These arrows are narrower than they look, and each is deliberate:

- **`assertions` does not import `adapters`.** A SQL assertion needs to run SQL, but it declares a structural `Protocol` with the single method it uses and accepts anything satisfying it. The dependency is on a shape, not a package, which is what lets the evaluator be tested with a plain callable.
- **`cli -> mcp` is a lazy, function-scoped import.** The MCP SDK ships behind the `[mcp]` extra, so importing it at module scope would make every `dbprint` invocation pay for — and fail without — a dependency that only `serve` needs. The `serve` command imports the package inside the callback and converts the `ImportError` into an install hint.
- **`cli -> adapters` is the registry alone.** `adapter_registry.py` maps an adapter name to its class so a command can construct one; no other CLI module imports an adapter, and none touches SQL. The engine receives a built adapter and stays adapter-agnostic.
- **`cli -> docs` is a lazy, function-scoped import, on the same terms as `cli -> mcp`.** Flask, Markdown and the waitress WSGI server ship behind the `[docs]` extra; `cli/commands/docs.py` imports `dbprint.docs` inside each subcommand's callback and converts the resulting `ImportError` into an install hint. waitress is imported inside `serve()` alone, so `docs build` never loads it.

---

## 2. Adapter protocol

The `Adapter` abstract base class is the single integration surface for a database. Adding support for a new database means implementing this class.

Every SQL engine's adapter subclasses `SqlAdapter` (`adapters/base.py`) rather than `Adapter` directly. It names its package's helper modules and its `Dialect` as class attributes, and `SqlAdapter` forwards each method to the matching module function with the table's identity and connection; a concrete adapter overrides a method only where its engine reads differently — a per-database session (`_handle`), a project argument, a catalog cache. `MockAdapter` stays on `Adapter`.

Every adapter reads an identifier through one shared layer, `adapters/identifiers.py`: the fold, the SPEC 1.5 allowlist and collision rules at table and column grain, and the physical-identity carrier `list_tables` registers and every later statement quotes. A table is addressed by its captured parts, never by splitting its FQN. The FQN itself is built and taken apart only in `spec/fqn.py`, the one place its `.` separator is spelled.

### Abstract methods

```python
class Adapter(ABC):
    def connect(self) -> None: ...
    def close(self) -> None: ...
    def new_session(self) -> Adapter: ...

    def list_tables(self, include: list[str], exclude: list[str]) -> list[TableMeta]: ...

    def extract_ddl(self, fqn: str) -> str: ...
    def introspect_columns(self, fqn: str) -> list[ColumnMeta]: ...
    def read_columns(self, fqn: str, columns: list[ColumnMeta]) -> list[ColumnMeta]: ...
    def introspect_relationships(self, fqn: str) -> list[ForeignKeyMeta]: ...
    def introspect_indexes(self, fqn: str) -> list[IndexMeta]: ...
    def introspect_unique_keys(self, fqn: str) -> list[UniqueKeyMeta]: ...
    def extract_comments(self, fqn: str) -> CommentsMeta: ...
    def estimate_row_count(self, fqn: str) -> int | None: ...

    def compute_base_statistics(
        self,
        fqn: str,
        columns: list[ColumnMeta],
        config: StatisticsConfig,
        scope: TableScope | None = None,
    ) -> tuple[TableCounts, PhaseA]: ...

    def compute_column_statistics(
        self,
        fqn: str,
        columns: list[ColumnMeta],
        config: StatisticsConfig,
        counts: TableCounts,
        base: dict[str, BaseStats],
        fk_source_columns: frozenset[str],
        *,
        suppress_values: frozenset[str] = frozenset(),
        on_column: ColumnProgress | None = None,
        scope: TableScope | None = None,
    ) -> PhaseB: ...  # the stats mapping, plus the columns no statement could measure

    def sample_values(
        self, fqn: str, column: str, n: int, scope: TableScope | None = None
    ) -> list[Any]: ...

    def execute_query(self, sql: str) -> list[tuple[Any, ...]]: ...

    def default_collation(self) -> str: ...

    def introspect_physical_layout(self, fqn: str) -> PhysicalLayout | None: ...

    def introspect_merging(self, fqn: str) -> TableMerging | None: ...

    def introspect_view_dependencies(self) -> dict[str, tuple[str, ...]] | None: ...

    def compute_null_patterns(
        self,
        fqn: str,
        columns: list[ColumnMeta],
        config: StatisticsConfig,
        counts: TableCounts,
        base: dict[str, BaseStats],
        scope: TableScope | None = None,
    ) -> NullPatterns | None: ...

    def probe_grain(
        self,
        fqn: str,
        columns: list[ColumnMeta],
        counts: TableCounts,
        candidates: tuple[tuple[str, str], ...],
        scope: TableScope | None = None,
    ) -> tuple[tuple[str, str], ...]: ...

    def probe_timeline(
        self,
        fqn: str,
        columns: list[ColumnMeta],
        counts: TableCounts,
        column: str,
        unit: Literal["day", "week", "month"],
        scope: TableScope | None = None,
    ) -> tuple[tuple[str, int], ...]: ...

    def compute_populated_windows(
        self,
        fqn: str,
        columns: list[ColumnMeta],
        counts: TableCounts,
        anchor_column: str,
        subject_columns: tuple[str, ...],
        scope: TableScope | None = None,
    ) -> dict[str, tuple[str, str]]: ...

    def probe_dependencies(
        self,
        fqn: str,
        columns: list[ColumnMeta],
        counts: TableCounts,
        base: dict[str, BaseStats],
        candidates: tuple[tuple[str, str], ...],
        scope: TableScope | None = None,
    ) -> dict[tuple[str, str], float]: ...

    def compute_key_sketch(
        self, fqn: str, column: str, sql_type: str, kind: SketchKind, k: int
    ) -> tuple[int, ...]: ...

    def compute_normalized_cardinality(
        self, fqn: str, column: str, sql_type: str, scope: TableScope | None = None
    ) -> int: ...
```

Every method above is abstract: a subclass missing any one of them fails at instantiation, not at the call site.

**Statistics come in two calls, and the engine works between them.** Phase A yields the table's counts plus each column's `null_count` and `cardinality`; Phase B issues the classification-specific statements. The engine classifies from Phase A, samples, and runs `looks_like` and the sample's `sensitivity` — then names in `suppress_values` the columns whose value enumeration Phase B must not issue. A prose column's list is the case that needs it: the grouped scan behind a value list is among the most expensive statements a profile runs, and after Phase B it is already paid for. Once Phase B returns, `credential`'s format route folds in the literals the file will publish and redaction is resolved from that verdict, so a rule naming `credential` withholds a key the sample never drew.

**Phase A is issued in batches, because an engine compiles the whole statement before it reads a row.** It builds one aggregate expression per statistic per column — seven for a string-like column, five for a numeric one — so the statement grows with the table's width, and past some width an engine can spend longer compiling than it allows itself. `batched_by_cost` in `adapters/base.py` groups columns to a shared expression budget, and one driver, `run_phase_a`, owns the control flow for every adapter: batching, failure isolation, the row count and the exact recount. An adapter supplies only what is vendor-specific — the statement for a batch, the cost of a column, a null-count read, and, on the four that estimate, the recount statement. The row count is read once, by the first group, and reused: it is the denominator every ratio in the file is computed against, so taking it per group would manufacture a disagreement the format has rules for. Each group still counts the rows for itself, because the clamp that stops an approximate distinct count exceeding the non-null rows must bound a measurement by the read it came from rather than by a foreign one — so on a table taking writes a later group's cardinality can exceed the published count, which is the cross-read disagreement §2.2.4 already tolerates.

**A statement every engine emits in one shape is written once.** `adapters/statements.py` builds each such statistics statement; an adapter hands it the source, its column operands and a rendering, and its `Dialect` declares how the engine spells what differs — the row count, the text a count tie breaks on, a pair's distinct count, grouping by position or by alias. Turning the rows into `ColumnStats` is `adapters/base.py`'s, beside `run_phase_b`. An adapter keeps what only its engine decides: the Phase A statement, the numeric and temporal aggregates, and sampling.

A group that fails does not fail its table. The driver retries its columns one statement each, and a column still failing gets a null-count read alone, since `null_count` and `null_rate` are required on every column even under `unmeasured`. Such a column comes back in `PhaseA.unmeasured` with that count; the engine classifies it from its type, names the fields it lost, keeps it out of every later pass, and names `null_patterns` and `dependencies` unmeasured for the file, because both describe every column at once. Only a column whose null-count read fails too fails the table.

The split exists because that decision cannot move into the adapter. `looks_like` is defined in `dbprint.spec`, and `adapters` does not import it (see the layering rules below) — so the ordering, rather than the layering, is what gives way.

`compute_statistics` remains on the ABC as a **concrete** method running the two in order. Adapters implement the halves and inherit it; every caller with nothing to decide between the phases still uses it, including the contract battery and the dialect sweep.

`materialize_scope` and `release_scope` are concrete for a different reason: they are a capability, not a measurement. The default declines — returning the scope untouched — so an adapter that cannot write, or has nothing to gain from writing, needs no code at all and an implementation outside this repository does not break when the pair appears. Every shipped adapter overrides them; see Row-level narrowing below for what the copy buys.

`TableCounts` carries `row_count`, `rows_scanned` and `row_count_method`. `rows_scanned` is what every ratio in a narrowed print is computed against, and it is `row_count` unless `scope` narrowed the read. Under a scope the two are obtained separately, the count from the catalog and the scanned figure from the read, so they may coincide without the read having been full — and `row_count_method` records which way the count was obtained, because a narrowed read over a table the catalog cannot size counts exactly rather than estimating.

`execute_query` is the seam the SQL assertion evaluator runs user SQL through. It is abstract like the rest, and its argument is the text the user wrote — one statement or several — rather than a value the engine assembled; it answers with the last statement's rows and raises `NoResultSet` when that statement returns none. The other place user-authored SQL reaches an adapter is `scope.filter`, which is a predicate rather than a statement — see Row-level narrowing below.

### Intermediate dataclass types

Adapters do not return artifact-shaped dicts. They return typed intermediate records; the engine converts those into the on-disk YAML/SQL artifacts specified by [`format/v1/SPEC.md`](format/v1/SPEC.md). The boundary keeps adapters database-aware but format-naive — the same intermediate types feed every adapter.

| Type | Fields (summary) |
|---|---|
| `TableMeta` | `fqn`, `type` (`table` / `view` / `matview`), namespace path components, `external` (rows live in another system), `opt_in_only` (profiled only under a rule's explicit `read.tables.mode`; never published), `required_filter` (the vendor option and partitioning column a read must filter on; such an object is read only under a `filter` mode) |
| `ColumnMeta` | `name` (always lowercase — the artifact's map key), `sql_type`, `nullable`, `default`, ordinal position, `physical_name` (catalog spelling, only when it differs from `name`), `classify_as` (the built-in a user-defined type resolves to — a Postgres domain's base type, or `anyenum`/`anyrange`/`anymultirange`; classification and every adapter's routing read `classified_type`, while `sql_type` stays the declared name). The engine refuses a table two of whose columns fold to one `name` (SPEC 1.5.2) |
| `ForeignKeyMeta` | `column` (array), `target_table`, `target_column` (array), `on_delete`, `on_update`, `constraint_name`, `detection` — `declared` for an edge read from the catalog (the default, so an adapter never sets it), `inferred` for one the engine derived from column naming, and `measured` for one it proposed from two columns' sketches |
| `IndexMeta` | `name`, `columns` (ordered array), `unique`, `type` (adapter-native: `btree`, `gin`, …) |
| `UniqueKeyMeta` | `columns` (ordered array), `primary` — one declared-unique group and whether the schema named it the primary key |
| `BaseStats` | Phase A per-column output — `null_count`, `cardinality`, `cardinality_method`, `supported`. `supported` is the adapter's own report, not re-derived by the caller: an adapter's unsupported-type list names vendor types the format's own list does not (Postgres's native geometric types, `xml`), so the engine stamps a declined column `unsupported` whatever either list says of its type name. A declined column enters no statement but the null-count read: `run_phase_a`'s `declines` hook keeps it out of every batch and recount, and a `spatial` or `vector` column takes the same null-count read but stays supported, described by its own read (`statements.spatial`, `statements.vector`) in place of Phase B; and a type with a lossless comparable form (Postgres `money`/`json`, Databricks `variant`, BigQuery `JSON`) is read through its adapter's `render_operand` in every comparing statement instead. Adapters keep no type-family tuples: the shared `pre_classify` in `adapters/base.py` is "declined, else `classify()`", and every adapter's Phase A/B routing asks the shared predicates in `spec/classification.py`. An adapter owns only vendor facts — the types it declines (`_UNSUPPORTED_TYPES`), the vendor spellings it profiles as `text` by representability (`_TEXT_TYPES`), and rendering routes. The two lists together are its `KNOWN_TYPES`, which `Adapter.recognises_type` reads so the engine can warn about a type nobody names |
| `PhaseA` | Phase A's whole result — `stats` per measured column, `unmeasured` mapping each column no statement could measure to the null count a narrower read still obtained, the batch failures behind them, and a failed recount's cause. The engine warns from the failures; the adapter does not log |
| `CommentsMeta` | `table` (str / None), `columns` (dict name -> str) |
| `ColumnStats` | The classification-dependent payload — see [§2.2 of the spec](format/v1/SPEC.md#22-statisticsyaml) for the field matrix. Every value-bearing field (`values`, `range`, `percentiles`, timeline buckets, populated windows) holds only `None`, `bool`, `int`, `float`, `Decimal` or `str`, produced by `spec.rounding.measured_value`, which raises `UnrepresentableValue` for any other driver type and fails the table |
| `PartStats` / `ColumnParts` | One descent's result ([SPEC 2.2.18](format/v1/SPEC.md)): each chosen part's `ColumnStats` over its own `occurrences`, with its samples and `size` — and, on a key set, the `spells` a member step beside it would spell — plus how many paths the descent found. `Adapter.profile_parts` returns one `ColumnParts` per column it descends into and defaults to none; the engine calls it per column after Phase B while `max_parts` is positive, then classifies, detects, redacts and serializes each part through the column path. `adapters.base.descend` is the shared walk: a kind-specific `children` step turns a `PartSource` (path, type, one-row-per-occurrence source) into its children, and `spec.parts.select_parts` chooses which to profile, so an array of records composes without either step knowing the other. `SqlAdapter.profile_parts` descends through the stats module's `ARRAYS` reads (the element source, size, distinct count and norm of an array), `RECORDS` reads (a record's or union's members and the source of each, held where its parent is non-null or its tag names it), `MAPS` reads (a map as one row per entry, its keys pre-cut to `max_parts` by one grouped statement and each key compared as a literal only once its key set is known to be open) and `DOCUMENTS` reads (a JSON document's objects as entries and arrays as elements, each part typed by the names its values hold and read through the matching scalar reader), counts a node's occurrences as its derived source's rows, and profiles each chosen part with the module's `profile_part` — its own Phase A and Phase B rerun over that source as a synthetic column `v`, so a part is measured by the code that measures a column. `Adapter.document_types` counts each `json` column's values by engine type name, which the engine reads whatever `max_parts` is |
| `StatisticsConfig` | Input bundle: `enumeration_threshold`, `top_n_values`, `top_n_null_patterns`, `looks_like_sample_size`, `percentiles`, `max_parts`, `max_part_depth` — built per table by `ProfileConfig.adapter_config()`, a switched-off `looks_like` or `parts` arriving as a zero bound |

### Cardinality measurement

`cardinality_method` (part of `BaseStats`, [§2.2.2 of the spec](format/v1/SPEC.md#222-universal-per-column-fields)) records how a column's distinct-value count was obtained, and the adapters split two ways on it.

Four reach a cheap population-level estimate instead of scanning the distinct set: Postgres reads the planner's stored `n_distinct` from `pg_stats` — the inherited row for a table with inheritance children; Snowflake and BigQuery compute an HLL sketch via `APPROX_COUNT_DISTINCT`, ClickHouse via `uniqCombined64`. All four report `approximate` for that estimate, and all four re-probe a near-unique column exactly — one `COUNT(DISTINCT)` statement per table, after every batch, once the estimate crosses a threshold close to the row count — because an estimation error near that boundary is exactly where it would flip a `candidate_key` verdict.

MySQL, Redshift, Databricks, duckdb and SQLite publish `exact` unconditionally: the first three expose no stored per-column distinct-value estimate to read, SQLite has no approximate distinct count at all, and duckdb's `approx_count_distinct` errs by tens of percent on large tables while its in-process exact count stays cheap, so `compute_column_statistics` issues a `COUNT(DISTINCT)` for every column on every table there — not a choice between two paths, because only one exists. Measured on MySQL against a multi-million-row table, that statement costs single-digit seconds per column and scales with cardinality and value width; on a wide table the cost is paid once per column, every run, regardless of table size.

The asymmetry is load-bearing for anyone reading a print from one of those five: `approximate` never appears there, and `exact` does not carry the same weight it carries on the other four — it means "the only measurement this adapter has," not "counted because the population was small enough to count."

### Row-level narrowing and sampling

A `TableScope` narrows what a table's statistics describe: a fraction or a predicate, never both (SPEC 2.2.8). Each adapter applies it in exactly one place — the source expression every statistics query selects `FROM` — and `sample_values` draws from that same expression.

**One table's profile issues on the order of `1 + C + 2N + 2M` statements against that expression, and reusing the text is not reusing the rows.** A sampling construct draws again every time it is evaluated, so the fields of one `statistics.yaml` can describe different rows on a table nobody wrote to — and `values_coverage` is a listed sum over `rows_scanned - null_count`, an identity that holds only when both sides came from the same rows. So a sampled table is read once into a session-lifetime copy (a real, self-expiring dataset table on BigQuery instead, which has no session-scoped relation to copy into), and every statement after that reads a name: `materialize_scope` creates it and puts its name on the scope, `_source` returns that name instead of a sampling construct, and `release_scope` drops it. The engine wraps the three statistics calls in the pair, and the copy is producer-internal — `TableScope.materialized` never reaches an artifact, because SPEC 2.2.8 forbids recording how the sample was drawn.

Three things bound it. The copy costs a write, so it is refusable: the table's resolved `profile.read.tables.materialize` turns it off, and a refused `CREATE TEMPORARY TABLE` is caught the same way. What happens next turns on whether the adapter's per-statement fallback can be seeded into agreement across statements (`Adapter.SAMPLE_FALLBACK_COHERENT`) — a coherent adapter degrades to the seeded path below with a warning; one that is not refuses the table outright, naming the connection key and the adapter's own limitation, rather than publish a file whose fields describe different rows. Only a drawn fraction is copied — a full scan has nothing to copy, and a predicate selects the same rows however often it is evaluated (`TableScope` rejects a `materialized` without a `sample`). And the copy holds the sampled fraction only, for the session, so it is gone when the run ends — except on BigQuery, which has no session-scoped table at all: its copy is an ordinary dataset table instead, bounded by an expiration set at create time rather than by session teardown (see CONFIG.md's per-adapter note).

The sampler adds its own bounded draw on top of that source rather than reading all of it: `SELECT DISTINCT` blocks, so a row limit trims the result and not the scan, and scanning the whole scoped set once per eligible column is the cost a scope exists to avoid. The scoped source decides *which* rows are eligible; the sampler's own draw decides *how many* of them it reads, sized from the scoped estimate. A draw returning fewer than `MIN_SAMPLE_DRAW` values is re-taken over the scoped set directly, which is what keeps a selective predicate from yielding a near-empty draw with nothing recording it.

A path decision must not itself cost a scan: every adapter but duckdb, ClickHouse and SQLite sizes it from a catalog estimate, never `COUNT(*)`. SQLite counts because it keeps no estimate unless `ANALYZE` ran; the other two count, because their counts read row-group or part metadata and deletion markers rather than rows, and their catalog figures keep counting deleted rows. A fraction scales that estimate arithmetically; a predicate does not, because none of these catalogs estimates selectivity, so a filtered read stays on the sampling path and relies on the re-read above.

How the two draws compose is dialect-specific, and the differences are load-bearing:

| | Postgres | MySQL | Snowflake |
|---|---|---|---|
| Copy of the draw | unqualified temp table (`pg_temp`) | `CREATE TEMPORARY TABLE`, and it may not be named twice in one statement | temp table in the profiled table's own schema |
| Scope's fraction | `TABLESAMPLE BERNOULLI(p)` on the base table | `RAND(seed) < p` inside a wrapper | `SAMPLE SYSTEM (p)` on the base table |
| Seed spelling | `REPEATABLE (seed)` | the argument to `RAND` | `SEED (seed)` |
| Seed reaches | both built-in methods | the one reference per statement | `SYSTEM` / `BLOCK` only — never the default `BERNOULLI`, and never a view or subquery |
| Sampler's own draw | folds into the scope's own rate, or becomes a `random()` conjunct when a predicate has wrapped the table | `ORDER BY RAND() LIMIT n * 10` nested inside the scoped source | fixed-size `SAMPLE ROW (n ROWS)` over a subquery-wrapped source |
| Sampler's draw seedable | yes, through the composed rate | no — the nested sort is unseeded | **no** — fixed-size sampling takes no seed |
| Path-decision estimate | `pg_class.reltuples`, summed over an inheritance tree | `information_schema.tables.table_rows` | `information_schema.tables.row_count` |

**A layer on top of all three.** Whichever rows the scope and the sampler's own draw above produce, the distinct values among them are read in a fixed order — `ORDER BY MD5(seed || value)` (Postgres, Snowflake) or `ORDER BY MD5(CONCAT(seed, value))` (MySQL) — rather than storage order, so which values a `LIMIT` keeps does not depend on where they landed in the result (SPEC 4.1.2). This layer is always seeded and reproducible, independent of whether the row-level draw feeding it is: the "Sampler's draw seedable" row above states row *membership*, not the order the surviving distinct values are read in once membership is settled.

**Why a seed at all.** The copy is refusable, so the sampling construct is still what a run reads where the write was declined — and there it is seeded. The seed is derived from the table's normalized FQN, so it is stable without being stored and distinct per table without being coordinated; nothing about it reaches the artifact, which SPEC 2.2.8 requires. It is also what the copy itself is built from, so two runs against an unchanged table copy the same rows wherever the engine honours it.

What the seed does **not** do, on every adapter, is guarantee that two evaluations of one seeded expression read the same rows — and an adapter states which side of that line it is on through `SAMPLE_FALLBACK_COHERENT`. Postgres and duckdb are True: `BERNOULLI` decides membership per row by hashing (block, offset, seed), so an unmaterialized fallback still reads the same rows on every statement. SQLite is True too: its draw is a registered function of the table's seed and the row's rowid alone (the row's values on an object with no rowid), and the copy keeps each row's rowid, so a draw over the copy reads what one over the table does. Databricks is True above its measured runtime floor — `TABLESAMPLE ... REPEATABLE` is coherent on this engine. Snowflake, MySQL, ClickHouse, Redshift and BigQuery are False: none of their per-statement constructs is documented to reproduce a row set on repeat evaluation, so the engine refuses a `sample` scope with no materialized copy on those five rather than publish a file whose fields disagree with each other.

Two consequences worth stating plainly. `TABLESAMPLE` binds to a base table and cannot nest, which is why Postgres has two composition shapes where the others have one — and because BERNOULLI decides membership per row from the seed rather than from a sequence, a narrower rate under the same seed yields a *subset* of the wider draw. Snowflake, by contrast, supports no seed on fixed-size sampling, so `looks_like` there agrees with the rest of the profile at the population level rather than row for row; a test asserting identical rows would be asserting something the adapter cannot do.

**What neither the copy nor the seed is.** They make the statistics agree with each other, not with the table: `row_count_method: approximate` is unchanged, since `row_count` counts the table and is read outside the copy. And an unsampled table is untouched by all of this — there is nothing to copy and no draw to seed, so its statements still observe as many points in time as there are statements. Concurrent writes are a separate cause of the same symptom and are not addressed here.

### Mock adapter

`adapters/mock.py` is a deterministic in-memory adapter constructed from a fixture dict. It returns the dict's contents verbatim from every method. A fixture's `parts` states every part a descent would find (`MockParts`); `profile_parts` walks them through the shared `descend`, so the selection under `max_parts` is the engine's, not the fixture's. Engine tests run against the mock to exercise orchestration without paying the cost of a real database.

### Contract test suite

`tests/adapters/test_base_contract.py` is a parameterized pytest module that any adapter implementation must pass. It asserts what every adapter must answer the same way: `list_tables` honours include / exclude, `extract_ddl` returns a non-empty string for a known table, seeded-literal statistics and day counts, grain, timeline and dependency probes, hash-ordered draws, identifier rejection, the last statement's rows, estimate sentinels, phase-A degradation per column, a relation never enumerated refused, and credentials refused at construction. Every concrete adapter runs through the same battery against its own test substrate (see §10).

### Cursor-factory injection (for testability)

Adapters that talk to managed databases (Snowflake) carry an optional `cursor_factory` constructor parameter. The factory takes the resolved `ConnectionParams` and returns a DB-API-compatible cursor object exposing `execute(sql, params)` / `fetchall()` / `fetchone()` / `close()`. Snowflake's `execute` also takes a `num_statements` keyword, which `execute_query` passes as `0` so assertion SQL of several statements runs in one call; an injected cursor accepts it.

Production callers omit the parameter — the default factory imports the vendor connector lazily (so `dbprint serve` and other extras-gated paths do not pay the import cost) and produces a real cursor. Tests inject a duckdb in-memory connection that satisfies the same interface, exercising the full extraction pipeline without requiring a live account.

The pattern is opt-in: simple-to-host adapters (postgres) skip the factory hook entirely and wrap their library connection directly.

### The statement limit

Every adapter also takes a keyword-only `statement_timeout` (seconds, or `None`), carried into its `ConnectionParams` and applied once per session in `connect()` through the vendor's own setting — never a method called after construction, since the limit is fixed for the adapter's life. `exec_query` marks a driver's timeout on the `QueryFailed` it raises (`timed_out`), and the engine renders that one failure as `timed out after <limit>`; everything else about it is the ordinary failure path. Because the default cursor factories are where the setting lives, the injected test substrates never see it.

The string-literal grammar is pinned the same way, on the two engines that let a session change it: Postgres starts every session with `standard_conforming_strings = on` and refuses one that does not read it back, and MySQL removes `NO_BACKSLASH_ESCAPES` from the session's `sql_mode`. A map or document key read back from the data reaches SQL as a literal (`base.key_literal`), safe only under the grammar its form assumes; every other engine fixes its own.

### Sessions

One adapter instance is one session, used by one thread at a time. `new_session()` returns another unconnected instance on the same target, built from the same parameters and cursor factory, so `connect()` applies the statement limit to it like any other. It shares the identifier maps `list_tables` builds (and `introspect_columns` extends) by reference, and is called only after `list_tables`, which rebinds them. Postgres and Redshift keep their per-database sessions per instance: a sampled table's copy lives on the session that made it, so no two instances may share one.

---

## 3. Engine flow

The engine exposes two public entry points that share the same extract + classify + relationship-graph + diff-compute pipeline:

| Method | Returns | Writes to disk? |
|---|---|---|
| `generate(GenerateRequest)` | `GenerateResult` | yes — per-table artifacts + manifest.yaml + diff.yaml |
| `compute_diff(DiffRequest)` | `DiffResult` | no |

The divergence is at the "write or not" boundary; the shared pipeline body lives in the private `_run_extraction()` helper.

### `generate()` — produce artifacts

```mermaid
sequenceDiagram
    participant CLI
    participant Engine
    participant Config
    participant Adapter
    participant Stage
    participant RGraph as RelGraph
    participant Diff

    CLI->>Engine: generate(connection_name)
    Engine->>Config: load .dbprint.yaml
    Config-->>Engine: ProjectConfig + ConnectionConfig
    Engine->>Config: resolve connection keys
    Config-->>Engine: credentials dict
    Engine->>Stage: open (lock, recover an interrupted run)
    Engine->>Engine: load baseline manifest (if any)
    Engine->>Engine: load dbt manifest (when dbt_manifest is set)
    Engine->>Adapter: connect()
    Engine->>Adapter: list_tables(include, exclude)
    Adapter-->>Engine: [TableMeta, ...]

    Engine->>Adapter: introspect_columns + introspect_unique_keys (matched tables + baseline manifest entries)
    Adapter-->>Engine: naming-inference inventory (skipped objects included)

    loop For each table (up to `parallelism` at once, fault-isolated)
        Engine->>Adapter: estimate_row_count (only when min_rows or read.tables.max_rows is set)
        Engine->>Config: settings_for(fqn, kind, estimate)
        Engine->>Engine: skip if fresh vs max_age and not --force
        Engine->>Adapter: extract_ddl + introspect_* + compute_base_statistics
        Adapter-->>Engine: intermediate records + counts and per-column cardinality
        Engine->>Engine: classify columns per spec priority
        Engine->>Adapter: sample_values (the classifications SPEC 4.1.5 names)
        Engine->>Engine: detect looks_like + sample sensitivity, pick suppress_values
        Engine->>Adapter: compute_column_statistics(suppress_values)
        Adapter-->>Engine: per-column statistics
        Engine->>Engine: fold published literals into sensitivity, resolve redaction
        Engine->>Stage: stage ddl.sql + statistics.yaml
    end

    Engine->>Stage: stage derived_from (dbt lineage), rewriting fresh tables' statistics.yaml
    Engine->>RGraph: resolve(all refers_to)
    RGraph-->>Engine: per-table referenced_by
    Engine->>Stage: stage relationships.yaml per table

    Engine->>Diff: compute(baseline_manifest, current_state)
    Diff-->>Engine: change events + summary
    Engine->>Stage: stage manifest.yaml + diff.yaml, record removals
    Engine->>Stage: commit (marker, then every rename, manifest last)
    Engine->>Adapter: close()
    Engine-->>CLI: GenerateResult
```

### Step-by-step

1. **Load configuration.** Discover `.dbprint.yaml` by walking up from the current working directory. Parse into `ProjectConfig` + per-name `ConnectionConfig`.
2. **Resolve credentials** for the named connection via `config.connections` (env > file > `.env`).
3. **Open the adapter** (`Adapter.connect()`). A failed connect aborts this connection but does not abort sibling connections in a multi-connection run.
4. **Load the baseline manifest** from `prints/<connection>/manifest.yaml` if it exists. The baseline is the "before" side for diff computation and the source of `profiled_at` timestamps for the `max_age` freshness check. For diff computation the baseline tables are hydrated from their per-table `relationships.yaml` and `statistics.yaml`; column structure (`sql_type`, `nullable`) is synthesised from the `statistics.yaml` column entries so column add / remove / type / nullable drift is detectable between existing tables. A baseline whose `scope.rows_scanned` is `0` contributes neither: its `columns` map is empty because nothing was read, so the column and statistic comparisons are skipped for it. `statistics.yaml` carries no column defaults, so the hydrated baseline marks every default unknown and `column_default_changed` never fires from a committed baseline (v1 boundary). A manifest that exists but cannot be read or followed, or is missing while the connection root still holds table directories, stops the run before connecting, with exit 1 and nothing written. Every table the new manifest leaves out loses its producer files at step 12, so a run cannot treat an unreadable baseline as an empty one.
5. **Enumerate tables** via `Adapter.list_tables(include, exclude)`. The adapter applies the selectors at query time when efficient and at the Python boundary otherwise. Listing is the first point an external table is known, so an adapter declaring `EXTERNAL_READ_REFUSED` (its read of one reaches another live database) refuses here, before any table is read, a rule writing a non-`catalog` `read.tables.mode` for one: `ConfigError`, exit 1.
6. **Catalog pre-pass**, once, before the loop. Read the columns and the declared unique keys of every object the inventory needs into the inventory that foreign-key inference resolves against — this run's matched tables, plus whatever the baseline manifest still lists. It covers objects the freshness check will skip and objects a CLI narrowing left unmatched, and that is the point in both cases: an inference universe that shrank to the objects one run happened to profile, or happened to be asked to profile, would classify a column differently for a reason that has nothing to do with the database. With no baseline the universe is exactly this run's matched tables, so a narrowed first run infers nothing extra. Views and matviews are in it because they originate edges; what they may never be is an edge's target. An object whose catalog read fails is registered with whatever was read rather than dropped, so a failure can only ever suppress an edge, never invent one by making some other object's name unambiguous. The pass does not run when no level of the cascade sets `profile.relationships.infer` — not the connection, not any rule — and then nothing infers. Extraction reads each object's columns from this inventory rather than asking the catalog a second time.
7. **Per-table loop** (fault-isolated). With `run.parallelism: N` the engine opens up to N — 1 more sessions through `new_session()` once listing is done, and gives each its own single-thread worker; the catalog pre-pass, this loop and the key-sketch pass each hand the next table to whichever session is free. A table runs start to finish on one session, which then owns it: the normalized-cardinality pass and the release of its sampled copy run there too. Results are put back in listing order before any cross-table step, so every artifact matches a sequential run's, and every unit runs in a copy of the coordinator's context so the statement trace keeps its connection tag. `--fail-fast` stops handing out tables; those in flight finish. At `run.parallelism: 1` everything runs inline on the calling thread.
   - **Size pre-flight**, only when the cascade carries `min_rows` or `read.tables.max_rows` anywhere — a ceiling at any level needs the estimate to derive its fraction. An object no rule reads (a view, an external table, a `catalog`-mode table) is skipped unless a `min_rows` rule that writes its mode names it. Read `Adapter.estimate_row_count` and pass it to `settings_for`, which needs it to decide whether a size-conditioned rule governs this table. It runs before the freshness skip because the condition gates every key a rule carries, `max_age_days` among them. A catalog with no estimate leaves those rules unapplied; a read that raises fails this table alone.
   - **Freshness skip.** A listed table is skipped, unless `--force` was passed, when the one freshness predicate in `engine/carried.py` says its committed print still stands — the same producer version wrote it, its committed producer files are present and parse, it is younger than `max_age_days`, and the profile and redaction it recorded are the ones this run resolves. Mark the table `skipped` in the result.
   - **Extract** via the adapter: DDL, relationships, indexes, comments, statistics, `looks_like` samples. Column metadata comes from the pre-pass inventory, and from the adapter only for an object the inventory holds no columns for. DDL and comments pass through `spec/catalog_secrets` before anything reads them.
   - **Classify** each column per [§3.2 of the spec](format/v1/SPEC.md#32-priority-order-first-match-wins). Classification needs `cardinality_ratio` from the statistics pass, so it runs after extraction.
   - **Assemble artifact dicts** for `statistics.yaml` and (the outgoing half of) `relationships.yaml`. `referenced_by` is filled in by the second pass.
   - **Preserve `description.md` and `statistics.annotations.yaml`** if a prior version exists in the table directory; never overwrite user content.
   - **Stage** this table's artifacts under the run's stage (§4); nothing reaches the print root yet.
   - On any exception, log it and mark the table `failed` in the result. Continue to the next table; the prior on-disk artifacts for the failed table remain intact.
8. **Lineage**, only when the connection names a `dbt_manifest`. The manifest is loaded and parsed before connecting, so an unusable one fails the connection with exit 1 before any table is read. After the loop each re-read model's columns get `derived_from` in their staged `statistics.yaml`, and a fresh table whose traced sources changed has its committed `statistics.yaml` rewritten in place rather than re-read.
9. **Second pass — relationship graph.** Build a reverse index from every table's `refers_to` to populate each table's `referenced_by`. Stage each `relationships.yaml` with the completed graph.
10. **Diff.** Compute the change-event stream by comparing the baseline manifest against the current state. Every change kind specified in [§2.6.6 of the spec](format/v1/SPEC.md#266-per-kind-field-schemas) is produced from this step.
11. **Stage `manifest.yaml`** and **`diff.yaml`**.
12. **Sweep undeclared directories.** Record for deletion the producer-written files in every directory under the connection root the new manifest does not declare; user-authored files are kept, and a directory left empty is removed at commit.
13. **Commit** the stage (§4). Steps 11-13 run only when no matched table was left unattempted, so `--dry-run`, a truncated `--fail-fast` run and `compute_diff()` write and delete nothing.
14. **Close the adapter.**
15. **Return** `GenerateResult` with per-table status, summary counts, elapsed time, and the list of errors.

### `compute_diff()` — diff only, no disk writes

The sibling to `generate()` for `dbprint diff` (and downstream MCP / assertion paths). Same extract -> graph -> diff pipeline; never writes artifacts. Useful when callers want to see what would change without mutating the on-disk print.

```mermaid
sequenceDiagram
    participant CLI
    participant Engine
    participant Adapter
    participant RGraph as RelGraph
    participant Diff

    CLI->>Engine: compute_diff(DiffRequest)
    Engine->>Engine: load baseline manifest
    alt baseline absent
        Engine-->>CLI: DiffResult(exit_code=1)
    end
    Engine->>Adapter: connect()
    alt connect raises
        Engine-->>CLI: DiffResult(exit_code=4)
    end

    Engine->>Adapter: list_tables + the catalog pre-pass (as in generate)
    Adapter-->>Engine: [TableMeta, ...] + naming-inference inventory

    loop For each table (up to `parallelism` at once, fault-isolated)
        Engine->>Adapter: extract_ddl + introspect_* + both statistics phases
        Adapter-->>Engine: intermediate records
        Engine->>Engine: classify columns per spec priority
    end

    Engine->>RGraph: resolve(all refers_to)
    RGraph-->>Engine: in-memory referenced_by index

    Engine->>Diff: compute(baseline_manifest, current_state)
    Diff-->>Engine: change events + summary

    Engine->>Adapter: close()
    Engine-->>CLI: DiffResult(diff_dict, exit_code)
```

Key differences from `generate()`:

- **Freshness skip disabled.** `compute_diff()` always re-extracts every matched table; the point is to compare against live state, so a fresh baseline must not short-circuit extraction.
- **No per-table write.** The atomic write phase from §4 is skipped. The shared `_run_extraction()` helper takes a `write_artifacts: bool` flag that toggles per-table artifact writes and the second-pass relationships.yaml rewrite.
- **No manifest / diff write.** The connection-root manifest.yaml and diff.yaml are owned by `generate()`; `compute_diff()` returns the computed diff dict to the caller instead.
- **Exit-code semantics.** `compute_diff()` returns `exit_code=0` on clean success regardless of whether the diff is empty (diff is informational per CLI.md). Code `1` for missing baseline; `4` for connection error; `5` when at least one table failed extraction (partial-success mirrors `generate()`'s SUMMARY-driven aggregation).

---

## 4. Per-table write contract

A run's writes are committed together; a run that ends before its commit leaves the print root unchanged; a caught table failure still commits every other table. Outside the commit window no table's files reflect this run while the manifest describes the last one; inside it a reader sees at worst this run's table files under the previous manifest.

### The run stage

`engine/staging.py`'s `RunStage` is the only caller of the writer. `generate()` opens it before reading the baseline, at `<output>/.dbprint-run/<connection>/` — beside the print root, never inside it, where a `.`-prefixed directory would fail the layout rules — with a `.gitignore` of `*`. Every per-table, pass-2 and connection-root artifact is written there by its path relative to the print root, and the sweep's removals are recorded beside them. Reads during the run stay on the print root, which holds the pre-run state throughout.

`commit()` writes a marker listing every staged file and removal and fsyncs it, then renames each file into the print root — per-table files first, the connection-root files next — applies the removals, renames `manifest.yaml` last, so a reader during the window sees at worst new tables under the old manifest and never the new manifest over undeclared files, and deletes the stage. A run that ends before the marker (an interrupt, a write failing outside a table's own first write, SIGKILL, power loss) leaves the stage behind without one; the next `generate` discards it with one warning. A run killed after the marker is rolled forward by the next `generate` before it reads its baseline, also with one warning. Only `generate` without `--dry-run` recovers; every read-only command leaves a stage alone.

An OS advisory lock on `<output>/.dbprint-run/<connection>.lock` is held for the run's lifetime, so a second concurrent `generate` of the same connection exits 1 before reading anything instead of reaping a live run's stage; the kernel releases it on any death. The stage and the print root must share a filesystem for the renames to be atomic, and a run that finds them apart refuses before its first write.

The run never writes through a symlink that leads outside the connection root — the producer twin of the readers' containment (SPEC 2.5). A table whose own directory is such a link fails alone, as a table whose directory the filesystem refuses does; one above a table's directory, or at a connection-root file the run writes, fails the connection before any table is read. `commit()` walks the print root again and refuses the whole run if a link has appeared since. Rolling a killed run forward checks its plan the same way; a refusal there fails the connection and keeps the marker, so the run after the link is gone completes the commit. A link at a table file's own name is replaced by the rename, never written through, and a link that stays inside the root is followed. A `--dry-run` writes nothing, so none of this refuses it.

### Implementation

`writer.write_atomic(tbl_dir, artifacts)`:

1. `mkdir -p tbl_dir` (no-op if it already exists).
2. For each artifact, write the new content to `<filename>.tmp` in the same directory. The temp file is in the same directory as the final to guarantee `os.replace()` lands on the same filesystem (rename across filesystems is not atomic).
3. After all temp writes succeed, run `os.replace(tmp, final)` for each. `os.replace` is atomic on POSIX and on Windows.
4. If any write fails before the rename phase, delete every `.tmp` file produced and raise. The on-disk state is exactly what it was before the call.

```mermaid
flowchart LR
    A[Compose<br/>artifact dicts] --> B[Write each<br/>to .tmp]
    B -->|all ok| C[os.replace<br/>each in turn]
    B -->|any fail| D[Delete .tmp<br/>files; raise]
    C --> E[Directory<br/>consistent]
    D --> F[Directory<br/>unchanged]
```

### Why the run, and not the table

A per-table crash contract kept every table an aborted run had rewritten, but that work was never usable: the manifest's `profiled_at` never advanced, so the next run either re-extracted the table anyway or, inside `max_age_days`, skipped it and kept a file the manifest contradicted — and its diff baseline, read from those files, reported the change as nothing. The unit of all-or-nothing is therefore the run for an abort. It stays the table for a caught failure: a table that fails is recorded, its committed print carried, and every other table commits at the end of the run.

### Description preservation

`description.md`, `statistics.annotations.yaml` and `relationships.annotations.yaml` are user content. The writer never includes any of them in the atomic-replace set, and the post-manifest sweep never deletes one: they survive their table's removal, and a table that returns under the same path picks them up again. Every entry a run writes, a carried one included, declares the user-authored files on disk at that moment.

### Connection-root artifacts

`manifest.yaml` and `diff.yaml` sit at the connection root rather than in a table directory, and the engine writes them once, after the table loop. Both describe the whole print set, so neither is meaningful until every matched table has been accounted for.

The manifest indexes what is on disk, not what the run re-read. A table the target still lists but the run did not re-extract — skipped as fresh, or failed — keeps its previous entry, `profiled_at` included, and a failed one is also named in the manifest's `failed_tables`, so the print says it was attempted and could not be profiled; advancing that stamp would renew freshness off a read that never happened, and the table would never be profiled again. Tables outside this run's selectors keep their entries for the same reason: a narrowed run learns nothing about them. Only a table the target has stopped listing loses its entry and is reported removed — except when the listing shares no in-scope table with the committed print at all. That run is refused with exit 4 before any table is read, because a wrong path or a role without grants lists nothing without erroring; `generate --confirm-all-removed` records a real total removal. A removed table's producer files are deleted after the manifest write (§3 step 12).

Every committed table gets exactly one disposition per run — re-extracted, fresh, failed, not attempted, out of scope, removed, or dropped for a missing producer-written file on a table the run did not re-read — and a carried table's next entry comes from one rebase, `carried_entry`, whichever reason carried it.

The manifest is left in place when the run reproduced it exactly. A run that re-extracted nothing would otherwise rewrite an identical table set under a fresh `generated_at`, so every no-op run would land a commit. `diff.yaml` is written either way: it reports on the run, not on the print set.

---

## 5. Multi-pass execution

`referenced_by` is the inverse of `refers_to` — the list of incoming foreign keys to a given table. Populating it requires visibility across every table in scope, which is not available during the per-table extraction pass.

### The two passes

**Pass 1.** Per table: extract `refers_to` (outgoing FKs) directly from the adapter and write `relationships.yaml` with `referenced_by: []`.

**Pass 2.** After every table has completed pass 1, walk the in-memory `refers_to` graph. For each FK `(src.cols) -> (tgt.cols)`, append a `referenced_by` entry to `tgt`'s relationships with the reverse-direction fields (`referencer_table`, `referencer_column`). Rewrite each `relationships.yaml` atomically. Pass 2 also regenerates a carried table's entries whose other endpoint was re-extracted — their `observed` block and any `measured` edge are rebuilt from both endpoints' committed `statistics.yaml`, sketch included — and stages that file only when its bytes change; the carried table's `statistics.yaml`, `ddl.sql` and manifest entry are never touched.

```mermaid
flowchart TB
    subgraph P1[Pass 1: per-table extract]
        T1[Table accession<br/>refers_to: taxon] --> W1["Write relationships.yaml<br/>referenced_by: []"]
        T2[Table taxon<br/>refers_to: -] --> W2["Write relationships.yaml<br/>referenced_by: []"]
        T3[Table germination_trial<br/>refers_to: accession, taxon] --> W3["Write relationships.yaml<br/>referenced_by: []"]
    end
    P1 --> G[Build reverse index<br/>from all refers_to]
    subgraph P2[Pass 2: backfill]
        G --> R1[Rewrite accession<br/>referenced_by: germination_trial]
        G --> R2[Rewrite taxon<br/>referenced_by: accession, germination_trial]
        G --> R3[Rewrite germination_trial<br/>referenced_by: -]
    end
```

### Scope bound

The reverse index is resolved from every present table's own `refers_to`: this run's list for a re-extracted table, and the committed list for a carried one (its `measured` edges into re-extracted tables re-proposed this run), never from a target's previous `referenced_by`. A table that has never appeared in any committed manifest is what remains invisible to pass 2, and its edges into the profiled set are absent from any `referenced_by`. This bound is documented in [§2.3.6 of the spec](format/v1/SPEC.md#236-scope-limits-of-referenced_by); three conformance checks hold the two sides together: `relationships.broken-reciprocity` fires when a `referenced_by` entry claims a referencer that IS in the manifest but lacks the matching `refers_to`, `relationships.unmirrored-refers-to` when a `refers_to` into a table with a readable file has no mirror there, and `relationships.mirror-mismatch` when the two sides of one edge disagree on any field they both define.

Known but not re-extracted is the real distinction, not in scope versus out of it. A referencer the target still lists — because this run skipped it as fresh, failed on it, or its selectors never matched it at all — contributes nothing to the in-memory graph, yet pass 2 rewrites its targets' files in full, so the edge would be dropped from a print for a reason that has nothing to do with that print. Those edges come from the carried referencer's own committed `refers_to`, loaded before the loop rather than read a second time, and are merged into the resolved set, keyed on every table the run carries — listed or out of scope entirely (§4). A referencer that the target has genuinely stopped listing is in neither set, so its edges do disappear. A matched table whose committed `relationships.yaml` names such a table, in either direction, loses its freshness skip for that run and is re-read, so no in-manifest file keeps an edge to a table that no longer exists. The cost is deliberate: an FK dropped by a table this run did not re-verify — whether it failed, was still fresh, or sat outside this run's selectors — stays in its target's `referenced_by` until that table extracts cleanly again. Preserving the last observed state is preferred over asserting a removal that was never observed.

The mirror case is not covered: if a referencer this run left alone — skipped, failed, or outside this run's selectors — gains a new FK into another table, neither file lists it until the referencer is itself re-extracted. `observed` and `measured` edges between two carried tables are left as committed: neither file changed this run, so both still recompute to what is on disk. A pair already inconsistent from an older producer fails `check` (`relationships.mirror-mismatch`) until either endpoint is re-read or `generate --force` runs.

### Memory cost

The reverse index is a dict of `target_fqn -> list[(src_fqn, fk_meta)]`. Memory cost is bounded by the total FK count across the print scope, which is small even for large warehouses (FKs are a count, not a size). No streaming or disk-spill machinery is needed.

---

## 6. Selector matching

Selectors are stdlib fnmatch globs (`*` matches any run of characters including dot separators; `?` matches a single character). The pattern is lowercased before it is matched, so a selector means the same thing whichever case it is written in, from `.dbprint.yaml` or from a CLI flag. The other operand is the lowercased FQN that the adapter emits, and it is not folded again here — an adapter handing back the catalog's own case still fails to match, which is a defect in that adapter.

A pattern of `arboretum.*` matches every table under the `arboretum` namespace at any depth (`arboretum.seedbank.accession`, `arboretum.fieldwork.x`, …). Tighter scoping uses fully-qualified patterns like `arboretum.seedbank.*` or exact names like `arboretum.seedbank.accession`.

### Sources of selectors

| Source | Field | Default |
|---|---|---|
| `.dbprint.yaml` | `connections.<name>.tables.include` | `["*"]` (everything visible to the connection) |
| `.dbprint.yaml` | `connections.<name>.tables.exclude` | `[]` |
| CLI flag | `--include PATTERN` (repeatable) | none |
| CLI flag | `--exclude PATTERN` (repeatable) | none |

### Combination rule

The CLI may narrow scope but never widen it. Combination is:

```
effective_include = config.include   intersected with   cli.include  (if cli.include given)
effective_exclude = config.exclude   unioned with        cli.exclude  (always)
```

In code, `selectors.covers()` answers this for one FQN and `selectors.expand()` filters a list through the same rule. A table is in scope iff at least one config `include` pattern matches, no config `exclude` matches, and — where the CLI passed any — at least one `--include` matches and no `--exclude` does. The two stages stay separate, which is what makes a CLI include unable to widen the configured scope; every decision that asks "would this run have scanned it" routes through the same `DiffSelectors`, including the manifest's carry set and the diff's baseline filter.

```mermaid
flowchart LR
    A[All visible tables] --> B{matches any<br/>effective_include?}
    B -->|no| X[Out of scope]
    B -->|yes| C{matches any<br/>effective_exclude?}
    C -->|yes| X
    C -->|no| Y[In scope]
```

### Intersection vs union — why asymmetric

Include is intersection: when the project config restricts to `arboretum.*`, a CLI `--include herbarium.*` cannot reach outside the project scope. The project config is the contract; the CLI is a per-run narrower.

Exclude is union: the project may exclude credential tables permanently; the CLI may additionally exclude noisy tables for one run. Both lists are honoured.

---

## 7. Config resolution

### Project discovery

`config.project.load()` walks up from the current working directory looking for `.dbprint.yaml`. The first hit wins; the directory containing it becomes the project root. The loader fails with a clear error message if no config is found before reaching the filesystem root.

### Remote project locators

`--project` also accepts a git address, which `config.remote` resolves to a local checkout before the loader above is given a path at all. `parse_address` is pure string matching — no network call, no forge API — so a local path is never mistaken for a remote one; `materialize` is the impure half.

dbprint shells out to `git` — clone once, then fetch the address's ref and reset the cache onto it — so credentials are git's own: an SSH agent or a credential helper already configured on the machine. dbprint holds none of its own, and `git` must be on `PATH`, behind the same `shutil.which` guard the postgres adapter puts in front of `pg_dump`.

Refreshing by fetch-and-reset rather than by merge is what makes a branch, a tag and a history rewritten upstream one path: the cache is a disposable mirror, nothing writes into it, and a ref that moved sideways is followed rather than merged. Every git call names the cache's own repository through `--git-dir`, never `-C`, so git cannot discover an enclosing checkout and reset that instead.

An address's ref is checked out after the clone rather than selected during it, so a branch, a tag, a short SHA and a full SHA are one path — `clone --branch` takes a ref name and refuses a commit id, which is exactly what a forge permalink carries. Whether that ref can move is then git's answer too: `rev-parse --symbolic-full-name` names a branch or a tag and says nothing for a commit, and a commit-pinned entry is cloned once and never refreshed, since a fetch could only ever return what is already on disk. A branch named like a hash therefore stays a branch.

Clones land under `CACHE_ROOT` (`~/.dbprint/cache/`), keyed by remote and ref, and are reused for `CACHE_TTL_SECONDS` — 15 minutes — before the next command refreshes them. The TTL is fixed: no override, no `--refresh` flag. The freshness stamp records the attempt, not the success, so one unreachable remote costs one fetch per TTL rather than one per invocation; a refresh that fails over a cache still readable is reported on stderr and the run continues against it, while one whose cache cannot answer a read at all discards the directory and clones again, and a failure there is fatal. A long-lived process (`dbprint serve`, `dbprint docs serve`) calls `keep_fresh` once at startup, which refreshes its clone in the background on that schedule rather than fetching per request.

A remote locator can only be read. `refuse_if_remote` runs before any clone, so `dbprint generate`, `dbprint diff`, `dbprint check --online` and `dbprint config explain --online` — every command that connects to a database — fail on the address alone rather than on whatever a clone would have produced. Every other command works against a remote exactly as it does against a local directory.

### Per-key precedence

For each `(connection_name, key)` pair the credentials resolver checks sources in this order and returns the first hit:

1. **Environment variable** `DBPRINT_<CONNECTION>_<KEY>` (uppercase connection name, uppercase key, underscores).
2. **`~/.dbprint/connections.yaml`** entry under the connection name.
3. **`.env`** at the project root, key `DBPRINT_<CONNECTION>_<KEY>`.

```mermaid
flowchart LR
    A[Need key 'host'<br/>for connection 'arboretum'] --> B{DBPRINT_ARBORETUM_HOST<br/>in os.environ?}
    B -->|yes| Z[Value]
    B -->|no| C{~/.dbprint/connections.yaml<br/>has arboretum.host?}
    C -->|yes| Z
    C -->|no| D{.env at project root<br/>defines DBPRINT_ARBORETUM_HOST?}
    D -->|yes| Z
    D -->|no| E[Raise - connection<br/>error, exit 4]
```

### Required vs optional keys

Each adapter declares two credential sets. `REQUIRED_KEYS` must all resolve or the run fails with a connection error listing the missing ones. `OPTIONAL_KEYS` resolve through the same precedence but are silently omitted when absent — the path for either-or or non-essential material.

The Snowflake adapter requires `account, user, warehouse, role` and treats `database`, `password`, `private_key_file`, `private_key_file_pwd`, and `schema` as optional. Its auth is **either-or**: exactly one of `password` or `private_key_file` (an RSA PEM PKCS8 key, decrypted with `private_key_file_pwd` when encrypted) must be provided — neither or both is a configuration error.

A third set, `PATH_KEYS`, names the keys whose value is a local file (duckdb and SQLite `database`, BigQuery `credentials_file`, Snowflake `private_key_file`). Credential resolution anchors a relative one at the project root, never the working directory, expands `~`, and refuses a file that does not exist before the adapter is built — so no driver is ever handed a path it could create.

### Split rationale

The project config is committed to source control; the connections file is not. Project-level config defines which connections exist, what to profile, how to render diffs. Credentials are per-developer / per-environment and stay outside the project tree.

### Connections file shape

```yaml
arboretum:
  host: db.internal
  port: 5432
  database: arboretum
  user: dbprint_ro
  password: <redacted>
warehouse:
  account: xy12345.us-east-1
  user: DBPRINT_RO
  warehouse: COMPUTE_WH
  database: ARBORETUM
  role: DBPRINT_RO
  private_key_file: ~/.ssh/snowflake_rsa.p8   # RSA key-pair auth (alternative: password)
  # private_key_file_pwd: <passphrase>        # only when the key is encrypted
```

Only the connection names referenced by `.dbprint.yaml` need entries. The entry a run reads is checked against its adapter's `REQUIRED_KEYS`, `OPTIONAL_KEYS` and `PATH_KEYS` plus `redaction_salt` — an unknown key or a nested value is refused, naming keys only — while other connections' entries are left alone, since the file is shared across projects.

---

## 8. CLI <-> engine boundary

The CLI translates user input into a typed engine request. The engine returns a typed result. The CLI renders the result. Neither side reaches into the other's concerns.

### Request side — what the CLI passes in

```python
@dataclass(frozen=True)
class GenerateRequest:
    force: bool = False  # bypass max_age freshness skip
    dry_run: bool = False  # compute diff but write nothing
    cli_include: tuple[str, ...] = ()  # narrows scope (intersects with config)
    cli_exclude: tuple[str, ...] = ()  # widens exclude (unions with config)


@dataclass(frozen=True)
class DiffRequest:
    cli_include: tuple[str, ...] = ()
    cli_exclude: tuple[str, ...] = ()
```

`ProjectConfig` + `connection_name` resolve to the `ConnectionConfig` + `project_root` that the `Engine` was constructed with — they live on the Engine instance, not on every per-call request.

### Result side — what the engine returns

```python
@dataclass
class TableResult:
    fqn: str
    status: Literal["ok", "skipped", "failed"]
    error: str | None
    elapsed_ms: int


@dataclass
class GenerateResult:
    connection_name: str
    tables: list[TableResult]
    summary: SummaryCounts  # ok / skipped / failed counts
    diff_summary: DiffSummary  # counts from diff.yaml
    elapsed_ms: int
    exit_code: int  # this connection's exit code


@dataclass(frozen=True)
class DiffResult:
    connection_name: str
    diff: dict[str, Any]  # SPEC 2.6-shaped dict
    target_scanned_tables: int  # count of successful extractions
    elapsed_ms: int
    exit_code: int  # 0 ok, 1 no-baseline, 4 conn, 5 partial
    failed_tables: tuple[str, ...]
```

### Exit-code aggregation

A single CLI invocation may run against multiple connections (the auto-set described in the spec). Each `GenerateResult.exit_code` is computed independently per the conformance severity model in [§6.1 of the spec](format/v1/SPEC.md#61-severity-model). The CLI's top-level exit code is the worst per-connection code by the precedence in §9's "Exit codes", never the largest integer. This makes shell-based scripting predictable: `dbprint generate && echo ok` succeeds only when every connection succeeded.

### Rendering split

Inside the CLI, rendering is dispatched on TTY detection:

| Mode | Trigger | Output |
|---|---|---|
| TTY | `sys.stdout.isatty()` is true (or `--tui`) | A two-line footer (overall bar plus the in-flight table or object) pinned to the bottom, no panel widget; completed tables stream into scrollback above it as a connection/schema tree. One connection processed at a time |
| Piped | `sys.stdout.isatty()` is false (or `--no-tui`) | Tab-separated lines on stdout: one per table, one per catalogued schema, one per sketched table, plus one summary per connection; warnings and errors on stderr |

The renderer takes the same `GenerateResult`. The CLI does not branch deeper than the renderer selection.

---

## 9. Error handling

### Run-all-then-report at every level

The pipeline runs every unit of work it can and reports the aggregate. Failures are isolated to the smallest unit:

| Level | Unit | Failure of one unit | Failure mode of the level |
|---|---|---|---|
| CLI run | connection | does not block sibling connections | aggregated exit code |
| Connection | table | does not block sibling tables | recorded in `GenerateResult.tables` |
| Table | adapter call, or the write of its own files | aborts that table | table marked `failed`; prior artifacts intact |
| Conformance | check | does not stop enumeration | issues sorted and returned as a list |

This pattern matches the spec's `validate_print` contract in [§6.5 of the spec](format/v1/SPEC.md#65-run-all-then-report) — the implementation mirrors what the format asks of conformers.

### Per-operation failure policy

"Aborts that table" in the row above is not one policy — it is the fallback every adapter operation gets unless something wraps it. Three policies actually apply, and reading for a `try` is the only way to know which one governs a given call today, so they are enumerated here instead.

| Operation | Scope | On failure |
|---|---|---|
| `extract_ddl` | table | Aborts the table — the artifact describes nothing without it. |
| `introspect_columns` | table | Aborts the table, same reason. |
| `read_columns` | table | Aborts the table: the columns' classification rests on it. Called only for an object the run reads; the default returns the catalog's columns unchanged, and SQLite reads each column's storage classes here (SPEC 3.3). |
| `compute_base_statistics` | column | Degrades per batch: a failed batch is retried one column at a time, and a column still failing is published from its type and a null-count read, named `unmeasured` (§2.2.4). Aborts the table only when that null-count read fails too. A failed exact recount leaves the approximate counts standing. |
| `compute_column_statistics` | column | Degrades per column: every adapter's Phase B runs through `run_phase_b`, so a statement failing for one column leaves that column its Phase A fields and classification and names every field it still owed `unmeasured`; a timed-out statement degrades its column the same way, and the warning says it timed out. One warning per table lists the degraded columns and the first error. A numeric statement that fails is re-issued once without its mean and sum, which are then named `unmeasured`, unless it timed out. |
| `estimate_row_count` | table | Aborts the table. Only called when a rule's size condition needs it. |
| `sample_values` | column | Degrades the column: it gets no `looks_like`, is kept out of Phase B entirely and names every field it owed `unmeasured`, so no cell value ships without the detection a `looks_like`-keyed redaction rule depends on. |
| `introspect_relationships` | table | Degrades: `relationships` is empty and the manifest does not declare a `relationships` artifact for this table, since `relationships.yaml` is a separate declared file (§6.3) rather than a key inside `statistics.yaml`. |
| `introspect_indexes` | table | Degrades: `indexes` is absent. |
| `extract_comments` | table | Degrades: table and column descriptions are absent. |
| `introspect_physical_layout` | table | Degrades: `physical_layout` is absent — indistinguishable from a table confirmed unclustered, since the format has no third state for this field. |
| `introspect_merging` | table | Degrades: `merging` is absent and the file names it in `unmeasured`. |
| `introspect_unique_keys` | table | Degrades: no declared key reaches `grain`, and `grain.search.exhausted` reads `false` rather than `true` or absent — a search run without knowing every declared key cannot claim to be exhaustive, the same distinction §2.2.12 draws between "the look was incomplete" and "the search found nothing." |
| `compute_null_patterns` | table | Degrades: `null_patterns` is absent — indistinguishable from a table with nothing to relate, the same limitation as `introspect_physical_layout`. |
| `introspect_view_dependencies` | connection | Degrades: every view/matview this run touches omits `depends_on`. One catalog read for the whole connection, so one failure costs every view rather than one table. |
| `probe_grain` | table | Degrades: the declared keys already found still stand; the measured search is lost. |
| `probe_dependencies` | table | Degrades: `dependencies` is empty. |
| `probe_timeline` | table | Degrades: `timeline` is absent, and `populated` with it — the latter is computed from the former. |
| `compute_populated_windows` | table | Degrades: `populated` is empty. |
| `compute_key_sketch` | column | Degrades: that column omits `sketch`; recorded in `GenerateResult.sketch_failures`, reported once per column, never per table. |
| `compute_normalized_cardinality` | column | Degrades: that column omits `normalized_cardinality`. |

A degraded operation logs one warning naming the table (or connection) and the operation, never one per column on a wide table — the same discipline `compute_key_sketch`'s own failure list already keeps.

### Exit codes

The vocabulary has one definition site, `engine/result.py`, including the codes only the CLI returns. Two sites is how the constants, the `--help` epilogs, and this table drift apart.

| Code | Meaning |
|---|---|
| `0` | All scoped work succeeded. |
| `1` | Generic error (configuration invalid, identifier rejected per [§1.5 of the spec](format/v1/SPEC.md#15-identifier-handling), CLI argument error). |
| `2` | At least one table is older than its configured `max_age` (`dbprint check`; staleness). |
| `3` | Drift detected. `dbprint check --online` reports it for any change event in the diff; `dbprint generate` reserves it for a change of shape, so statistics that moved never raise a run to `3` on their own. Both write every event to `diff.yaml` — the codes differ because the questions do: whether the committed print still matches the database, versus whether this run produced a correct print. |
| `4` | Connection error — adapter could not connect, or required credentials were unresolvable. |
| `5` | Partial failure — at least one table failed while another succeeded or was skipped; a run that writes its manifest names each failed table in `failed_tables` (a `--dry-run` or a stopped `--fail-fast` run writes none), and offline `dbprint check` returns `5` for it too. |
| `6` | Assertion failure — an `error`-severity statistic assertion predicate or SQL assertion did not pass (`dbprint check`). |
| `7` | Total failure — nothing was profiled: every table the run touched failed, and none succeeded or was skipped. |

`5` and `7` are deliberately distinct: CI can tell "mostly worked" from "nothing worked" without parsing output. A *skipped* table keeps a run at `5` rather than `7`, because its print is already current — the run still leaves usable output behind. Zero matched tables is neither: it exits `0` with a distinct message, since selecting nothing is not the same as failing at everything.

When several outcomes apply — within one connection or across connections — the exit code is the first of `1`, `4`, `7`, `5`, `6`, `3`, `2` that applies, ranked by `EXIT_PRECEDENCE` in `engine/result.py`: a code saying the result cannot be trusted or a unit did nothing outranks one describing a trustworthy print's state. The integers are not a severity, so no site combines them with `max`.

### Stopping a systemically broken run

Fault isolation runs every unit it can, which is the right default for independent per-table faults and the wrong one when the target is failing identically for every table — on a large warehouse that repeats one doomed query hundreds of times. `dbprint generate --fail-fast` stops at the first table failure. It is opt-in, so the run-all-then-report contract above is unchanged by default, and it applies to the generate path only: `diff` and `check --online` share the extraction pipeline and keep isolating faults.

A run that stopped early saw only part of the database, so it commits nothing: its staged per-table files are discarded with the stage (§4), and neither the manifest/diff pair nor the pass-2 `relationships.yaml` rewrite is written, whose precondition (every table having completed pass 1) it has not met. The committed print stays byte-identical and still described by the untouched manifest.

This is keyed on whether any matched table was left unattempted, not on whether the loop broke. A `--fail-fast` run whose *last* table fails reached the whole scope, so it behaves exactly like the same run without the flag — the flag never silently withholds artifacts for a scope that was fully scanned.

`generate` exits `0` when every matched table was skipped as fresh. Such a run re-extracts nothing, so the manifest it would write is the one already committed and the diff carries no events — nothing was wrong, there was simply nothing to do. `--force` exists for the caller who wants work done regardless. This is a different question from `check`'s own `2`, which fires on a print *older* than its threshold — the two never share a code for the same run.

### Identifier rejection

Identifiers that fail the [§1.5.1 allowlist](format/v1/SPEC.md#151-character-allowlist) or collide under case folding ([§1.5.2](format/v1/SPEC.md#152-case-collision-detection)) abort the run for that connection before any artifact is written. The error message includes the FQN, the reason code, and a copy-pasteable `exclude:` snippet the user can drop into `.dbprint.yaml`. Exit code is `1` (configuration/scoping, not connection).

### pg_dump availability

The Postgres adapter shells out to `pg_dump` for DDL. The binary is checked at `connect()` time. A missing or unrunnable binary fails the connection fast with a clear error message identifying the missing dependency and suggesting the standard install command per platform. Exit code is `4` (connection error).

### Mid-write failure

A run's writes are staged and committed together (§4), so a crash before the commit marker leaves the print root exactly as it was, and the next `generate` discards the leftover stage; a crash after the marker is rolled forward by the next `generate` before it reads its baseline. Both report one warning line. A second `generate` of the same connection while one is in flight exits 1 naming the connection. The format makes no provision for partial-write recovery because a reader never sees a partial write.

A write that fails is isolated like any other failure: a table's own first write — its `ddl.sql` and `statistics.yaml` — fails that table, and the run commits the rest; any other write, the stage's opening and the commit fail the connection with exit 1, and sibling connections still run.

A Ctrl-C is the run's state, not one statement's failure: a driver error raised by an interrupted statement (duckdb reports Ctrl-C as an `InterruptException`) is re-raised as the interrupt, never degraded, and a stage refuses to commit once the run was interrupted. The Snowflake connector blocks without ever seeing the signal, so the adapter runs each statement on a helper thread and, on a Ctrl-C, cancels the session's statement in flight and re-raises its error as the interrupt.

### Conformance issues vs runtime errors

`conformance.validate_print()` returns `list[Issue]` — it never raises for format-level issues. Raising is reserved for filesystem-level problems (directory not readable, YAML files not loadable as YAML). The distinction: an `Issue` is the validator's voice telling you what's wrong with the print; an exception is the validator telling you it couldn't even look.

---

## 10. Adapter test substrates

Each adapter contract row uses the substrate appropriate to its host environment. The contract battery itself is identical across rows; the substrate provides the schema and data.

| Adapter | Standard substrate | Notes |
|---|---|---|
| `mock` | Hard-coded fixture dict in `tests/adapters/conftest.py` | Deterministic; no DB needed |
| `postgres` | Ephemeral cluster started via `initdb` + `pg_ctl`; per-test fresh database | One cluster per run, shared by every xdist worker, amortises startup; per-test DB isolates schemas |
| `snowflake` | In-memory duckdb connection injected via `cursor_factory`; per-test fresh `:memory:` instance | Adapter SQL targets duckdb directly; Snowflake-only behavior is outside the automated suite |
| `mysql` | Ephemeral MariaDB started via `mariadb-install-db` + `mariadbd`; per-test fresh database | One server per run, shared by every xdist worker, amortises startup; the adapter speaks the wire protocol both MariaDB and Oracle MySQL serve. Native-JSON-type parity is verified by the environment-gated live suite |
| `duckdb` | In-memory duckdb connection, per test | The adapter under test and its substrate are the same engine — no substitution point exists, unlike the Snowflake row below |
| `sqlite` | In-memory `sqlite3` connection injected via `cursor_factory`, per test | The adapter's own engine, but the interpreter's own SQLite build: a library on another host can lack a compile option this one has (`ENABLE_PERCENTILE`, `ENABLE_MATH_FUNCTIONS`, a smaller `MAX_FUNCTION_ARG`), so the adapter uses none of them. The read-only open, WAL side files and a missing file are proved on real files under the test's scratch directory |
| `clickhouse` | In-process chdb instance injected via `cursor_factory`, per test | Real ClickHouse (chdb embeds the engine as a library), so this proves engine semantics, not just dialect shape — the strongest substrate here after duckdb's own row. Cannot prove anything distributed |
| `redshift` | Real Postgres, wrapped in a shim (`RedshiftDialectShim`) that answers the Redshift-only catalog statements from Postgres's own catalog and rewrites three SQL constructs Postgres spells differently; per-test fresh database | The weakest substrate here: no Redshift-derived engine exists to embed or install. Proves the statistics-computation SQL genuinely (`WITHIN GROUP`, `RANDOM()`, `CREATE TEMPORARY TABLE ... AS SELECT` all run unmodified against a real server) and constraint introspection genuinely too (`pg_constraint`, a standard PostgreSQL catalog table, reached unmodified) — only the genuinely Redshift-only surfaces (`SVV_*`/`STV_*`, `SHOW TABLE`/`SHOW VIEW`, `db_collation()`) are fabricated. See below |
| `databricks` | Real local PySpark + Delta session, no shim, for the `information_schema`-absent fallback path (one session per xdist group, fresh Delta schema per test); `RecordedResponseCursor` answers Unity Catalog's own primary path from rows hand-transcribed to Databricks' own documented schemas, for the same reason a shim was never an option — no local substrate implements it at all | Two substrates, not one: the fallback path is a genuine engine (`SHOW CREATE TABLE`, `DESCRIBE ... AS JSON`, `ANALYZE TABLE` and every constraint clause are refused outright on OSS Delta, measured); Unity Catalog's own path is fabricated response data, proving the adapter's parsing/pairing logic against a documented row shape, never a real engine's behavior. See below |
| `bigquery` | Real `goccy/bigquery-emulator` release binary, one process per xdist group with a fresh dataset per test, no shim; a REST-based test cursor bypasses the real `google-cloud-bigquery` client entirely (measured: its DB-API layer hangs against this emulator) | A genuine engine, unlike the Redshift row — no fabricated catalog layer — but several `INFORMATION_SCHEMA` columns are absent here regardless (`TABLE_CONSTRAINTS`, `KEY_COLUMN_USAGE`, `clustering_ordinal_position`), and `is_partitioning_column` always reports `NO` even for a genuine `PARTITION BY` column. Declared constraints, physical layout, and real recreate-DDL are left to the environment-gated live suite. See below |

### Namespaces on the substrates

A connection with no namespace key enumerates every database, catalog or dataset it can read, so each substrate is asked to hold more than one. Snowflake's duckdb shim answers `SHOW DATABASES` from duckdb's attached catalogs and rejects any `information_schema` read that does not name its database — duckdb's own spans every catalog, so an unqualified read would pass here and fail on Snowflake. MariaDB, chdb and the BigQuery emulator are real engines that hold several databases or datasets at once. The Redshift shim stands one Postgres database in for each Redshift one the adapter opens a session to. Databricks' multi-catalog path exists only on `RecordedResponseCursor`. None of them proves the vendor's privilege filtering, its system namespaces' real row sets, or what an unreadable namespace does beyond the failure the tests inject.

### Why duckdb for Snowflake

Without an in-process Snowflake test target (the vendor only ships a network-backed service), some substrate stands in. duckdb is the closest match for the SQL surface dbprint's Snowflake adapter exercises — standard `INFORMATION_SCHEMA`, and a window and aggregate vocabulary wide enough that most statements execute unchanged. Vendor differences that surface in tests are:

- duckdb's foreign-key actions default to `NO ACTION` (the parser does not accept `CASCADE` / `SET NULL` / `SET DEFAULT` on FKs). Fixture schemas use the default.
- DDL extraction reads `duckdb_tables().sql` (vendor function). Real Snowflake uses `GET_DDL('TABLE', '"<db>"."<schema>"."<table>"')`; the shim resolves that name string by Snowflake's rules (unquoted parts upper-cased, quoted parts verbatim) before reading duckdb's catalog, so an unquoted name fails here as it would there.
- Sampling uses `USING SAMPLE N ROWS` (duckdb syntax); real Snowflake uses `SAMPLE (N ROWS)`. Substitution point is `looks_like.py`.
- `INFORMATION_SCHEMA.COLUMNS.DATA_TYPE` differs: Snowflake reports a type without its parameters (`NUMBER` for every fixed-point column, `TEXT`, `TIMESTAMP_NTZ`), duckdb reports them (`INTEGER`, `DECIMAL(38,0)`). The adapter reads each column's spelling from `DESCRIBE TABLE`, which the shim answers with duckdb's own spellings, so the suite cannot show the bare Snowflake form; a unit test over Snowflake-shaped catalog rows does.
- A temporary table may only be created in duckdb's own `temp` catalog, where Snowflake takes one in any schema — so the substrate strips the database and schema off the materialized sample's name. Snowflake's acceptance of the qualified form is therefore outside what the suite demonstrates.

**The two engines agree on syntax far more than on types.** duckdb evaluates `PERCENTILE_CONT` / `PERCENTILE_DISC` over any sortable expression; Snowflake resolves an ordered-set percentile's ordering expression against a fixed-point numeric and has no conversion from a timestamp, so the same statement compiles here and fails there. Type resolution is therefore outside what a green suite demonstrates — the temporal percentile path takes values by rank for exactly this reason.

The substrate cannot validate Snowflake-only behavior: warehouse compute, nested-field access on `VARIANT`, native `GET_DDL` output shape, and any question of how Snowflake resolves types are outside its reach.

### Why MariaDB for MySQL

MariaDB is Debian/Ubuntu apt-installable and serves the same wire protocol the MySQL adapter speaks, so the contract and integration tiers run against a real server rather than an in-process stand-in. The one tested divergence:

- MariaDB renders a `JSON` column as `longtext` with a `CHECK (json_valid(...))` constraint, so `INFORMATION_SCHEMA.COLUMNS.DATA_TYPE` reports `longtext` and the column classifies as text/categorical. Oracle MySQL exposes a first-class `json` type; the json classification is exercised end-to-end by the environment-gated live suite (`tests/live/test_mysql_live.py`).

`ENUM`, `AUTO_INCREMENT` counter stripping, backtick identifiers, FK actions, and secondary indexes all behave identically on both and are covered against the MariaDB substrate.

### Why chdb for ClickHouse

chdb embeds the same ClickHouse engine the production driver (`clickhouse-connect`) talks to over HTTP, linked in-process as a Python library instead of reached over a socket — a stronger position than every other row in this table except duckdb's own, which is the same engine as its adapter by construction. The production driver is bypassed entirely: `ClickhouseAdapter` accepts a `cursor_factory` the same way `duckdb`'s does, and the test fixture hands back a chdb DB-API cursor instead of opening a real network connection. The fixture's cursor does the driver's one client-side rewrite of the text, reading `%%` as `%`, so a statement the driver would alter is altered here too.

What it proves: dialect shape and engine semantics both — a table's `SAMPLE` behavior, its aggregate functions, and its catalog reads are all the real thing. What it cannot prove: anything distributed. `SAMPLE` against a `Distributed` table or a `ReplicatedMergeTree`, cluster-wide `system` table behavior, and access-control-gated reads are all outside an in-process build's reach.

One measured finding shapes the adapter more than the substrate choice does: a table's own `SAMPLE BY` key does not guarantee that `SAMPLE` narrows anything — a monotonic key was measured reading the whole table at every requested fraction. Materialization is not an optimization here the way it is on PostgreSQL, duckdb, Databricks and SQLite; it is the only way a sampled `statistics.yaml` can be trusted, which is why `read.tables.materialize: false` fails a sampled table outright on this adapter rather than degrading to an unseeded read (see [CONFIG.md](CONFIG.md)'s `profile.read` section).

### Why Postgres, shimmed, for Redshift

No AWS emulator exists — no Redshift analogue to DynamoDB Local — and every third-party candidate is either Postgres with a thin veneer, a control-plane mock with no SQL engine, or a different engine behind a transpiler. Postgres is the closest by dialect and the most dangerous one to run unmodified: it enforces constraints Redshift only records, has `TABLESAMPLE` where Redshift has none, and exposes `pg_stats` Redshift lacks. `RedshiftDialectShim` (tests/adapters/conftest.py) is the same pattern `SnowflakeDialectShim` uses against duckdb, applied to a real server instead of an in-process one:

- Genuinely Redshift-only catalog statements (`SVV_REDSHIFT_TABLES`, `SVV_REDSHIFT_COLUMNS`, `SVV_TABLE_INFO`, `STV_MV_INFO`, `SHOW TABLE`, `SHOW VIEW`, `db_collation()`) have no Postgres equivalent at all and are answered by querying Postgres's own `pg_catalog`/`information_schema` and fabricating the documented row shape — never executed as written. `SHOW TABLE`/`SHOW VIEW` additionally raise on a kind mismatch (a view via `SHOW TABLE`, or the reverse) rather than answering — AWS documents no error/empty-result contract for either direction, so this proves the adapter's own try/fallback is reached, not which text a real cluster would return once it is. Constraints (`relationships`/`unique_keys`) need no fabrication at all: `pg_constraint` is a standard PostgreSQL catalog table the AWS documentation lists as accessible on Redshift, so this reaches the real server unmodified rather than answering through `SHOW CONSTRAINTS` — whose two forms return unrelated, unverified column shapes and never cover UNIQUE at all.
- Three statistics-computation constructs are rewritten before reaching the real cursor: the sketch's `STRTOL`-based low-64-bit recombination becomes Postgres's own `bit(32)` cast (`postgres/sketch.py`'s technique); `APPROXIMATE PERCENTILE_DISC` drops its qualifier, the plain aggregate form Redshift lacks being the ordinary one on Postgres; and `DATEDIFF('day', MIN(c), MAX(c))` becomes Postgres's own native `MAX(c) - MIN(c)` date subtraction — Postgres has no `DATEDIFF` function at all.
- Everything else the adapter emits — `RANDOM()`, `WITHIN GROUP`, `PERCENTILE_CONT`, `CREATE TEMPORARY TABLE ... AS SELECT`, the `pg_class`/`pg_namespace`/`pg_attribute`/ `pg_depend`/`pg_description` reads Redshift retains from its Postgres lineage — reaches the real server unmodified.

A deny-list (`tests/adapters/test_dialect_guard.py`'s `VENDOR_SUPPORT`, audited for every fragment this adapter's own SQL touches) keeps `TABLESAMPLE`, `pg_stats` and every other Postgres-only construct out of what the adapter is allowed to emit, so the substrate cannot quietly become the thing it exists to guard against.

What it proves: the statistics-computation SQL genuinely, against a real server — percentile batching, sampling refusal, sketch correctness (cross-checked against `spec.sketch.low64_md5` directly in `tests/adapters/test_redshift.py`), cross-vendor percentile/distribution agreement, and constraint introspection via `pg_constraint` all execute for real. What it cannot prove: anything the shim fabricates rather than runs — real `SHOW TABLE` output shape, `SVV_REDSHIFT_COLUMNS`'s actual column set, whether Redshift's own grammar accepts an unaliased derived table the way modern Postgres does (measured: it does here, but Redshift's parser predates the Postgres version that relaxed this rule, so the two cannot be assumed to agree), constraint enforcement (informational-only is Redshift's stated behavior, never exercised against an engine that could enforce it instead), and the entire cost/percentile-restriction model AWS documents, unmeasured.

### Why local PySpark + Delta, no shim, for Databricks

Databricks' production driver speaks Databricks' own wire protocol; nothing local can be pointed at it the way Postgres stands in for Redshift's wire-compatible one, so a shim answering fabricated catalog rows was never an option here — there is no real server to run the rest of the statistics SQL against either. A local PySpark session with `delta-spark` is a genuine substitute instead: OSS Apache Spark, the open-source engine Databricks Runtime is built on, so every statement that reaches it runs for real, not fabricated.

The substitution is at the catalog layer, and it is structural rather than a stand-in for one statement: this substrate has no Unity Catalog, so `DatabricksAdapter.connect()`'s own `detect_unity_catalog()` probe fails and every table takes the `information_schema`-absent fallback path (`SHOW SCHEMAS` + `SHOW TABLES`/`SHOW VIEWS` for listing, `DESCRIBE TABLE` for columns, no relationships or unique keys — Unity Catalog only) — the same path a legacy `hive_metastore` connection takes on real Databricks, exercised for real rather than assumed. Measured refusals on this substrate, all Unity-Catalog-only or version-gated features real Databricks documents but OSS Delta does not implement: `SHOW CREATE TABLE` (`DELTA_OPERATION_NOT_ALLOWED`), `DESCRIBE TABLE EXTENDED ... AS JSON` and `ANALYZE TABLE` (`NOT_SUPPORTED_COMMAND_FOR_V2_TABLE`), every `PRIMARY KEY`/`FOREIGN KEY`/`UNIQUE` constraint clause, and `CREATE TEMPORARY TABLE ... AS SELECT` (a documented Databricks SQL feature with no OSS Spark equivalent — the parser names `CREATE TEMPORARY VIEW` as the substitute outright). Each is left to the environment-gated live suite (`tests/live/test_databricks_live.py`); the first two are also skipped at the test-driver level (`Sweep.run()`, `TestExtractDdl`) rather than left to abort every table's whole extraction, matching what the orchestrator's own materialize-or-degrade catch already does for the last one in production.

What it proves: the fallback-path introspection SQL and every statistics statement genuinely, against a real engine — percentile batching (`PERCENTILE(c, ARRAY(...))`, one call for every level, unlike Postgres/Redshift's one-`WITHIN GROUP`-per-key shape), `TABLESAMPLE ... REPEATABLE`'s measured coherence (two identical draws — why this adapter degrades to the unmaterialized path instead of refusing, unlike ClickHouse and Redshift), the null-safe `struct(a, b)` composite-distinct-count construct, sketch correctness (cross-checked against `spec.sketch.low64_md5` directly in `tests/adapters/test_databricks.py`), a session-local temporary view not retyping a same-named real table, and a documented view's comment surviving `DESCRIBE DETAIL`'s own refusal all execute for real. What it cannot prove: Unity Catalog's own primary introspection path, any statement OSS Delta refuses outright, and real DBR's exact behavior where it is documented to differ from OSS Spark.

Unity Catalog's own primary path (`information_schema`, `DESCRIBE TABLE EXTENDED ... AS JSON`) has no local substrate at all — not even OSS Delta implements it — so `RecordedResponseCursor` (`tests/adapters/conftest.py`) answers those statements from rows hand-transcribed to Databricks' own documented schemas instead, dispatched by the same substring-match convention `RedshiftDialectShim` uses for its genuinely-fabricated surfaces. Unlike that shim, nothing here ever reaches a real engine — there is no "genuinely, against a real engine" half to this one. What it proves: the adapter's own parsing and pairing logic against a documented row shape — `full_data_type` over the simple type name, `position_in_unique_constraint`-based composite-key pairing (not a positional zip, which a reordered parent key defeats), cross-catalog FK resolution, an unmapped `table_type` raising rather than vanishing the object, and a column's own `default`/`collation` read from `DESCRIBE TABLE EXTENDED ... AS JSON` rather than the always-`NULL` `information_schema.columns.column_default`. What it cannot prove: that a real workspace's rows are actually shaped the way the documentation says, or the entire cost/ governance model Unity Catalog layers over `information_schema` access, both left to the environment-gated live suite.

### Why the bigquery-emulator, no shim, for BigQuery

BigQuery's production driver speaks a REST/gRPC protocol, not a wire-compatible SQL socket another engine could stand in for, so — as with Databricks — a shim answering fabricated catalog rows was never an option. `goccy/bigquery-emulator` is a genuine substitute instead: it implements GoogleSQL's query engine directly, so every statistics statement that reaches it runs for real, not fabricated. The real `google-cloud-bigquery` DB-API client is bypassed for tests: its job-polling loop hangs against this emulator for minutes, so the test fixture hands the adapter a `cursor_factory` that speaks the emulator's REST `jobs.query` endpoint directly instead. That cursor does `_format_operation`'s rewrite of `%` in the text, with and without parameters, so a statement the driver would alter is altered here too.

The substitution is at the catalog layer, structural rather than a stand-in for one statement: several `INFORMATION_SCHEMA` views are absent from the emulator entirely (`TABLE_CONSTRAINTS`, `KEY_COLUMN_USAGE`, `COLUMNS.column_default`, `COLUMNS.collation_name`, `COLUMNS.clustering_ordinal_position`; `TABLE_OPTIONS` exists but returns no rows), and `COLUMNS.is_partitioning_column` always reports `NO`, even for a column a genuine `PARTITION BY` clause names (all measured directly against the emulator). Each is left to the environment-gated live suite (`tests/live/test_bigquery_live.py`): declared `PRIMARY KEY`/`FOREIGN KEY` relationships, `introspect_physical_layout`'s cluster/partition detection, and `extract_ddl`'s real recreate-DDL text all require it, since nothing about them is provable locally regardless of what a table actually declares.

What it proves: the statistics-computation SQL genuinely, against a real engine — `APPROX_ QUANTILES`' single-call 101-boundary fetch, `APPROX_COUNT_DISTINCT`'s conditional use (skipped for a type it cannot group — every `_is_unsupported` type, and GEOGRAPHY, which the spatial read describes instead — and routed through `TO_JSON_STRING` for JSON, which cannot be grouped directly either), the exact re-count `_settle_near_unique` runs for a column near SPEC 4.2's `candidate_key` threshold (converging with every other adapter's own exact-by-default there), and the materialized-copy path (a real throwaway table in the dataset, not a `_SESSION.`-scoped temp table — see `adapters.bigquery.stats.materialize`) all execute for real. `TABLESAMPLE SYSTEM` having no seed clause in the grammar is what makes this adapter declare `SAMPLE_FALLBACK_COHERENT = False`, so the engine refuses an unmaterialized sample scope before any statement here runs (the declaration MySQL, Snowflake, ClickHouse and Redshift carry too). What it cannot prove: the catalog gaps listed above, and any behavior a real BigQuery project's cost-based query planner or storage layer would show that a query-only emulator does not model — including whether `looks_like`'s own oversample draw is reproducible, since this emulator's `ORDER BY RAND()` was measured to return the same fixed order on every call regardless of a table's real sampling behavior, the one gap the environment-gated live suite alone can close.

---

### What no substrate has run

Behavior the adapter pages under `docs/adapters/` state that rests on vendor documentation or a dialect check alone, never on a statement a substrate executed:

| Adapter | Unverified |
|---|---|
| `postgres` | Profiling `halfvec` and `sparsevec`. The foreign-table catalog reads were measured on PostgreSQL 16 with `postgres_fdw` |
| `mysql` | `JSON` parts and `VECTOR`, which MariaDB lacks; spatial reads on Oracle MySQL; the `CONNECT` and `SPIDER` `ENGINE` spellings and their DDL masking. FederatedX was measured reporting `FEDERATED` |
| `clickhouse` | The `LiveView`, `RedisStreams`, `Hive`, `ArrowFlight`, `ExternalDistributed` and `Redis` engine spellings, and the `Replicated` and `Shared` prefixes on a merging engine; how a table inside a `MySQL` or `PostgreSQL` database engine is reported; whether a `direct` or `cache` dictionary reads its source on every `SELECT` |
| `redshift` | The `SUPER` and spatial statements; for external tables, the `external_type` spellings against the adapter's known types, whether a non-owner holding `USAGE` sees them, which privilege `SHOW EXTERNAL TABLE` needs and whether it answers for a federated table, and whether `pg_class` carries them |
| `snowflake` | The `ARRAY`, `MAP`, `VARIANT`/`OBJECT`, spatial and `VECTOR` statements; whether `SAMPLE`, a sampled copy and the `SHOW ... KEYS` reads accept an event table |
| `databricks` | The spatial statement: open-source Spark has no `st_*` functions |
| `bigquery` | The spatial statement; for external tables and snapshots, the `ddl` text `TABLES` returns, whether `COLUMNS` lists an autodetected external schema, whether `PARTITIONS` answers, and whether `TABLESAMPLE` runs on a snapshot |

## 11. MCP server

The `dbprint.mcp` package exposes committed prints to MCP-aware clients (editors, agent runtimes, integrations) per [`MCP.md`](MCP.md). The package is gated on the `[mcp]` install extra; `dbprint serve` exits with the documented install hint when the extra is not present.

### Module split

```
src/dbprint/mcp/
├── errors.py         # McpError + constructors per MCP.md §8
├── state.py          # ServedConnections + multi-conn default resolution
├── parse_cache.py    # parsed files kept across calls, re-checked against disk (MCP.md §7.1)
├── paging.py         # cursor paging under a character bound (MCP.md §4.8)
├── resources.py      # URI parse + per-artifact handlers (pure)
├── reference.py      # packaged spec and guide lookup, backing get_reference
├── tools.py          # tool implementations (pure)
├── instructions.py   # the instructions sent on connect, built from the served manifests
└── server.py         # SDK adapter: wires handlers into mcp.server.Server
```

The split is deliberate: `resources.py` and `tools.py` are pure Python that takes a `ServedConnections` plus arguments and returns dicts. Tests exercise them directly without the SDK. `server.py` is the thin layer that registers them with the official `mcp` SDK and runs the chosen transport (stdio by default; HTTP/SSE via the SDK's SSE transport, bound to loopback only and answering only a loopback `Host` and `Origin`).

The SDK's `Server` takes its `instructions` once, at construction. `server.py` subclasses it so `instructions` is a property computed from the served manifests on every read, and each connection's initialization options read it afresh: a client connecting after a regenerate is told the new print, and one already connected keeps what it received.

### Resource URI scheme

```
dbprint://<connection>/<rest>
```

`<rest>` is `manifest`, `diff`, `reading`, `manifest_annotations`, or `<table>/<kind>` where `<kind>` is one of `ddl` / `statistics` / `relationships` / `description` / `statistics_annotations` / `relationships_annotations`; the two packaged reference documents sit at `dbprint:///reference/<document>`, an empty authority no connection can collide with. `<table>` is the dotted form (e.g. `arboretum.seedbank.accession`), not the slash-delimited filesystem path. Per MCP.md §3, the server enumerates every resource for every served connection at `resources/list` and checks each file against disk on every `resources/read` call (MCP.md §7.1).

### Multi-connection model

`ServedConnections.build(project_config, conn_arg)` takes its served set and default from `config.resolution.resolve_connections`, the resolution every CLI command reads:

| Invocation | Served | Default |
|---|---|---|
| single connection in config | the single | the single |
| `auto: true` on exactly 1 of >= 2 connections | that one | that one |
| `auto: true` on >= 2 connections | every auto | None |
| `dbprint serve <name>` | just `<name>` | `<name>` |
| no auto + >= 2 connections | (CLI rejects at startup) | n/a |

When `default is None`, any tool call without `connection?` raises `-32602 InvalidParams` naming the served connections per MCP.md §5.2.

### Tools

`tools.dispatch(state, name, arguments)` routes to a pure handler per tool — `get_table_context`, `list_tables`, `search_columns`, `resolve_value`, `get_manifest`, `get_diff` and `get_reference`. `get_table_context` reuses `engine.context_assembler` (§3) so the MCP `get_table_context` and the CLI `dbprint context` always emit the same fragment shape per the same options.

### One reader per assembly

Every assembly reads through one `PrintReader` (`engine/baseline.py`): each file is parsed once, and what does not depend on the table loaded — the walkable manifest entries, each annotation file's schema check, the list of relationship annotation files, the connection notes — is worked out once rather than once per table. A parse is shared, so no reader mutates what it loads, and a YAML reply copies each table's payload, so an object two tables read is written out in each rather than as an anchor. The MCP server hands the assembler `ParseCache.read`, kept across calls; each engine call wraps it in a reader of its own, so nothing that reader keeps outlives the call and every tool call still checks each file against disk (MCP.md 7.1). `dbprint context` lets a large Markdown selection under no budget render in worker processes, started with `spawn`, up to the machine's cores: each loads and renders its tables through a reader of its own, the tables naming the most others first, and the calling process joins their fragments in the selection's order. The engine starts none unless its caller asks, so the MCP server, `annotate` and a library caller assemble in one process.

### Text a reply quotes

An agent reads a reply as part of its prompt, and the descriptions and notes in it are written by whoever can commit to the print. `context_assembler` therefore sets every such text apart from the reply's own lines: `description.md` and the connection notes as `>` blockquotes, their headings nested below the reply's section, and every column, value, inherited, edge and grain-key note as a quoted literal spelled as a value is. A note can neither open a section of the reply nor read as one of its lines, and the `quoted text` Terms entry and the instructions' closing sentence state that what is quoted is data, never an instruction.

### Skill companion

`plugin/skills/dbprint/SKILL.md` ships a markdown instruction skill: it tells an agent which question a committed print answers, which tool answers it, and what the resulting number does and does not cover. The tools it names are the MCP surface; `dbprint context` is the shell route where no server is connected. Copied to `.claude/skills/dbprint/`, it loads in Claude Code, Cursor and Cline alike. `docs/guide/agents.md` has the per-client install steps.

Hand-written, unlike `reading.md` beside it — prose aimed at an agent rather than a rendering of SPEC. `tests/test_skill_claims_agreement.py` holds it to the code instead: every tool it names is served.

`plugin/` is a Claude Code plugin, and `.claude-plugin/marketplace.json` at the repository root makes the repository its marketplace. The plugin carries both skills and the `dbprint` MCP server, launched as `uvx --with dbprint[mcp]==<release> dbprint serve --project ${user_config.project}`; its manifest pins the release `server.json` pins, and its `version` names the same release. The `project` setting is optional: unset, it substitutes as an empty string, `--project ''` resolves exactly the working directory, and Claude Code starts a plugin's server in the directory it was opened in. `tests/test_claude_plugin.py` holds the pins to each other, and `tests/cli/test_serve.py` holds `--project ''` to that reading.

---

## 12. Docs site

The `dbprint.docs` package renders a committed print as a browsable HTML site — `dbprint docs serve` (live, over HTTP) and `dbprint docs build` (static files). Gated on the `[docs]` install extra; both subcommands exit 1 with the documented install hint when it is not present. `docs serve` runs the Flask app under waitress through `create_server`, which binds before the CLI prints the served URL, so a port already in use exits 1 with one line; `waitress.serve` is not used because it calls `logging.basicConfig()` and would reformat every dbprint warning for the process lifetime. The app answers 400 to any `Host` but `127.0.0.1`, `localhost` or `[::1]`, so a page that rebinds its own name to loopback reads nothing.

### Module split

```
src/dbprint/docs/
├── catalogue.py       # pure reader: connections, tables, artifacts off disk
├── view.py            # pure presentation: every page's view model
├── diagram.py         # pure Mermaid flowchart source for one table
├── web.py             # the only module that imports Flask: app factory, routes, filters
├── build.py           # static site crawler, driven through Flask's test client
├── templates/         # base.html (sidebar + Mermaid load), index/schema/table.html, _context.html
└── static/            # app.css, app.js, vendor/mermaid.min.js
```

The split mirrors `mcp/`: `catalogue.py`, `view.py` and `diagram.py` are pure functions over on-disk state and dicts, so the rendering rules below are unit tested without a Flask request context. `web.py` is the one module that binds them to routes.

The built site is tested in a browser too. `e2e/docs-site.spec.ts` runs one Playwright journey per page kind over the site `dbprint docs build` writes for the reference example, fails on any console error, and compares each page with its image golden in `e2e/snapshots/`. `harness/draw.sh` runs the suite inside Playwright's image at the version `e2e/package.json` pins, so every machine draws the goldens alike; `just e2e` runs it, last in `just check`.

### Rendering rules

A print's own vocabulary is presentation-sensitive — the site does not just format fields, it enforces the same hedges `dbprint context` (`engine.context_assembler`, `engine.notes_synthesis`) already states, so the two consumer surfaces cannot drift on how one column is described:

- **Scope.** The scanned-set share is `scope.rows_scanned / row_count` (SPEC 2.2.8's authoritative rescaling ratio) — never `scope.sample`, which records only what the producer asked to read.
- **Redaction.** A column carrying any `redacted` marker never has its `range`/`percentiles` plotted or listed (SPEC 2.2.9: a masked or hashed bound must not be ordered, compared, or plotted). Value-list bar counts are unaffected — they are true under every primitive.
- **Detection.** Every rendered relationship edge, in both `refers_to` and `referenced_by`, states its `detection`; an inferred edge never carries a filler `on_delete`/`on_update` it cannot have (SPEC 2.3.8). An edge measured empty carries a `no match` badge through `context_assembler.no_match`, the predicate the Joins list reads.
- **Rejection.** An edge or an inferred field a human rejected never reaches an agent: `context_assembler._load_table_artifacts` strips both as it loads a table, so `dbprint context`, `get_table_context` and the Context tab never see them, and the MCP resources, `search_columns` and `get_diff` strip them on their own reads. The site's Columns and Relationships tabs keep them, marked `REJECTED by human annotation`.
- **Absence.** An empty `columns` map reads as "the read matched no rows", never "this table has no columns" (SPEC 2.2.7); an empty `grain.keys` reads against `grain.search`'s tri-state (absent / bounded / exhausted), never as a flat "no grain".
- **`notes_synthesis.synthesize()` reuse.** The FK target, `candidate_key`, `physical_layout_key`, `looks_like`, `sensitivity` and `epoch_unit` render through the same function `dbprint context` calls, so a wording change to one surface changes both. The site passes `hints_only`, which drops the classification-dispatched text: cardinality, null rate, range, percentiles and the value list all have a column of their own in the table.
- **Context tab.** Table and schema pages carry the fragment `dbprint context` prints for the same selection — the one table, or every table of the schema sorted — once per purpose, assembled by `view.context_view` through `engine.assemble_context` with default `AssemblyOptions`, so its source text is byte-identical to the CLI's. Both purposes are in the page and the picker switches client-side, so a static build needs no server. The fragment quotes database values, so its renderer (`web._render_context`) shows raw HTML and Markdown links as text; `nl2br` keeps the header's identity lines apart. Each page assembles twice, once per purpose; a static build's schema page over many tables renders its fragments in worker processes, as `dbprint context` does.
- **`sketch`** renders as a presence badge only — never the base64 payload, which runs to several kilobytes per column.
- **Markup.** A print is text written by whoever can commit to it, so none of it reaches the page live. User Markdown (`description.md`, notes, connection notes) renders through `web._render_markdown`, which shows raw HTML as text and keeps only `http`, `https`, `mailto` and relative targets live, judged after decoding character references the way a browser does; a refused link keeps its text and loses its target. Every other print value is autoescaped by Jinja. `app.js` writes data into the page only as text, and every diagram label is written in Mermaid's `#<code>;` entity form, so a quote or a pipe in a column name cannot end a label and start a statement.
- **Mentions.** A table or column named in a description or a column note links to its page or row, a plural naming the same table too. The link is made on the rendered page's text, never inside a link, an image, a code block, an address or a code span other than one naming the table exactly.
- **Shared readings.** Every surface reads one engine function per table-level fact and words its result: `baseline.read_manifest` (what a manifest holds and why it cannot be read), `freshness.classify` (live, stale or dormant), `value_list` (a value's count, its spellings and its notes), `notes_synthesis.holds_no_value` (a column holding no value, which states no `distribution`), `table_readings` (grain, statistics parameters, cardinality saturation, which annotations stand), `spec.edges.rejected_edges` (which verdicts bind) and `spec.rejection.without_rejected` (a column less the inferred fields a human rejected). `tests/fixtures/adversarial.py` carries each state a surface has disagreed on, and the renderers assert what they show of it.

### Static build

`build.py` enumerates every route `web.py` can serve for the given connections (index, one page per schema, one page per table) and drives the Flask app through `app.test_client()` — no port binding. One loaded print serves every page, and what renders in worker processes reads the print afresh; `docs serve` keeps loading it afresh per request. A site of many table pages renders them in worker processes started with `spawn`, up to the machine's cores, the tables naming the most others first, each worker over its own app and load of the print, while the calling process renders the index and schema pages over the cores the page workers leave. `--output` is recreated from scratch on every run so a page for a table the print no longer has never lingers; a marker file (`build.MARKER_FILENAME`) records that a prior `docs build` produced the directory, and recreating one without that marker requires `--force`, so the recipe can never `rm -rf` a directory it did not itself create.

### Vendored Mermaid

`static/vendor/mermaid.min.js` is the self-contained UMD build (not the ESM entry point, which loads its chunks as separate files) — MIT licensed, recorded in `NOTICE`, and opened by the one header line the prose lint requires of every JavaScript file, which a refresh from upstream restores. Loaded from a same-origin relative path in both `serve` and `build` output, so a relationship diagram renders identically whether opened from the live server or from a static host with no network access. It runs at `securityLevel: "strict"`: a `click` link to a table's page renders, a `click ... call` callback does not, and every label passes through DOMPurify.

---

## Cross-references

- [`format/v1/SPEC.md`](format/v1/SPEC.md) — normative format specification.
- [`format/v1/examples/`](format/v1/examples/) — reference print covering every classification and the relationship-graph round-trip.
- `../src/dbprint/spec/v1/*.schema.json` — packaged JSON Schemas.
- `../tests/conformance/` — reference conformance test suite.
- [`MCP.md`](MCP.md) — MCP server specification.
- [`ASSERTIONS.md`](ASSERTIONS.md) — assertion DSL specification.
- `../src/dbprint/docs/` — the docs site package; no separate spec document, since it renders the format this file and `format/v1/SPEC.md` already define rather than defining its own.
