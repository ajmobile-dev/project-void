#!/usr/bin/env python

import wave
import noisereduce
try:
    import sounddevice
except Exception as e: print(e)

import soundfile
from scipy.signal import lfilter, butter
from  _shell import *


new_voice_ids_directory:str="/python/voice_ids/new_voices"

def get_wav_audio_data(wav_path:str):
    return soundfile.read(wav_path, dtype='float32')


def play_wav_audio(wav_path:str):
    data, sr = soundfile.read(wav_path, dtype='float32')
    sounddevice.play(data,sr, blocking=True)
    return sounddevice.wait()


def get_wav_audio_data(wav_path:str):
    return soundfile.read(wav_path, dtype='float32')



def record_voice_id(duration: float = 5.0, save_as:str=None)->str:
    if save_as is not None: mkdir(str(Path(save_as).parent.resolve()))
    mkdir(new_voice_ids_directory)
    file_count:int=( len(listFiles(new_voice_ids_directory,"wav")) + 1 )
    save_as = f"{new_voice_ids_directory}/voice_{file_count}.wav" if save_as is None else save_as
    r_start=time.time()
    rm(save_as)
    record_16Khz_mono_wav(save_as=save_as,duration=duration)
    return save_as


def _butter_highpassv2(cutoff: float, fs: float, order: int = 4):
    """Generates coefficients for a stable, lower-order Butterworth high-pass filter."""
    nyq = 0.5 * fs
    normal_cutoff = cutoff / nyq
    b, a = butter(order, normal_cutoff, btype='high', analog=False)
    return b, a


def _apply_highpass_filterv2(data: numpy.ndarray, cutoff: float, fs: float) -> numpy.ndarray:
    """Applies a high-pass filter to strip out low-end rumble and DC offset."""
    b, a = _butter_highpassv2(cutoff, fs, order=4)
    return lfilter(b, a, data)



def record_16Khz_mono_wav(save_as: str, duration: float = 5.0) -> None:


    target_dir = os.path.dirname(os.path.abspath(save_as))
    mkdir(target_dir)


    try:
        # 3. Direct Hardware Capture
        total_samples = int(duration * 16_000)
        audio_data = sounddevice.rec(
            total_samples,
            samplerate=16_000,
            channels=1,
            dtype='int16',
            blocking=True
        )

        audio_flat = audio_data.flatten()

        # 4. Phase 1 Restoration: Stable Low-End Cut
        # Strips room pressure waves and mic hum below 80Hz before spectral analysis
        restored_audio = _apply_highpass_filterv2(audio_flat, cutoff=80.0, fs=16_000)

        # 5. Phase 2 Restoration: Non-Stationary Spectral Smoothing
        # - non_stationary=True adapts to moving background noise levels.
        # - prop_decrease=0.8 leaves a tiny, natural noise floor to prevent the "underwater" gating effect.
        # - n_fft=2048 increases frequency resolution for smoother vocal processing.
        cleaned_audio = noisereduce.reduce_noise(
            y=restored_audio,
            sr=16_000,
            prop_decrease=0.8,
            n_fft=2048,
            win_length=2048,
            hop_length=512
        )

        # 6. Peak Normalization & Quantization to 16-bit PCM
        max_val = numpy.max(numpy.abs(cleaned_audio))
        if max_val > 0:
            cleaned_audio = cleaned_audio / max_val

        audio_int16 = (cleaned_audio * 32767.0).astype(numpy.int16)
        raw_bytes = audio_int16.tobytes()

        # 7. Low-Overhead File Serialization
        with wave.open(save_as, 'wb') as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)  # 16-bit signed integer
            wav_file.setframerate(16_000)
            wav_file.writeframes(raw_bytes)

    except sounddevice.PortAudioError as e:
        raise RuntimeError(f"PortAudio communication failed: {e}") from e
    except Exception as e:
        raise RuntimeError(f"Audio processing workflow broken: {e}") from e
