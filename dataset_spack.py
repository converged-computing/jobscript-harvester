#!/usr/bin/env python3
"""Export the harvested Spack environments as a small, self-describing dataset.

Output (default ./dataset-spack):
  environments.jsonl.gz  one JSON record per unique spack.yaml or spack.lock
  index.csv.gz           one row per unique file with what was read from it, no content
  repos.csv.gz           one row per discovered repository
  manifest.json          counts, schema, and a SHA-256 for every file
  README.md              dataset card

    python3 dataset_spack.py --db spack.sqlite --out dataset-spack
"""

import argparse
import csv
import json
import os
import sys
import time

from dataset import _close, _gzip_writer, _sha256, open_ro, permalink, write_repos

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "experiments", "spack"))
from analyze import read_lock, read_yaml  # noqa: E402

FIELDS = {
    "blob_sha": "git blob SHA-1 of the file content; the file's identity",
    "kind": "spack.yaml or spack.lock",
    "size": "content size in bytes",
    "content": "the file text (UTF-8, undecodable bytes replaced)",
    "n_occurrences": "number of (repository, path) places this exact content was found",
    "occurrences": "list of {repo, commit, path, url, license}; url is a permalink at the scanned commit",
    "parsed": "what experiments/spack/analyze.py read from the file, or null if it could not be read",
}
PARSED = {
    "packages": "spack.yaml: packages asked for in specs; spack.lock: every package in the resolved build",
    "root_names": "spack.lock only: the packages that were asked for",
    "compilers": "compilers named",
    "mpi": "MPI libraries named",
    "gpu": "GPU variants switched on (+cuda, +rocm, ...)",
    "targets": "target architectures named",
    "os": "spack.lock only: operating systems of the resolved build",
    "externals": "spack.yaml only: packages pointed at an install already on the machine",
    "not_buildable": "spack.yaml only: at least one package is marked buildable: false",
    "sections": "spack.yaml only: top-level sections present",
    "unify": "spack.yaml only: the concretizer unify setting, if set",
    "matrix": "spack.yaml only: specs use a matrix",
}
INDEX = ["blob_sha", "kind", "size", "n_occurrences", "repo", "path", "commit", "license", "readable",
         "n_packages", "packages", "compilers", "mpi", "gpu", "targets", "os", "externals"]

CARD = """# Spack environments

{files:,} unique Spack environment files ({occurrences:,} file occurrences) from {repos:,} public
GitHub repositories: {yaml:,} `spack.yaml` and {lock:,} `spack.lock`. Each has its content, a
permalink to the scanned commit, and what was read from it. Built by
[jobscript-harvester](../README.md) on {created}.

This is a small collection. It holds what GitHub code search returns for these file names in
repositories that are not forks, not every public Spack environment. One repository can hold
thousands of files, so count by repository.

## Files

- `environments.jsonl.gz`: one JSON record per unique file.
- `index.csv.gz`: one row per unique file, no content. `repo`, `path` and `commit` give the first
  occurrence. List columns are joined with `;`.
- `repos.csv.gz`: one row per discovered repository with license and scan status.
- `manifest.json`: counts, field descriptions, and a SHA-256 per file.

## Record

{field_list}

## Parsed fields

{parsed_list}

`parsed` is a plain reading of the text. A spec is not resolved, so a `spack.yaml` that names no
compiler or target says nothing about what Spack would pick on a given machine.

## Licenses

Of the {repos:,} repositories, {licensed:,} declare a license GitHub recognizes. Each occurrence
carries its repository's SPDX id, or null. Files remain under the terms of their repositories.
"""


def listed(values):
    """Return a sorted list for a set, or the value unchanged."""
    return sorted(values) if isinstance(values, (set, frozenset)) else values


def records(db_path):
    """Yield one dict per unique kept file, in blob SHA order."""
    db = open_ro(db_path)
    licenses = dict(db.execute("SELECT repo, license FROM repos WHERE status='ok'"))
    places = {}
    for sha, repo, commit, path in db.execute(
            "SELECT blob_sha, repo, commit_sha, path FROM occurrences ORDER BY blob_sha, repo, path"):
        places.setdefault(sha, []).append({
            "repo": repo, "commit": commit, "path": path, "url": permalink(repo, commit, path),
            "license": licenses.get(repo)})
    for sha, size, content in db.execute("SELECT blob_sha, size, content FROM blobs ORDER BY blob_sha"):
        occurrences = places.get(sha)
        if not occurrences:
            continue
        lock = occurrences[0]["path"].endswith(".lock")
        facts = (read_lock if lock else read_yaml)(content or "")
        yield {"blob_sha": sha, "kind": "spack.lock" if lock else "spack.yaml", "size": size,
               "content": content, "n_occurrences": len(occurrences), "occurrences": occurrences,
               "parsed": {k: listed(v) for k, v in sorted(facts.items())} if facts else None}


def index_row(record):
    """Return the index.csv row of one record."""
    first, parsed = record["occurrences"][0], record["parsed"] or {}
    row = {"blob_sha": record["blob_sha"], "kind": record["kind"], "size": record["size"],
           "n_occurrences": record["n_occurrences"], "repo": first["repo"], "path": first["path"],
           "commit": first["commit"], "license": first["license"],
           "readable": int(record["parsed"] is not None),
           "n_packages": len(parsed.get("packages", []))}
    for name in ("packages", "compilers", "mpi", "gpu", "targets", "os", "externals"):
        row[name] = ";".join(parsed.get(name, []))
    return row


def export(db_path, out):
    """Write the dataset to out and return its manifest."""
    os.makedirs(out, exist_ok=True)
    data, index_handles = _gzip_writer(os.path.join(out, "environments.jsonl.gz")), _gzip_writer(
        os.path.join(out, "index.csv.gz"))
    index = csv.DictWriter(index_handles[0], fieldnames=INDEX)
    index.writeheader()
    kinds, occurrences, unreadable, repos = {}, 0, 0, {}
    for record in records(db_path):
        data[0].write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        index.writerow(index_row(record))
        kinds[record["kind"]] = kinds.get(record["kind"], 0) + 1
        occurrences += record["n_occurrences"]
        unreadable += record["parsed"] is None
        for place in record["occurrences"]:
            repos.setdefault(record["kind"], set()).add(place["repo"])
    _close(data)
    _close(index_handles)
    total = sum(kinds.values())
    files = [{"name": "environments.jsonl.gz", "records": total},
             {"name": "index.csv.gz", "records": total},
             {"name": "repos.csv.gz", "records": write_repos(db_path, os.path.join(out, "repos.csv.gz"))}]
    for entry in files:
        path = os.path.join(out, entry["name"])
        entry["bytes"], entry["sha256"] = os.path.getsize(path), _sha256(path)
    db = open_ro(db_path)
    one = lambda sql: db.execute(sql).fetchone()[0]  # noqa: E731
    with_files = set().union(*repos.values()) if repos else set()
    manifest = {
        "name": "spack-environments", "created": time.strftime("%Y-%m-%d", time.gmtime()),
        "files_unique": total, "files_unique_by_kind": kinds, "occurrences": occurrences,
        "files_not_readable": unreadable,
        "repos_found": one("SELECT COUNT(DISTINCT repo) FROM repo_sources"),
        "repos_scanned_ok": one("SELECT COUNT(*) FROM scans WHERE status='ok'"),
        "repos_with_files": len(with_files),
        "repos_with_files_by_kind": {k: len(v) for k, v in repos.items()},
        "repos_with_metadata": one("SELECT COUNT(*) FROM repos WHERE status='ok'"),
        "repos_with_files_and_license": one(
            "SELECT COUNT(*) FROM repos WHERE status='ok' AND license IS NOT NULL AND "
            "license != 'NOASSERTION' AND repo IN (SELECT DISTINCT repo FROM occurrences)"),
        "record_fields": FIELDS, "parsed_fields": PARSED, "index_columns": INDEX, "files": files,
    }
    with open(os.path.join(out, "manifest.json"), "w") as fh:
        json.dump(manifest, fh, indent=1)
    with open(os.path.join(out, "README.md"), "w") as fh:
        fh.write(CARD.format(
            files=total, occurrences=occurrences, repos=len(with_files), created=manifest["created"],
            yaml=kinds.get("spack.yaml", 0), lock=kinds.get("spack.lock", 0),
            licensed=manifest["repos_with_files_and_license"],
            field_list="\n".join(f"- `{k}`: {v}" for k, v in FIELDS.items()),
            parsed_list="\n".join(f"- `{k}`: {v}" for k, v in PARSED.items())))
    return manifest


def main():
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--db", default="spack.sqlite")
    parser.add_argument("--out", default="dataset-spack")
    args = parser.parse_args()
    manifest = export(args.db, args.out)
    print(json.dumps({k: v for k, v in manifest.items()
                      if k not in ("record_fields", "parsed_fields", "index_columns", "files")}, indent=1))
    print("%.1f MB" % (sum(f["bytes"] for f in manifest["files"]) / 1e6))


if __name__ == "__main__":
    main()
