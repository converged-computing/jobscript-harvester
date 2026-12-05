#!/usr/bin/env python3
"""Find when each harvested file was first written, from git history.

The harvest keeps one copy of each file as it is today. This reads the
history of every repository and records, for each file we kept, the date of
the commit that added it and the date of the commit that last changed it.

A repository is cloned with its history and without file contents, so the
clone is small. A file that was renamed without being changed keeps the date
of its first name.

Results go to their own database (default dates.sqlite):

    files(repo, path, first_ts, last_ts, changes)
    repos(repo, status, commits, root_ts, head_ts, seconds)

A file with no row in `files` could not be dated (the repository is gone, too
large, or the path is not in its history), and the caller falls back to the
repository's own dates.

    python3 dates.py --workers 12              # everything not yet done
    python3 dates.py --limit 500 --sample      # a random 500, to time it
    python3 dates.py --stats
"""

import argparse
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

# git log needs a file or two from some repositories (.gitmodules and the
# like), so it is left free to fetch them; exact renames need no contents.
GIT_ENV = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
# Dates outside this range are clocks set wrong, and the commit date is used.
EARLIEST = 946684800  # 2000-01-01

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    repo TEXT, path TEXT, first_ts INTEGER, last_ts INTEGER, changes INTEGER,
    PRIMARY KEY (repo, path));
CREATE TABLE IF NOT EXISTS repos (
    repo TEXT PRIMARY KEY, status TEXT, commits INTEGER, root_ts INTEGER,
    head_ts INTEGER, seconds REAL);
"""


def when(author, commit, now):
    """Return the author time, or the commit time if the author time is not believable."""
    return author if EARLIEST <= author <= now else commit


def read_history(lines, wanted, now):
    """Return ({path: [first, last, changes]}, commits, root_ts, head_ts) from git log lines.

    lines are from `git log --reverse --format=%x01%at %ct --name-status
    --find-renames=100%`, oldest commit first.
    """
    first, last, changes = {}, {}, {}
    commits, root_ts, head_ts, ts = 0, None, None, None
    for line in lines:
        if line.startswith("\x01"):
            author, commit = line[1:].split()
            ts = when(int(author), int(commit), now)
            commits += 1
            root_ts = ts if root_ts is None else min(root_ts, ts)
            head_ts = ts if head_ts is None else max(head_ts, ts)
            continue
        parts = line.rstrip("\n").split("\t")
        if len(parts) < 2 or ts is None:
            continue
        code, path = parts[0][:1], parts[-1]
        if code == "R" and len(parts) == 3 and parts[1] in first:
            born = first[parts[1]]
        else:
            born = ts
        first[path] = min(first.get(path, born), born)
        if path in wanted:
            last[path] = max(last.get(path, ts), ts)
            changes[path] = changes.get(path, 0) + 1
    out = {p: [first[p], last[p], changes[p]] for p in wanted if p in first and p in last}
    return out, commits, root_ts, head_ts


def date_repo(repo, paths, timeout):
    """Clone repo's history and return its row and the dates of paths."""
    start, now = time.time(), int(time.time()) + 86400
    workdir = tempfile.mkdtemp(prefix="dates-")
    dest = os.path.join(workdir, "repo")
    row = {"repo": repo, "status": "ok", "commits": 0, "root_ts": None, "head_ts": None}
    found, proc = {}, None
    try:
        subprocess.run(["git", "clone", "--quiet", "--filter=blob:none", "--no-checkout",
                        "--single-branch", "--no-tags", f"https://github.com/{repo}.git", dest],
                       env=GIT_ENV, capture_output=True, timeout=timeout, check=True)
        proc = subprocess.Popen(
            ["git", "-c", "core.quotepath=off", "log", "--reverse", "--format=%x01%at %ct",
             "--name-status", "--find-renames=100%", "--diff-filter=AMR", "HEAD"],
            cwd=dest, env=GIT_ENV, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, errors="replace")
        deadline = start + timeout

        def lines():
            for line in proc.stdout:
                if time.time() > deadline:
                    raise subprocess.TimeoutExpired("git log", timeout)
                yield line

        found, row["commits"], row["root_ts"], row["head_ts"] = read_history(
            lines(), set(paths), now)
        if proc.wait() != 0:
            row["status"] = "log_error"
    except subprocess.TimeoutExpired:
        row["status"] = "timeout"
    except subprocess.CalledProcessError as err:
        row["status"] = "git_error: " + err.stderr.decode(errors="replace").strip()[:120]
    finally:
        if proc and proc.poll() is None:
            proc.kill()
        shutil.rmtree(workdir, ignore_errors=True)
    row["seconds"] = round(time.time() - start, 2)
    return row, found


def reachable(canary):
    """Return True if GitHub answers for a repository known to exist."""
    try:
        return subprocess.run(["git", "ls-remote", "--heads", f"https://github.com/{canary}.git"],
                              env=GIT_ENV, capture_output=True, timeout=60).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def wait_until_reachable(canary, pause=60):
    """Sleep until GitHub answers again."""
    while not reachable(canary):
        print(f"GitHub is refusing clones; sleeping {pause}s", file=sys.stderr, flush=True)
        time.sleep(pause)
        pause = min(pause * 2, 900)


def todo(source, out, max_repo_kb):
    """Return {repo: [paths]} for repositories with kept files and no row in out yet."""
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    done = {r for (r,) in out.execute("SELECT repo FROM repos")}
    big = {r for (r,) in src.execute("SELECT repo FROM repos WHERE size_kb > ?", (max_repo_kb,))}
    repos = {}
    for repo, path in src.execute("SELECT repo, path FROM occurrences"):
        if repo not in done:
            repos.setdefault(repo, []).append(path)
    skipped = [r for r in repos if r in big]
    for repo in skipped:
        out.execute("INSERT OR REPLACE INTO repos VALUES (?,?,?,?,?,?)",
                    (repo, "too_large", 0, None, None, 0))
        del repos[repo]
    out.commit()
    return repos


def stats(out):
    """Print what has been dated so far."""
    for row in out.execute("SELECT substr(status,1,9), COUNT(*), ROUND(SUM(seconds)/3600,2), "
                           "ROUND(AVG(seconds),1) FROM repos GROUP BY 1 ORDER BY 2 DESC"):
        print("repos %-10s %7d  %6.2f h  %5.1f s each" % row)
    print("files dated", out.execute("SELECT COUNT(*) FROM files").fetchone()[0])
    for row in out.execute("SELECT strftime('%Y', first_ts, 'unixepoch'), COUNT(*), "
                           "COUNT(DISTINCT repo) FROM files GROUP BY 1 ORDER BY 1"):
        print("first written %s: %7d files, %6d repos" % row)


def main():
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", default="harvest.sqlite", help="the harvest database")
    parser.add_argument("--out", default="dates.sqlite")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--sample", action="store_true", help="take --limit at random")
    parser.add_argument("--timeout", type=int, default=900, help="seconds for one repository")
    parser.add_argument("--max-repo-kb", type=int, default=20_000_000)
    parser.add_argument("--batch", type=int, default=100, help="repositories between checks")
    parser.add_argument("--canary", default="git/git", help="a repository known to exist")
    parser.add_argument("--retry-errors", action="store_true",
                        help="do repositories again whose clone failed")
    parser.add_argument("--stats", action="store_true")
    args = parser.parse_args()

    out = sqlite3.connect(args.out, timeout=60)
    out.executescript(SCHEMA)
    if args.stats:
        return stats(out)
    if args.retry_errors:
        out.execute("DELETE FROM repos WHERE status LIKE 'git_error%' OR status = 'log_error'")
        out.commit()
    repos = todo(args.source, out, args.max_repo_kb)
    names = sorted(repos)
    if args.sample:
        random.Random(0).shuffle(names)
    names = names[:args.limit]
    print(f"{len(names)} repositories to date", file=sys.stderr)
    start, files, done = time.time(), 0, 0
    # GitHub refuses clones for a while when there are too many, with the same
    # error a missing repository gives. So work in batches, and keep a batch's
    # errors only if a repository known to exist could be reached before and
    # after it. Otherwise wait and do those again.
    queue = [names[i:i + args.batch] for i in range(0, len(names), args.batch)]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        while queue:
            batch = queue.pop(0)
            wait_until_reachable(args.canary)
            results = list(pool.map(lambda r: date_repo(r, repos[r], args.timeout), batch))
            refused = [] if reachable(args.canary) else [
                row["repo"] for row, _ in results if row["status"].startswith("git_error")]
            if refused:
                queue.append(refused)
            for row, found in results:
                if row["repo"] in refused:
                    continue
                out.execute("INSERT OR REPLACE INTO repos VALUES (?,?,?,?,?,?)", (
                    row["repo"], row["status"], row["commits"], row["root_ts"], row["head_ts"],
                    row["seconds"]))
                out.executemany("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?)",
                                [(row["repo"], p, *v) for p, v in found.items()])
                files += len(found)
                done += 1
            out.commit()
            rate = max(done, 1) / (time.time() - start)
            print(f"[{done}/{len(names)}] {files} files dated, {len(refused)} to do again, "
                  f"{rate:.1f} repos/s, {(len(names) - done) / rate / 3600:.1f} h left",
                  file=sys.stderr, flush=True)
    out.commit()


if __name__ == "__main__":
    main()
