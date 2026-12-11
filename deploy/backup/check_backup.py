import shutil
import subprocess
import sys
import time
from pathlib import Path


DATA_DIR = Path("/var/lib/postgresql/18/main")
MAX_WAL_WAIT_SECONDS = 10 * 60
MIN_FREE_BYTES = 10 * 1024**3
MIN_FREE_FRACTION = 0.15


def main():
    problems = []
    disk = shutil.disk_usage(DATA_DIR / "pg_wal")
    if disk.free < max(MIN_FREE_BYTES, disk.total * MIN_FREE_FRACTION):
        problems.append(f"Свободно {disk.free / 1024**3:.1f} ГиБ на диске с WAL.")

    now = time.time()
    for ready in (DATA_DIR / "pg_wal/archive_status").glob("*.ready"):
        try:
            wait_seconds = now - ready.stat().st_mtime
        except FileNotFoundError:
            continue
        if wait_seconds >= MAX_WAL_WAIT_SECONDS:
            problems.append(f"WAL {ready.stem} ждёт отправки более 10 минут.")
            break

    state = subprocess.run(
        [
            "/usr/bin/psql",
            "--no-psqlrc",
            "--no-align",
            "--tuples-only",
            "--host=/run/postgresql",
            "--port=5432",
            "--dbname=postgres",
            "--set=ON_ERROR_STOP=1",
            "--command",
            """
            SELECT current_setting('archive_mode'),
                   coalesce(last_failed_time > last_archived_time,
                            last_failed_time IS NOT NULL)
            FROM pg_stat_archiver;
            """,
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    archive_mode, failure = state.stdout.strip().split("|")
    if archive_mode != "on":
        problems.append("Архивация WAL выключена.")
    if failure == "t":
        problems.append("После ошибки архивации ещё не было успешной выгрузки WAL.")

    for problem in problems:
        print(problem, file=sys.stderr)
    return bool(problems)


if __name__ == "__main__":
    sys.exit(main())
