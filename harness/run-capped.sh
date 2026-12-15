#!/bin/bash
# Run a command under a time cap and a memory cap, each enforced by a monitor that names it and a backstop.
set -euo pipefail

# Bash cannot call prctl, so python sets the child-subreaper attribute and execs bash again; it survives execve.
# Python ignores SIGPIPE and SIGXFSZ, so python resets both to default for the command.
# A python shim changes the environment, so bash saves its own first and python restores it.
if [[ -z ${RUN_CAPPED_REAPER:-} ]]; then
  saved=$(mktemp)
  exec 3</proc/self/environ
  cat <&3 >"$saved"
  exec 3<&-
  RUN_CAPPED_REAPER=$saved exec python3 -I -c '
import ctypes, os, signal, sys
saved = os.environ["RUN_CAPPED_REAPER"]
with open(saved, "rb") as f:
    env = dict(e.split(b"=", 1) for e in f.read().split(b"\0") if b"=" in e)
os.unlink(saved)
if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0):
    sys.exit("run-capped: cannot become a child subreaper, so no cap can be enforced")
for sig in (signal.SIGPIPE, signal.SIGXFSZ):
    signal.signal(sig, signal.SIG_DFL)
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

# Rootless podman keeps one pause process for the life of its user namespace and records it here.
# Killing it leaves a pid file naming a dead process, and every later podman call fails.
PAUSE_PID_FILE=${XDG_RUNTIME_DIR:-/run/user/${_CONTAINERS_ROOTLESS_UID:-$UID}}/libpod/tmp/pause.pid

# /proc may be an outer pid namespace's, as in a nested container: there $$ names another process, and ps cannot read it.
# So the monitor reads its own entry through /proc/self, and every pid from /proc comes with its pid in this namespace.
read -r SELF_STAT </proc/self/stat
SELF_PID=${SELF_STAT%% *}
read -r _ _ OWN_GROUP _ <<<"${SELF_STAT##*) }"

while read -r key pids; do
  [[ $key == NSpid: ]] && NS_DEPTH=$(wc -w <<<"$pids")
done </proc/self/status

# The backstops hold if this monitor dies: timeout keeps its own clock a minute past the time cap.
# The kernel enforces the address-space limit on every process the command starts.
# That limit is per process, never a total - a JVM reserves address space it never touches.
# So as_mb sits far above mem_mb.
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
    echo "run-capped: the command exited leaving $(wc -w <<<"$left") process(es) running, killing them" >&2
    halt
  fi

  echo "run-capped: peak $((peak_kb / 1024)) MB in use of ${CAP_MB} MB cap" >&2
  exit "$status"
}

stop() {
  local code=$1 reason=$2 pids=$3

  echo "run-capped: $reason, killing:" >&2
  describe "$pids" >&2 || true
  halt
  exit "$code"
}

# SIGSTOP and re-read the tree until it holds nothing new: a stopped process cannot fork, so none escapes the kill.
halt() {
  local -A frozen=()
  local -a fresh
  local pid token

  while :; do
    fresh=()

    for token in $(tree); do
      pid=${token%%:*}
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

# Every live descendant of this monitor outside its own process group, which holds only its helpers, as own:proc pairs:
# the pid in this namespace, which kill takes, and the pid in /proc, which names its files there.
# The monitor is a child subreaper, so orphans and setsid escapees stay in the walk.
tree() {
  local spare=

  { read -r spare <"$PAUSE_PID_FILE"; } 2>/dev/null || true

  { cat /proc/[0-9]*/stat 2>/dev/null || true; } | awk -v root="$SELF_PID" -v own="$OWN_GROUP" -v depth="$NS_DEPTH" -v spare="$spare" '
    {
      rest = $0
      sub(/^.*\) /, "", rest)
      split(rest, field, " ")
      parent[$1] = field[2]; group[$1] = field[3]; state[$1] = field[1]
    }
    function own_pid(proc,   file, line, parts) {
      file = "/proc/" proc "/status"
      while ((getline line < file) > 0) {
        if (line ~ /^NSpid:/) {
          split(line, parts, "[ \t]+")
          close(file)
          return parts[depth + 1]
        }
      }
      close(file)
    }
    END {
      found[root] = 1; grew = 1
      while (grew) {
        grew = 0
        for (p in parent) if (!(p in found) && (parent[p] in found)) { found[p] = 1; grew = 1 }
      }
      for (p in found) {
        if (p == root || group[p] == own || state[p] ~ /^Z/) continue
        mine = own_pid(p)
        if (mine != "" && mine != spare) out = out (out == "" ? "" : " ") mine ":" p
      }
      print out
    }'
}

describe() {
  local token proc key value rss args

  for token in $1; do
    proc=${token##*:}
    rss=0

    while read -r key value _; do
      [[ $key == VmRSS: ]] && rss=$value
    done 2>/dev/null <"/proc/$proc/status" || true

    args=$(tr '\0' ' ' 2>/dev/null <"/proc/$proc/cmdline") || true
    echo "${token%%:*} $rss $args"
  done | sort -k2 -rn | head -5 | cut -c1-160
}

# PSS counts a page shared between processes once, where summing RSS counts it once per process.
# A process whose smaps_rollup this user cannot read, another user's or a non-dumpable one, counts by its RSS.
pss_kb() {
  awk -v tokens="$1" '
    function kb(proc,   file, line, parts) {
      file = "/proc/" proc "/smaps_rollup"
      while ((getline line < file) > 0) {
        if (line ~ /^Pss:/) {
          split(line, parts, " ")
          close(file)
          return parts[2]
        }
      }
      close(file)

      file = "/proc/" proc "/status"
      while ((getline line < file) > 0) {
        if (line ~ /^VmRSS:/) {
          split(line, parts, " ")
          close(file)
          return parts[2]
        }
      }
      close(file)
      return 0
    }
    BEGIN {
      n = split(tokens, token, " ")
      for (i = 1; i <= n; i++) {
        split(token[i], pair, ":")
        total += kb(pair[2])
      }
      print total + 0
    }'
}

main
