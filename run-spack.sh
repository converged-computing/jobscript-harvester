#!/bin/bash
while true; do
    python3 harvest.py --db spack.sqlite search --plan plan-spack.json --max-queries 100
    python3 harvest.py --db spack.sqlite scan --kind spack --workers 8
done
