# Spack environments

3,328 unique Spack environment files (5,015 file occurrences) from 645 public
GitHub repositories: 3,047 `spack.yaml` and 281 `spack.lock`. Each has its content, a
permalink to the scanned commit, and what was read from it. Built by
[jobscript-harvester](../README.md) on 2026-12-05.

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

- `blob_sha`: git blob SHA-1 of the file content; the file's identity
- `kind`: spack.yaml or spack.lock
- `size`: content size in bytes
- `content`: the file text (UTF-8, undecodable bytes replaced)
- `n_occurrences`: number of (repository, path) places this exact content was found
- `occurrences`: list of {repo, commit, path, url, license}; url is a permalink at the scanned commit
- `parsed`: what spack_stats.py read from the file, or null if it could not be read

## Parsed fields

- `packages`: spack.yaml: packages asked for in specs; spack.lock: every package in the resolved build
- `root_names`: spack.lock only: the packages that were asked for
- `compilers`: compilers named
- `mpi`: MPI libraries named
- `gpu`: GPU variants switched on (+cuda, +rocm, ...)
- `targets`: target architectures named
- `os`: spack.lock only: operating systems of the resolved build
- `externals`: spack.yaml only: packages pointed at an install already on the machine
- `not_buildable`: spack.yaml only: at least one package is marked buildable: false
- `sections`: spack.yaml only: top-level sections present
- `unify`: spack.yaml only: the concretizer unify setting, if set
- `matrix`: spack.yaml only: specs use a matrix

`parsed` is a plain reading of the text. A spec is not resolved, so a `spack.yaml` that names no
compiler or target says nothing about what Spack would pick on a given machine.

## Licenses

Of the 645 repositories, 236 declare a license GitHub recognizes. Each occurrence
carries its repository's SPDX id, or null. Files remain under the terms of their repositories.
