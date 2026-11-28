import glob, os
import numpy as np
import matplotlib.pyplot as plt
from scipy import signal
from scipy.io import wavfile
from pydub import AudioSegment

FS_CLOCK, FS_AUDIO = 25_000_000, 48_000
DECIMATION = int(FS_CLOCK / FS_AUDIO)
base_dir = os.path.dirname(os.path.abspath(__file__))
input_mp3_path = os.path.join(base_dir, "input_song.mp3")

orig_float = None
if os.path.exists(input_mp3_path):
    orig = AudioSegment.from_file(input_mp3_path).set_channels(1).set_frame_rate(FS_AUDIO).set_sample_width(2)[:4000]
    orig_float = np.frombuffer(orig.raw_data, dtype=np.int16).astype(np.float64) / 32768.0

sos = signal.butter(4, 20_000, btype="low", fs=FS_CLOCK, output="sos")

for pdm_path in sorted(glob.glob(os.path.join(base_dir, "pdm_*.npy"))):
    name = os.path.splitext(os.path.basename(pdm_path))[0].replace("pdm_", "")
    wav_out = os.path.join(base_dir, f"asic_{name}.wav")
    mp3_out = os.path.join(base_dir, f"asic_{name}.mp3")
    png_out = os.path.join(base_dir, f"fft_{name}.png")

    pdm_sig = np.load(pdm_path).astype(np.float64) * 2.0 - 1.0
    pcm_float = np.clip(signal.sosfilt(sos, pdm_sig)[::DECIMATION], -1.0, 1.0)
    wavfile.write(wav_out, FS_AUDIO, (pcm_float * 32767).astype(np.int16))
    AudioSegment.from_wav(wav_out).export(mp3_out, format="mp3", bitrate="192k")

    nperseg = min(4096, len(pcm_float))
    f_out, psd_out = signal.welch(pcm_float, fs=FS_AUDIO, nperseg=nperseg)
    plt.figure(figsize=(10, 5))
    if orig_float is not None and len(orig_float) >= nperseg:
        f_in, psd_in = signal.welch(orig_float[:len(pcm_float)], fs=FS_AUDIO, nperseg=nperseg)
        plt.semilogx(f_in, 10 * np.log10(psd_in + 1e-12), label="Original Input (4s)", alpha=0.65)
    plt.semilogx(f_out, 10 * np.log10(psd_out + 1e-12), label=f"ASIC Output ({name})", linewidth=1.8)
    plt.title(f"Frequency-Domain Analysis — {name.upper()} Filter")
    plt.xlabel("Frequency (Hz)")
    plt.ylabel("Power Spectral Density (dB/Hz)")
    plt.xlim([20, FS_AUDIO / 2])
    plt.legend()
    plt.grid(True, which="both", linestyle="--", alpha=0.6)
    plt.tight_layout()
    plt.savefig(png_out, dpi=150)
    plt.close()
