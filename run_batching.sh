#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j "${BUILD_JOBS:-2}"
ctest --test-dir build --output-on-failure
python3 tools/benchmark_batching.py "$@"
