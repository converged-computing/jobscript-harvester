"""Detect workload-manager signals in jobscript text."""

import re

# Directive lines as documented by each manager:
#   Slurm: lines beginning with "#SBATCH" (sbatch man page)
#   PBS:   default directive prefix "#PBS" (OpenPBS qsub.1B)
#   LSF:   lines starting with "#BSUB" (LLNL/IBM LSF docs)
#   Cobalt: lines starting with "#COBALT" (ALCF docs)
#   OAR:   lines starting with "#OAR" (oarsub man page)
#   Flux:  RFC 36 sentinel, regex copied from flux-core
#          src/bindings/python/flux/job/directives.py
DIRECTIVES = {
    "slurm": re.compile(r"^#SBATCH\b"),
    "pbs": re.compile(r"^#PBS\b"),
    "lsf": re.compile(r"^#BSUB\b"),
    "cobalt": re.compile(r"^#COBALT\b"),
    "oar": re.compile(r"^#OAR\b"),
}
FLUX_SENTINEL = re.compile(r"^([^\w]*)((?:flux|FLUX):)(.*)$")
FLUX_COMMAND = re.compile(
    r"^\s*(?:exec\s+)?flux\s+(run|submit|batch|alloc|bulksubmit)\b"
)


def detect(text):
    """Return per-manager counts of directive and command lines found in text."""
    counts = {}

    def bump(key):
        counts[key] = counts.get(key, 0) + 1

    for line in text.splitlines():
        for name, pattern in DIRECTIVES.items():
            if pattern.match(line):
                bump(f"{name}_directive")
        match = FLUX_SENTINEL.match(line)
        # flux-core only accepts a directive whose first argument starts with "-"
        # (Directive.action == "SETARGS"); anything else is a no-op or an error.
        if match and match.group(3).strip().startswith("-"):
            # A whitespace-only prefix is valid RFC 36 (e.g. inside a Python
            # docstring) but also matches YAML keys, so count it separately.
            if match.group(1).strip():
                bump("flux_directive")
            else:
                bump("flux_bare_directive")
        if FLUX_COMMAND.match(line):
            bump("flux_command")
    return counts


def managers(counts):
    """Return the sorted set of managers with a confident signal in counts."""
    confident = {f"{name}_directive" for name in DIRECTIVES} | {"flux_directive"}
    return sorted({key.split("_")[0] for key in counts if key in confident})


# Spack environments are found by file name, not by a line in the file:
#   spack.yaml  the environment as written (top-level key "spack:", or "env:"
#               in old versions of Spack)
#   spack.lock  the same environment after Spack has resolved it: every
#               package with its version, compiler, variants and CPU target
SPACK_FILES = {"spack.yaml": "spack_env", "spack.yml": "spack_env", "spack.lock": "spack_lock"}
SPACK_ENV_KEY = re.compile(r"^(spack|env)\s*:", re.MULTILINE)


def spack_kind(path):
    """Return "spack_env" or "spack_lock" if the file name is a Spack environment's."""
    return SPACK_FILES.get(path.rsplit("/", 1)[-1])


def detect_spack(path, text):
    """Return {signal: 1} if the file at path is a Spack environment or lock file."""
    kind = spack_kind(path)
    if kind == "spack_env" and SPACK_ENV_KEY.search(text):
        return {kind: 1}
    if kind == "spack_lock" and ('"concrete_specs"' in text or '"roots"' in text):
        return {kind: 1}
    return {}
