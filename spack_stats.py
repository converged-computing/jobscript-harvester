#!/usr/bin/env python3
"""Summarize the harvested Spack environments: what people build, and how.

Reads the database written by `harvest.py --db spack.sqlite scan --kind spack`
and counts, for spack.yaml and spack.lock files, the packages asked for, the
compilers, MPI libraries, GPU variants and targets named, and which features
of an environment are used. Every count is given by files and by
repositories, because one repository can hold thousands of files.

    python3 spack_stats.py                                # prints nothing, writes spack-stats.json
    python3 spack_stats.py --out docs/data/spack.json     # the data behind docs/spack.html

File text is other people's data. It is parsed with yaml.safe_load and
json.loads and never run.
"""

import argparse
import json
import os
import re
import sqlite3
import time
from collections import Counter, defaultdict

import yaml

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]*")
COMPILER = re.compile(r"%\s*([A-Za-z][A-Za-z0-9_\-]*)")
DEPENDENCY = re.compile(r"\^\s*([A-Za-z0-9][A-Za-z0-9_.\-]*)")
TARGET = re.compile(r"\btarget\s*=\s*([A-Za-z0-9_\-]+)")
ARCH = re.compile(r"\barch\s*=\s*([A-Za-z0-9_\-]+)")
GPU_VARIANTS = ("+cuda", "+rocm", "+sycl", "+hip", "+opencl", "+openacc", "cuda_arch=")
MPIS = {"openmpi", "mpich", "mvapich", "mvapich2", "intel-mpi", "intel-oneapi-mpi", "cray-mpich",
        "spectrum-mpi", "hpe-mpi", "mpt", "fujitsu-mpi", "msmpi", "hpcx-mpi", "mpitrampoline",
        "mvapich2-gdr", "mvapich-plus", "nvhpc", "cray-mpt"}
SECTIONS = ("specs", "view", "packages", "concretizer", "compilers", "mirrors", "repos", "config",
            "modules", "container", "develop", "definitions", "include", "ci", "gitlab-ci",
            "cdash", "upstreams", "toolchains", "include_concrete", "env_vars")
OTHER = "(other)"


def strings(value):
    """Yield every string inside nested lists and dicts."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from strings(item)


def package_name(spec):
    """Return the package a spec string asks for, or None for a bare constraint or reference."""
    spec = spec.strip()
    if not spec or spec[0] in "$%^+~@/-" or "=" in spec.split()[0].split("@")[0]:
        return None
    found = NAME.match(spec)
    if not found:
        return None
    name = found.group(0).rstrip(".-").lower()
    return name.split(".")[-1] if "." in name else name


def variant_names(spec):
    """Return the GPU variants a spec string switches on."""
    return {v.rstrip("=") for v in GPU_VARIANTS if v in spec}


def read_yaml(text):
    """Return what one spack.yaml says, or None if it is not an environment."""
    try:
        doc = yaml.safe_load(text)
    except (yaml.YAMLError, RecursionError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    env = doc.get("spack", doc.get("env"))
    if not isinstance(env, dict):
        return None
    out = {"sections": {s for s in SECTIONS if s in env}}
    spec_text = list(strings(env.get("specs"))) + list(strings(env.get("definitions")))
    out["packages"] = {n for n in map(package_name, spec_text) if n}
    out["compilers"] = {c.lower() for s in spec_text for c in COMPILER.findall(s)}
    out["gpu"] = set().union(*map(variant_names, spec_text)) if spec_text else set()
    out["targets"] = {t for s in spec_text for t in TARGET.findall(s) + ARCH.findall(s)}
    out["mpi"] = {n for n in out["packages"] if n in MPIS}
    out["mpi"] |= {d.lower() for s in spec_text for d in DEPENDENCY.findall(s) if d.lower() in MPIS}
    out["roots"] = len(out["packages"])

    packages = env.get("packages") if isinstance(env.get("packages"), dict) else {}
    out["externals"], out["not_buildable"] = set(), False
    for name, body in packages.items():
        if not isinstance(body, dict):
            continue
        if body.get("externals"):
            out["externals"].add(str(name).lower())
        if body.get("buildable") is False:
            out["not_buildable"] = True
        rules = list(strings(body.get("require"))) + list(strings(body.get("prefer")))
        rules += list(strings(body.get("variants"))) + list(strings(body.get("compiler")))
        rules += list(strings(body.get("target")))
        for rule in rules:
            out["compilers"] |= {c.lower() for c in COMPILER.findall(rule)}
            out["gpu"] |= variant_names(rule)
            out["targets"] |= set(TARGET.findall(rule))
        if name == "all":
            out["compilers"] |= {package_name(c) for c in strings(body.get("compiler"))
                                 if package_name(c)}
            out["targets"] |= {t for t in strings(body.get("target")) if NAME.fullmatch(t)}
            providers = body.get("providers") if isinstance(body.get("providers"), dict) else {}
            out["mpi"] |= {package_name(p) for p in strings(providers.get("mpi")) if package_name(p)}
    for entry in env.get("compilers") or []:
        spec = entry.get("compiler", {}).get("spec") if isinstance(entry, dict) and isinstance(
            entry.get("compiler"), dict) else None
        if isinstance(spec, str) and package_name(spec):
            out["compilers"].add(package_name(spec))
    out["mpi"] |= out["externals"] & MPIS
    concretizer = env.get("concretizer") if isinstance(env.get("concretizer"), dict) else {}
    out["unify"] = str(concretizer.get("unify")).lower() if "unify" in concretizer else None
    out["matrix"] = any(isinstance(s, dict) and "matrix" in s for s in env.get("specs") or []
                        if isinstance(env.get("specs"), list))
    return out


def read_lock(text):
    """Return what one spack.lock says, or None if it cannot be read."""
    try:
        doc = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("concrete_specs"), dict):
        return None
    out = {"packages": set(), "compilers": set(), "targets": set(), "os": set(), "mpi": set(),
           "gpu": set(), "roots": len(doc.get("roots") or [])}
    names = {}
    for key, node in doc["concrete_specs"].items():
        if not isinstance(node, dict):
            continue
        if "name" not in node and len(node) == 1:  # the oldest lock format
            name, node = next(iter(node.items()))
            if not isinstance(node, dict):
                continue
        else:
            name = node.get("name")
        if not isinstance(name, str):
            continue
        name = name.lower()
        names[key] = name
        out["packages"].add(name)
        if name in MPIS:
            out["mpi"].add(name)
        compiler = node.get("compiler")
        if isinstance(compiler, dict) and isinstance(compiler.get("name"), str):
            out["compilers"].add(compiler["name"].lower())
        arch = node.get("arch")
        if isinstance(arch, dict):
            target = arch.get("target")
            target = target.get("name") if isinstance(target, dict) else target
            if isinstance(target, str):
                out["targets"].add(target)
            if isinstance(arch.get("platform_os"), str):
                out["os"].add(arch["platform_os"])
        params = node.get("parameters")
        if isinstance(params, dict):
            out["gpu"] |= {"+" + v for v in ("cuda", "rocm", "sycl", "hip", "openacc")
                           if params.get(v) is True}
    out["size"] = len(out["packages"])
    out["root_names"] = {names[r["hash"]] for r in doc.get("roots") or []
                         if isinstance(r, dict) and r.get("hash") in names}
    return out


class Tally:
    """Count a thing by files and by the repositories that hold those files."""

    def __init__(self):
        self.files = defaultdict(Counter)
        self.repos = defaultdict(lambda: defaultdict(set))

    def add(self, table, key, repos, files):
        self.files[table][key] += files
        self.repos[table][key] |= repos

    def table(self, name, total_files, total_repos, top=None, by="repos"):
        rows = [{"name": k, "repos": len(self.repos[name][k]), "files": self.files[name][k],
                 "pct_of_repos": round(100 * len(self.repos[name][k]) / total_repos, 2),
                 "pct_of_files": round(100 * self.files[name][k] / total_files, 2)}
                for k in self.files[name]]
        rows.sort(key=lambda r: (-r[by], -r["files"], r["name"]))
        return rows[:top] if top else rows


def bucket(n):
    """Return a size bin for a count of packages."""
    for limit, label in ((0, "0"), (1, "1"), (5, "2-5"), (20, "6-20"), (100, "21-100")):
        if n <= limit:
            return label
    return "more than 100"


def summarize(kind, parsed, tally, top):
    """Return the result block for one kind of file from [(facts, repos, files)]."""
    files = sum(n for _, _, n in parsed)
    repos = set().union(*(r for _, r, _ in parsed)) if parsed else set()
    for facts, where, n in parsed:
        def add(table, key, where=where, n=n):
            tally.add(kind + ":" + table, key, where, n)
        for name in facts["packages"]:
            add("package", name)
        for name in facts.get("root_names", ()):
            add("root package", name)
        for name in facts["compilers"]:
            add("compiler", name)
        add("compiler", "(none named)") if not facts["compilers"] else None
        for name in facts["mpi"]:
            add("mpi", name)
        add("mpi", "(none named)") if not facts["mpi"] else None
        for name in facts["gpu"]:
            add("gpu variant", name)
        add("gpu variant", "(any)") if facts["gpu"] else None
        for name in facts["targets"]:
            add("target", name)
        add("target", "(none named)") if not facts["targets"] else None
        for name in facts.get("os", ()):
            add("os", name)
        for name in facts.get("sections", ()):
            add("section", name)
        if kind == "yaml":
            add("feature", "names an external package") if facts["externals"] else None
            add("feature", "marks a package not buildable") if facts["not_buildable"] else None
            add("feature", "uses a spec matrix") if facts["matrix"] else None
            add("feature", "no specs listed") if not facts["roots"] else None
            add("unify", facts["unify"] or "(not set)")
            for name in facts["externals"]:
                add("external", name)
            add("size", bucket(facts["roots"]))
        else:
            add("size", bucket(facts["size"]))
    n_repos = max(len(repos), 1)
    block = {"files": files, "unique_files": len(parsed), "repos": len(repos)}
    for name in sorted({t.split(":", 1)[1] for t in tally.files if t.startswith(kind + ":")}):
        small = name in ("size", "unify", "feature", "section", "gpu variant", "os")
        block[name] = tally.table(kind + ":" + name, max(files, 1), n_repos,
                                  top=None if small else top)
    return block


def main():
    """Command-line entry point."""
    here = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", default=os.path.join(here, "spack.sqlite"))
    parser.add_argument("--out", default=os.path.join(here, "spack-stats.json"))
    parser.add_argument("--top", type=int, default=40)
    args = parser.parse_args()

    db = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    where = defaultdict(lambda: [set(), 0, ""])
    for sha, repo, path in db.execute("SELECT blob_sha, repo, path FROM occurrences"):
        where[sha][0].add(repo)
        where[sha][1] += 1
        where[sha][2] = path
    parsed = {"yaml": [], "lock": []}
    unread = Counter()
    for sha, content in db.execute("SELECT blob_sha, content FROM blobs"):
        if sha not in where or content is None:
            continue
        repos, n, path = where[sha]
        kind = "lock" if path.endswith(".lock") else "yaml"
        facts = read_lock(content) if kind == "lock" else read_yaml(content)
        if facts is None:
            unread[kind] += n
            continue
        parsed[kind].append((facts, repos, n))

    tally = Tally()
    scans = dict(db.execute("SELECT substr(status, 1, 9), COUNT(*) FROM scans GROUP BY 1"))
    per_repo = Counter()
    for _, repos, n in parsed["yaml"] + parsed["lock"]:
        for repo in repos:
            per_repo[repo] += n
    result = {
        "generated": time.strftime("%Y-%m-%d", time.gmtime()),
        "note": "Counts are by files and by repositories that hold at least one such file. "
                "Use the repository counts: one repository can hold thousands of files. "
                "Found by GitHub code search, public repositories that are not forks.",
        "search": {"queries": db.execute("SELECT COUNT(*) FROM queries").fetchone()[0],
                   "hits": db.execute("SELECT COUNT(*) FROM search_hits").fetchone()[0],
                   "repos_found": db.execute(
                       "SELECT COUNT(DISTINCT repo) FROM search_hits").fetchone()[0]},
        "scans": scans,
        "files_not_readable": dict(unread),
        "largest_repositories": per_repo.most_common(10),
        "spack_yaml": summarize("yaml", parsed["yaml"], tally, args.top),
        "spack_lock": summarize("lock", parsed["lock"], tally, args.top),
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w") as handle:
        json.dump(result, handle, indent=1)
    print("wrote", args.out)


if __name__ == "__main__":
    main()
