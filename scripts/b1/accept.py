"""PG18 acceptance on a fresh, single-job GitHub-hosted Ubuntu runner."""
import hashlib
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time

ROOT = Path(os.environ["RUNNER_TEMP"]) / "elmo-b1"
WORK = ROOT / "work"
NODE = "node:24.14.1-bookworm"
PG = "postgres:18"
UID = "42424"
DB = {
    "reports": ("reports_isolation_test", "reports_fixture_admin", 35431, "REPORTS_DISPOSABLE_TEST_URL"),
    "pilot": ("pilot_budget_test", "pilot_fixture_admin", 35432, "PILOT_DISPOSABLE_TEST_URL"),
}
NAMES = ["b1-test", "b1-install", "b1-pilot", "b1-reports"]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def command(args, *, env=None, check=True):
    return subprocess.run(args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, check=check)


def docker(*args, **kwargs):
    return command(["docker", *args], **kwargs)


def psql(key, query):
    name, role, _, _ = DB[key]
    return docker("exec", "b1-" + key, "psql", "-XAt", "-v", "ON_ERROR_STOP=1",
                  "-p", str(DB[key][2]), "-U", role, "-d", name, "-c", query).stdout.decode().strip()


def observe(key, stop, seen):
    # Only server-generated integers may enter the public log.
    query = ("SELECT pid FROM pg_stat_activity WHERE usename IN "
             "('reports_fixture_web','reports_fixture_worker')" if key == "reports" else
             "SELECT pid FROM pg_stat_activity WHERE application_name LIKE 'pilot-fixture-%' "
             "AND cardinality(pg_blocking_pids(pid)) > 0")
    while not stop.is_set():
        try:
            seen.update(int(pid) for pid in psql(key, query).splitlines() if pid.isdecimal())
        except subprocess.SubprocessError:
            return
        stop.wait(0.1)


def cleanup():
    live = set(docker("ps", "-a", "--format", "{{.Names}}").stdout.decode().splitlines())
    for name in NAMES:
        if name in live:
            docker("rm", "-f", "-v", name)
    remaining = set(docker("ps", "-a", "--format", "{{.Names}}").stdout.decode().splitlines())
    require(not remaining.intersection(NAMES), "container cleanup")
    if ROOT.exists():
        shutil.rmtree(ROOT)
    require(not ROOT.exists(), "temporary source cleanup")
    print("Disposal verified: fixture containers absent; database tmpfs and temporary workspace released.")


def run():
    print("Preparing official Node and PostgreSQL images.", flush=True)
    for image in (NODE, PG):
        docker("pull", image)
        digest = docker("image", "inspect", "-f", "{{index .RepoDigests 0}}", image).stdout.decode().strip()
        require(re.fullmatch(r"[a-z0-9/.-]+@sha256:[a-f0-9]{64}", digest), "image digest")
        print(digest, flush=True)
    suite = (ROOT / "suite").read_text().splitlines()
    physical = {f"packages/lib/src/{k}/postgres.node-test.mjs": k for k in DB}
    require(set(physical) <= set(suite) and len(set(suite)) == 12, "suite selection")
    print("Installing the locked library dependency closure with lifecycle scripts disabled.", flush=True)
    tools = ROOT / "fixture-tools"
    tools.mkdir()
    public = ROOT / "public-install"
    docker("run", "--rm", "--name", "b1-install", "--user", f"{os.getuid()}:{os.getgid()}",
           "-v", f"{public}:/work", "-v", f"{tools}:/tools", "-w", "/work", "-e", "HOME=/tmp", "-e", "CI=true", NODE,
           "sh", "-eu", "-c", """
test "$(node -v)" = v24.14.1
cd /tmp
npm install --prefix /tools --ignore-scripts --no-audit --no-fund pnpm@12.18.0 typescript@6.0.3
node -e "const t=require('/tools/node_modules/typescript'); if(t.version !== '6.0.3' || typeof t.transpileModule !== 'function') process.exit(1)"
pnpm=/tools/node_modules/.bin/pnpm
test "$("$pnpm" --version)" = 12.18.0
cd /work
"$pnpm" --filter '@workspace/lib...' install --frozen-lockfile --ignore-scripts --store-dir=/work/.b1-store
""")
    # Recreate the same /work paths in the offline test container. Preserve pnpm symlinks.
    entries = command(["git", "-C", str(public), "ls-files", "-z"]).stdout.split(b"\0")
    packages = [Path(p.decode()).parent for p in entries if p == b"package.json" or p.endswith(b"/package.json")]
    for relative in [Path(".b1-store"), *(p / "node_modules" for p in packages)]:
        installed = public / relative
        if installed.is_dir():
            require(not (WORK / relative).exists(), "dependency path collision")
            installed.rename(WORK / relative)
    print("Dependency install passed; Node 24.14.1 and pnpm 12.18.0 verified.", flush=True)
    urls = {}
    clusters = set()
    for key, (name, role, port, variable) in DB.items():
        print("Starting isolated PG18 instance:", key, flush=True)
        password = secrets.token_hex(32)
        # Separate servers, PGDATA and roles; one loopback-only network namespace on the runner.
        network = "none" if key == "reports" else "container:b1-reports"
        docker("run", "-d", "--name", "b1-" + key, "--network", network,
               "--tmpfs", "/var/lib/postgresql:rw", "-e", "PGPORT=" + str(port), "-e", "POSTGRES_PASSWORD", "-e",
               "POSTGRES_INITDB_ARGS=--auth-host=scram-sha-256", "-e",
               "POSTGRES_DB=" + name, "-e", "POSTGRES_USER=" + role, PG,
               "-c", "listen_addresses=127.0.0.1", "-c", "port=" + str(port),
               env=dict(os.environ, POSTGRES_PASSWORD=password),
               )
        # PGPORT also selects the in-container Unix socket for readiness and SQL.
        urls[variable] = f"postgresql://{role}:{password}@127.0.0.1:{port}/{name}"
        for _ in range(60):
            if docker("exec", "b1-" + key, "pg_isready", "-h", "127.0.0.1", "-p", str(port),
                      "-U", role, "-d", name, check=False).returncode == 0:
                break
            time.sleep(1)
        else:
            raise ValueError("database readiness " + key)
        tcp = ["exec", "-e", "PGPASSWORD", "b1-" + key, "psql", "-wXAt",
               "-h", "127.0.0.1", "-p", str(port), "-U", role, "-d", name, "-c", "SELECT 1"]
        require(docker(*tcp, env=dict(os.environ, PGPASSWORD=secrets.token_hex(32)), check=False).returncode != 0
                and docker(*tcp, env=dict(os.environ, PGPASSWORD=password)).stdout.strip() == b"1",
                "fixture password authentication")
        identity = psql(key, "SELECT current_database(),session_user,current_setting('server_version_num')::int/10000,"
                        "system_identifier FROM pg_control_system()").split("|")
        require(identity[:3] == [name, role, "18"] and identity[3].isdigit(), "cluster identity")
        clusters.add(identity[3])
    require(len(clusters) == 2, "distinct clusters")
    print("Two distinct PostgreSQL 18 system identifiers; expected databases and fixture roles verified.", flush=True)

    for key in DB:
        require(docker("exec", "b1-" + key, "ls", "/sys/class/net").stdout.split() == [b"lo"],
                "loopback-only fixture namespace")

    total = 0
    for sequence, file in enumerate([*physical, *(p for p in suite if p not in physical)], 1):
        key = physical.get(file)
        label = key or f"regression-{sequence:02d}"
        print("Starting " + label, flush=True)
        args = ["run", "--rm", "--name", "b1-test", "--network", "container:b1-reports",
                "--user", UID + ":" + UID, "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                "--tmpfs", "/tmp:rw,nosuid,nodev", "-v", f"{WORK}:/work:ro", "-v", f"{tools}:/tools:ro", "-w", "/work",
                "-e", "HOME=/tmp", "-e", "DISABLE_TELEMETRY=1",
                "-e", "ELMO_TEST_TYPESCRIPT=/tools/node_modules/typescript"]
        child_env = dict(os.environ)
        if key:
            variable = DB[key][3]
            args += ["-e", variable]
            child_env[variable] = urls[variable]
        stop, seen = threading.Event(), set()
        observer = threading.Thread(target=observe, args=(key, stop, seen)) if key else None
        if observer:
            observer.start()
        try:
            result = docker(*args, NODE, "node", "--experimental-transform-types", "--test", "--test-reporter=tap",
                            "--test-concurrency=1", file, env=child_env, check=False)
        finally:
            if observer:
                stop.set()
                observer.join()
                print(label, "sampled backend PIDs" if key == "reports" else "sampled blocked PIDs",
                      sorted(seen) or "not observed", flush=True)
        tap = result.stdout.decode(errors="replace")
        counts = {k: int(v) for k,v in re.findall(r"^# (tests|pass|fail|skipped|todo) (\d+)$", tap, re.M)}
        # Forward only numeric counters and fixed diagnostics. TAP failures may contain SQL or credentials.
        print(label, {k: counts.get(k) for k in ("tests","pass","fail","skipped","todo")}, flush=True)
        if result.returncode:
            print("Captured TAP SHA256:", hashlib.sha256(result.stdout).hexdigest(), flush=True)
            for migration in ("0034", "0035"):
                if "Fixture migration failed in " + migration in tap:
                    print("Migration failed:", migration)
            raise ValueError("original suite failed: " + label)
        require(len(counts) == 5 and counts["pass"] == counts["tests"] > 0 and
                counts["fail"] == counts["skipped"] == counts["todo"] == 0, "incomplete TAP: " + label)
        total += counts["pass"]
        if key == "reports":
            require(counts["pass"] == 1 and psql(key, "SELECT to_regclass('public.report_dispatch') IS NOT NULL "
                    "AND to_regclass('public.pilot_accounts') IS NOT NULL") == "t", "reports migration evidence")
            print("Original PG assertions passed: 0034/0035, RLS, nonprivileged roles, FK, same backend PID "
                  "after commit/rollback, ordinary monitoring.", flush=True)
        if key == "pilot":
            require(counts["pass"] == 2 and psql(key, "SELECT count(*) FROM public.pilot_receipts") != "0",
                    "pilot receipt evidence")
            print("Original PG assertions passed: 0035, real blocked PID(s), account and organization limits, "
                  "late/duplicate receipts and refund.", flush=True)
    require(total == 72, "suite count")
    print("Original regression suite: 72 PASS, 0 FAIL, 0 SKIP. Physical PG cases included once.")


if __name__ == "__main__":
    try:
        {"run": run, "cleanup": cleanup}[sys.argv[1]]()
    except subprocess.CalledProcessError as error:
        output = error.stdout or b""
        print("Command exit:", error.returncode, "output SHA256:", hashlib.sha256(output).hexdigest())
        for code in (b"ERR_PNPM_OUTDATED_LOCKFILE", b"ERR_PNPM_FETCH_404", b"ENOSPC", b"ECONNRESET"):
            if code in output:
                print("Diagnostic:", code.decode())
        sys.exit(1)
    except Exception:
        sys.exit("Acceptance command failed; raw command output suppressed.")
