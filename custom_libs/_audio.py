import threading
from fastapi import exception_handlers
from microphone import play_wav_audio
import io
import os
import subprocess
import sys
import threading
import time
import warnings
import wave
from io import BytesIO
from pathlib import Path

import colorama
import filetype
import noisereduce
import numpy
import scipy.ndimage
import scipy.signal
import soundfile
import soundfile as sf
import torch
import torchaudio
from fastapi import exception_handlers
from librosa.effects import pitch_shift
from pydub import AudioSegment
from scipy.io.wavfile import write
from scipy.signal import butter, lfilter
from torch import Tensor

from file_utils import *
from microphone import play_wav_audio

import soundcard
import sounddevice

# Cross-platform PulseAudio guard (Linux vs macOS CoreAudio)
try:
    if sys.platform.startswith("linux"):
        import pulsectl
    else:
        pulsectl = None
except (ImportError, OSError):
    pulsectl = None

# Cross-platform ALSA guard (Linux vs macOS CoreAudio)
try:
    if sys.platform.startswith("linux"):
        import alsaaudio
    else:
        alsaaudio = None
except (ImportError, OSError):
    alsaaudio = None

debug_enabled = False


def is_mic_muted() -> bool:
    if pulsectl is not None:
        with pulsectl.Pulse("mic-status-checker") as pulse:
            default_source_name = pulse.server_info().default_source_name
            source = pulse.get_source_by_name(default_source_name)
            return bool(source.mute)
    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(
                ["osascript", "-e", "input volume of (get volume settings)"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            return int(out) == 0
        except Exception:
            return False
    return False


def play_wav_bytes(wav_bytes: bytes):
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        channels = wf.getnchannels()
        sample_rate = wf.getframerate()
        sample_width = wf.getsampwidth()
        num_frames = wf.getnframes()
        raw_data = wf.readframes(num_frames)

    # Determine proper numpy dtype based on bit depth
    dtype_map = {1: numpy.int8, 2: numpy.int16, 4: numpy.int32}
    if sample_width not in dtype_map:
        raise ValueError(f"Unsupported sample width: {sample_width}")

    audio_data = numpy.frombuffer(raw_data, dtype=dtype_map[sample_width])

    # Reshape to (frames, channels) if stereo/multi-channel
    if channels > 1:
        audio_data = audio_data.reshape(-1, channels)

    # Normalize integer PCM data to float32 between -1.0 and 1.0 (required by SoundCard)
    max_val = float(2 ** (8 * sample_width - 1))
    audio_data = audio_data.astype(numpy.float32) / max_val

    # 3. Play audio through the default speaker
    default_speaker = soundcard.default_speaker()
    default_speaker.play(audio_data, samplerate=sample_rate)


def tensor_to_wav_bytes(audio_tensor: torch.Tensor, sample_rate: int) -> bytes:
    """
    Converts a PyTorch audio tensor to WAV bytes.
    Expects audio_tensor shape: (channels, time) or (1, time)
    """
    # Create an in-memory binary stream
    buffer = io.BytesIO()

    # Save the tensor to the buffer, specifying the format
    torchaudio.save(buffer, audio_tensor, sample_rate, format="wav")

    # Retrieve the raw bytes
    wav_bytes = buffer.getvalue()
    return wav_bytes


def enable_audio_debug():
    global debug_enabled
    debug_enabled = True


def disable_audio_debug():
    global debug_enabled
    debug_enabled = False


try:
    # get a list of all speakers:
    speakers = soundcard.all_speakers()
    default_speaker = soundcard.default_speaker()
except Exception as e:
    speakers = []
    default_speaker = {}
    sc = None
    sd = None
    print(e)


def generate_sinewav_audio():
    # Generate 2 seconds of a 440 Hz sine wave (A4 note)
    samplerate = 44100
    t = numpy.linspace(0, 2.0, int(samplerate * 2.0), endpoint=False)
    data = 0.3 * numpy.sin(2 * numpy.pi * 440 * t)
    # For stereo, shape the array to (N, 2)
    data_stereo = numpy.column_stack((data, data))
    return data_stereo


def record2wav_v1(save_as: str, duration: float = 5.0, sample_rate: int = 44100, channels: int = 1):
    try:
        rm(save_as)
        mkdir(parent(save_as))
        print("record2wav_v1 recording to " + save_as)
        write(save_as, sample_rate, record(duration=duration, channels=channels))
        return True
    except (RuntimeError, ValueError, TypeError, Exception) as e:
        raise e


def record2wav_v2(save_as: str, duration: float = 5.0, sample_rate: int = 44100, channels: int = 1):
    try:
        rm(save_as)
        mkdir(parent(save_as))
        print("record2wav_v2 recording to " + save_as)
        audio_data = torch.from_numpy(record(duration=duration, channels=channels))
        torchaudio.save(save_as, audio_data, sample_rate=sample_rate)
        return True
    except (RuntimeError, ValueError, TypeError, Exception) as e:
        raise e


def record(duration: float = 5.0, sample_rate: int = 44100, channels: int = 1):
    return sounddevice.rec(
        int(duration * sample_rate),
        samplerate=sample_rate,
        channels=channels,
        dtype="int16",
        blocking=True,
    )


def get_audio_format(path: str):
    kind = filetype.guess(path)
    if kind is None:
        raise ValueError("cannot determine file type")
    elif kind.mime.startswith("audio/"):
        return kind.extension.lower()
    else:
        error = f"{kind.mime} is not supported"
        raise Exception(error)


def clip_audio_file(path: str, output_audio_path: str, start_sec: float, duration: float) -> str:
    _format, _audio_data = getAudioSegment(path)
    start_ms: float = float(start_sec * 1000)
    end_ms: float = float(start_ms + (duration * 1000))
    clip = _audio_data[int(start_ms) : int(end_ms)]
    rm(output_audio_path)
    mkdir(Path(output_audio_path).parent.resolve())
    clip.export(output_audio_path, format=_format)
    return output_audio_path


def get_audio_file_clip(path: str, output_audio_path: str, start_sec: float, duration: float):
    _format, _audio = getAudioSegment(path)
    start_ms: float = float(start_sec * 1000)
    end_ms: float = float(start_ms + (duration * 1000))
    return _audio[int(start_ms) : int(end_ms)]


def getAudioSegment(path: str) -> tuple[str, AudioSegment]:
    fmt = get_audio_format(path)
    return (fmt, AudioSegment.from_file(file=path, format=fmt))


def get_wavfile_duration(path: str) -> float:
    # Open the WAV file
    with wave.open(path, "rb") as audio_file:
        frames = audio_file.getnframes()
        frame_rate = audio_file.getframerate()
        return frames / float(frame_rate)


def get_content_duration(path: str) -> float:
    # Open the WAV file
    with wave.open(path, "rb") as audio_file:
        frames = audio_file.getnframes()
        frame_rate = audio_file.getframerate()
        return frames / float(frame_rate)


def play_wavfile(path: str) -> int:
    target_path = Path(path).resolve()
    if not target_path.exists() or not target_path.is_file():
        return 1
    try:
        with soundfile.SoundFile(target_path) as wav_file:
            samplerate = wav_file.samplerate
            channels = wav_file.channels
            default_speaker = soundcard.default_speaker()
            with default_speaker.player(samplerate=samplerate, channels=channels) as player:
                block_size = 2048
                for block in wav_file.blocks(blocksize=block_size, dtype="float32"):
                    player.play(block)
        return 0
    except (RuntimeError, ValueError, TypeError):
        return 2


def _butter_highpassv2(cutoff: float, fs: float, order: int = 4):
    """Generates coefficients for a stable, lower-order Butterworth high-pass filter."""
    nyq = 0.5 * fs
    normal_cutoff = cutoff / nyq
    b, a = butter(order, normal_cutoff, btype="high", analog=False)
    return b, a


def _apply_highpass_filterv2(data: numpy.ndarray, cutoff: float, fs: float) -> numpy.ndarray:
    """Applies a high-pass filter to strip out low-end rumble and DC offset."""
    b, a = _butter_highpassv2(cutoff, fs, order=4)
    return lfilter(b, a, data)


def record_pcm_16khz_mono(save_as: str, duration: float = 5.0) -> None:
    """
    Records audio from the default microphone, applies high-pass filtering,
    performs smooth non-stationary spectral noise tracking, and saves a
    consistent 16-bit PCM WAV file.
    """
    if duration <= 0:
        raise ValueError(f"Duration must be greater than zero. Got: {duration}")

    target_dir = os.path.dirname(os.path.abspath(save_as))
    if target_dir and not os.path.exists(target_dir):
        raise ValueError(f"Target directory does not exist: {target_dir}")

    try:
        total_samples = int(duration * 16_000)
        audio_data = sounddevice.rec(
            total_samples,
            samplerate=16_000,
            channels=1,
            dtype="int16",
            blocking=True,
        )

        audio_flat = audio_data.flatten()
        restored_audio = _apply_highpass_filterv2(audio_flat, cutoff=80.0, fs=16_000)

        cleaned_audio = noisereduce.reduce_noise(
            y=restored_audio,
            sr=16_000,
            prop_decrease=0.8,
            n_fft=2048,
            win_length=2048,
            hop_length=512,
        )

        max_val = numpy.max(numpy.abs(cleaned_audio))
        if max_val > 0:
            cleaned_audio = cleaned_audio / max_val

        audio_int16 = (cleaned_audio * 32767.0).astype(numpy.int16)
        raw_bytes = audio_int16.tobytes()

        with wave.open(save_as, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(16_000)
            wav_file.writeframes(raw_bytes)

    except sounddevice.PortAudioError as e:
        raise RuntimeError(f"PortAudio communication failed: {e}") from e
    except Exception as e:
        raise RuntimeError(f"Audio processing workflow broken: {e}") from e


def _butter_highpass(cutoff: float, fs: float, order: int = 5):
    """Generates coefficients for a Butterworth high-pass filter."""
    nyq = 0.5 * fs
    normal_cutoff = cutoff / nyq
    b, a = butter(order, normal_cutoff, btype="high", analog=False)
    return b, a


def _apply_highpass_filter(data: numpy.ndarray, cutoff: float, fs: float) -> numpy.ndarray:
    """Applies a high-pass filter to remove low-end rumble and DC offset."""
    b, a = _butter_highpass(cutoff, fs, order=5)
    return lfilter(b, a, data)


def record_pcm_16_clean(
    save_as: str,
    duration: float = 5.0,
    sample_rate: int = 44100,
    channels: int = 1,
    noise_reduction_strength: float = 1.0,
) -> None:
    print("record_pcm_16_clean: start speaking")
    if duration <= 0:
        raise ValueError(f"Duration must be greater than zero. Got: {duration}")
    if not (0.0 <= noise_reduction_strength <= 1.0):
        raise ValueError("Noise reduction strength must be between 0.0 and 1.0")

    target_dir = os.path.dirname(os.path.abspath(save_as))
    if target_dir and not os.path.exists(target_dir):
        raise ValueError(f"Target directory does not exist: {target_dir}")

    try:
        total_samples = int(duration * sample_rate)
        audio_data = sounddevice.rec(
            total_samples,
            samplerate=sample_rate,
            channels=channels,
            dtype="int16",
            blocking=True,
        )

        audio_flat = audio_data.flatten()
        restored_audio = _apply_highpass_filter(audio_flat, cutoff=80.0, fs=sample_rate)

        cleaned_audio = noisereduce.reduce_noise(
            y=restored_audio,
            sr=sample_rate,
            prop_decrease=noise_reduction_strength,
            n_fft=1024,
            win_length=1024,
            hop_length=512,
        )

        max_val = numpy.max(numpy.abs(cleaned_audio))
        if max_val > 0:
            cleaned_audio = cleaned_audio / max_val

        audio_int16 = (cleaned_audio * 32767.0).astype(numpy.int16)
        raw_bytes = audio_int16.tobytes()
        print("record_pcm_16_clean: stop speaking")
        with wave.open(save_as, "wb") as wav_file:
            wav_file.setnchannels(channels)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(raw_bytes)

    except sounddevice.PortAudioError as e:
        raise RuntimeError(f"PortAudio communication failed: {e}") from e
    except Exception as e:
        raise RuntimeError(f"Audio processing workflow broken: {e}") from e


def record_pcm_16_v2(
    save_as: str, duration: float = 5.0, sample_rate: int = 44100, channels: int = 1
) -> None:
    if duration <= 0:
        raise ValueError(f"Duration must be greater than zero. Got: {duration}")

    target_dir = os.path.dirname(os.path.abspath(save_as))
    if target_dir and not os.path.exists(target_dir):
        raise ValueError(f"Target directory does not exist: {target_dir}")

    try:
        total_samples = int(duration * sample_rate)
        audio_data = sounddevice.rec(
            total_samples,
            samplerate=sample_rate,
            channels=channels,
            dtype="int16",
            blocking=True,
        )

        raw_bytes = audio_data.tobytes()

        with wave.open(save_as, "wb") as wav_file:
            wav_file.setnchannels(channels)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(raw_bytes)

    except sounddevice.PortAudioError as e:
        raise RuntimeError(f"PortAudio error. Details: {e}") from e
    except Exception as e:
        raise RuntimeError(f"Failed to write audio package cleanly to storage: {e}") from e


def record_pcm_16(
    save_as: str, duration: float = 5.0, samplerate: int = 44100, channels: int = 1
) -> None:
    num_samples = int(duration * samplerate)
    audio_data = sounddevice.rec(
        num_samples,
        samplerate=samplerate,
        channels=channels,
        dtype="int16",
        blocking=True,
    )
    write(save_as, samplerate, audio_data)


_saved_mac_input_vol: int = 80


def mute(mute_: bool = True, debug_enabled: bool = False) -> None:
    global _saved_mac_input_vol
    if alsaaudio is not None:
        try:
            mixer = alsaaudio.Mixer(control="Capture", cardindex=-1)
            mixer.setrec(0 if mute_ else 1)
            if debug_enabled:
                print(
                    f"default microphone {'muted' if mute_ else 'unmuted'} successfully via alsa."
                )
            return
        except Exception as e:
            print(f"alsa control error: {e}")
            raise e

    if pulsectl is not None:
        try:
            with pulsectl.Pulse("mic-muter") as pulse:
                default_source_name = pulse.server_info().default_source_name
                source = pulse.get_source_by_name(default_source_name)
                pulse.mute(source, mute_)
            return
        except Exception:
            pass

    if sys.platform == "darwin":
        try:
            if mute_:
                out = subprocess.check_output(
                    ["osascript", "-e", "input volume of (get volume settings)"],
                    text=True,
                    stderr=subprocess.DEVNULL,
                ).strip()
                cur_vol = int(out)
                if cur_vol > 0:
                    _saved_mac_input_vol = cur_vol
                subprocess.run(
                    ["osascript", "-e", "set volume input volume 0"],
                    check=False,
                    stderr=subprocess.DEVNULL,
                )
            else:
                subprocess.run(
                    ["osascript", "-e", f"set volume input volume {_saved_mac_input_vol}"],
                    check=False,
                    stderr=subprocess.DEVNULL,
                )
            if debug_enabled:
                print(
                    f"default microphone {'muted' if mute_ else 'unmuted'} successfully via macOS CoreAudio."
                )
        except Exception as e:
            if debug_enabled:
                print(f"macOS mic mute warning: {e}")


def get_default_speaker():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return soundcard.default_speaker()


def speak_data(data: numpy.ndarray, sample_rate, _post_play_wait_time: float = 1.5):
    mute(True)
    play_audio_soundcard(data, sample_rate, _post_play_wait_time)
    time.sleep(_post_play_wait_time)
    mute(False)


def play_audio_inference_data(
    data: tuple[Tensor | list, int, str], mute_: bool = True, print_response: bool = False
):
    if print_response:
        print(data[2])
    play_audio_soundcard(data[0], data[1], mute_)


def play_audio_soundcard_no_mute(data: numpy.ndarray, sample_rate):
    _speaker = get_default_speaker()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with _speaker.player(samplerate=sample_rate) as ap:
            ap.play(data)


def play_audio_soundcard_tensor(data: torch.Tensor, sample_rate, _mute: bool = True):
    play_audio_soundcard(data.numpy(), sample_rate, _mute)


def play_audio_soundcard(data: numpy.ndarray, sample_rate, _mute: bool = True):
    if _mute:
        mute(True)
    _speaker = get_default_speaker()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with _speaker.player(samplerate=sample_rate) as ap:
            ap.play(data)
    if _mute:
        mute(False)


def play_audio_sounddevice(_numpy_array, sample_rate):
    sounddevice.play(_numpy_array, sample_rate)
    sounddevice.wait()
    sounddevice.stop()


def echo_effect(signal, sample_rate=24000, delay_seconds=0.05, decay=0.5):
    """
    Applies an echo effect to a torch.Tensor, numpy.ndarray, or bytes (WAV or raw float32 PCM)
    and returns the echoed audio in the same format as the input `signal`.
    """
    return_type = "numpy"
    was_wav_container = False

    if isinstance(signal, torch.Tensor):
        return_type = "tensor"
        device = signal.device
        dtype = signal.dtype
        signal = signal.detach().cpu().numpy().flatten()
    elif isinstance(signal, (bytes, bytearray, memoryview)):
        return_type = "bytes"
        raw_bytes = bytes(signal)
        try:
            signal, parsed_sr = sf.read(BytesIO(raw_bytes), dtype="float32")
            sample_rate = parsed_sr
            was_wav_container = True
        except Exception:
            signal = numpy.frombuffer(raw_bytes, dtype=numpy.float32).copy()

    signal = numpy.asarray(signal, dtype=numpy.float32).flatten()

    delay_samples = int(delay_seconds * sample_rate)
    echoed_signal = numpy.zeros(len(signal) + delay_samples, dtype=numpy.float32)
    echoed_signal[: len(signal)] += signal
    echoed_signal[delay_samples:] += decay * signal

    max_val = numpy.max(numpy.abs(echoed_signal))
    if max_val > 1.0:
        echoed_signal /= max_val

    if return_type == "bytes":
        if was_wav_container:
            wav_buf = BytesIO()
            sf.write(wav_buf, echoed_signal, sample_rate, format="WAV", subtype="FLOAT")
            return wav_buf.getvalue()
        return echoed_signal.astype(numpy.float32).tobytes()

    if return_type == "tensor":
        return torch.from_numpy(echoed_signal).to(device=device, dtype=dtype)

    return echoed_signal


def add_echo(signal, sample_rate, delay_seconds=0.05, decay=0.5):
    if isinstance(signal, torch.Tensor):
        signal = signal.detach().numpy()
    delay_samples = int(delay_seconds * sample_rate)
    echoed_signal = numpy.zeros(len(signal) + delay_samples)
    echoed_signal[: len(signal)] += signal
    echoed_signal[delay_samples:] += decay * signal
    max_val = numpy.max(numpy.abs(echoed_signal))
    if max_val > 1.0:
        echoed_signal /= max_val
    return echoed_signal


def shift_pitch(_tensor, sample_rate: int = 44100, bins_per_octave=12, n_steps=0) -> numpy.ndarray:
    return pitch_shift(_tensor, sr=sample_rate, bins_per_octave=bins_per_octave, n_steps=n_steps)


def apply_jarvis_vocal_chain(audio: numpy.ndarray, sample_rate: int) -> numpy.ndarray:
    out_audio = numpy.array(audio, dtype=numpy.float32)
    if len(out_audio) == 0:
        return out_audio

    threshold = 0.3
    ratio = 3.0
    abs_audio = numpy.abs(out_audio)
    mask = abs_audio > threshold
    if numpy.any(mask):
        out_audio[mask] = numpy.sign(out_audio[mask]) * (
            threshold + (abs_audio[mask] - threshold) / ratio
        )

    def apply_comms_eq(data, low_f, high_f, fs):
        w_low = 2 * numpy.pi * low_f / fs
        w_high = 2 * numpy.pi * high_f / fs

        hp_data = numpy.zeros_like(data)
        rc_hp = 1.0 / w_low
        alpha_hp = rc_hp / (rc_hp + (1.0 / fs))
        for i in range(1, len(data)):
            hp_data[i] = alpha_hp * (hp_data[i - 1] + data[i] - data[i - 1])

        lp_data = numpy.zeros_like(hp_data)
        rc_lp = 1.0 / w_high
        alpha_lp = (1.0 / fs) / (rc_lp + (1.0 / fs))
        for i in range(1, len(hp_data)):
            lp_data[i] = lp_data[i - 1] + alpha_lp * (hp_data[i] - lp_data[i - 1])

        return lp_data

    out_audio = apply_comms_eq(out_audio, 150.0, 6000.0, sample_rate)

    lfo_rate = 0.5
    min_delay_ms = 0.8
    max_delay_ms = 2.5

    min_samples = int((min_delay_ms / 1000.0) * sample_rate)
    max_samples = int((max_delay_ms / 1000.0) * sample_rate)
    delay_range = max_samples - min_samples

    flanged_audio = numpy.copy(out_audio)
    for i in range(max_samples, len(out_audio)):
        lfo = 0.5 * (1.0 + numpy.sin(2 * numpy.pi * lfo_rate * i / sample_rate))
        current_delay = min_samples + (lfo * delay_range)

        delay_floor = int(numpy.floor(current_delay))
        delay_frac = current_delay - delay_floor

        idx_1 = i - delay_floor
        idx_2 = idx_1 - 1

        delayed_val = (1.0 - delay_frac) * out_audio[idx_1] + delay_frac * out_audio[idx_2]
        flanged_audio[i] = 0.75 * out_audio[i] + 0.25 * delayed_val

    out_audio = flanged_audio

    reflection_times_ms = [12.0, 23.0, 37.0, 41.0]
    reflection_gains = [0.25, 0.18, 0.12, 0.08]

    reverb_signal = numpy.zeros_like(out_audio)
    for t_ms, gain in zip(reflection_times_ms, reflection_gains):
        delay_samples = int((t_ms / 1000.0) * sample_rate)
        if delay_samples < len(out_audio):
            reverb_signal[delay_samples:] += out_audio[:-delay_samples] * gain

    out_audio = out_audio + 0.4 * reverb_signal

    max_val = numpy.max(numpy.abs(out_audio))
    if max_val > 0:
        out_audio = (out_audio / max_val) * 0.89

    return out_audio


def to_robotic_voice(audio: numpy.ndarray, sample_rate: int = 44100) -> numpy.ndarray:
    processed = audio.astype(numpy.float32).flatten()

    b_hp, a_hp = scipy.signal.butter(4, 150 / (sample_rate / 2), btype="high")
    processed = scipy.signal.filtfilt(b_hp, a_hp, processed)

    f_center = 3400.0 * 2
    bandwidth = 1000.0 * 2
    low_cut = (f_center - bandwidth / 2) / (sample_rate / 2)
    high_cut = (f_center + bandwidth / 2) / (sample_rate / 2)
    b_bp, a_bp = scipy.signal.butter(2, [low_cut, high_cut], btype="bandpass")
    high_mid_resonance = scipy.signal.filtfilt(b_bp, a_bp, processed)

    processed = processed + 0.8 * high_mid_resonance

    b_air, a_air = scipy.signal.butter(2, 8000 / (sample_rate / 2), btype="high")
    air_resonance = scipy.signal.filtfilt(b_air, a_air, processed)
    processed = processed + 0.4 * air_resonance

    n_fft = 1024
    hop_length = 256

    frequencies, times, stft_matrix = scipy.signal.stft(
        processed, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop_length
    )

    magnitude = numpy.abs(stft_matrix)
    phase = numpy.angle(stft_matrix)

    smoothed_magnitude = scipy.ndimage.gaussian_filter1d(magnitude, sigma=1.2, axis=1)
    magnitude = (0.5 * magnitude) + (0.5 * smoothed_magnitude)

    phase_diff = numpy.diff(phase, axis=1)
    phase_diff_smoothed = scipy.ndimage.gaussian_filter1d(phase_diff, sigma=1.0, axis=1)

    new_phase = numpy.zeros_like(phase)
    new_phase[:, 0] = phase[:, 0]
    for t in range(1, phase.shape[1]):
        new_phase[:, t] = new_phase[:, t - 1] + phase_diff_smoothed[:, t - 1]

    modified_stft = magnitude * numpy.exp(1j * new_phase)

    # Fixed typo: numpyerseg -> nperseg
    _, processed = scipy.signal.istft(
        modified_stft, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop_length
    )

    if len(processed) > len(audio):
        processed = processed[: len(audio)]
    elif len(processed) < len(audio):
        processed = numpy.pad(processed, (0, len(audio) - len(processed)))

    delay_samples_1 = int((11 / 1000.0) * sample_rate)
    delay_buffer_1 = numpy.zeros_like(processed)
    if len(processed) > delay_samples_1:
        delay_buffer_1[delay_samples_1:] = processed[:-delay_samples_1]

    delay_samples_2 = int((24 / 1000.0) * sample_rate)
    delay_buffer_2 = numpy.zeros_like(processed)
    if len(processed) > delay_samples_2:
        delay_buffer_2[delay_samples_2:] = processed[:-delay_samples_2]

    processed = (0.75 * processed) + (0.15 * delay_buffer_1) + (0.10 * delay_buffer_2)

    max_val = numpy.max(numpy.abs(processed))
    if max_val > 0:
        processed = processed / max_val

    return processed


def process_robotic_voice2(audio: numpy.ndarray, sample_rate: int = 44100) -> numpy.ndarray:
    processed = audio.astype(numpy.float32).flatten()

    b_hp, a_hp = scipy.signal.butter(6, 180 / (sample_rate / 2), btype="high")
    processed = scipy.signal.filtfilt(b_hp, a_hp, processed)

    f_center = 3200.0
    bandwidth = 800.0
    low_cut = (f_center - bandwidth / 2) / (sample_rate / 2)
    high_cut = (f_center + bandwidth / 2) / (sample_rate / 2)
    b_bp, a_bp = scipy.signal.butter(3, [low_cut, high_cut], btype="bandpass")
    high_mid_resonance = scipy.signal.filtfilt(b_bp, a_bp, processed)

    processed = processed + 1.2 * high_mid_resonance

    n_fft = 1024
    hop_length = 256

    frequencies, times, stft_matrix = scipy.signal.stft(
        processed, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop_length
    )

    magnitude = numpy.abs(stft_matrix)
    phase = numpy.angle(stft_matrix)

    smoothed_magnitude = scipy.ndimage.gaussian_filter1d(magnitude, sigma=2.0, axis=1)
    magnitude = (0.3 * magnitude) + (0.7 * smoothed_magnitude)

    phase_diff = numpy.diff(phase, axis=1)
    phase_diff_smoothed = scipy.ndimage.gaussian_filter1d(phase_diff, sigma=1.5, axis=1)

    new_phase = numpy.zeros_like(phase)
    new_phase[:, 0] = phase[:, 0]
    for t in range(1, phase.shape[1]):
        new_phase[:, t] = new_phase[:, t - 1] + phase_diff_smoothed[:, t - 1]

    modified_stft = magnitude * numpy.exp(1j * new_phase)

    _, processed = scipy.signal.istft(
        modified_stft, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop_length
    )

    if len(processed) > len(audio):
        processed = processed[: len(audio)]
    elif len(processed) < len(audio):
        processed = numpy.pad(processed, (0, len(audio) - len(processed)))

    delay_ms = 15
    delay_samples = int((delay_ms / 1000.0) * sample_rate)

    delayed_signal = numpy.zeros_like(processed)
    if len(processed) > delay_samples:
        delayed_signal[delay_samples:] = processed[:-delay_samples]

    processed = (0.7 * processed) + (0.3 * delayed_signal)

    max_val = numpy.max(numpy.abs(processed))
    if max_val > 0:
        processed = processed / max_val

    return processed


def process_robotic_voice(audio: numpy.ndarray, sample_rate: int = 44100) -> numpy.ndarray:
    processed = audio.astype(numpy.float32).flatten()

    b_hp, a_hp = scipy.signal.butter(4, 100 / (sample_rate / 2), btype="high")
    processed = scipy.signal.filtfilt(b_hp, a_hp, processed)

    f_center = 3500.0
    bandwidth = 1500.0
    low_cut = (f_center - bandwidth / 2) / (sample_rate / 2)
    high_cut = (f_center + bandwidth / 2) / (sample_rate / 2)
    b_bp, a_bp = scipy.signal.butter(2, [low_cut, high_cut], btype="bandpass")
    high_mid_resonance = scipy.signal.filtfilt(b_bp, a_bp, processed)

    processed = processed + 0.3 * high_mid_resonance

    n_fft = 2048
    hop_length = 512

    frequencies, times, stft_matrix = scipy.signal.stft(
        processed, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop_length
    )

    magnitude = numpy.abs(stft_matrix)
    phase = numpy.angle(stft_matrix)

    smoothed_magnitude = scipy.ndimage.gaussian_filter1d(magnitude, sigma=0.5, axis=1)
    magnitude = (0.85 * magnitude) + (0.15 * smoothed_magnitude)

    modified_stft = magnitude * numpy.exp(1j * phase)

    _, processed = scipy.signal.istft(
        modified_stft, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop_length
    )

    delay_ms = 12
    delay_samples = int((delay_ms / 1000.0) * sample_rate)

    delayed_signal = numpy.zeros_like(processed)
    if len(processed) > delay_samples:
        delayed_signal[delay_samples:] = processed[:-delay_samples]

    processed = (0.88 * processed) + (0.12 * delayed_signal)

    max_val = numpy.max(numpy.abs(processed))
    if max_val > 0:
        processed = processed / max_val

    return processed


def read_wav(wav_path: str):
    from RealtimeSTT.audio_recorder import AudioToTextRecorder

    if not os.path.exists(wav_path):
        raise FileNotFoundError(f"File not found: {wav_path}")

    with wave.open(wav_path, "rb") as wav_file:
        channels = wav_file.getnchannels()
        sample_rate = wav_file.getframerate()
        sample_width = wav_file.getsampwidth()

        if channels != 1 or sample_rate != 44100 or sample_width != 2:
            error_msg = (
                f"Invalid WAV layout format. Expected 1-channel, 44100Hz, 16-bit PCM. "
                f"Got: {channels} channels, {sample_rate}Hz, sample width: {sample_width} bytes."
            )
            print(error_msg)
            raise ValueError(error_msg)

        raw_frames = wav_file.readframes(wav_file.getnframes())

    recorder = None
    try:
        recorder = AudioToTextRecorder(
            post_speech_silence_duration=2,
            silero_sensitivity=0.4,
            input_device_index=None,
            model="large-v1",
            language="en",
            use_microphone=False,
            spinner=False,
            compute_type="float32",
            handle_buffer_overflow=False,
            allowed_latency_limit=2000,
            enable_realtime_transcription=True,
            on_realtime_transcription_update=lambda transcription: print(transcription),
        )

        print(f"Injecting {len(raw_frames)} raw bytes into RealtimeSTT buffer...")
        recorder.feed_audio(raw_frames, original_sample_rate=sample_rate)
        recorder.text(lambda t: print(t))

    except Exception as e:
        print("An unhandled exception occurred during speech transcription pipeline processing.")
        raise e

    finally:
        if recorder is not None:
            try:
                recorder.shutdown()
            except Exception as shutdown_err:
                print(f"Error occurred during component shutdown lifecycle: {shutdown_err}")


print(colorama.Style.BRIGHT + colorama.Fore.BLUE + f"imported {basename(__file__, True)}")