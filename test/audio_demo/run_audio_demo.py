"""Run after building build/audio_demo/audio_sim; use the repository root."""

import argparse
import math
from pathlib import Path
import subprocess

from verify_and_encode import RATE, verify


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', type=Path, default=Path('test/H.E.R. - Best Part (Lyrics) Ft. Daniel Caesar.mp3'))
    parser.add_argument('--seconds', type=float, default=5)
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or not 0.01 <= args.seconds <= 30:
        parser.error('--seconds must be between 0.01 and 30')
    if not args.input.is_file():
        parser.error(f'Audio file not found: {args.input}; commit it to the repository first')
    simulator = Path('build/audio_demo/audio_sim').resolve()
    if not simulator.is_file():
        parser.error('Build build/audio_demo/audio_sim with Verilator first; see README.md')
    root = Path('audio_demo_results')
    root.mkdir(exist_ok=True)
    # Avoid stale success summaries after a failed rerun.
    for name in ('summary.md', 'summary.json'):
        (root / name).unlink(missing_ok=True)
    try:
        subprocess.run([
            'ffmpeg', '-nostdin', '-y', '-v', 'error', '-i', str(args.input.resolve()),
            '-t', str(args.seconds), '-vn', '-ac', '1', '-ar', str(RATE),
            '-c:a', 'pcm_s16le', '-f', 's16le', str(root / 'decoded.pcm'),
        ], check=True)
        for mode in ('low', 'high'):
            print(f'Running {mode}-pass RTL simulation', flush=True)
            with (root / f'{mode}-simulation.log').open('w') as log:
                result = subprocess.run([
                    str(simulator), mode, str(root / 'decoded.pcm'), str(root / f'{mode}.csv'),
                ], stdout=log, stderr=subprocess.STDOUT, timeout=480)
            print((root / f'{mode}-simulation.log').read_text(), end='', flush=True)
            result.check_returncode()
        verify(root)
    except Exception as error:
        (root / 'summary.md').write_text(
            '# Verilator audio demo\n\nFAILED: ' + str(error) +
            '\n\nSee the workflow console and simulation logs. No verification PASS is claimed.\n'
        )
        raise


if __name__ == '__main__':
    main()
