"""Shared test-environment provisioning for DB-backed fixtures.

Locates a server binary (initdb, mariadbd, ...); a container apt-installs what is missing and
retries, while a host miss raises rather than mutating the developer's system. apt runs with
`APT::Sandbox::User=root`, since `_apt` cannot write its temp files in some images.

Run directly (`python -m tests._provisioning`, wired into `just install`) to fetch the BigQuery
emulator and warm Delta Lake's Maven/Ivy jar resolution once at install time - see
`ensure_bigquery_emulator()` and `warm_delta_ivy_cache()`.
"""

from __future__ import annotations

import fcntl
import hashlib
import io
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import warnings
from collections.abc import Generator
from contextlib import contextmanager
from glob import glob
from pathlib import Path


# One fixed path, so every xdist worker in the run agrees on the same lock file.
INSTALL_LOCK_PATH = Path("/tmp/dbprint--provisioning.lock")

# One fixed path, shared by `warm_delta_ivy_cache()` and every xdist worker's Databricks fixture -
# a per-process tempdir would make each worker re-resolve Delta's Maven jars from scratch.
SPARK_IVY_CACHE_PATH = Path("/tmp/dbprint--spark-ivy-cache")

# Inside the cache, so a cache removed or moved aside reads as unresolved again.
_DELTA_RESOLVED_MARKER = SPARK_IVY_CACHE_PATH / "dbprint-resolved"
_DELTA_RESOLUTION_LOCK_PATH = Path("/tmp/dbprint--spark-ivy-cache.lock")

_BIGQUERY_EMULATOR_VERSION = "0.8.1"
_BIGQUERY_EMULATOR_SHA256 = {
    "amd64": "8dbe6d3ebe3e8963523bada4a88a012d6a1bbc2ea779fbdc2e31d2e8c8c51c36",
    "arm64": "4c6913619c90b4a8a9378993e797774390289f9c94deba483d2a6db9cefbc8c5",
}
_BIGQUERY_EMULATOR_DIR = Path(f"/tmp/dbprint--bigquery-emulator-{_BIGQUERY_EMULATOR_VERSION}")


def in_container() -> bool:
    """True when running inside an OCI / Docker container."""

    return Path("/run/.containerenv").exists() or Path("/.dockerenv").exists()


def discover_or_install(
    binary: str,
    apt_packages: tuple[str, ...],
    candidate_globs: tuple[str, ...] = (),
    host_install_hint: str = "",
) -> Path:
    """Locate `binary`; apt-install on miss inside a container; raise on host miss.

    Resolution order is PATH, then `candidate_globs`, then (in a container) apt-install
    and re-resolve. Raises RuntimeError carrying `host_install_hint` on a host miss.
    """

    found = _locate(binary, candidate_globs)

    if found is not None:
        return found

    if in_container():
        with _install_lock():
            found = _locate(binary, candidate_globs)

            if found is None:
                _apt_install(apt_packages)
                found = _locate(binary, candidate_globs)

        if found is not None:
            return found

        raise RuntimeError(
            f"{binary!r} still not found after installing {', '.join(apt_packages)}.",
        )

    raise RuntimeError(
        host_install_hint or f"{binary!r} not found on PATH. Install: {', '.join(apt_packages)}.",
    )


def ensure_postgres_extension(bin_dir: Path, extension: str, package: str) -> None:
    """Make `extension` creatable in the cluster `bin_dir` runs, apt-installing `package` on miss
    inside a container; raise on a host miss.
    """

    control = Path(
        "/usr/share/postgresql",
        bin_dir.parent.name,
        "extension",
        f"{extension}.control",
    )

    if not control.exists() and in_container():
        with _install_lock():
            if not control.exists():
                _apt_install((package,))

    if not control.exists():
        raise RuntimeError(
            f"Postgres extension {extension!r} is not installed. Install: {package}.",
        )


def ensure_duckdb_spatial() -> None:
    """Make duckdb's `spatial` extension loadable, downloading it on miss inside a container."""

    import duckdb

    try:
        duckdb.connect().execute("LOAD spatial")
    except duckdb.Error:
        if not in_container():
            raise RuntimeError(
                "duckdb's spatial extension is not installed. Install: "
                "`python -c \"import duckdb; duckdb.connect().execute('INSTALL spatial')\"`.",
            ) from None

        with _install_lock():
            duckdb.connect().execute("INSTALL spatial")


def ensure_java() -> Path:
    """Locate a JVM, apt-installing a headless JRE on miss inside a container."""

    return discover_or_install(
        "java",
        ("default-jre-headless",),
        host_install_hint=(
            "'java' not found on PATH, and pyspark ships no JVM of its own. "
            "Install: default-jre-headless."
        ),
    )


def ensure_bigquery_emulator() -> Path:
    """Locate the pinned bigquery-emulator binary, downloading its checksummed release on miss."""

    binary = _BIGQUERY_EMULATOR_DIR / "bigquery-emulator"

    if not binary.exists():
        with _install_lock():
            if not binary.exists():
                _download_bigquery_emulator(binary)

    return binary


def delta_jars_resolved() -> bool:
    """Whether a resolution of Delta's jars into the shared Ivy cache has run to completion.

    A cached `delta-spark` jar is not enough: resolutions racing on one cache leave it beside missing
    dependencies.
    """

    return _DELTA_RESOLVED_MARKER.exists()


@contextmanager
def delta_resolution() -> Generator[None]:
    """Run a Spark start resolving Delta's jars, holding other workers off a cache not yet resolved.

    A resolved cache passes straight through, keeping warm starts parallel; only a clean exit marks
    it resolved.
    """

    if not delta_jars_resolved():
        with _install_lock(_DELTA_RESOLUTION_LOCK_PATH):
            if not delta_jars_resolved():
                yield  # noqa: RUF075 - a start that raised must leave the cache unresolved
                _DELTA_RESOLVED_MARKER.touch()

                return

    yield


def warm_delta_ivy_cache() -> int:
    """Resolve and cache Delta Lake's Maven/Ivy jars once, returning the process exit code.

    `delta-spark` ships no jars, so warming here turns a Maven outage into a clear install-time
    error.
    """

    ensure_java()

    # Spark binds to a LAN interface, and warns, when the hostname resolves to loopback.
    os.environ.setdefault("SPARK_LOCAL_IP", "127.0.0.1")

    # PySpark 4.2 warns on the pandas 3 that chdb and databricks-sql-connector pull in.
    warnings.filterwarnings("ignore", "PySpark does not yet fully support pandas", FutureWarning)

    from delta import configure_spark_with_delta_pip
    from pyspark.sql import SparkSession

    SPARK_IVY_CACHE_PATH.mkdir(parents=True, exist_ok=True)
    builder = (
        SparkSession.builder.master("local[1]")
        .appName("dbprint-ivy-warm")
        .config("spark.jars.ivy", str(SPARK_IVY_CACHE_PATH))
        .config("spark.ui.enabled", "false")
    )

    try:
        with delta_resolution():
            spark = configure_spark_with_delta_pip(builder).getOrCreate()
    except Exception as exc:  # noqa: BLE001 - any resolution failure is the one thing to report
        print(f"warm_delta_ivy_cache: could not resolve Delta's Maven jars: {exc}", file=sys.stderr)

        return 1

    spark.stop()
    print("warm_delta_ivy_cache: Delta's Maven jars resolved and cached")

    return 0


def _locate(binary: str, candidate_globs: tuple[str, ...]) -> Path | None:
    """Return the binary path from PATH or the candidate globs, else None."""

    on_path = shutil.which(binary)

    if on_path:
        return Path(on_path)

    for pattern in candidate_globs:
        for candidate in sorted(glob(pattern)):
            path = Path(candidate)

            if path.is_file() and os.access(path, os.X_OK):
                return path

    return None


@contextmanager
def _install_lock(path: Path = INSTALL_LOCK_PATH) -> Generator[None]:
    """Hold an exclusive file lock for the duration of an install.

    pytest-xdist fans fixtures out across processes, and apt fails outright on a held
    `/var/lib/apt/lists/lock` rather than waiting, so every worker but one would error at
    setup. The caller re-locates inside the lock and skips apt if a peer already installed.
    """

    path.touch(exist_ok=True)

    with path.open("r+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)

        try:
            yield
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def _apt_install(apt_packages: tuple[str, ...]) -> None:
    """apt-get update + install the given packages inside the container."""

    env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
    base = ["apt-get", "-y", "-o", "APT::Sandbox::User=root"]

    for argv in (base + ["update"], base + ["install", *apt_packages]):
        result = subprocess.run(argv, env=env, capture_output=True, text=True, check=False)

        if result.returncode != 0:
            raise RuntimeError(
                f"`{' '.join(argv)}` failed (exit {result.returncode}): "
                f"{result.stderr.strip()[:500]}",
            )


def _download_bigquery_emulator(binary: Path) -> None:
    arch = {"x86_64": "amd64", "aarch64": "arm64"}[platform.machine()]
    version = _BIGQUERY_EMULATOR_VERSION
    url = (
        f"https://github.com/goccy/bigquery-emulator/releases/download/v{version}/"
        f"bigquery-emulator_v{version}_linux_{arch}.tar.gz"
    )

    with urllib.request.urlopen(url, timeout=60) as response:
        archive = response.read()

    digest = hashlib.sha256(archive).hexdigest()

    if digest != _BIGQUERY_EMULATOR_SHA256[arch]:
        raise RuntimeError(
            f"{url} has sha256 {digest}, not the pinned {_BIGQUERY_EMULATOR_SHA256[arch]}.",
        )

    # Renamed in from a staging dir: `exists()` must never see a partially extracted binary.
    staging = binary.parent.with_name(binary.parent.name + ".partial")
    shutil.rmtree(staging, ignore_errors=True)

    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extract(binary.name, staging, filter="data")

    binary.parent.mkdir(exist_ok=True)
    (staging / binary.name).replace(binary)
    staging.rmdir()


if __name__ == "__main__":
    ensure_bigquery_emulator()
    raise SystemExit(warm_delta_ivy_cache())
