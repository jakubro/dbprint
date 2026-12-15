# dbprint Guidelines

> **Audience**: engineers working on this codebase. Not end users — nothing here describes how to use dbprint, and nothing here is part of its public contract.
>
> **Purpose**: the conventions code, tests and documents in this repository follow. For how the pieces fit together at runtime, see [ARCHITECTURE.md](ARCHITECTURE.md). For the on-disk format contract, see [format/v1/SPEC.md](format/v1/SPEC.md) (normative).

<!-- shared:conventions -->
Each rule names what is easy to get wrong, not what a competent engineer already does by reflex. A rule a tool enforces is still written down, so code is right the first time.
<!-- /shared:conventions -->

Conventions here reflect patterns **actually in the codebase**.

**Test substrates are named here and in `ARCHITECTURE.md` only** — a user page states what the adapter does, not what the suite runs it on. The generators under `scripts/` emit the markdown shape the docs keep. `just lint` enforces both.

## Package conventions

Each package's runtime role is documented in [ARCHITECTURE.md](ARCHITECTURE.md); below are the style rules that ride on top. Dependencies flow downward only — see [ARCHITECTURE.md §1](ARCHITECTURE.md) for the layering rule.

### `adapters` — talk to one database

- ✅ Implement the `Adapter` ABC ([ARCHITECTURE.md §2](ARCHITECTURE.md)); return typed intermediate records (`TableMeta`, `ColumnStats`, ...), **never** artifact-shaped dicts.
- ✅ Honor the full abstract signature even when ignoring arguments (`del` the unused params with a comment rather than dropping them).
- ✅ Parameterize values, using the placeholder style the driver's configured `paramstyle` expects (`%s` for psycopg and mysql-connector; `?` for the Snowflake connector, which is opened with `paramstyle="qmark"`). **Fold and quote identifiers only through `adapters/identifiers.py`** — the carrier `list_tables` captures quotes every name a statement addresses; `just lint` fails a hand-rolled copy. **Build and split an FQN only through `spec/fqn.py`**, anywhere in the package; `just lint` fails a hand-rolled `.` split or join. Never interpolate raw values; row limits and sample sizes come from validated config integers, not from user input.
- ✅ **`scope.filter` is the one interpolated string, and the exception is deliberate.** It cannot be bound: a placeholder carries a value, and this is a boolean expression — and [SPEC 2.2.8](format/v1/SPEC.md) requires it recorded verbatim and forbids a producer parsing, rewriting or validating it, so there is nothing to hand a driver. It reaches SQL in exactly one place per adapter, the source expression every statistics query selects `FROM`. The trust boundary is `.dbprint.yaml`, which already names the connection whose credentials the run uses: anyone who can edit it can already reach the database. Nothing else in that block relaxes — the sample fraction is a float validated into `(0, 1]` at load, and a new scope key is parameterized or validated unless it is a predicate too.
- ✅ **A statement that carries a quoted column, a key literal or `scope.filter` binds no parameters.** pyformat drivers parse `%` in the text on their own side once parameters are passed (psycopg, clickhouse-connect and BigQuery's DB-API any `%`, redshift_connector one outside quotes, mysql-connector `%s`), so the seed goes in as a literal through `statements.seed_order`. Catalog statements binding names stay parameterized. `tests/adapters/test_dialect_guard.py` fails a bound statement that carries a swept column or the filter. A key literal's escaping is correct under one string-literal grammar only, so an engine whose session can change that grammar pins it when the session opens.
- ✅ **An unbound statement reaches the engine as written.** google-cloud-bigquery's DB-API and clickhouse-connect's DB-API cursor turn `%%` into `%` even with nothing bound, so their `exec_query` doubles every `%` first. Both test cursors do the drivers' rewrite.
- ✅ Gate vendor connectors behind a lazy import + extras message; expose a `cursor_factory` seam for databases that cannot run in-process (see [ARCHITECTURE.md §2](ARCHITECTURE.md)).
- ✅ **An adapter's SQL is validated against its own engine's dialect, and that is not optional.** Each adapter package declares a `DIALECT` (vendor + driver paramstyle); `tests/adapters/test_dialect_guard.py` sweeps every statement the adapter emits from a recording proxy on its live cursor and rejects syntax the declared vendor does not accept. A new adapter adds its declaration, and the sweep covers it. Two things the guard needs to keep working: the contract fixture must stay wide enough for the classification-specific statistics branches to run (they emit nothing on a three-row table, so their SQL would go unchecked), and a new vendor-exclusive construct belongs in `adapters/dialect.py`'s support table.
- ✅ **Every hand-written SQL statement keeps one house style.** Keywords, built-in function names and type names are uppercase; identifiers stay exactly as written. `JOIN`, never `INNER JOIN`; `FULL JOIN`, never `FULL OUTER JOIN`; a single short condition stays on the `JOIN ... ON` line, and several end that line with `ON` and follow two spaces deeper, `AND` leading. Every table and derived table carries an alias written without `AS` — a statistics source is always `src` (`identifiers.SOURCE_ALIAS`) — and every column reference is qualified with it, single-table statements included. `COUNT(1)` counts rows, `COUNT(col)` counts non-nulls, never `SUM(CASE WHEN col IS NOT NULL ...)`. Percentages put the multiplier first (`100 * x / y`). Carve-outs: ClickHouse function and type names keep their own case, since ClickHouse resolves them case-sensitively; the table inside a `scope.filter` wrapper or a sample copy stays unaliased, so a filter written against the table's own name still resolves; output-column references (`ORDER BY cnt`, a CTE's own columns) stay bare; `GRANT`, `SHOW`, `DESCRIBE` and DDL (a view's body included) follow the casing rule alone. A table function takes an alias like any table, so `GENERATE_SERIES(1, n) gen (i)` is read as `gen.i`. Every alias is a three-letter mnemonic of its object (`cls`, `att`, `nsp`). Layout is judged on the Python source, not on the emitted text: a statement or fragment written across lines is one triple-quoted f-string, never pieces joined by `\n`. Inside it each clause keyword (`SELECT`, `FROM`, `WHERE`, `GROUP BY`, `HAVING`, `QUALIFY`, `ORDER BY`) stands alone and its body starts on the next line two spaces deeper (`SELECT DISTINCT` and `LIMIT n` keep their word on the keyword's line); a select list puts one item per line, trailing commas; joins sit under the first source; a `CASE` with more than one `WHEN` puts each `WHEN`, `ELSE` and `END` on its own line; a multi-line fragment interpolated into it goes through `indented(x, N)`, N being the column it sits at in the source. A statement stays a one-line f-string only when all of these hold: it is under 100 characters, selects `tbl.*` or one `tbl.column` (an `AS` alias on that column allowed), reads one table with no sample clause and no join, and has at most one `WHERE` condition with no `AND` or `OR` — an interpolated `scope.filter` counts as one, and the `scope.filter` wrapper keeps its unaliased `SELECT * FROM table WHERE ...` form. A fragment that fits one source line is written on one line. `just lint` checks every `.sql` file against the casing, alias, qualification and layout rules above, with no line over 120 characters, and an adapter page's `sql` fence against the same rules, casing alone where it holds a `<placeholder>`. Review holds the statements adapters build and what no check can judge: the clause body's two-space indent, one `WHERE` condition per line, blank lines grouping a long `SELECT`, and whether a `CASE` handles NULL first where its input can be NULL.
- ✅ **Every type spelling an adapter's catalog can report is declared.** It is listed in `tests/adapters/fixtures/type_spellings.yaml` with the classification it must publish; the adapter keeps no numeric/temporal/boolean/json tuples of its own (the shared predicates in `spec/classification.py` decide the family), adds a vendor type its engine cannot compare or enumerate to `_UNSUPPORTED_TYPES`, and a vendor type it profiles as `text` to `_TEXT_TYPES`.
- ✅ **A statement near-identical across engines is written once, in `adapters/statements.py`.** What an engine spells differently becomes a `Dialect` field once a second engine needs the same seam; a quirk only one engine has stays in that adapter, passed in as an operand or a rendering.
- ✅ **A declined column is kept out of statements by the driver, never by a builder.** An adapter hands `run_phase_a` its `declines` predicate, and its Phase B goes through `run_phase_b`, so one column's failed statement degrades that column, not its table.
- ✅ **A type with a lossless comparable form goes in the rendering module's operand map** (`render_operand`), never into a statement: every comparing, grouping or aggregating statement reads the column through it.
- ✅ **A per-type rendering rule lives in the adapter's `rendering.py` and nowhere else.** A temporal type tuple or a `_render*` function in any other adapter module fails `just lint`.
- ✅ **A cell value reaches a `ValueCount` only through `spec.rounding.measured_value`.** No adapter converts a numeric cell itself; `just lint` fails on a `float(...)` or a `ValueCount` that bypasses it.
- 🚫 Do not stamp `classification` onto stats — the engine applies the spec priority. Do not log anything beyond the one statement trace `exec_query`/`pg_dump` already emit (see Logging, under Python). Do not catch user-SQL execution errors (let them propagate so the assertion layer surfaces them).

> **What the dialect guard does not prove.** It proves an adapter emits syntax its own engine accepts. It cannot prove the engine accepts the statement — only running it against that account does. The Snowflake adapter runs against an in-process duckdb substrate, so a green suite is evidence of dialect conformance, never of live validation.

### `cli` — parse, dispatch, render

- ✅ `import rich_click as click`. One module per subcommand under `commands/`, each exporting a `<verb>_command` callback wired into the root group in `main.py` via `add_command`.
- ✅ A command callback's docstring **is** its `--help` text, and it carries every section: a one-line summary, then purpose + side effects, then `**Arguments:**` documenting positionals (Click renders no `help=` on arguments), then `**Exit codes:**` and `**Examples:**`. Every one of these is a Markdown heading inside the docstring itself: `main.py` sets `rich_click.TEXT_MARKUP = "markdown"`, so the docstring is the entire help text and Markdown renders as written. Make every option `help=` concrete, with an inline example where the value is non-obvious. The reference at `docs/CLI.md` is generated from `--help` (`just docs`) and golden-tested, so help is the single source of truth — never hand-edit `docs/CLI.md`. That golden is the one test of help text.
- ✅ Exit via `ctx.exit(worst_exit(*codes))` — engine exit codes are data on the result objects; the command combines them by `EXIT_PRECEDENCE`, never with `max`. Never `sys.exit`.
- ✅ Detect TTY in exactly one place (`rendering.resolve_render_mode`, the only `isatty()` caller). The TTY/piped branch belongs only at renderer selection. Machine formats and `--output` writes always force piped.
- ✅ Catch per-connection setup failures and turn them into a synthetic result with the connection exit code; never let one connection abort the run.
- 🚫 No SQL, adapter, or engine logic in the CLI. It builds an adapter via the registry, constructs `Engine`, and renders the result.

### `config` — load and validate

- ✅ Pure parsing and validation of `.dbprint.yaml`, the connections file, and `.env`. Frozen dataclasses; `tuple` fields; `default_factory` for nested config.
- ✅ Validate `.dbprint.yaml` whole against the packaged `config/project.schema.json` — the schema editors use — plus the few cross-field checks a schema cannot state, and raise one `ConfigError` listing every problem by its full path. The builders after it construct, never validate. Accumulate every unresolved credential key and raise once, listing them all.
- ✅ A constraint the schema states is tested once per error kind, with the path it reports — never once per block it may sit in.
- 🚫 No database I/O. The only filesystem access is config discovery (walk up for `.dbprint.yaml`).

### `conformance` — validate a print

- ✅ `validate_print()` returns `list[Issue]`, ordered (it relies on `Issue` being `frozen=True, order=True` with field order == sort order). It **never raises for a format-level problem** — malformed YAML becomes a `schema.invalid-yaml` Issue.
- ✅ Raise only for filesystem/IO problems it genuinely cannot inspect.
- ✅ A validator recomputes a published value through the same shared `spec/` rule the producer wrote it with, clamp included (as in `coverage_share`) — a hand-rolled division instead rejects every clamp the producer legitimately applies. The clamp does hide the condition that caused it, so the operands it was applied to are checked separately, and that check is what reports the disagreement. Where the operands settle a flag the rule takes (`exhaustive`), derive it from them rather than reading it back, or the compare becomes a value against itself; where only the producer knows — a list may be short by its own truncation — the published field is the only source and `_is_exhaustive` reads it.
- ✅ A rule the producer and the validator both apply lives once in `spec/`, which `conformance` may import ([ARCHITECTURE.md §1](ARCHITECTURE.md)); no package keeps a twin held in step by an agreement test.
- ✅ Issue codes are dotted namespaces (`schema.*`, `stats.*`, `version.*`); `spec_ref` cites the section (`§2.2.3`). Severity is exactly `error` or `warning` — there is no `info`.

### `spec` — normative helpers

- ✅ Pure, deterministic, no I/O, no state (`classification.py`, `looks_like.py`). The branch order **is** the spec priority — first match wins; do not reorder.
- ✅ `FORMAT_VERSION` lives in `spec/v1/__init__.py` as the single source. JSON Schemas load once via `importlib.resources` (shipped in the wheel).
- ✅ **Artifact YAML is parsed only through `spec/artifact_yaml.py`**, never `yaml.safe_load` or a PyYAML loader class: its loader runs on libyaml's parser, and a custom loader subclasses `ArtifactLoader`. `config/` is exempt — it reads user-authored files, not artifacts. `just lint` fails any other module naming a PyYAML load function or loader.
- ✅ A closed vocabulary with a `Literal` in `spec/` and an enum in a `spec/v1/*.schema.json` keeps one hand-written copy and generates the other from it.

### `engine` — orchestrate

- ✅ `generate()` and `compute_diff()` share the private `_run_extraction()` pipeline; the divergence is the write-or-not boundary ([ARCHITECTURE.md §3](ARCHITECTURE.md)). Frozen request dataclasses in, result dataclasses out, `Literal` status fields.
- ✅ A run's writes go through its stage and commit together ([ARCHITECTURE.md §4](ARCHITECTURE.md)): the unit of all-or-nothing is the run's commit, and a caught table failure still isolates to that table. Never overwrite user-authored `description.md` or `statistics.annotations.yaml`.
- ✅ **Every number a renderer shows goes through `spell_number` or `spell_percent`** (`spec/value_text.py`): no format spec, `round()`, `%`-formatting or Jinja `round`/`format` filter in a renderer outside layout geometry; `just lint` fails one.
- ✅ **Artifact YAML targets YAML v1.2's core schema**, not PyYAML's own (1.1-based) default resolver: `yaml_dumper.py`'s `str` representer quotes a scalar whenever a 1.2 parser would retype it (null/bool/int/float), covering the exponent-form float production 1.1 misses. A new driver type is handled where the value is read — `render_text` in the adapter's `rendering.py` for a string-like column, `spec.rounding.measured_value` for every other published cell — never by a new dumper representer. The dumper refuses `set`, `bytes` and any unrecognised type with `UnrepresentableValue` rather than writing a `!!set`/`!!binary` tag.
- ✅ **No reader mutates what it loads.** A `PrintReader` (`engine/baseline.py`) parses each file once and hands every caller the same document — every table of one context assembly, and every page `docs build` renders from one load of the print — so a change made to one reaches all the rest. Copy a document before changing it ([ARCHITECTURE.md §11](ARCHITECTURE.md)).
- 🚫 The engine knows the on-disk layout but not Click — it returns typed results, it does not render.

### `assertions` — the check DSL

- ✅ Structural problems raise `ParseError` (in `parser.py` only). Bad predicates and failed checks **return** (`MalformedPredicate`, `Outcome(malformed=True)`, an `Issue`) — the evaluators never raise for assertion failure.
- ✅ The predicate AST is a closed set of frozen dataclasses unified by a `Predicate` union alias (not an enum, not a class hierarchy). Adding a form means: new dataclass, extend the union, add the `_parse_*` branch **and** the `_eval_*` branch.
- ✅ Every evaluator's `evaluate()` sorts its `Issue` list before returning — determinism is part of the contract. Issue codes come from the codes module, never hardcoded strings.

### `mcp` — serve prints

- ✅ `resources.py` and `tools.py` are **pure**: `(state, *args) -> dict | dataclass`, no SDK import, no `async`. `server.py` is the only file that imports `mcp` and wires the pure handlers to the SDK ([ARCHITECTURE.md §11](ARCHITECTURE.md)).
- ✅ The `[mcp]` extra is gated by the CLI caller, not re-checked in `server.py`. HTTP transport binds to loopback only (enforced upstream), and `server.py` answers only a loopback `Host` and `Origin` (MCP.md 6.2). Every parse goes through the served state's `ParseCache` (`mcp/parse_cache.py`), which re-checks each file's identity on disk per call (MCP.md 7.1); a cached document is shared, so no reader mutates what it loads.
- ✅ Errors are factory functions returning a frozen `McpError` (which subclasses `Exception`); codes are restricted to the `JsonRpcCode` `Literal`. Both entry points surface the typed error to the client: `read_resource` translates it into the SDK's own error object (`mcp.shared.exceptions.MCPError(code, message)`), and `call_tool` catches it explicitly and returns `CallToolResult(..., is_error=True)` itself — the SDK does not wrap a raised exception into one.

<!-- shared:testing -->
## Testing

A test pays for itself only by catching a regression that a user or consumer would notice and nothing cheaper catches. Every other test is maintenance cost.

### Principles

- **Two-sided acid test.** A test fails on a wrong implementation and passes on a correct rewrite that keeps the contract: a rewording, a restyle, a refactor. One that fails the second half is a change detector and is deleted or rewritten to the contract, never updated to the new wording. Deleting or rewriting a test that pins implementation is ordinary work, never weakening the suite.
- **Test stable invariants** (keys, relationships, contracts), not derived or computed values, which break when logic legitimately evolves.
- **Test the public contract.** Input to output through the surface a consumer uses: an API, a command line, a protocol, a user journey. Real dependencies where practical.
- **Assert an observable outcome.** A test never ends at "does not raise"; it names the value, state, status or output that proves the behaviour.
- **Each behaviour once, at the lowest layer that observes it.** A pure function's variants are one table in its unit test. Its wiring into a page or a command is one end-to-end case. A component test replaying an end-to-end journey is a duplicate.
- **One table row per equivalence class of input,** never one test per example, per tool, per status or per flag.
- **A change adds a test only for a new or changed public contract that no test covers.** A rewording, a restyle or a refactor adds none. Removed behaviour removes its test.
- **A fix proves itself once.** The fails-before, passes-after run is a one-off against the unfixed code. A regression test stays only for a silent failure that can plausibly recur (a race, data loss, a leak, a contract between modules), folded into the contract test it extends and named for the behaviour.
- **Keep as load-bearing:** one negative case per conformance rule or error code, real-dependency integration, containment, data loss, races, leaks, and a property test where a pure helper promises something for every input.
- **A property test states the helper's contract, never its implementation.** The expected value comes from the contract or an independent parser, never from the helper's own arithmetic. A counterexample the search finds is pinned beside its fix.
- **Coverage floors and mutation runs locate untested contracts and are never quotas.** A surviving mutant in a string literal or display code is no gap, a line reached only through a private-helper test is not covered, and one test may cover several claims.
- **A unit-test file covers one source module** and splits when that module splits. An end-to-end file covers one feature.

### Expected values and mocks

- **The expected value is independent of the code under test.** A literal written by hand, or the output of an independent reader. Never a field read back from the config it was parsed from, a live object's own attribute, a constant, or a formula recomputed from the source's own rounding or formatting.
- **Ask what source change would make the test fail.** If the only answer is editing the artifact the expectation was derived from, it is not a test.
- **A message or refusal is asserted by its kind and its subject:** the error code, exit status or field, and the thing it names. Not by a sentence copied from the source. A log line is asserted by its level and the object it names, never by its text. Where text is the product, one golden per artifact, regenerated by a command and reviewed in the diff.
- **Do not mock a pure function** to isolate a test. A hand-written stand-in diverges silently from the real one, and the real logic never runs. Mock only what is impure: the network, the clock, non-determinism. Where a mock is unavoidable, its shape is reviewed against the real implementation whenever that changes.
- **A bound is checked against a fixture past it.** `<= CAP` over fewer rows than the cap passes with the cap removed.
- **Two hand-kept copies are never held in step by a test.** Import one copy, or generate one from the other and check the generator once. A hand-written document is checked at release review, never by a suite test that reads it.
- **A test whose failure only warns cannot fail the run.** Make it block or delete it.

### Not tested

- **Language and framework guarantees:** dataclass defaults, `default_factory` execution, enum or `Literal` membership, `isinstance` on typed constructs, a framework's serialization, render counts. The declaration is the spec.
- **A mocked collaborator echoed back:** mocking the only collaborator and asserting its return reaches the response tests the framework.
- **Presentation:** colours, classes, glyphs, pixel distances. The visual snapshots own the look.
- **Style, naming, ordering, charset, import policy and "every X declares Y" rules.** Those are lint steps, never test cases, and the lint script gets no tests of its own.
- **Private functions and private attributes.** Test through the public surface. A branch only a private-helper test reaches is dead code or a missing public test.
- **The harness:** fakes, shims, stand-in databases, fixtures, sandboxes and test helpers. Delete the test unless the harness ships to users.
- **A past bug's one-off shape:** a test named after an incident or a review ruling, or one per error variant a fix once handled.

### Tests that fail on no bug

| Shape                 | Example                                                                               | Fix                                        |
| --------------------- | ------------------------------------------------------------------------------------- | ------------------------------------------ |
| Same-source assertion | parse a config, assert a field read from the same file                                | an independently authored literal          |
| Reimplemented mock    | a hand-rolled formatter standing in for the real one                                  | let the real function run                  |
| Change detector       | `assert "whoever maintains" in err.detail`; a button's colour; `mock.call_count == 2` | assert the kind and the subject, or delete |
| Agreement test        | a constant compared with its twin in another file                                     | one copy, imported or generated            |
| Convention test       | an AST walk in pytest flagging `open()` without an encoding                           | a lint rule                                |
| Layer duplicate       | a component test and an end-to-end spec with one title                                | keep the lowest layer plus one wiring case |
| Private surface       | calling `svc._fork_copy()` directly                                                   | go through the public API                  |
| Incident pin          | a test named for one review ruling; one test per error variant a fix once handled     | fold into the contract test or delete      |
| Harness test          | asserting a stand-in database answers like the vendor                                 | delete                                     |

### Running tests

- **A warning fails the step that prints it.** Test runners escalate warnings to errors, and every other step of the gate passes its output through a filter that fails on a warning line. A warning that cannot be removed at its cause is dropped by name with the reason it cannot be, so any other warning from the same tool still fails.
- **Writes go to temporary paths,** never the working tree.
- **The suite opens no network socket.** A test needing a loopback server opts in for that module alone.
- **Every run is capped** in time and memory by the recipe; a heavier run raises its own cap through the recipe's variables.
<!-- /shared:testing -->

### How the suite runs

`just test-cov` enforces the coverage floor over the whole suite; `just test-python` runs without coverage, so a scoped run measures nothing and fails nothing.

- **A per-file coverage percentage disagreeing between two runs of an unchanged tree is worth a second run before it is trusted as a regression.** Re-run `test-cov` once more on the same tree; only a repeat disagreement is real. A single run's number is not self-certifying — coverage.py's own run-to-run stability on this suite has not been proven.
- **`-n auto` is sized by memory, not by cores.** `tests/conftest.py` divides the smallest of a 32 GiB ceiling, the cgroup limit and `MemAvailable` by a per-worker allowance; `DBPRINT_TEST_MEMORY_MB` overrides the ceiling.
- **Postgres and MariaDB are one server per run, shared by every worker.** The first worker to need one starts it; each test takes its own database, and the run's controller stops the server at session end. A Spark session and the BigQuery emulator cannot be shared that way, so `--dist loadgroup` spreads their tests over a few xdist groups, one instance each (`_GROUPED_SUBSTRATES` in `tests/conftest.py`).
- **A test needing a server says so at collection.** The collection hook marks an item `live_server` from its fixtures: a substrate fixture taken as an argument, or a vendor parameter resolved through `adapter_factory` / `sql_adapter_factory`. A fixture fetched inside the body with `request.getfixturevalue` and no vendor parameter is invisible to it, so `test-fast` would start that server — take the fixture as an argument instead.
- **The warnings dropped by name here:** an `ignore` in one test's `filterwarnings` mark, the Spark launcher lines and PySpark's pandas notice `install` drops, Vite's chunk-size limit sized to Mermaid's own chunks.
- **Optional extras**: `postgres` (`psycopg[binary]`), `mysql` (`mysql-connector-python`), `snowflake` (`snowflake-connector-python`), `duckdb` (`duckdb`), `clickhouse` (`clickhouse-connect`), `redshift` (`redshift-connector`), `databricks` (`databricks-sql-connector`), `bigquery` (`google-cloud-bigquery`), `mcp` (the `serve` command: the MCP SDK plus the anyio, Starlette and uvicorn it imports directly), `docs` (the `dbprint docs` site: Flask, Markdown, inflect, and the Jinja2 and MarkupSafe it imports directly), `dbt` (`sqlglot`, for `dbt_manifest` lineage). `deptry` fails `lint` on a package imported but not declared, or declared but imported by nothing; a connector imported through `importlib` and the test toolchain are named in `[tool.deptry]` instead. `dev` pulls the test + lint toolchain, plus `chdb` for the ClickHouse contract suite — the one substrate here that is a library, not a server — and `pyspark`/`delta-spark` for the Databricks one. Redshift has no substrate of any kind, local or in-process; its contract suite runs against Postgres, wrapped in a shim that answers the Redshift-only catalog statements from Postgres's own catalog (tests/adapters/conftest.py). Databricks has none either: its production driver speaks Databricks' own wire protocol, which nothing local can stand in for, so its contract suite runs a real local PySpark + Delta session instead — a genuine engine, but the `information_schema`-absent fallback path only, never real Unity Catalog. BigQuery's contract suite runs against a real `goccy/bigquery-emulator` container instead, reached through a REST-based test cursor rather than the real `google-cloud-bigquery` client (measured to hang against this emulator) — a genuine query engine, but several `INFORMATION_SCHEMA` views are absent from it regardless. Vendor connectors are imported lazily so a base install never pays for them.

### What the suite asserts

- **The real dependencies are the substrates in [ARCHITECTURE.md §10](ARCHITECTURE.md),** and what a substrate cannot show is stated there, never pinned as SQL text. Only a vendor rule no substrate models is asserted on the emitted statement.
- **A SPEC clause is not re-tested at every layer**, and a per-adapter file holds only what the contract battery cannot express.
- **A renderer asserts the states it shows; a pass-through channel asserts once that it passes through.** `tests/fixtures/adversarial.py` carries each state that has produced a wrong rendering, and `dbprint context` and the docs site each assert what they show of it. An MCP tool's reply equals the CLI's, a resource read equals the file's bytes, `context --format json` carries `statistics.yaml` less the stripped fields.
- **Property tests read their expected value through `yaml.safe_load`, `float()` or `Decimal()`:** a round trip, a spelling that never takes an exponent, a share that never reads as `0%`. A counterexample is pinned with `@example`.
- **Mutation runs cover `spec`, `assertions` and `conformance`** (`just mutate-python <package>`). A surviving mutant one of those packages' tests cannot reach, because a test outside `tests/<package>` kills it, is no gap. An equivalent mutant is recorded with its reason in `[tool.mutmut]`'s `do_not_mutate_patterns`.

### Structure

The pytest tree under `tests/` mirrors the source layout.

- **`conformance` is the format gate.** Tests validate generated prints through `validate_print()` and assert zero `error`-severity issues; the suite is also consumable by external CI ([ARCHITECTURE.md §1](ARCHITECTURE.md)). A validator negative case lives in `tests/conformance` alone.
- **`MockAdapter`** (`adapters/mock.py`) drives engine tests without a database. Every adapter runs the shared contract battery (`tests/adapters/test_base_contract.py`) against its substrate. Its answers are the fixture's, so two reads of one table agree by construction — pass `responses={method: [...]}` where a test needs one read to disagree with the next, which is the only way a table taking writes between two statements is representable here.
- **Scaffolding a second module would copy lives in a `tests/_*.py` helper, and a production rule is imported, never respelled.** A test of a rule itself keeps literal values as its ground truth, since one derived from the rule cannot fail.
- **A producer test asserts against the validator, not against a remembered shape.** It folds one `validate_print` assertion into its own body, never a standalone `*_conforms` test — a test that never validates what the engine emits can bless an artifact the suite rejects.
- **Fixture objects are named from the reference example's seed-bank domain.** The canonical objects come from `scripts/sql/schema.sql` — `seedbank.taxon`, `seedbank.collector`, `seedbank.vault`, `seedbank.accession`, `seedbank.germination_trial`, `seedbank.specimen_image`, `seedbank.storage_reading`, `fixture.shape_probe` — and the same domain already covers `curator`, `herbarium`, `herbarium_sheet`, `viability_check`, `botanist`, `curation_event`, `active_curators`, `garden`, `cultivar`, `fieldwork`, `sowing_trial`, `germination_reading`, `curator_profile`, `curator_note`, `batch`, `fixture.staging`, `fixture.contact_probe`, `fixture.credential_probe`, `fixture.probe_target` and `fixture.type_probe`. `arboretum` is the vocabulary's word for the database-level segment of a three-part FQN, a tier none of the above names. Two things stay: the schema names a database itself supplies (`public`, `information_schema`, `pg_catalog`, `mysql`, `sys`), and structural placeholders carrying no domain at all (`public.t`, `a`/`b`/`c`, `wide`, `narrow`). `loan` is excluded, not sanctioned — a specimen loan is real vocabulary here, but the word reads as financial on sight; qualify it (`specimen_loan`) or reach for a different object. Extend the vocabulary here as a fixture needs it — add the word in the same commit that uses it. `field_site`, `field_log`, `field_round` and `sample` are further structural table names, carrying no fixed shape of their own. `orchard`, `nursery`, `seed_lot`, `tally`, `gauge`, `bed` and `plot` are further table names, and an inheritance or partition child suffixes its parent's name (`orchard_row`, `nursery_bed`, `fieldwork_backlog`, `herbarium_eu`, `sowing_trial_early`).
- **A view suffixes the object it reads: `_v`, or `_mv` when materialized.** `active_curators_v`, `specimen_loan_v`, `germination_by_taxon_mv`. The stem stays a sanctioned name, so the suffix adds a shape rather than inventing vocabulary.
- **A pluralized object name is a divergence everywhere except where the plural is the subject.** Fixtures are singular (`seedbank.taxon`, `seedbank.botanist`), because a plural reads as a different object from the one the vocabulary sanctions. The one exception is `tests/engine/test_inference.py`'s `public.curators`, where the foreign-key stem rule under test is what strips the `s` — renaming it would delete the case.
- **A column is named by the role a fixture needs it to play**, so a rename cannot silently move a test's subject: a foreign-key-shaped id is `herbarium_id`; a low-cardinality categorical is `rank`; a nullable integer is `seed_count`; a nullable timestamp is `withdrawn_at`; a non-nullable future-dated timestamp is `matures_at`; a row's last-update stamp, the one column a page may read as the data's currency, is `updated_at`; a self-referential FK is `mentor_id`; an id column carrying no constraint is `recorded_by`; a binary blob is `field_photo`; a free-text column is `field_notes`; a numeric measure is `viability_pct`; `herbarium`'s own climate categorical is `biome`; a digit-shaped numeric identifier carrying no sensitivity token of its own is `accession_number`; a column existing only as an annotation, with no statistics of its own, is `shelf_location`; a free-typed column with no role beyond filling out a shape (a composite-key member, a column outside a declared key) is `condition`, `cohort` or `plot`; a personal-data column is one of `seedbank.collector`'s own — `full_name`, `email`, `phone`, `institution`, `street_address`, `postal_code`, `country_code`. `tests/spec/test_sensitivity.py`'s corpus is not fixture vocabulary: its names are the classifier's own input and stay real-world PII, finance, health, HR and telecom words; a shipped example needing a materialized sensitivity case already has one in `vocabulary_schema.sql`.
- **A fixture name implies a shape.** A test may use a real seed-bank object's name only with that object's real columns; a fixture needing a different shape invents a different object rather than borrowing a name it does not honour.
- **pytest runs with `--disable-socket --allow-unix-socket`,** so a test reaching a TCP address fails. A test against a loopback server carries `allow_hosts(["127.0.0.1", "::1"])`, which the collection hook adds to every `live_server` item; a live-warehouse module carries `enable_socket`.
- **Tests write to pytest's tmp paths, the scratch tree.** The live clusters build under the first system temp directory their own account can write to, and a session-scoped guard fails the run if anything the suite named appears outside it.
- **The suite sandboxes itself outside a container.** `pytest_configure` re-execs under `bwrap` with the host bound read-only, only the scratch tree writable and a private PID space, so a fixture writing to an unexpected path fails instead of reaching the machine, and no server the run starts outlives it. Inside a container it is skipped deliberately — the blast radius is already the container, and namespace creation is usually unavailable there. A missing `bwrap` outside one raises rather than falling back: a sandbox that quietly does not run is worse than none, because it is trusted. CI gains nothing from this, since the workflow itself runs in a container.
- **A run reclaims what an interrupted run left behind, by owner, never by name.** Every live substrate is recorded in `dbprint--substrates/` under the scratch root before it starts; the next session's start stops each one whose recording process is provably dead and leaves a live or unjudgeable owner's alone, so two suites can share a machine.
- **A skip total means nothing without its reasons.** Every skip is a declared capability or credential gate — a vendor lacking the primitive a test exercises, or a live tier's credentials. A substrate that is present but cannot start fails its tests, naming what held the port or the memory, so a starved run cannot pass as a green one with tests silently unrun. Compare skips per reason line, never as a bare count.

<!-- shared:python -->
## Python

### Tooling

- **Ruff lints and formats; `ty` checks types; pytest runs the tests.** Line length is 100.
- **Ruff runs its default rules plus additions,** never an enumerated rule list, so a version bump adopts the new defaults. A rule that does not fit a site is suppressed at that site with its reason. A config-level or file-level opt-out is indistinguishable from never adopting the rule, and the one pattern exception is `F401` in `__init__.py`.
- **Ruff's `RUF001` to `RUF003` are not the ASCII gate.** They flag only characters confusable with ASCII, so they miss the em dash, the section sign and the box-drawing dash. The ASCII prose check in `just lint` is the gate; the Ruff rules stay on as defence against homoglyphs.
- **Run `uv` through `just`.** The recipes route `uv` to a virtual environment outside the source tree; a bare `uv sync` or `uv run` creates `.venv` in the working directory.
- **Run `just check` before every commit** and fix every issue. A change touching only comments and docstrings runs `just lint`.

### Module layout and docstrings

- **Every `.py` file opens with a module docstring,** then a blank line, then `from __future__ import annotations`, then the imports. A package marker holding nothing but its docstring has no code to annotate.
- **A blank line follows every docstring:** module, class, function.
- **Docstrings sit on the public surface:** public functions, classes and methods, in imperative mood. On that mandated surface a one-liner may restate the name and the hints; anything beyond the restatement adds a fact. A private helper gets none unless a reader would otherwise get its behaviour wrong. A `test_*` function is not public surface: its name is its description.
- **One line is the default.** A second line carries a fact the first does not: a non-obvious contract, an edge case, a `Raises` clause. Never restate the signature or the type hints.
- **A public class carries a docstring,** dataclasses and records included, where field semantics or ordering rules need stating.
- **No `Args` or `Returns` sections** where the type hints carry the meaning.
- **Public definitions precede private ones,** at module level and inside classes, wherever the reorder keeps the code valid. A private consumed at import time (a decorator target, a base class, a constant's input) stays above.
- **One subject per module:** one behaviour class, or one set of functions on one subject. The value types it uses (dataclasses, NamedTuples, TypedDicts, protocols) and its exceptions sit beside it. A module holding two behaviour classes is two modules.
- **A module stays under about 500 lines, a test module under about 1,000.** The cap is advisory: a module whose one subject needs more lines keeps them.

### Type hints

- **PEP 604 unions and built-in generics:** `str | None`, `list[str]`, `dict[str, Any]`. Never `Optional`, `Union` or `typing.List`.
- **A return type on every function,** `-> None` included.
- **`Protocol` for structural contracts,** with `...` as the method body; a `Callable` alias for factory hooks.
- **`cast` only to narrow a value the checker cannot see is narrower,** such as a catalog string into a `Literal`, and never as a habit.
- **`| None` only where `None` is a meaningful value,** not for an attribute that is not yet initialized.

### Imports

- **Four groups, blank-line separated:** `__future__`, standard library, third party, first party. Intra-package relative imports continue the first-party group. Two blank lines before the first definition.
- **Cross-package imports are absolute; intra-package imports are relative.**
- **A lazy import is for two reasons:** an optional extra, imported inside the function with the `ImportError` re-raised as the install command that fixes it, or a cycle or a heavy import taken off the hot path.
- **`__all__` in a package with a curated public surface.** Everywhere else an import nothing uses fails the lint, and `from x import *` appears only in an `__init__.py` that defines `__all__`.

### Data structures

- **`@dataclass(frozen=True)` is the default** for records, results, requests and config. A mutable dataclass is for an accumulating result.
- **A mutable default comes from `field(default_factory=...)`,** never a bare `[]` or `{}`; a function argument defaults to `None` and builds the list or dict in its body. A module-level default constant is copied inside the factory.
- **`tuple[...]` over `list[...]`** for fields that never change after construction; vocabulary sets are `frozenset`.
- **`Literal` for closed string sets, never `enum.Enum`.** The alias is declared at module top in `PascalCase`.

### Naming

- **Private helpers, attributes and constants take a leading `_`.** Constants are `UPPER_SNAKE`; compiled regexes end in `_RE`; classes and type aliases are `PascalCase`; everything else is `snake_case`.
- **Idioms:** a walrus for filter-then-check (`if items := [...]:`), tuple unpacking over index access, a comprehension over an append loop when the body is one expression.
- **Paths are `Path` objects,** resolved once when configuration loads.
- **Shared expensive resources** (database and API clients) are hoisted to `UPPER_CASE` module constants. A one-shot script runs at module level; `def main()` with a `__main__` guard is for a module also imported elsewhere.
- **Never shadow a builtin or a standard-library name,** such as `id`, `type`, `list` or `filter`.
- **Keyword-only arguments (`*`)** for options that would otherwise be positional noise.

### Whitespace and layout

- **A blank line precedes every control block** (`if`, `for`, `while`, `with`, `try`) and every `return` or `raise` that is not the first statement in its block, and follows a block before the next outer statement.
- **Tight, no blank lines:** dataclass fields, dict and list literals, comprehensions, runs of related assignments, and `elif`, `else`, `except`, `finally` chains.
- **`if`, `elif`, `else` for mutually exclusive return dispatch,** not a run of bare `if cond: return` ending in a fallthrough.
- **A construct split across lines puts one element per line,** with a trailing comma; comprehensions are exempt, since they carry no element commas. The formatter owns blank lines between definitions.
- **Siblings share one shape.** Constructs of one kind side by side — the elements of a collection, the values of a dict, a run of assignments, the same argument across sibling calls — are all split or all on one line, never split only where one outgrows the line. The formatter joins whatever fits, so a trailing comma holds a short sibling split.

```python
def shipping_band(weight_kg: float, express: bool) -> Band:
    """Return the band a parcel ships in."""

    billed_kg = math.ceil(weight_kg)

    if express:
        return "express"
    elif billed_kg <= LIGHT_LIMIT_KG:
        return "light"
    else:
        return "heavy"
```

### Error handling

- **Raise for caller errors and structural problems the caller cannot recover from in line;** return a typed outcome when the failure is data the caller aggregates. Match the package's existing split.
- **Raise the most precise standard-library exception.** A custom class exists only where a handler selects on it, and subclasses the most precise base.
- **A message is lowercase, actionable and quotes the offending value with `!r`.** A user-facing error embeds its remediation.
- **The message goes inline in the `raise`.** A variable holds it only when it is built over several statements or read again, such as logged before the raise.
- **`raise NewError(...) from exc`** whenever wrapping a caught exception.
- **Catch specifically.** A broad `except Exception` belongs at the seam that fans work out: wrap each unit, log it, keep the partial results and raise the collected group so the run still fails. Inside a computation the only honest outcome is to stop. A deliberate broad catch carries its reason at the site.
- **Never `except: pass`,** and never a guard against a state the surrounding code guarantees cannot occur.
- **Paths derived from the home directory are accessor functions,** not module-level constants: a constant freezes the home at import time and ignores a test's patched one.
<!-- /shared:python -->

### Citations

**Spec citations in docstrings and comments are written `SPEC 2.2.3` / `MCP.md 3.1`, never with a section sign.** String literals keep theirs: `spec_ref` values are written to the terminal by `check`, and the format specification illustrates that field with a section sign, so rewriting them would both change what users see and diverge from the normative document. Error-message literals reach stderr for the same reason.

### Run-all-then-report

- **Run-all-then-report**: a failure in one unit (table, connection, check) never aborts its siblings; outcomes aggregate. See [ARCHITECTURE.md §9](ARCHITECTURE.md) for the level matrix and the exit-code model. Where a package raises and where it returns a typed outcome is set per package under [Package conventions](#package-conventions).
- **A broad `except Exception` is common here** — run-all-then-report, close-time cleanup, and a stdlib/protocol contract that forbids raising (`logging.Handler.emit`, an MCP tool call) all need one. Each carries its per-site `# noqa: BLE001` reason. An interrupt never reaches one: `exec_query` re-raises a driver's converted Ctrl-C as `KeyboardInterrupt`, so no seam needs its own check.

### Logging

dbprint is a library; it stays quiet.

- ✅ The **engine** uses stdlib logging for the rare operational warning: `_LOG = logging.getLogger(__name__)` at module level.
- ✅ **adapters may log one DEBUG statement trace per `exec_query`/`pg_dump` call** — text, bound parameters (never merged into the text), elapsed time, row count where the driver reports one — tagged with the connection/table/operation context the engine sets via `adapters/trace_context.py`. This is the only logging this carve-out adds; it does not license further logging elsewhere in an adapter.
- 🚫 **config, conformance, spec, assertions, and mcp do not log at all; new adapter code adds no logging beyond that one statement trace.** Every other adapter concern communicates through return values and raised exceptions.
- ✅ **User-facing output is the CLI's job**: Rich `Console` for TTY rendering, `click.echo(..., err=True)` for messages and warnings to stderr.
- 🚫 Never `print()` — except protocol I/O (the MCP stdio transport) and the CLI's piped-stream writes.

### Definition order in `spec/predicate.py`

- **`spec/predicate.py` keeps its `parse` / `_parse_*` / `evaluate` / `_eval_*` grouping** over public-before-private ordering: it mirrors the two branches a new predicate form must add.

<!-- shared:js-ts -->
## JavaScript

Biome formats and lints where the project configures it, `tsc` checks types under `strict`, and Vitest runs the unit tests.

### Naming and files

- **camelCase** for functions, methods, variables and parameters. **PascalCase** for classes, components, type aliases and `@typedef` names. **UPPER_SNAKE_CASE** for module-level constants.
- **One component or one class per file.** A private component under about 30 lines and the error classes the file throws sit beside it; a file of functions holds one subject.
- **A file stays under about 500 lines, a test file under about 1,000.** The cap is advisory: a file whose one subject needs more lines keeps them.
- **File names:** PascalCase for a file holding one component or class; camelCase by domain otherwise (`sessionTree.js`), never a generic `helpers.js`.

### Types

- **Inference first:** a value the checker already types gets no annotation.
- **A declaration annotation where the code reads a narrower or wider type than the checker infers.**
- **A cast only where it widens.** `as const` and `satisfies` are not casts of this kind.
- **No `any`.** A value of unknown type is `unknown`, checked before it is read.
- **Where semicolons are omitted, a statement never opens with a parenthesis or a cast;** it continues the line before. Bind the value to a `const` first.
- **An expression carrying several casts, or a cast in the middle of one,** is split into statements, each value in a `const`.
- **A value narrowed by a check is copied into a `const` before a closure reads it.** Inside a callback the checker forgets the narrowing of a `let` or a property.

### Narrowing

- **Never narrow with a cast,** in JSDoc form or TypeScript's `as`, or with a non-null assertion `x!`. It only quiets the checker, and the program still fails on the missing value at a line that names nothing. A value that may be null, undefined, unknown or wider than the code reads (a query selector, a lookup, `find`, a ref's `current`, a caught value) is checked.
- **A required value:** an explicit throw naming what is missing. Product code holds one generic helper, `must(value, what)`, returning the value or throwing `what is missing`. A function serialized into another context, such as a Playwright `page.evaluate` body, carries the check inline, since it imports nothing.
- **A narrower type:** an `instanceof` check. A caught value is `unknown`: `instanceof Error` first, then `'field' in thrown` with a `typeof` check for any field beyond `Error`'s.
- **A legitimate absence is tolerated** where the code's contract says the value may be missing: a poll waiting for something not drawn yet returns false, an optional element is skipped. `?.` and `??` belong there, never in place of a throw to satisfy the checker.
- **Test and spec files keep their casts:** a stub factory casts its partial object to the real type once, and a looked-up element is cast where the test reads it. Shared helpers and stand-ins that tests import follow the rules above and fail on missing data instead of tolerating it.

```javascript
const root = must(document.getElementById('root'), '#root')
```

### File header and layout

- **Every file opens with a one-line `/** Brief description. */` comment,** after a shebang where there is one, then a blank line before the imports. A file that only re-exports (a barrel) carries none. A test file carries its file header and no other comment unless the comment rules admit one: test names document.
- **A blank line separates a multi-line block** (an `if`, loop, `try`, function, object or call spanning lines) from the statements around it; consecutive one-line statements stay tight.
<!-- /shared:js-ts -->

<!-- shared:js -->
### JSDoc

JavaScript is typed through JSDoc and checked by `tsc` under `strict` with `checkJs`.

#### Types in JSDoc

- **A declaration annotation is a type tag:** `/** @type {?HTMLElement} */` above `const undo = document.querySelector('#undo')` makes the generic lookup return that type.
- **A widening cast is a type tag over a parenthesized expression:** `new Set(/** @type {string[]} */ ([]))`.
- **A cast that narrows is the same form and is never written:** `/** @type {HTMLElement} */ (document.getElementById('root'))` claims the element is present, and a missing one crashes later, naming nothing. Use `must` or an `instanceof` check.

#### JSDoc and layout

- **A blank ` *` line separates a JSDoc description from its first tag.**
- **A one-line block holds a description alone, or one of `@type`, `@import`, `@typedef` or `@satisfies`.** A block carrying any other tag (`@param`, `@returns`, `@template`, `@property`) is multi-line, each tag on its own line.
- **A function bound to a name,** whether a declaration, a `const` arrow or a method, types its parameters, and its return where stated, in its own JSDoc block: one `@param {T} name` line per parameter or prop, a description after the name optional, `@returns {T}` where the return type is stated. Its parameters carry no inline type.
- **A callback passed as an argument** (`useCallback`, `.map`, an options value) is anonymous: its parameters keep an inline `/** @type {T} */`.
- **A description or tag description that restates the name or the type is deleted.**
- **A JSDoc type tag is a type annotation `tsc` reads,** not a comment the comment rules count. A line of prose in a block, a description or a tag's text, is a comment and clears the comment rules on its own terms, so a summary line is written only where it does.
- **A blank line precedes a JSDoc block that follows code;** a block that opens a file or a scope needs none.

```javascript
/**
 * @param {number} seconds
 * @returns {string}
 */
function formatDuration(seconds) {
  return `${Math.floor(seconds / 60)}m ${seconds % 60}s`
}
```
<!-- /shared:js -->

<!-- shared:comments -->
## Comments

### The default is none

- **A comment is denied by default.** Code is the documentation, and a comment concedes the code failed to carry its own meaning.
- **A comment needs one named thing a senior reader gets wrong without it:** a gotcha, a non-obvious algorithm, a deliberate deviation, or a constraint invisible from the line. If it cannot be named in one sentence, there is no comment. "It clarifies" and "it documents intent" name nothing.
- **On a typical change the right number of new comments is zero.** A change that adds several claims the code is unreadable, and the fix is usually a name, a smaller function or an extracted constant.
- **The default binds every comment form:** inline, trailing, block, banner, commented-out code, TODO bodies and test comments, and a rewrite that introduces prose the old comment did not carry. Compressing, correcting or deleting an existing comment is not adding one.
- **Exceptions that need no named justification:** the file header, and the public-surface docstring a language section above requires. A private member's docstring is not an exception.
- **Deleting a comment requires it to be wrong, stale or one of the shapes below,** never merely uncertain.

### What a comment is

- **Code shows how; a comment explains why,** and only when it is non-obvious to a senior reader. The audience is engineers who know the language, the libraries and this codebase.
- **Never explain language semantics, library APIs, type-system mechanics or arithmetic clear from the line,** narrate obvious control flow, or restate a name, except in the mandated public-surface docstring above.
- **Never narrate change history:** "was", "previously", "replaced Y", "now does Z instead of W". Describe the current state; version control tracks the rest.
- **Never reference an ephemeral coordination identifier:** a ticket id, sprint number, pull-request number, cutover date or tracker tag. Code is durable and a reader of this repository cannot resolve them. The same holds for test names and docstrings. The one exception is the marker for an inherited claim that cannot be verified, `per <source>, unverified here`, which records epistemic status.
- **Never record deliberation:** hedging, self-address, "not sure if", "tried X first", "revisit later". The reader gets the conclusion. Residual uncertainty about the subject is a fact and stays ("unverified on version 8").
- **Never define a thing by who calls it today.** State the contract: inputs, guarantee, failure mode.
- **Never write a count or roll-call of code artifacts in prose** ("the three adapters", "five stages"). Name the pattern, not the population.
- **A statement that was true when written and cannot announce its own staleness** ("currently", "not yet", "the new parser", a measurement) does not belong in a surface that implies permanence. Put it in a tracker or a report that carries its own date.
- **A TODO is `TODO: category: explanation`,** with enough context to act on without the surrounding code. It is reserved for follow-up work outside the change's scope, never for deferring part of the change itself.

### Form and width

- **One line is the target, not the floor.** A second line carries a fact the first does not, or it is deleted.
- **Lines stay near 100 to 115 characters,** or the formatter's limit where one is set. A comment that compresses to one line is one line, and a block comment keeps the one-line target instead of wrapping a paragraph; one that does not is split into tight lines, each a complete thought, never word-wrapped mid-thought and never one crammed line.
- **Match the local style.** A multi-line docstring next to one-line siblings is wrong; match the file.
- **Form follows role** in a language with two comment forms. A block comment (`/** */`, a docstring) describes the subject it sits on: a file header, a module-level or class-level declaration. A line comment (`//`, `#`) explains code inside a body, even above a local declaration. A note trailing a declaration moves above it as a block comment.
- **Every file declares its purpose at the top,** in the form the language uses: a docstring, a `/** */` line or a `#` header.

### Characters

- **Code, comments, docstrings and identifiers are pure ASCII.** Hyphen for dashes, `<=`, `>=`, `!=` and `->` for operators, straight quotes. Prose in a comment stays ASCII even where a string literal does not.
- **A string literal is ASCII unless it is user-facing display text:** a prompt, a label, a human-facing error message. Test, log and internal strings stay ASCII.
- **Markdown prose and plain-text documents are exempt.** A fenced code block inside Markdown is not.

### The sweep

- **Every code change ends with a comment sweep,** a one-line edit as much as a large one. Re-check each comment and docstring the change touched against these rules, and list each with its verdict. "Comments reviewed" with no list does not clear it.
- **A comment the change added arrives with the thing it needed to name.** Without it, the comment is removed.
- **Ending with fewer comments than the change started with is a normal, good outcome.**
<!-- /shared:comments -->

<!-- shared:documentation -->
## Documentation voice

Every document except `README.md` states what the product does, in a neutral register: site pages, guides, references, guidelines and architecture documents. A README keeps a voice of its own. Prose that is itself the product, such as marketing copy, is outside the rule.

- **Always state what a feature does, what a command prints, what appears on screen, or what a file holds.**
- **Always give a heading the name of what its section contains.**
- **Never describe an audience:** what people, users, newcomers, readers or teams do, want, reach for, configure first or get wrong.
- **Never write a line whose job is to persuade:** a slogan, a closing flourish, a contrast with another tool.
<!-- /shared:documentation -->

<!-- shared:markdown -->
## Markdown

Markdown is end-user prose, which the ASCII rule for code does not reach.

- **One line per paragraph.** A paragraph, list item or quote is never hard-wrapped; the renderer wraps it. Newlines carry structure only: a blank line between paragraphs, one line per list item, table row and heading.
- **The dash is the em dash `—`,** never a spaced hyphen. A spaced hyphen in prose, a heading or a table cell fails `just lint`.
- **Code spans, fenced code, command lines, HTML comments and quoted text keep their hyphens.** A fenced code block follows the code rules, so its content is ASCII.
- **A fence names its language,** so it highlights.
- **Generated Markdown follows the same shape,** so a regenerated page passes the check it is compared against.
<!-- /shared:markdown -->

## Cross-references

- [ARCHITECTURE.md](ARCHITECTURE.md) — module map, layering, adapter protocol, engine flow, write contract, error model, exit codes, test substrates.
- [format/v1/SPEC.md](format/v1/SPEC.md) — normative on-disk format specification.
- [CONFIG.md](CONFIG.md) — every `.dbprint.yaml` and credentials key, with defaults.
- [MCP.md](MCP.md) — MCP server specification.
- [ASSERTIONS.md](ASSERTIONS.md) — assertion DSL specification.
