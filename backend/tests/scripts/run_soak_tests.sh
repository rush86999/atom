#!/bin/bash
################################################################################
# Soak Test Execution Script
#
# This script executes pytest-based soak tests with extended timeout control.
# Soak tests run for long durations to detect memory leaks and stability issues.
#
# Usage:
#   ./run_soak_tests.sh                    # Run all soak tests with their configured durations
#   ./run_soak_tests.sh -d 2h              # Set the default pytest timeout to 2 hours
#   ./run_soak_tests.sh -t test_file.py    # Run specific test file
#
# Reference: Phase 209 Plan 05
################################################################################

set -e  # Exit on error
trap 'echo "❌ Soak test interrupted"; exit 1' INT  # Trap Ctrl+C

# Default parameters
DURATION=${DURATION:-}
TESTS=${TESTS:-tests/soak/}

# Parse command line arguments
while getopts "d:t:" opt; do
  case $opt in
    d) DURATION="$OPTARG" ;;
    t) TESTS="$OPTARG" ;;
    \?)
      echo "Usage: $0 [-d DURATION] [-t TEST_FILE]"
      echo ""
      echo "Options:"
      echo "  -d DURATION  Default pytest timeout (for example 1800, 30m, or 2h)"
      echo "  -t TEST_FILE Specific test file to run (default: all soak tests)"
      echo ""
      echo "Examples:"
      echo "  $0 -d 2h"
      echo "  $0 -t tests/soak/test_memory_stability.py::test_governance_cache_memory_stability_1hr"
      echo "  $0 -d 30m -t tests/soak/test_connection_pool_stability.py"
      exit 1
      ;;
  esac
done

# Explicit durations override pytest's configured default timeout.
timeout_args=()
if [[ -n "$DURATION" ]]; then
  if [[ ! "$DURATION" =~ ^([1-9][0-9]*)([smh]?)$ ]]; then
    echo "Invalid timeout: $DURATION. Use a positive integer with optional s, m, or h." >&2
    exit 2
  fi
  amount=${BASH_REMATCH[1]}
  case ${BASH_REMATCH[2]} in
    m) amount=$((amount * 60)) ;;
    h) amount=$((amount * 3600)) ;;
  esac
  timeout_args=(--timeout="$amount")
fi

# The script lives in backend/tests/scripts.
cd "$(dirname "$0")/../.."

# Create logs directory
mkdir -p tests/soak/logs

# Generate timestamp for log file
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
LOG_FILE="tests/soak/logs/soak_test_${TIMESTAMP}.log"

echo "=========================================="
echo "Soak Test Configuration"
echo "=========================================="
echo "Timeout:      ${DURATION:-pytest configuration}"
echo "Tests:        $TESTS"
echo "Log File:     $LOG_FILE"
echo "=========================================="
echo ""

pytest_cmd=(pytest "$TESTS" -m soak "${timeout_args[@]}" -v --tb=short --log-cli-level=INFO)

printf 'Command:'
printf ' %q' "${pytest_cmd[@]}"
printf '\n'
"${pytest_cmd[@]}" 2>&1 | tee "$LOG_FILE"

# Capture pytest exit code
EXIT_CODE=${PIPESTATUS[0]}

echo ""
echo "=========================================="
if [ $EXIT_CODE -eq 0 ]; then
  echo "✅ Soak test completed successfully"
  echo "📋 Log: $LOG_FILE"
else
  echo "❌ Soak test failed with exit code $EXIT_CODE"
  echo "📋 Log: $LOG_FILE"
fi
echo "=========================================="

exit $EXIT_CODE
