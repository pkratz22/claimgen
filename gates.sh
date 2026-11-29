#!/bin/sh
# Run crapper and dryer on the project's own modules. Naming the files keeps the tools out of mutmut's mutants/ copy.
# Needs crapper and dryer cloned in ~/ub-tools (https://github.com/unclebob). Mutation testing: see README, "Quality gates".
set -e
[ -x ~/ub-tools/crapper/crapper ] || { echo "crapper and dryer not found: clone them into ~/ub-tools (see README, Quality gates)" >&2; exit 1; }
cd "$(dirname "$0")"
files=$(ls ./*.py | grep -v '/test_')
~/ub-tools/crapper/crapper $files
~/ub-tools/dryer/dryer --threshold 0.8 $files
