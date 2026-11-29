"""Run from the repo root: python test/audio_demo/plot_audio.py

Reads the WAVs and summary.json in audio_demo_results; supports 24 or 48 kHz
without changing any constants. Requires numpy and matplotlib.
"""

import argparse
import json
from pathlib import Path
import wave

import matplotlib
matplotlib.use('Agg')  # Save PNGs without a display on GitHub Actions.
import matplotlib.pyplot as plt
import numpy as np


def read_wav(path):
    with wave.open(str(path), 'rb') as audio:
        if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
            raise ValueError(f'{path}: expected mono signed 16-bit PCM')
        rate = audio.getframerate()
        samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype='<i2')
    if samples.size < 8:
        raise ValueError(f'{path}: too few samples')
    return rate, samples.astype(float) / 32768.0


def spectrum(samples, rate, size):
    """Hann-windowed, one-sided, averaged power spectral density."""
    window = np.hanning(size)
    starts = list(range(0, samples.size - size + 1, max(1, size // 2)))
    power = np.zeros(size // 2 + 1)
    for start in starts:
        frame = samples[start:start + size]
        transformed = np.fft.rfft((frame - frame.mean()) * window)
        power += np.abs(transformed) ** 2 / (rate * np.sum(window ** 2))
    power /= len(starts)
    if size % 2 == 0:
        power[1:-1] *= 2
    else:
        power[1:] *= 2
    return np.fft.rfftfreq(size, 1 / rate), 10 * np.log10(np.maximum(power, 1e-16))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--results', type=Path, default=Path('audio_demo_results'))
    args = parser.parse_args()
    root = args.results
    clips = [
        ('Input', root / '01_input.wav', '#475569'),
        ('Low-pass (PDM reconstruction)', root / '02_low_pass.wav', '#2563eb'),
        ('High-pass (PDM reconstruction)', root / '03_high_pass.wav', '#ea580c'),
    ]
    audio = [(label, *read_wav(path), color) for label, path, color in clips]
    rate = audio[0][1]
    length = audio[0][2].size
    if any(fs != rate or samples.size != length for _, fs, samples, _ in audio):
        raise ValueError('WAV sample rates and lengths must match')
    metadata = json.loads((root / 'summary.json').read_text())
    fig, axes = plt.subplots(3, 1, figsize=(12, 11), layout='constrained')
    fig.suptitle(f'Audio DSP comparison | {rate / 1000:g} kHz | {length / rate:.3f} s', fontsize=17)

    # Min/max envelopes preserve transients while keeping long clips readable.
    block = max(1, int(np.ceil(length / 1800)))
    starts = np.arange(0, length, block)
    times = starts / rate
    for label, _, samples, color in audio:
        low = np.minimum.reduceat(samples, starts)
        high = np.maximum.reduceat(samples, starts)
        axes[0].fill_between(times, low, high, color=color, alpha=0.30, label=label)
    axes[0].set(title='Waveform envelopes', xlabel='Time (s)', ylabel='Amplitude (full scale)')
    axes[0].set_ylim(-1.05, 1.05)

    size = min(4096, length)
    for label, _, samples, color in audio:
        frequency, power = spectrum(samples, rate, size)
        axes[1].plot(frequency / 1000, power, color=color, linewidth=1.1, label=label)
    axes[1].set(title='Audio spectra — same power scale for all three signals',
                xlabel='Frequency (kHz)', ylabel='Power density (dB re FS²/Hz)', ylim=(-140, 0))
    axes[1].set_xlim(0, rate / 2000)

    frequency = np.linspace(0, rate / 2, 8193)
    for key, label, color in [('low_q15', 'Low-pass coefficients', '#2563eb'),
                              ('high_q15', 'High-pass coefficients', '#ea580c')]:
        coeff = np.asarray(metadata[key], dtype=float) / 32768
        response = np.exp(-2j * np.pi * frequency[:, None] * np.arange(coeff.size) / rate) @ coeff
        gain = 20 * np.log10(np.maximum(np.abs(response), 1e-6))
        axes[2].plot(frequency / 1000, gain, color=color, label=label)
    axes[2].axhline(-3, color='#64748b', linestyle='--', linewidth=0.9, label='−3 dB')
    axes[2].set(title='Ideal FIR response from the programmed Q15 coefficients',
                xlabel='Frequency (kHz)', ylabel='Gain (dB)', ylim=(-80, 5))
    axes[2].set_xlim(0, rate / 2000)
    for axis in axes:
        axis.grid(alpha=0.20)
        axis.legend(loc='lower left', fontsize=9)
    output = root / 'audio_comparison.png'
    fig.savefig(output, dpi=160)
    plt.close(fig)
    print(f'Saved {output}')


if __name__ == '__main__':
    main()
