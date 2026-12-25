# Experiments

Lab-scale validation of the platform's models against measurements.
Experiment 1 (this folder): how accurate is the CPU energy model?

## Setup

**On the mini PC (Linux, root):**

    sudo apt install stress-ng
    # stop other workloads (the demo containers) so they do not distort readings
    docker ps                       # note what is running; restart it afterwards

**On a laptop (analysis):**

    pip install numpy matplotlib

## Run

1. Quick idle check (60 s, machine otherwise untouched):

       sudo python3 powerlog.py --seconds 60 --out idle.csv

2. Calibration (about 50 minutes with the defaults, do not use the machine):

       sudo python3 calibrate.py --outdir results/cal-001

   Defaults: loads 0/10/25/50/75/100 %, 120 s each (first 20 s discarded),
   3 repetitions in shuffled order, 45 s idle gap between runs.

3. Copy `results/cal-001` to the laptop and analyse:

       python3 analyze_calibration.py results/cal-001 --tdp 45

   Use the TDP your firmware is configured for (Ryzen 7 8745H: 45 W default,
   configurable). `--sci-core PATH` points at `backend/sci_core.py` if the
   folder layout differs.

Test the pipeline without hardware: `python3 calibrate.py --outdir /tmp/t --mock --secs 30`
(mock results are flagged in `meta.json` and in the plot title, never publish them).

## Method notes

- RAPL measures CPU package and core energy, not wall power. On AMD it is
  the chip's own estimate. Add a wall meter or smart plug to measure whole-
  system power, and report both.
- The model is compared on CPU power only (`curve(util) x TDP`), the same
  term `sci_core.compute_sci_pipeline` uses. Memory, network and PUE are not
  part of this comparison.
- Utilisation fed to the model is the *measured* utilisation, not the
  requested level, because `stress-ng --cpu-load` is approximate.
- Keep the same governor, boost setting and room temperature for every run;
  they are recorded in `meta.json`. Report spread (sd across repetitions),
  not single numbers. Publish `calibration_raw.csv` with any result.
