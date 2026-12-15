# Python development recipes: the Python flavour's steps, which the standard recipes of common.just run.
# The repository's justfile sets NAME, allow-duplicate-variables and allow-duplicate-recipes.
# It imports this file; a variable or a recipe it defines replaces the one here.
# Where PATHS is set or the repository has no Python project, the tools read the tracked Python files under PATHS:
# those named *.py or opening with a python or `uv run --script` shebang, outside a harness/ folder with no __init__.py.

import 'common.just'
import 'python-caps.just'
import 'python-settings.just'

PROJECT_DIR := PYTHON_DIR
DIST := env_var_or_default(uppercase(NAME) + "_TEST_DIST", "loadgroup")
PYTHON_MUTATE_CHILDREN := "4"

CONTAINER := `if [ -f /run/.containerenv ] || [ -f /.dockerenv ]; then echo 'true'; else echo 'false'; fi`
# Where a folder's .venv goes: inside a container under /tmp, so a venv made on the host is never touched
VENV_ROOT := if CONTAINER == "true" { clean("/tmp" / justfile_directory()) } else { justfile_directory() }
VENV := clean(VENV_ROOT / PROJECT_DIR / ".venv")
VENV_NEWEST := VENV + "-" + PIN_PYTHON_NEWEST
UV_ENV := if CONTAINER == "true" { f"UV_PROJECT_ENVIRONMENT='{{ VENV }}' UV_LINK_MODE=copy VIRTUAL_ENV=" } else { "VIRTUAL_ENV=" }
UV_ENV_NEWEST := if CONTAINER == "true" { f"UV_PROJECT_ENVIRONMENT='{{ VENV_NEWEST }}' UV_LINK_MODE=copy VIRTUAL_ENV=" } else { f"UV_PROJECT_ENVIRONMENT='{{ VENV_NEWEST }}' VIRTUAL_ENV=" }
UV_FLAGS := "--locked " + prepend("--extra ", EXTRAS)
UV_RUN := UV_ENV + " uv --directory " + PROJECT_DIR + " run " + UV_FLAGS
FAST_MARKERS := if PYTHON_FAST_MARKERS == "" { "" } else { "-m " + quote(PYTHON_FAST_MARKERS) }
LIST_MODE := if PATHS != "" { "true" } else if PYTHON_PROJECT == "false" { "true" } else { "false" }
TOOL := if PYTHON_PROJECT == "true" { UV_RUN + " " } else { VENV + "/bin/" }
PYTEST := if PYTHON_PROJECT == "true" { "uv --directory " + PROJECT_DIR + " run " + UV_FLAGS + " python -m pytest" } else { VENV + "/bin/python -m pytest" }
# ruff warns on every format run while COM812 is selected
RUFF_FORMAT := TOOL + "ruff format --extend-exclude ./harness --config \"lint.ignore = ['COM812']\""
FIND_PYTHON := '''
files=()
while IFS= read -r -d '' file; do
    [ -f "$file" ] || continue
    dir=$file
    while [[ $dir == */* ]]; do
        dir=${dir%/*}
        [[ ${dir##*/} == harness && ! -f $dir/__init__.py ]] && continue 2
    done
    first=
    IFS= read -r first <"$file" 2>/dev/null || true
    if [[ $file == *.py || $first =~ ^'#!'.*(python|'uv run --script') ]]; then
        files+=("$file")
    fi
done < <(git ls-files -z --cached --others --exclude-standard -- "${paths[@]}")
'''
PYTHON_SETUP := f'''
files=()
ruff_config=()
ty_flags=(--exclude harness)
if [ "{{ LIST_MODE }}" = true ]; then
    paths=({{ PATHS }})
    {{ FIND_PYTHON }}
    [ "${#files[@]}" -gt 0 ] || { echo "no Python files"; exit 1; }
    ty_flags=(--force-exclude --python '{{ VENV }}')
    for config in .ruff.toml ruff.toml; do
        if [ -f "$config" ]; then
            ruff_config=(--config "$config")
            break
        fi
    done
fi
'''

# Install the dev environment
install-python:
    #!/usr/bin/env bash
    set -euo pipefail
    packages=({{ PYTHON_PACKAGES }})
    if [ "{{ PYTHON_PROJECT }}" = true ]; then
        {{ UV_ENV }} uv --directory {{ PROJECT_DIR }} sync {{ UV_FLAGS }} 2>&1 | {{ WARNINGS }}
    else
        [ -x '{{ VENV }}/bin/python' ] || {{ UV_ENV }} uv venv --quiet --python {{ PIN_PYTHON }} '{{ VENV }}'
        packages+=('ruff>={{ PIN_RUFF }}' 'ty>={{ PIN_TY }}' 'vulture>={{ PIN_VULTURE }}' 'pytest>={{ PIN_PYTEST }}' 'pytest-socket>={{ PIN_PYTEST_SOCKET }}' 'hypothesis>={{ PIN_HYPOTHESIS }}' pytest-cov pytest-xdist)
    fi
    [ "${#packages[@]}" -eq 0 ] || uv pip install --quiet --python '{{ VENV }}/bin/python' "${packages[@]}" 2>&1 | {{ WARNINGS }}

# Run tests under a time and memory cap; ARGS narrows
[positional-arguments]
test-python *ARGS:
    {{ UV_ENV }} nice -n 19 {{ RUN_CAPPED }} {{ PYTHON_TEST_MINUTES }} {{ PYTHON_TEST_MEMORY_MB }} {{ PYTHON_TEST_PROCESS_MB }} -- {{ PYTEST }} -rfEs "$@" 2>&1

# Run the whole suite with coverage, on every core
[positional-arguments]
test-cov-python *ARGS:
    just test-python -n "{{ WORKERS }}" --dist "{{ DIST }}" --durations=20 {{ prepend("--cov=", PYTHON_COVERAGE) }} --cov-report=term-missing "$@"

# Run the whole suite on every core, without coverage
[positional-arguments]
test-fast *ARGS:
    just test-python -n "{{ WORKERS }}" {{ FAST_MARKERS }} "$@"

# Run the whole suite on the newest Python, under the same caps
[positional-arguments]
test-newest *ARGS:
    [ "{{ PYTHON_PROJECT }}" = true ] || { echo "test-newest needs a Python project; this repository has none" >&2; exit 2; }
    {{ UV_ENV_NEWEST }} nice -n 19 {{ RUN_CAPPED }} {{ PYTHON_TEST_MINUTES }} {{ PYTHON_TEST_MEMORY_MB }} {{ PYTHON_TEST_PROCESS_MB }} -- uv --directory {{ PROJECT_DIR }} run {{ UV_FLAGS }} --python {{ PIN_PYTHON_NEWEST }} python -m pytest -rfEs -n {{ WORKERS }} --dist loadgroup "$@" 2>&1 | tee /tmp/{{ NAME }}--test-newest.log

# Format check, lint, types, dependencies, import layers and unused code
lint-python:
    #!/usr/bin/env bash
    set -euo pipefail
    {{ PYTHON_SETUP }}
    names='{{ PYTHON_VULTURE_NAMES }}'
    decorators='{{ PYTHON_VULTURE_DECORATORS }}'
    vulture_flags=()
    [ -z "$names" ] || vulture_flags+=(--ignore-names "${names// /,}")
    [ -z "$decorators" ] || vulture_flags+=(--ignore-decorators "${decorators// /,}")

    echo "==> ruff format"
    {{ RUFF_FORMAT }} "${ruff_config[@]}" --check "${files[@]}" 2>&1 | {{ WARNINGS }}
    echo "==> ruff check"
    {{ TOOL }}ruff check --extend-exclude ./harness "${ruff_config[@]}" "${files[@]}" 2>&1 | {{ WARNINGS }}
    echo "==> ty"
    PYTHONPATH= {{ TOOL }}ty check "${ty_flags[@]}" "${files[@]}" 2>&1 | {{ WARNINGS }}

    if [ "{{ PYTHON_PROJECT }}" = true ]; then
        echo "==> deptry"
        {{ UV_RUN }} deptry {{ if PATHS == "" { "src" } else { PATHS } }} 2>&1 | {{ WARNINGS }}
        if grep -q '^\[tool\.importlinter\]' '{{ clean(PROJECT_DIR / "pyproject.toml") }}'; then
            echo "==> import-linter"
            PYTHONPATH=src {{ UV_RUN }} lint-imports --no-logo --cache-dir /tmp/.import-linter-{{ NAME }} 2>&1 | {{ WARNINGS }}
        fi
    fi

    echo "==> vulture"
    {{ TOOL }}vulture "${files[@]}" "${vulture_flags[@]}" 2>&1 | {{ WARNINGS }}
    echo "==> vulture ignores"
    {{ TOOL }}python -I {{ source_directory() }}/vulture_ignores.py "${files[@]}" "${vulture_flags[@]}" 2>&1 | {{ WARNINGS }}

# Mutation-test one package or module of src/NAME in a /tmp copy; by hand, never in check
mutate-python TARGET:
    #!/usr/bin/env bash
    set -euo pipefail

    [ "{{ PYTHON_PROJECT }}" = true ] || { echo "mutate-python needs a Python project; this repository has none" >&2; exit 2; }

    package='{{ clean(PROJECT_DIR / "src" / NAME / TARGET) }}'
    if [ -d "$package" ]; then path=$package; glob='{{ TARGET }}/*'
    elif [ -f "$package.py" ]; then path=$package.py; glob='{{ TARGET }}.py'
    else echo "no package or module $package" >&2; exit 2; fi

    if ! grep -rqE --include='*.py' '^\s*(async )?def ' "$path"; then
        echo "$path holds no function, so mutmut makes no mutant"
        exit 0
    fi

    project='{{ clean(PROJECT_DIR / "pyproject.toml") }}'
    if ! grep -q '^\[tool\.mutmut\]' "$project"; then
        echo "$project has no [tool.mutmut] table" >&2
        exit 2
    fi

    dir=/tmp/{{ NAME }}--mutate
    rm -rf "$dir" && mkdir -p "$dir"
    git ls-files -z --cached --others --exclude-standard \
        | while IFS= read -r -d '' file; do [ -e "$file" ] && printf '%s\0' "$file"; done \
        | xargs -0 cp --parents -t "$dir"
    # /tmp may lie inside a repository: a .git of its own and a ceiling at /tmp keep git from reaching it
    git init --quiet "$dir"
    export GIT_CEILING_DIRECTORIES="$(realpath /tmp)"
    sed -i "/^\[tool\.mutmut\]/a only_mutate = [\"src/{{ NAME }}/$glob\"]" "$dir/$project"
    cd "$dir/{{ PROJECT_DIR }}"

    tests=
    part='{{ TARGET }}'
    while [ -z "$tests" ]; do
        if [ -d "tests/{{ NAME }}/$part" ]; then tests=tests/{{ NAME }}/$part
        elif [ -d "tests/$part" ]; then tests=tests/$part
        elif [[ $part == */* ]]; then part=${part%/*}
        elif [ -d "tests/{{ NAME }}" ]; then tests=tests/{{ NAME }}
        else break; fi
    done
    if [ -n "$tests" ]; then
        sed -i "/^\[tool\.mutmut\]/a pytest_add_cli_args_test_selection = [\"$tests\"]" pyproject.toml
        echo "mutants run the tests of $tests"
    else
        echo "no tests folder for {{ TARGET }}, so mutants run the whole suite"
    fi

    export {{ UV_ENV }}
    mutmut="uv run --project {{ clean(justfile_directory() / PROJECT_DIR) }} {{ UV_FLAGS }} mutmut"
    log=$dir.log
    none='could not find any test case for any mutant'
    while :; do
        set +e
        nice -n 19 {{ RUN_CAPPED }} {{ PYTHON_MUTATE_MINUTES }} {{ PYTHON_MUTATE_MEMORY_MB }} {{ PYTHON_MUTATE_PROCESS_MB }} \
            -- $mutmut run --max-children {{ PYTHON_MUTATE_CHILDREN }} 2>&1 | tee "$log" | tr '\r' '\n' \
            | grep -v '^[^0-9]*Generating mutants' \
            | sed "/Stopping early, because we $none/,/^If some of the mutated code should be covered/d"
        status=${PIPESTATUS[0]}
        set -e
        [ "$status" -ne 0 ] || break
        grep -q "$none" "$log" || exit "$status"
        if [ -z "$tests" ]; then
            echo "no test reaches {{ TARGET }}" >&2
            exit 1
        fi
        echo "no test in $tests reaches {{ TARGET }}, so mutants run the whole suite"
        sed -i '/^pytest_add_cli_args_test_selection = /d' pyproject.toml
        tests=
    done
    $mutmut results \
        | sed -n 's/^ *\([^:]*\): \(survived\|timeout\)$/\1/p' \
        | while read -r name; do $mutmut show "$name"; done

# Auto-fix lint and formatting
fix-python:
    #!/usr/bin/env bash
    set -euo pipefail
    {{ PYTHON_SETUP }}
    for _ in 1 2 3 4 5; do
        {{ TOOL }}ruff check --fix --exit-zero --extend-exclude ./harness "${ruff_config[@]}" "${files[@]}" 2>&1
        {{ RUFF_FORMAT }} "${ruff_config[@]}" "${files[@]}" 2>&1
        {{ TOOL }}ruff check --quiet --extend-exclude ./harness "${ruff_config[@]}" "${files[@]}" 2>/dev/null && break
    done
    PYTHONPATH= {{ TOOL }}ty check --fix "${ty_flags[@]}" "${files[@]}" 2>&1
