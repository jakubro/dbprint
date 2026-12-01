#!/bin/bash
# Run a Playwright suite inside Playwright's pinned image, where every machine draws goldens alike, under a cap.
set -euo pipefail

USAGE="Usage: draw.sh <minutes> <mem_mb> <as_mb> <dir> [<playwright test argument>...]
DIR is relative to the repository root. In the environment:
  DRAW_IMAGE           the image to run instead of Playwright's, at the version DIR/package.json pins
  DRAW_PODMAN_OPTIONS  podman run options placed before the image, separated by whitespace (no path may hold any);
                       --env NAME passes the exported value of NAME
  DRAW_INPUTS          folders copied into the run's /tmp under their own names, separated by whitespace"

MINUTES=${1:?$USAGE}
MEMORY_MB=${2:?$USAGE}
ADDRESS_MB=${3:?$USAGE}
DIR=${4:?$USAGE}
shift 4

cd "$(dirname "$0")"
HARNESS=$PWD
cd ..
ROOT=$PWD
CAPPED=("$HARNESS/run-capped.sh" "$MINUTES" "$MEMORY_MB" "$ADDRESS_MB" --)
# run-capped backgrounds its command, which then starts with INT and QUIT ignored.
RUN=(env "--default-signal=INT,QUIT")

if [[ ${PLAYWRIGHT_BROWSERS_PATH:-} == /ms-playwright ]]; then
  cd "$DIR"
  exec "${CAPPED[@]}" "${RUN[@]}" npx --no-install playwright test "$@"
fi

if ! command -v podman >/dev/null; then
  echo "draw.sh: the goldens are drawn inside Playwright's image, which needs podman" >&2
  exit 1
fi

pin=$(sed -nE 's/^ *"@playwright\/test": "([0-9.]+)",?$/\1/p' "$DIR/package.json")
image=${DRAW_IMAGE:-}

if [[ -z $image ]]; then
  [[ -n $pin ]] || {
    echo "draw.sh: $DIR/package.json pins no @playwright/test" >&2
    exit 1
  }
  image="mcr.microsoft.com/playwright:v${pin}-noble"
fi

echo "==> goldens drawn inside $image" >&2

options=()
read -ra extra <<<"${DRAW_PODMAN_OPTIONS:-}"
read -ra inputs <<<"${DRAW_INPUTS:-}"
[[ -t 1 ]] && options+=(--tty)

name="goldens-$$"
scratch=$(mktemp -d -t draw.XXXXXX)
capped=

finish() {
  if [[ -n $capped ]]; then
    kill -TERM "$capped" 2>/dev/null || true
    wait "$capped" 2>/dev/null || true
  fi
  # A cap kill or an interrupt takes podman down before --rm runs.
  [[ -z $name ]] || podman rm --force --ignore "$name" >/dev/null 2>&1 || true
  if [[ -n $scratch && -d $scratch && $(basename "$scratch") == draw.?????? ]]; then
    rm -rf -- "${scratch:?}"
  fi
  name=
  scratch=
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

for input in "${inputs[@]}"; do
  cp -a -- "$input" "$scratch/"
done

in_image=$(
  cat <<'EOF'
run=$(mktemp -d /tmp/run.XXXXXX); status=0; TMPDIR=$run npx --no-install playwright test "$@" || status=$?; rm -rf -- "${run:?}"; exit "$status"
EOF
)

status=0
"${CAPPED[@]}" "${RUN[@]}" podman run --rm --name "$name" "${options[@]}" \
  --security-opt label=disable \
  --env npm_config_update_notifier=false \
  --volume "$ROOT:$ROOT" \
  --volume "$scratch:/tmp" \
  --workdir "$ROOT/$DIR" \
  "${extra[@]}" \
  "$image" \
  bash -c "$in_image" draw "$@" &
capped=$!
wait "$capped" || status=$?
capped=
finish
exit "$status"
