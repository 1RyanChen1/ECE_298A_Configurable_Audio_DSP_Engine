# Verilator audio demo

Copy the ZIP contents into the root of the existing repository, preserving paths.
Include `.github/workflows/audio_demo.yaml`; `.github` may be hidden in your file manager.
Commit all six files to the default branch, then open **Actions → Verilator Audio Demo → Run workflow**.
Keep `test/input_song.mp3` or enter the path to another audio file you have committed.
The default processes the first five seconds; choose 0.01–30 seconds.

Download the `verilator-audio-demo` artifact from the completed run. Listen to:

- `01_input.mp3`: the decoded input segment, re-encoded for comparison.
- `02_low_pass.mp3`: low-pass output reconstructed from simulated PDM density.
- `03_high_pass.mp3`: high-pass output reconstructed from simulated PDM density.

The artifact also includes WAVs, decoded input PCM, per-sample CSVs (filtered PCM,
PDM one count, PDM clock count; no header), simulation logs, and verification summaries.
This workflow is separate from the existing `audio_test.yaml` cocotb workflow.
Production RTL, synthesis configuration and GDS workflows are unchanged.

## What runs

FFmpeg decodes to mono signed 16-bit little-endian PCM at 24 kHz. Verilator compiles
the five production files listed in `info.yaml`, plus `audio_probe.v` and the original
`audio_sim.cpp`. The probe only exposes existing FIR output wires for verification.
The C++ host sends configuration, coefficients and PCM packets through the real DTR
READY/VALID interface. It models a 25 MHz clock, matching the original demo.
It does not use the 20 MHz clock assumption in the STA report.

The demo configures seven active taps, output shift 15 and saturation enabled;
it writes all eight coefficient slots with the eighth set to zero.

| Filter | Q15 coefficients, tap 0 through tap 7 |
| --- | --- |
| Low-pass | 512, 3072, 7680, 10240, 7680, 3072, 512, 0 |
| High-pass | -512, -3072, -7680, 22528, -7680, -3072, -512, 0 |

`verify_and_encode.py` extends the original verifier to any nonempty clip length.
It requires every internal FIR PCM sample to match integer NumPy convolution,
arithmetic right shift by 15 and signed-16 clipping. It reconstructs PDM as
`round(65536 * ones / clocks - 32768)` and checks the finite-window counting error.
It also decodes the resulting MP3s to check their sample counts.

PDM counting starts after each filtered sample reaches the transmitter. It excludes
FIR computation time and is a sample-density demonstration, not a simulation of
a continuous analog low-pass reconstruction circuit. Verification is before lossy
MP3 encoding. This is functional RTL simulation, not gate-level or post-route timing simulation.

## Local run

Install Verilator, a C++ compiler, make, FFmpeg and NumPy, then run from the repo root:

```bash
mkdir -p build/audio_demo
verilator --cc --exe --build -j 2 --sv \
  --top-module audio_probe --Mdir build/audio_demo \
  -Wno-fatal -CFLAGS '-O3 -std=c++17' -o audio_sim \
  src/project.v src/packet_parser.v src/dsp_state_regs.v \
  src/fir_engine.v src/output_tx.v test/audio_demo/audio_probe.v \
  "$PWD/test/audio_demo/audio_sim.cpp"
python test/audio_demo/run_audio_demo.py --input test/input_song.mp3 --seconds 5
```

Warnings remain visible during compilation. Build failures and verification failures
fail the job; `if: always()` uploads any available diagnostic files.
