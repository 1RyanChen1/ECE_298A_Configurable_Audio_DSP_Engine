"""Check exact FIR PCM and reconstruct the measured PDM output as audio."""

import argparse
import json
from pathlib import Path
import subprocess
import wave

import numpy as np

RATE = 24_000
LOW = np.array([512, 3072, 7680, 10240, 7680, 3072, 512], dtype=np.int64)
HIGH = -LOW.copy()
HIGH[3] += 32768


def write_audio(path, pcm):
    with wave.open(str(path), 'wb') as output:
        output.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
        output.writeframes(np.asarray(pcm, dtype='<i2').tobytes())
    subprocess.run([
        'ffmpeg', '-nostdin', '-y', '-v', 'error', '-i', str(path),
        '-c:a', 'libmp3lame', '-b:a', '128k', str(path.with_suffix('.mp3')),
    ], check=True)


def verify(root):
    source = np.fromfile(root / 'decoded.pcm', dtype='<i2').astype(np.int64)
    if source.size == 0:
        raise ValueError('Input audio decoded to zero samples')
    write_audio(root / '01_input.wav', source)
    results = []
    for index, (name, coeff) in enumerate([('low', LOW), ('high', HIGH)], 2):
        data = np.loadtxt(root / f'{name}.csv', delimiter=',', dtype=np.int64, ndmin=2)
        if data.shape != (source.size, 3):
            raise ValueError(f'{name}: expected {source.size} PCM/ones/clocks rows; got {data.shape}')
        pcm, ones, clocks = data.T
        expected = np.clip(np.convolve(source, coeff)[:source.size] >> 15, -32768, 32767)
        np.testing.assert_array_equal(pcm, expected, err_msg=f'{name}: RTL FIR mismatch')
        if np.any(clocks <= 0) or np.any(ones < 0) or np.any(ones > clocks):
            raise ValueError(f'{name}: invalid PDM measurement')
        recovered = np.clip(np.rint(65536 * ones / clocks - 32768), -32768, 32767).astype('<i2')
        error = recovered.astype(np.int64) - pcm
        if not np.all(np.abs(error) <= np.ceil(65536 / clocks)):
            raise AssertionError(f'{name}: PDM error exceeds counting-error bound')
        dest = root / f'{index:02d}_{name}_pass.wav'
        write_audio(dest, recovered)
        playable = subprocess.check_output([
            'ffmpeg', '-nostdin', '-v', 'error', '-i', str(dest.with_suffix('.mp3')),
            '-ac', '1', '-ar', str(RATE), '-f', 's16le', 'pipe:1',
        ])
        if len(playable) != source.size * 2:
            raise AssertionError(f'{name}: MP3 sample count mismatch')
        result = {
            'filter': name, 'result': 'PASS', 'samples': int(source.size),
            'pdm_clocks_min': int(clocks.min()), 'pdm_clocks_max': int(clocks.max()),
            'pdm_peak_error_pcm_counts': int(np.abs(error).max()),
        }
        results.append(result)
        print(json.dumps(result), flush=True)
    (root / 'summary.json').write_text(json.dumps({
        'clock_hz': 25_000_000, 'sample_rate_hz': RATE,
        'duration_seconds': source.size / RATE,
        'low_q15': LOW.tolist() + [0], 'high_q15': HIGH.tolist() + [0],
        'filters': results,
    }, indent=2) + '\n')
    rows = [
        '# Verilator audio demo', '',
        f'25 MHz RTL simulation; mono 24 kHz audio; {source.size} samples ({source.size / RATE:.3f} s).',
        '', '| Filter | Exact FIR PCM | Peak PDM error (PCM counts) |',
        '| --- | --- | ---: |',
    ]
    rows.extend(f"| {r['filter']} | PASS | {r['pdm_peak_error_pcm_counts']} |" for r in results)
    rows.extend([
        '', 'Listen to `01_input.mp3`, `02_low_pass.mp3` and `03_high_pass.mp3` in the artifact.',
        '', 'Filtered MP3s use density-reconstructed PDM. Checks run before lossy MP3 encoding.',
        'Counting excludes FIR latency; this is not a continuous analog reconstruction filter.',
        'Functional RTL simulation, without routed delays.', '',
    ])
    (root / 'summary.md').write_text('\n'.join(rows))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--results', type=Path, default=Path('audio_demo_results'))
    verify(parser.parse_args().results)
