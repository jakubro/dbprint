#!/bin/bash
# Run a command under a time cap and a memory cap, each enforced by a monitor that names it and a backstop.
set -euo pipefail

# Bash cannot call prctl, so python sets the child-subreaper attribute and execs bash again; it survives execve.
# Python and a python shim change signals and environment; bash saves its own first and python restores them.
if [[ -z ${RUN_CAPPED_REAPER:-} ]]; then
  ignored=$(awk '/^SigIgn:/ {print $2}' /proc/$$/status)
  saved=$(mktemp)
  cat /proc/$$/environ > "$saved"
  RUN_CAPPED_REAPER=0x${ignored:-0}:$saved exec python3 -I -c '
import ctypes, os, signal, sys
mask, saved = os.environ["RUN_CAPPED_REAPER"].split(":", 1)
with open(saved, "rb") as f:
    env = dict(e.split(b"=", 1) for e in f.read().split(b"\0") if b"=" in e)
os.unlink(saved)
if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0):
    sys.exit("run-capped: cannot become a child subreaper, so no cap can be enforced")
for sig in (signal.SIGPIPE, signal.SIGXFSZ):
    signal.signal(sig, signal.SIG_IGN if int(mask, 16) >> (sig - 1) & 1 else signal.SIG_DFL)
env[b"RUN_CAPPED_REAPER"] = b"1"
os.execve("/bin/bash", ["bash", *sys.argv[1:]], env)
' "$0" "$@"
fi
unset RUN_CAPPED_REAPER

USAGE="Usage: run-capped.sh <minutes> <mem_mb> <as_mb> [--] <command...>"

CAP_MINUTES=${1:?$USAGE}
CAP_MB=${2:?$USAGE}
AS_MB=${3:?$USAGE}
shift 3
[[ ${1:-} == "--" ]] && shift

POLL_SECONDS=0.5

if ! ps -o pid= -p $$ > /dev/null 2>&1; then
  echo "run-capped: ps cannot read this process table, so no cap can be enforced" >&2
  exit 1
fi

OWN_GROUP=$(ps -o pgid= -p $$ | tr -d ' ')

# The backstops hold if this monitor dies: timeout keeps its own clock a minute past the time cap, and
# the kernel enforces the address-space limit on every process the command starts. That limit is per
# process, never a total - a JVM reserves address space it never touches - so as_mb sits far above mem_mb.
timeout --kill-after=10s "$(((CAP_MINUTES + 1) * 60))" prlimit --as="$((AS_MB * 1024 * 1024))" -- "$@" &
ROOT=$!
trap 'halt; exit 130' INT TERM

main() {
  local peak_kb=0 status=0 deadline=$((SECONDS + CAP_MINUTES * 60))

  while kill -0 "$ROOT" 2>/dev/null; do
    local pids use_kb
    pids=$(tree)
    use_kb=$(pss_kb "$pids")

    ((use_kb > peak_kb)) && peak_kb=$use_kb

    if ((use_kb > CAP_MB * 1024)); then
      stop 137 "$((use_kb / 1024)) MB in use exceeds the ${CAP_MB} MB cap" "$pids"
    fi

    if ((SECONDS >= deadline)); then
      stop 124 "still running at the ${CAP_MINUTES} minute cap" "$pids"
    fi

    sleep "$POLL_SECONDS"
  done

  wait "$ROOT" || status=$?

  local left
  left=$(tree)

  if [[ -n $left ]]; then
    echo "run-capped: the command exited leaving $(wc -w <<< "$left") process(es) running, killing them" >&2
    halt
  fi

  echo "run-capped: peak $((peak_kb / 1024)) MB in use of ${CAP_MB} MB cap" >&2
  exit "$status"
}

stop() {
  local code=$1 reason=$2 pids=$3

  echo "run-capped: $reason, killing:" >&2
  ps -o pid=,rss=,args= -p "${pids// /,}" --sort=-rss | head -5 | cut -c1-160 >&2 || true
  halt
  exit "$code"
}

# SIGSTOP and re-read the tree until it holds nothing new: a stopped process cannot fork, so none escapes the kill.
halt() {
  local -A frozen=()
  local -a fresh
  local pid

  while :; do
    fresh=()

    for pid in $(tree); do
      [[ -v frozen[$pid] ]] || fresh+=("$pid")
    done

    ((${#fresh[@]})) || break
    kill -STOP "${fresh[@]}" 2>/dev/null || true

    for pid in "${fresh[@]}"; do
      frozen[$pid]=1
    done
  done

  if ((${#frozen[@]})); then
    kill -9 "${!frozen[@]}" 2>/dev/null || true
  fi

  wait 2>/dev/null || true
}

# Every live descendant of this monitor outside its own process group, which holds only its helpers.
# The monitor is a child subreaper, so orphans and setsid escapees stay in the walk.
tree() {
  ps -eo pid=,ppid=,pgid=,stat= | awk -v root="$$" -v own="$OWN_GROUP" '
    { parent[$1] = $2; group[$1] = $3; state[$1] = $4 }
    END {
      found[root] = 1; grew = 1
      while (grew) {
        grew = 0
        for (p in parent) if (!(p in found) && (parent[p] in found)) { found[p] = 1; grew = 1 }
      }
      for (p in found) if (p != root && group[p] != own && state[p] !~ /^Z/) out = out (out == "" ? "" : " ") p
      print out
    }'
}

# PSS counts a page shared between processes once, where summing RSS counts it once per process.
# A process whose smaps_rollup this user cannot read, another user's or a non-dumpable one, counts by its RSS.
pss_kb() {
  local pid pids files=()

  read -ra pids <<< "$1"

  for pid in "${pids[@]}"; do
    files+=("/proc/$pid/smaps_rollup")
  done

  ((${#files[@]})) || { echo 0; return; }
  {
    grep -H '^Pss:' "${files[@]}" 2>/dev/null || true
    ps -o pid=,rss= -p "${1// /,}" 2>/dev/null | sed 's/^ */rss /' || true
  } | awk '
    /^rss / { rss[$2] = $3; next }
    { split($1, parts, "/"); pss[parts[3]] = $2 }
    END {
      for (p in pss) total += pss[p]
      for (p in rss) if (!(p in pss)) total += rss[p]
      print total + 0
    }'
}

main
