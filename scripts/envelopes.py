"""Estimate normalized RMS, low band, speech-band energy and spectral onset per output frame."""
from pathlib import Path
import argparse, subprocess as sp, numpy as np
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('audio',type=Path)
parser.add_argument('output',type=Path)
parser.add_argument('--ffmpeg',default='ffmpeg')
parser.add_argument('--fps',type=int,default=60)
parser.add_argument('--frames',type=int,help='Exact number of video frames, to avoid audio sample rounding at cuts')
args=parser.parse_args()
WAV,OUT,FPS=args.audio,args.output,args.fps
if OUT.exists() or OUT.suffix!='.npy' or not 1<=FPS<=240:parser.error('Use a new .npy and 1..240 fps')
raw = sp.check_output(
    [args.ffmpeg, "-v", "error", "-i", str(WAV), "-ac", "1", "-ar", "48000", "-f", "f32le", "-"]
)
pcm = np.frombuffer(raw, dtype=np.float32)

SR = 48000
N_FRAMES = args.frames if args.frames is not None else (len(pcm)*FPS + SR//2)//SR
if N_FRAMES<1 or abs(N_FRAMES-len(pcm)*FPS/SR)>.51:parser.error('Unexpected frame count for mix length')
WIN = 2048               # FFT window for good bass resolution
freqs = np.fft.rfftfreq(WIN, 1.0 / SR)
han = np.hanning(WIN).astype(np.float32)

mask_bass = (freqs >= 40) & (freqs <= 180)
mask_vocal = (freqs >= 350) & (freqs <= 3200)

rms = np.zeros(N_FRAMES, dtype=np.float32)
bass = np.zeros(N_FRAMES, dtype=np.float32)
vocal = np.zeros(N_FRAMES, dtype=np.float32)
flux = np.zeros(N_FRAMES, dtype=np.float32)

prev_mag = None
for i in range(N_FRAMES):
    l,r = round(i*SR/FPS), round((i+1)*SR/FPS)
    c = (l+r)//2
    s0 = max(0, c - WIN // 2)
    s1 = s0 + WIN
    if s1 > len(pcm):
        seg = np.pad(pcm[s0:], (0, s1 - len(pcm)))
    else:
        seg = pcm[s0:s1]
    frame_seg = pcm[l:r]
    if frame_seg.size:
        rms[i] = float(np.sqrt(np.mean(frame_seg * frame_seg) + 1e-12))
    mag = np.abs(np.fft.rfft(seg * han)).astype(np.float32)
    bass[i] = float(np.mean(mag[mask_bass]))
    vocal[i] = float(np.mean(mag[mask_vocal]))
    if prev_mag is not None:
        diff = mag - prev_mag
        flux[i] = float(np.mean(np.maximum(diff, 0.0)))
    prev_mag = mag


def norm_smooth(x, attack=0.55, release=0.18, lo_p=5, hi_p=98):
    lo = float(np.percentile(x, lo_p))
    hi = float(np.percentile(x, hi_p)) + 1e-6
    y = np.clip((x - lo) / max(1e-6, hi - lo), 0.0, 1.0)
    out = np.zeros_like(y)
    cur = 0.0
    for i, v in enumerate(y):
        a = attack if v > cur else release
        cur = cur * (1.0 - a) + float(v) * a
        out[i] = cur
    return out


ch_rms = norm_smooth(rms, attack=0.45, release=0.22)
ch_bass = norm_smooth(bass, attack=0.60, release=0.20, lo_p=10, hi_p=97)
ch_vocal = norm_smooth(vocal, attack=0.45, release=0.20, lo_p=10, hi_p=98)

# Sharp onset impulse (fast attack, ~120ms exponential decay = ~0.87 per frame @60fps)
f_lo = float(np.percentile(flux, 55))
f_hi = float(np.percentile(flux, 99)) + 1e-6
flux_n = np.clip((flux - f_lo) / max(1e-6, f_hi - f_lo), 0.0, 1.0)
ch_onset = np.zeros(N_FRAMES, dtype=np.float32)
cur = 0.0
for i, v in enumerate(flux_n):
    if v > cur:
        cur = float(v)
    else:
        cur *= 0.87**(60/FPS)
    ch_onset[i] = cur

beats = np.stack([ch_rms, ch_bass, ch_vocal, ch_onset], axis=1)
np.save(str(OUT), beats)

# Print top beat peaks for quick sanity check
peaks = [i for i in range(2, N_FRAMES - 2) if ch_onset[i] > 0.72 and ch_onset[i] >= ch_onset[i-1] and ch_onset[i] >= ch_onset[i+1]]
print(f"Saved {OUT} shape={beats.shape}")
print(f"Means: rms={ch_rms.mean():.3f} bass={ch_bass.mean():.3f} vocal={ch_vocal.mean():.3f} onset={ch_onset.mean():.3f}")
print(f"Strong onset peaks ({len(peaks)}): " + ", ".join(f"{p/FPS:.2f}s" for p in peaks[:18]))
