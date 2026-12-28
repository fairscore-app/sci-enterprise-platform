#!/usr/bin/env bash
# CA-CRI Capacity Experiment — mini PC runner
#
# Run from inside a screen session:
#   screen -S capacity
#   bash ~/fairscore-sci-platform/experiments/capacity/run_minipc.sh
#
# Detach with Ctrl-A D.  Reattach with: screen -r capacity
#
# Parameters:
#   --cpu-pct 50  capacity floor = 4 servers (ceil(50×5/70))
#   workers=4     default; sleep releases the GIL so all 4 run in parallel

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EXPERIMENT="$SCRIPT_DIR/run_experiment.py"
ANALYZE="$SCRIPT_DIR/analyze.py"

echo "=== Step 1: Run capacity experiment ==="
python3 "$EXPERIMENT" \
  --servers            5    \
  --cpu-pct            50   \
  --requests-per-hour  72000 \
  --rto-min            60   \
  --vm-boot-min        3    \
  --failover-share     0.8  \
  --hardware-age       0    \
  --warmup-min         15

echo ""
echo "=== Step 2: Generate chart and carbon summary ==="
python3 -c "import matplotlib" 2>/dev/null || pip3 install matplotlib --quiet
python3 "$ANALYZE"

echo ""
echo "=== Done. Chart saved to results/<run-id>/chart.png ==="
