#!/usr/bin/env bash
# Redraw the analysis figures of an existing final run without rerunning the benchmark.
# usage: ./run_final_figures.sh RUN_DIR [--no-breakdown] [--profile-dir DIR] [--title NAME]
#   e.g. ./run_final_figures.sh results/final_taiwan --profile-dir results/final_breakdown_profile/prof_taiwan
set -euo pipefail
cd "$(dirname "$0")"
python3 tools/final_analysis.py "$@"
