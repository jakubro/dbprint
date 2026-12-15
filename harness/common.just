# The standard recipes, which run each flavour's steps in turn, and what the flavour recipe files build on.
# The repository's justfile sets NAME, allow-duplicate-variables and allow-duplicate-recipes.
# It imports the recipe file of each flavour it runs, or this file alone when it runs none.
# A variable or a recipe it defines replaces the one here.

set shell := ["bash", "-euo", "pipefail", "-c"]

import 'pins.just'
import 'flavours.just'

RUN_CAPPED := source_directory() / "run-capped.sh"
WARNINGS := "python3 -I " + source_directory() / "warnings.py"
JSCPD := "npx --yes jscpd@" + PIN_JSCPD + " --config .jscpd.json --baseline .jscpd-baseline.json"
PROSE_FLAGS := if NODE_DIRS != "" { "--javascript" } else { "" }

# List available recipes
[default]
default:
    @just --list

# Full pre-commit gate: lint, the whole suite with coverage, the repository's extra steps, then the browser suites
check: lint test-cov && check-extra e2e

# Install the tools and dependencies of every flavour
install: (compose "install" "install" "") && install-extra

# Auto-fix lint and formatting in every flavour
fix: (compose "fix" "fix" "") && fix-extra

# Lint every flavour, then the prose check and the clone gate once
lint: (compose "lint" "lint" "lint-common") && lint-extra

# Run every flavour's tests; ARGS narrow them when the repository runs one flavour
[positional-arguments]
test *ARGS: && test-extra
    just compose test test "" "$@"

# Run every flavour's tests with coverage; ARGS narrow them when the repository runs one flavour
[positional-arguments]
test-cov *ARGS: && test-extra
    just compose test-cov test "" "$@"

# Mutation-test TARGET when the repository runs one flavour; by hand, never in check
mutate TARGET: (compose "mutate" "mutate" "" TARGET)

# ASCII prose over every flavour's files, the Markdown shape, copied code and its reasons, then the file-shape caps
lint-common:
    #!/usr/bin/env bash
    set -euo pipefail

    if [ -z "{{ FLAVOURS }}" ]; then
        echo "==> prose skipped: no flavour"
    else
        echo "==> prose"
        python3 -I {{ source_directory() }}/prose.py {{ PROSE_FLAGS }} {{ PATHS }} 2>&1 | {{ WARNINGS }}
    fi

    if [ -f {{ source_directory() }}/markdown.py ]; then
        echo "==> markdown"
        python3 -I {{ source_directory() }}/markdown.py {{ PATHS }} 2>&1 | {{ WARNINGS }}
    else
        echo "==> markdown skipped: off"
    fi

    echo "==> jscpd"
    {{ JSCPD }} --fail-on-new-clones --reporters json,sarif,silent 2>&1 | {{ WARNINGS }} \
        || { python3 -I {{ source_directory() }}/new_clones.py /tmp/{{ NAME }}--jscpd/jscpd-report.json; exit 1; }
    echo "==> clone reasons"
    just clone-reasons 2>&1 | {{ WARNINGS }}

    if [ -f {{ source_directory() }}/concerns.py ]; then
        echo "==> concerns"
        python3 -I {{ source_directory() }}/concerns.py {{ PATHS }} 2>&1 | {{ WARNINGS }}
    else
        echo "==> concerns skipped: off"
    fi

# Refresh the clone baseline, then print each accepted clone with its reason and both sides of every pair
dupes:
    {{ JSCPD }} --update-baseline --reporters sarif,silent 2>&1 | tee /tmp/{{ NAME }}--dupes.log
    python3 -I {{ source_directory() }}/clone_reasons.py --list /tmp/{{ NAME }}--jscpd/jscpd-report.sarif 2>&1 | tee -a /tmp/{{ NAME }}--dupes.log

# Fail unless each baseline clone has a reason and is found as often as accepted, and each reason has a clone
clone-reasons:
    python3 -I {{ source_directory() }}/clone_reasons.py /tmp/{{ NAME }}--jscpd/jscpd-report.sarif

# Print each file past its line cap or holding two subjects with the reason it is accepted
concerns:
    python3 -I {{ source_directory() }}/concerns.py --list {{ PATHS }} 2>&1 | tee /tmp/{{ NAME }}--concerns.log

# Accept every file past its line cap or holding two subjects that has no reason yet, with REASON
concerns-accept REASON:
    python3 -I {{ source_directory() }}/concerns.py --accept "{{ REASON }}" {{ PATHS }}

# Install steps of the repository's own, empty until its justfile defines them; runs last in install
[private]
install-extra:
    @true

# Gate steps of the repository's own, empty until its justfile defines them; runs before the browser suites in check
[private]
check-extra:
    @true

# The browser suites: none, unless node.just is imported and defines them
[private]
e2e *ARGS:
    @true

# Fix steps of the repository's own, empty until its justfile defines them; runs last in fix
[private]
fix-extra:
    @true

# Lint steps of the repository's own, empty until its justfile defines them; runs last in lint
[private]
lint-extra:
    @true

# Test steps of the repository's own, empty until its justfile defines them; runs last in test and test-cov
[private]
test-extra:
    @true

# Run STEP-<flavour> for each flavour, then the TAIL recipes, logging to /tmp/NAME--LOG.log
[private]
[positional-arguments]
compose STEP LOG TAIL *ARGS:
    #!/usr/bin/env bash
    set -euo pipefail

    shift 3

    if [ "$#" -gt 0 ] && [[ "{{ FLAVOURS }}" == *" "* ]]; then
        echo "just {{ STEP }} takes no arguments with several flavours; run just {{ STEP }}-<flavour>" >&2
        exit 2
    fi

    if [ -z "{{ FLAVOURS }}" ] && [ -z "{{ TAIL }}" ]; then
        echo "just {{ STEP }}: this repository runs no flavour"
    fi

    log=/tmp/{{ NAME }}--{{ LOG }}.log
    rm -f "$log"

    for recipe in {{ prepend(STEP + "-", FLAVOURS) }} {{ TAIL }}; do
        just "$recipe" "$@" | tee -a "$log"
    done
