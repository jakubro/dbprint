# dbprint development tasks

set allow-duplicate-variables
set allow-duplicate-recipes

NAME := "dbprint"
export DRAW_INPUTS := "/tmp/dbprint--e2e-site"
# Spark's launcher and Hadoop print these on every JVM start, and no switch of theirs silences them
SPARK_NOISE := '^WARNING: Using incubator modules: jdk\.incubator\.vector$|^WARNING: package sun\.security\.action not in java\.base$|^[^ ]+ [^ ]+ WARN NativeCodeLoader: Unable to load native-hadoop library for your|^Setting default log level to "WARN"\.$'

import 'harness/python.just'
import 'harness/node.just'

[private]
install-extra:
    {{ UV_RUN }} python -m tests._provisioning 2>&1 | grep -vE '{{ SPARK_NOISE }}' | {{ WARNINGS }} | tee -a /tmp/dbprint--install.log

[private]
lint-extra:
    for script in number_spelling identifiers rendering_rules exact_numerics sql_style doc_vocabulary fqn artifact_names; do \
        echo "==> $script" | tee -a /tmp/dbprint--lint.log; \
        {{ UV_RUN }} python scripts/lint_$script.py 2>&1 | {{ WARNINGS }} | tee -a /tmp/dbprint--lint.log; \
    done

# Regenerate every generated document (CLI, MCP schemas, conformance index, guide); golden-tested
docs:
    rm -f /tmp/dbprint--docs.log
    {{ UV_RUN }} python scripts/gen_cli_docs.py 2>&1 | tee -a /tmp/dbprint--docs.log
    {{ UV_RUN }} python scripts/gen_mcp_docs.py 2>&1 | tee -a /tmp/dbprint--docs.log
    {{ UV_RUN }} python scripts/gen_conformance_index.py 2>&1 | tee -a /tmp/dbprint--docs.log
    {{ UV_RUN }} python scripts/gen_statistics_matrix.py 2>&1 | tee -a /tmp/dbprint--docs.log
    {{ UV_RUN }} python scripts/gen_reading_guide.py 2>&1 | tee -a /tmp/dbprint--docs.log
    {{ UV_RUN }} python scripts/gen_annotation_schemas.py 2>&1 | tee -a /tmp/dbprint--docs.log
    {{ UV_RUN }} python scripts/gen_project_schema.py 2>&1 | tee -a /tmp/dbprint--docs.log

# Regenerate the v1 reference example against a throwaway Postgres; golden-tested by check
example:
    {{ UV_RUN }} python scripts/gen_reference_example.py 2>&1 | tee /tmp/dbprint--example.log

# Regenerate the v1 vocabulary example (looks_like values the reference example has no home for)
example-vocabulary:
    {{ UV_RUN }} python scripts/gen_vocabulary_example.py 2>&1 | tee /tmp/dbprint--example-vocabulary.log

# Regenerate the landing page's recording against a throwaway Postgres; golden-tested by check
demo:
    {{ UV_RUN }} python scripts/gen_demo_cast.py 2>&1 | tee /tmp/dbprint--demo.log

# Build the documentation site (Astro + Starlight over docs/); its own job, not part of check
[group('site')]
[working-directory('site')]
site:
    npm ci 2>&1 | {{ WARNINGS }} | tee /tmp/dbprint--site.log
    npm run build 2>&1 | {{ WARNINGS }} | tee -a /tmp/dbprint--site.log

# Serve docs/ with live reload at the configured base; `just preview 0.0.0.0` to reach it from outside
[group('site')]
[working-directory('site')]
preview HOST="127.0.0.1" PORT="4321":
    npm ci
    npm run dev -- --host {{ HOST }} --port {{ PORT }}

# Build the site the browser journeys read
[private]
build-e2e:
    {{ UV_RUN }} dbprint docs build --project docs/format/v1/examples/production --output /tmp/dbprint--e2e-site --force 2>&1 | {{ WARNINGS }}
