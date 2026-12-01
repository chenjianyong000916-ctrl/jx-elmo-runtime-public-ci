"""Read the one approved private ref into an ephemeral bare repository."""
import base64
import os
import re
import subprocess
import sys
import tempfile

URL = "https://github.com/chenjianyong000916-ctrl/jx-elmo-runtime-ci.git"
REF = "refs/heads/elmo-phase-06-b-physical-acceptance"


class ReadFailure(Exception):
    """Messages are fixed public diagnostics, never Git output."""


def verify():
    token = os.environ.pop("SOURCE_TOKEN", "")
    if not token:
        raise ReadFailure("Read failed: installation token unavailable.")
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as directory:
        env = {
            "PATH": os.defpath,
            "HOME": directory,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ALLOW_PROTOCOL": "https",
        }
        basic = base64.b64encode(("x-access-token:" + token).encode()).decode()
        auth = {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http." + URL + ".extraHeader",
            "GIT_CONFIG_VALUE_0": "Authorization: Basic " + basic,
        }

        def git(*args, remote=False, lookup=False):
            result = subprocess.run(
                ["git", "-c", "http.followRedirects=false", *args], cwd=directory,
                env=env | auth if remote else env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
            )
            if lookup and result.returncode == 2:
                raise ReadFailure("Read failed: approved private branch does not exist.")
            if result.returncode:
                raise ReadFailure("Read failed: Git access or object verification failed.")
            return result.stdout

        git("init", "--bare", "--quiet", "--template=", ".")
        listing = git("ls-remote", "--exit-code", "--refs", URL, REF, remote=True, lookup=True)
        match = re.fullmatch(rb"([0-9a-f]{40})\t" + re.escape(REF.encode()) + rb"\n", listing)
        if not match:
            raise ReadFailure("Read failed: unexpected ref advertisement.")
        if match[1] != b"67e29473ffcc22c48c04e4408f9754bd85f11b4d":
            raise ReadFailure("Read failed: unexpected source commit.")
        git("fetch", "--depth=1", "--no-tags", "--no-recurse-submodules", URL, REF, remote=True)
        commit = git("rev-parse", "--verify", "FETCH_HEAD^{commit}").strip()
        if commit != match[1]:
            raise ReadFailure("Read failed: source changed during verification.")
        # Count tracked blobs, including symlinks; omit directories and submodule gitlinks.
        types = git("ls-tree", "-r", "--format=%(objecttype)", commit.decode())
        count = types.splitlines().count(b"blob")
        if count != 107:
            raise ReadFailure("Read failed: unexpected tracked file count.")
    print(f"Read succeeded. Commit: {commit.decode()} Files: {count}")


if __name__ == "__main__":
    try:
        verify()
    except ReadFailure as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit("Read failed: verification could not complete.")
