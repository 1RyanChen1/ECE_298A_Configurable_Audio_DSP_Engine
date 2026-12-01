import argparse
from pathlib import Path
import wave

import matplotlib
matplotlib.use('Agg')  # Save PNGs without a display on GitHub Actions.
import matplotlib.pyplot as plt
import numpy as np
from scipy import signal


def read_wav(path):
    with wave.open(str(path), 'rb') as audio:
        if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
            raise ValueError(f'{path}: expected mono signed 16-bit PCM')
        rate = audio.getframerate()
        samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype='<i2')
    if samples.size < 8:
        raise ValueError(f'{path}: too few samples')
    return rate, samples.astype(float) / 32768.0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--results', type=Path, default=Path('audio_demo_results'))
    args = parser.parse_args()
    root = args.results

    rate, original = read_wav(root / '01_input.wav')
    outputs = [
        ('low_pass', root / '02_low_pass.wav'),
        ('high_pass', root / '03_high_pass.wav'),
    ]

    for name, path in outputs:
        fs, pcm = read_wav(path)
        if fs != rate:
            raise ValueError(f'{name}: sample rate {fs} does not match input {rate}')

        n = min(len(pcm), len(original))
        assert n >= 2, f'{name}: comparison segment too short'
        nperseg = min(4096, n)
        f_in, psd_in = signal.welch(original[:n], fs=rate, nperseg=nperseg)
        f_out, psd_out = signal.welch(pcm[:n], fs=rate, nperseg=nperseg)

        fig, ax = plt.subplots(figsize=(10, 5))
        ax.semilogx(f_in[1:], 10 * np.log10(psd_in[1:] + 1e-12),
                    label=f'Original Input ({n / rate:.3f}s)', alpha=0.65)
        ax.semilogx(f_out[1:], 10 * np.log10(psd_out[1:] + 1e-12),
                    label=f'ASIC Output ({name})', linewidth=1.8)
        ax.set_title(f'Frequency-Domain Analysis — {name.upper()} Filter')
        ax.set_xlabel('Frequency (Hz)')
        ax.set_ylabel('Power Spectral Density (dB/Hz)')
        ax.set_xlim(20, rate / 2)
        ax.legend()
        ax.grid(True, which='both', linestyle='--', alpha=0.6)
        fig.tight_layout()

        output = root / f'fft_{name}.png'
        fig.savefig(output, dpi=150)
        plt.close(fig)
        print(f'Saved {output}')


if __name__ == '__main__':
    main()
