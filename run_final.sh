#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
cmake -S . -B build-final -DCMAKE_BUILD_TYPE=Release
cmake --build build-final -j "${BUILD_JOBS:-2}"
ctest --test-dir build-final --output-on-failure
python3 tools/benchmark_final.py "$@"
