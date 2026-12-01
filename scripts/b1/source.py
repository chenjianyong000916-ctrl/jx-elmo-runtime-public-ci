"""Trusted public runner helper. Never forward Git stdout or stderr to the log."""
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import time

ROOT = Path(os.environ["RUNNER_TEMP"]) / "elmo-b1"
ARCHIVE = ROOT / "archive.git"
WORK = ROOT / "work"
PRIVATE = "https://github.com/chenjianyong000916-ctrl/jx-elmo-runtime-ci.git"
BRANCH = "refs/heads/elmo-phase-06-b-physical-acceptance"
COMMIT = "67e29473ffcc22c48c04e4408f9754bd85f11b4d"
PARENT = "f146fc220197b4594dbce586ff97564099255989"
UPSTREAM = "1f6994348cb3a690b7441860d26f928bf781300c"
MANIFEST = "490ebd5ecd001bc5a4a634d653f160f0f6f9820974e40aeef53a48fe82f70fcd"


def require(ok):
    if not ok:
        raise ValueError("invariant")


def git(directory, *args, auth=None):
    env = dict(PATH=os.defpath, HOME=str(ROOT), GIT_TERMINAL_PROMPT="0",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="https")
    if auth:
        env.update(auth)
    return subprocess.run(["git", "-c", "http.followRedirects=false", "-C", directory, *args],
                          env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, check=True).stdout


def fetch():
    ROOT.mkdir(mode=0o700)
    ARCHIVE.mkdir()
    git(ARCHIVE, "init", "--bare", "--quiet", "--template=")
    basic = base64.b64encode(("x-access-token:" + os.environ.pop("SOURCE_TOKEN")).encode()).decode()
    auth = dict(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http." + PRIVATE + ".extraHeader",
                GIT_CONFIG_VALUE_0="Authorization: Basic " + basic)
    git(ARCHIVE, "fetch", "--depth=2", "--no-tags", "--no-recurse-submodules", PRIVATE, BRANCH, auth=auth)
    require(git(ARCHIVE, "rev-parse", "FETCH_HEAD").decode().strip() == COMMIT)
    print("Pinned archive fetched.")


def revoke():
    token = os.environ.pop("SOURCE_TOKEN")
    for attempt in range(3):
        conn = http.client.HTTPSConnection("api.github.com", timeout=10)
        try:
            conn.request("DELETE", "/installation/token", headers={
                "Authorization": "Bearer " + token, "User-Agent": "elmo-b1"})
            status = conn.getresponse().status
            if status == 204:
                print("Installation token revoked (HTTP 204).")
                return
            require(status >= 500)
        except (OSError, http.client.HTTPException):
            pass
        finally:
            conn.close()
        if attempt < 2:
            time.sleep(attempt + 1)
    raise ValueError("revocation unconfirmed")


def tree(revision):
    entries = {}
    for item in git(ARCHIVE, "ls-tree", "-rz", revision).split(b"\0"):
        if item:
            info, path = item.split(b"\t", 1)
            mode, kind, oid = info.decode().split()
            require(kind == "blob")
            entries[path.decode()] = (mode, oid)
    return entries


def restore():
    require(git(ARCHIVE, "rev-list", "--parents", "-n1", COMMIT).decode().strip() == COMMIT + " " + PARENT)
    full, parent = tree(COMMIT), tree(PARENT)
    require(len(full) == 107 and len(parent) == 8 and all(full.get(p) == v for p,v in parent.items()))
    paths = sorted(full.keys() - parent.keys())
    require(len(paths) == 99)
    WORK.mkdir()
    git(WORK, "init", "--quiet", "--template=")
    git(WORK, "fetch", "--no-tags", "--depth=1", "https://github.com/elmohq/elmo.git", UPSTREAM)
    git(WORK, "checkout", "--detach", "FETCH_HEAD")
    require(git(WORK, "rev-parse", "HEAD").decode().strip() == UPSTREAM)
    # Only this pristine public checkout is mounted into the networked installer.
    git(WORK, "worktree", "add", "--detach", str(ROOT / "public-install"), UPSTREAM)
    manifest = hashlib.sha256()
    for p in paths:
        parts = PurePosixPath(p).parts
        dest = WORK / p
        require(full[p][0] == "100644" and not PurePosixPath(p).is_absolute()
                and not {"..", ".git"}.intersection(parts) and dest.resolve() == dest)
        blob = git(ARCHIVE, "cat-file", "blob", full[p][1])
        manifest.update((hashlib.sha256(blob).hexdigest() + "  " + p + "\n").encode())
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(blob)
    require(manifest.hexdigest() == MANIFEST)
    git(WORK, "add", "--", *paths)
    changes = git(WORK, "diff", "--cached", "--no-renames", "--name-status", "HEAD").decode().splitlines()
    pairs = [line.split("\t", 1) for line in changes]
    require(sorted(p for _, p in pairs) == paths and sum(s == "M" for s,_ in pairs) == 66
            and sum(s == "A" for s,_ in pairs) == 33)
    manifests = [p for p in paths if p.endswith("package.json")]
    require(manifests == ["packages/lib/package.json"])
    before = json.loads(git(WORK, "show", UPSTREAM + ":" + manifests[0]))
    after = json.loads((WORK / manifests[0]).read_bytes())
    before.pop("exports")
    after.pop("exports")
    require(before == after)
    tests = [p for p in paths if p.endswith(".node-test.mjs")]
    require(len(tests) == 12)
    (ROOT / "suite").write_text("\n".join(tests), encoding="utf-8")
    print("Verified upstream and archive commits, 107 archive blobs, 8 excluded, 99 approved (66 M, 33 A).")


if __name__ == "__main__":
    action = sys.argv[1]
    try:
        {"fetch": fetch, "restore": restore, "revoke": revoke}[action]()
    except Exception:
        sys.exit(f"Source stage failed: {action}.")
