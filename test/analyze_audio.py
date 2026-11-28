import glob
import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from scipy import signal
from scipy.io import wavfile
from pydub import AudioSegment

FS_CLOCK = 25_000_000
FS_AUDIO = 48_000
FS_INTERMEDIATE = 200_000
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_original():
    reference = os.path.join(BASE_DIR, 'audio_input.npy')
    if os.path.exists(reference):
        return np.load(reference).astype(np.float64) / 32768.0

    path = os.path.join(BASE_DIR, 'input_song.mp3')
    if not os.path.exists(path):
        return None

    audio = AudioSegment.from_file(path)
    audio = audio.set_channels(1).set_frame_rate(FS_AUDIO).set_sample_width(2)
    return np.frombuffer(audio.raw_data, dtype=np.int16).astype(np.float64) / 32768.0


def reconstruct_pcm(bits):
    assert bits.ndim == 1 and len(bits) > 0, 'Empty or invalid PDM capture'
    assert np.all((bits == 0) | (bits == 1)), 'PDM must contain only 0 and 1'
    pdm = bits.astype(np.float64) * 2.0 - 1.0
    intermediate = signal.resample_poly(pdm, 1, FS_CLOCK // FS_INTERMEDIATE,
                                        window=('kaiser', 8.6))
    sos = signal.butter(4, 20_000, btype='low', fs=FS_INTERMEDIATE, output='sos')
    filtered = signal.sosfilt(sos, intermediate)
    pcm = signal.resample_poly(filtered, 6, 25, window=('kaiser', 8.6))
    return np.clip(pcm, -1.0, 1.0)


def analyze():
    original = load_original()
    paths = sorted(glob.glob(os.path.join(BASE_DIR, 'pdm_*.npy')))
    if not paths:
        raise FileNotFoundError('No pdm_*.npy captures found')

    for pdm_path in paths:
        name = os.path.splitext(os.path.basename(pdm_path))[0][4:]
        wav_out = os.path.join(BASE_DIR, f'asic_{name}.wav')
        mp3_out = os.path.join(BASE_DIR, f'asic_{name}.mp3')
        png_out = os.path.join(BASE_DIR, f'fft_{name}.png')

        bits = np.load(pdm_path)
        pcm = reconstruct_pcm(bits)
        has_reference = os.path.exists(os.path.join(BASE_DIR, 'audio_input.npy'))
        if has_reference:
            pcm = pcm[:len(original)]
        assert len(pcm) >= 2, f'{name}: capture too short'

        pcm_i16 = np.clip(np.rint(pcm * 32768.0), -32768, 32767).astype(np.int16)
        wavfile.write(wav_out, FS_AUDIO, pcm_i16)
        AudioSegment.from_wav(wav_out).export(mp3_out, format='mp3', bitrate='192k')

        n = min(len(pcm), len(original)) if original is not None else len(pcm)
        assert n >= 2, f'{name}: comparison segment too short'
        nperseg = min(4096, n)
        f_out, psd_out = signal.welch(pcm[:n], fs=FS_AUDIO, nperseg=nperseg)

        fig, ax = plt.subplots(figsize=(10, 5))
        if original is not None:
            f_in, psd_in = signal.welch(original[:n], fs=FS_AUDIO, nperseg=nperseg)
            ax.semilogx(f_in[1:], 10 * np.log10(psd_in[1:] + 1e-12),
                        label=f'Original Input ({n / FS_AUDIO:.3f}s)', alpha=0.65)
        ax.semilogx(f_out[1:], 10 * np.log10(psd_out[1:] + 1e-12),
                    label=f'ASIC Output ({name})', linewidth=1.8)
        ax.set_title(f'Frequency-Domain Analysis — {name.upper()} Filter')
        ax.set_xlabel('Frequency (Hz)')
        ax.set_ylabel('Power Spectral Density (dB/Hz)')
        ax.set_xlim(20, FS_AUDIO / 2)
        ax.legend()
        ax.grid(True, which='both', linestyle='--', alpha=0.6)
        fig.tight_layout()
        fig.savefig(png_out, dpi=150)
        plt.close(fig)
        print(f'{name}: {len(bits)} PDM clocks -> {len(pcm)} PCM samples ({len(pcm) / FS_AUDIO:.3f}s)')


if __name__ == '__main__':
    analyze()
