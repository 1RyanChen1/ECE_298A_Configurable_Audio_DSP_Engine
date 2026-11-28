import os
import numpy as np
import matplotlib.pyplot as plt
from scipy import signal
from scipy.io import wavfile
from pydub import AudioSegment

FS_CLOCK = 25_000_000   # 25 MHz ASIC clock (40 ns period)
FS_AUDIO = 48_000       # 48 kHz target audio sample rate
DECIMATION = int(FS_CLOCK / FS_AUDIO)  # 520x downsampling

base_dir = os.path.dirname(os.path.abspath(__file__))
pdm_path = os.path.join(base_dir, "pdm_capture.npy")
input_mp3_path = os.path.join(base_dir, "input_song.mp3")
out_wav_path = os.path.join(base_dir, "asic_output.wav")
out_mp3_path = os.path.join(base_dir, "asic_output.mp3")
out_png_path = os.path.join(base_dir, "frequency_response.png")

# 1. Load captured 1-bit PDM stream and convert {0, 1} -> {-1.0, +1.0}
bits = np.load(pdm_path)
pdm_signal = bits.astype(np.float64) * 2.0 - 1.0

# 2. Low-pass filter (20 kHz cutoff) & decimate to demodulate sigma-delta to PCM
sos = signal.butter(4, 20_000, btype="low", fs=FS_CLOCK, output="sos")
filtered = signal.sosfilt(sos, pdm_signal)
pcm_float = np.clip(filtered[::DECIMATION], -1.0, 1.0)
pcm_int16 = (pcm_float * 32767).astype(np.int16)

# 3. Export WAV and MP3
wavfile.write(out_wav_path, FS_AUDIO, pcm_int16)
AudioSegment.from_wav(out_wav_path).export(out_mp3_path, format="mp3", bitrate="192k")
print(f"Exported {out_wav_path} and {out_mp3_path}")

# 4. Frequency-domain analysis (Input vs. ASIC Output)
nperseg = min(2048, len(pcm_float))
freqs_out, psd_out = signal.welch(pcm_float, fs=FS_AUDIO, nperseg=nperseg)

plt.figure(figsize=(10, 5))

if os.path.exists(input_mp3_path):
    orig = AudioSegment.from_file(input_mp3_path).set_channels(1).set_frame_rate(FS_AUDIO).set_sample_width(2)
    orig = orig[:int(len(pcm_float) / FS_AUDIO * 1000)]
    orig_float = np.frombuffer(orig.raw_data, dtype=np.int16).astype(np.float64) / 32768.0
    if len(orig_float) >= nperseg:
        freqs_in, psd_in = signal.welch(orig_float, fs=FS_AUDIO, nperseg=nperseg)
        plt.semilogx(freqs_in, 10 * np.log10(psd_in + 1e-12), label="Original Input MP3", alpha=0.75)

plt.semilogx(freqs_out, 10 * np.log10(psd_out + 1e-12), label="ASIC Filtered Output", linewidth=1.8)
plt.title("FIR Filter Frequency-Domain Analysis (Input vs. ASIC PDM Output)")
plt.xlabel("Frequency (Hz)")
plt.ylabel("Power Spectral Density (dB/Hz)")
plt.xlim([20, FS_AUDIO / 2])
plt.legend()
plt.grid(True, which="both", linestyle="--", alpha=0.6)
plt.tight_layout()
plt.savefig(out_png_path, dpi=150)
print(f"Saved FFT plot to {out_png_path}")
