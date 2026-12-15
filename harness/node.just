# Node development recipes: the node flavour's steps, which the standard recipes of common.just run.
# The repository's justfile sets NAME, allow-duplicate-variables and allow-duplicate-recipes.
# It imports this file; a variable or a recipe it defines replaces the one here.
# Each recipe visits every directory of NODE_DIRS and runs a tool only where its package.json pins it.

import 'common.just'
import 'node-caps.just'

export npm_config_update_notifier := "false"

NODE_MUTATE_CHILDREN := "4"
DRAW := source_directory() / "draw.sh"

NODE_HELPERS := '''
root=$PWD
has() { grep -qE "\"$1\"[[:space:]]*:" package.json; }
visit() { cd "$root/$dir"; where=; [ "$dir" = . ] || where=" $dir"; }
'''

# Install the dependencies from the lockfile, the browser a project drives, and an Astro site's types
install-node:
    #!/usr/bin/env bash
    set -euo pipefail
    {{ NODE_HELPERS }}
    for dir in {{ NODE_DIRS }}; do
        visit
        echo "==> npm ci$where"
        npm ci 2>&1 | {{ WARNINGS }}
        if has playwright || has "@playwright/test"; then
            echo "==> playwright$where"
            npx playwright install chromium 2>&1
        fi
        if has astro; then
            echo "==> astro sync$where"
            npx --no-install astro sync 2>&1 | {{ WARNINGS }}
        fi
    done

# Run the unit tests of every directory pinning vitest under a time and memory cap; ARGS narrows
[positional-arguments]
test-node *ARGS:
    #!/usr/bin/env bash
    set -euo pipefail
    {{ NODE_HELPERS }}
    ran=
    for dir in {{ NODE_DIRS }}; do
        visit
        has vitest || continue
        ran=1
        echo "==> vitest$where"
        nice -n 19 {{ RUN_CAPPED }} {{ NODE_TEST_MINUTES }} {{ NODE_TEST_MEMORY_MB }} {{ NODE_TEST_PROCESS_MB }} -- npx vitest run "$@" 2>&1
    done
    [ -n "$ran" ] || echo "no node directory pins vitest"

# Run the whole suite with coverage
[positional-arguments]
test-cov-node *ARGS:
    just test-node --coverage "$@"

# Format check, lint, JSDoc layout, types and unused code
lint-node:
    #!/usr/bin/env bash
    set -euo pipefail
    {{ NODE_HELPERS }}
    for dir in {{ NODE_DIRS }}; do
        visit
        if has "@biomejs/biome"; then
            echo "==> biome$where"
            npx biome check --error-on-warnings 2>&1 | {{ WARNINGS }}
        fi
        if has eslint; then
            echo "==> eslint$where"
            npx eslint --max-warnings 0 2>&1 | {{ WARNINGS }}
        fi
        if has typescript && [ -f tsconfig.json ]; then
            echo "==> tsc$where"
            npx tsc --noEmit 2>&1 | {{ WARNINGS }}
        fi
        if has knip; then
            echo "==> knip$where"
            npx knip --no-progress 2>&1 | {{ WARNINGS }}
        fi
    done

# Mutation-test the files TARGET names, a glob under each directory pinning Stryker; by hand, never in check
mutate-node TARGET:
    #!/usr/bin/env bash
    set -euo pipefail
    {{ NODE_HELPERS }}
    for dir in {{ NODE_DIRS }}; do
        visit
        has "@stryker-mutator/core" || continue
        FAST_CHECK_PROFILE=mutate nice -n 19 {{ RUN_CAPPED }} {{ NODE_MUTATE_MINUTES }} {{ NODE_MUTATE_MEMORY_MB }} {{ NODE_MUTATE_PROCESS_MB }} \
            -- npx stryker run --mutate '{{ TARGET }}' --concurrency {{ NODE_MUTATE_CHILDREN }} 2>&1
    done

# Run the Playwright suite of each directory pinning it, through draw.sh where present; ARGS go to playwright test
[positional-arguments]
e2e *ARGS: build-e2e
    #!/usr/bin/env bash
    set -euo pipefail
    {{ NODE_HELPERS }}
    {
        ran=
        for dir in {{ NODE_DIRS }}; do
            visit
            has "@playwright/test" || continue
            ran=1
            echo "==> playwright$where"
            # Only the run's stderr is checked for warnings: the reporter's test titles on stdout may name one.
            {
                if [ -x {{ DRAW }} ]; then
                    nice -n 19 {{ DRAW }} {{ NODE_E2E_MINUTES }} {{ NODE_E2E_MEMORY_MB }} {{ NODE_E2E_PROCESS_MB }} "$dir" "$@"
                else
                    nice -n 19 {{ RUN_CAPPED }} {{ NODE_E2E_MINUTES }} {{ NODE_E2E_MEMORY_MB }} {{ NODE_E2E_PROCESS_MB }} \
                        -- env --default-signal=INT,QUIT npx playwright test "$@"
                fi 2>&1 1>&3 3>&- | {{ WARNINGS }}
            } 3>&1
        done
        [ -n "$ran" ] || echo "no node directory pins @playwright/test"
    } | tee /tmp/{{ NAME }}--e2e.log

# Build steps of the repository's own, empty until its justfile defines them; runs before the browser suites
[private]
build-e2e:
    @true

# Auto-fix JSDoc layout, lint and formatting
fix-node:
    #!/usr/bin/env bash
    set -euo pipefail
    {{ NODE_HELPERS }}
    for dir in {{ NODE_DIRS }}; do
        visit
        if has eslint; then
            npx eslint --fix 2>&1
        fi
        if has "@biomejs/biome"; then
            npx biome check --write 2>&1
        fi
    done
