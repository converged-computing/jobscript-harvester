"""Tests for reading Spack environment files."""

import json

from spack_stats import package_name, read_lock, read_yaml

YAML = """
spack:
  specs:
  - hdf5@1.14 +mpi %gcc@12 ^openmpi
  - matrix:
    - [kokkos +cuda cuda_arch=80]
    - ['%clang']
  - py-numpy target=zen3
  view: true
  concretizer:
    unify: when_possible
  packages:
    all:
      providers:
        mpi: [mpich]
    cmake:
      externals:
      - spec: cmake@3.26
        prefix: /usr
      buildable: false
"""


def test_package_name():
    assert package_name("hdf5@1.14 +mpi %gcc") == "hdf5"
    assert package_name("%gcc@12") is None
    assert package_name("$compilers") is None
    assert package_name("builtin.zlib") == "zlib"


def test_read_yaml():
    facts = read_yaml(YAML)
    assert facts["packages"] == {"hdf5", "kokkos", "py-numpy"}
    assert facts["compilers"] == {"gcc", "clang"}
    assert facts["mpi"] == {"openmpi", "mpich"}
    assert facts["gpu"] == {"+cuda", "cuda_arch"}
    assert facts["targets"] == {"zen3"}
    assert facts["externals"] == {"cmake"} and facts["not_buildable"]
    assert facts["unify"] == "when_possible" and facts["matrix"]
    assert {"specs", "view", "concretizer", "packages"} <= facts["sections"]


def test_read_yaml_rejects_other_files():
    assert read_yaml("just: a file") is None
    assert read_yaml("spack: [") is None


def test_read_lock():
    lock = {"roots": [{"hash": "a", "spec": "hdf5"}], "concrete_specs": {
        "a": {"name": "hdf5", "compiler": {"name": "gcc", "version": "12"},
              "arch": {"platform_os": "rhel9", "target": {"name": "zen3"}},
              "parameters": {"cuda": True}},
        "b": {"name": "openmpi", "arch": {"platform_os": "rhel9", "target": "x86_64"}}}}
    facts = read_lock(json.dumps(lock))
    assert facts["packages"] == {"hdf5", "openmpi"} and facts["root_names"] == {"hdf5"}
    assert facts["compilers"] == {"gcc"} and facts["mpi"] == {"openmpi"}
    assert facts["targets"] == {"zen3", "x86_64"} and facts["os"] == {"rhel9"}
    assert facts["gpu"] == {"+cuda"}
    assert read_lock("{}") is None
