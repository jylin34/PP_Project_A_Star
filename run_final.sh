#!/usr/bin/env bash
# Build, test, run the final benchmark, then draw the analysis figures
# (tools/final_analysis.py: mean speedup, per-query, bidirectional, time breakdown, latency).
# FINAL_BREAKDOWN=0 skips the extra profiled runs needed for the time-breakdown figures.
# FINAL_BREAKDOWN_HASH="azobrist mixed" picks the HDA* hash(es) to break down (default azobrist).
set -euo pipefail
cd "$(dirname "$0")"
cmake -S . -B build-final -DCMAKE_BUILD_TYPE=Release
cmake --build build-final -j "${BUILD_JOBS:-2}"
ctest --test-dir build-final --output-on-failure
python3 tools/benchmark_final.py "$@"

OUT=results/final_grid   # benchmark_final.py default
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
  case ${args[i]} in
    --out) OUT=${args[i+1]} ;;
    --out=*) OUT=${args[i]#--out=} ;;
  esac
done
extra=()
[[ ${FINAL_BREAKDOWN:-1} == 0 ]] && extra+=(--no-breakdown)
[[ -n ${FINAL_BREAKDOWN_HASH:-} ]] && extra+=(--breakdown-hash ${FINAL_BREAKDOWN_HASH})
python3 tools/final_analysis.py "$OUT" "${extra[@]}"
