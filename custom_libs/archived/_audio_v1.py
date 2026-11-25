import threading
import time

from fastapi import exception_handlers

try:
    import soundcard
    import sounddevice
except Exception as e:
    sc = None
    sd = None
    print(e)

import pulsectl
import soundfile
import numpy
import warnings
import wave
import filetype
import noisereduce
import torchaudio
import torch
import io
from torch import Tensor
import scipy.signal
import scipy.ndimage
from librosa.effects import pitch_shift
from file_utils import *
from pathlib import Path
from pydub import AudioSegment
from scipy.signal import butter, lfilter
from scipy.io.wavfile import write
import colorama
from microphone import play_wav_audio

debug_enabled = False



def is_mic_muted() -> bool:
    with pulsectl.Pulse("mic-status-checker") as pulse:
        default_source_name = pulse.server_info().default_source_name
        source = pulse.get_source_by_name(default_source_name)
        return bool(source.mute)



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
    #mics = soundcard.all_microphones()
    #default_mic = soundcard.default_microphone()
    #data = default_mic.record(samplerate=48000, numframes=48000)
    #print(type(data))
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

def record2wav_v1(save_as:str, duration: float = 5.0, sample_rate: int = 44100, channels: int = 1):
    try:
        rm(save_as)
        mkdir(parent(save_as))
        print("record2wav_v1 recording to " + save_as)
        write(save_as, sample_rate, record(duration=duration, channels=channels))
        return True
    except (RuntimeError, ValueError, TypeError, Exception) as e: raise e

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
        dtype='int16',
        blocking=True
    )


def get_audio_format(path:str):
    kind = filetype.guess(path)
    if kind is None: raise "cannot determine file type"
    elif kind.mime.startswith('audio/'):
        return kind.extension.lower()
    else:
        error = f"{kind.mime} is not supported"
        raise Exception(error)




def clip_audio_file(path:str,output_audio_path:str,start_sec:float,duration:float)-> str:
    _format, _audio_data = getAudioSegment(path)
    start_ms: float = float(start_sec * 1000)
    end_ms: float = float(start_ms + (duration * 1000))
    clip = _audio_data[int(start_ms):  int(end_ms)]
    rm(output_audio_path)
    mkdir(Path(output_audio_path).parent.resolve())
    clip.export(output_audio_path, format=_format)
    return output_audio_path


def get_audio_file_clip(path:str,output_audio_path:str,start_sec:float,duration:float):
    _format, _audio = getAudioSegment(path)
    start_ms: float = float(start_sec * 1000)
    end_ms: float = float(start_ms + (duration * 1000))
    return _audio[int(start_ms):  int(end_ms)]


def getAudioSegment(path: str)-> tuple[str,AudioSegment]:
    return (get_audio_format(path),AudioSegment.from_file(file=path, format=get_audio_format(path)))


def get_wavfile_duration(path:str) -> float:
    # Open the WAV file
    with wave.open(path, "rb") as audio_file:
        # Get total number of frames
        frames = audio_file.getnframes()
        # Get the frame rate (sampling rate)
        frame_rate = audio_file.getframerate()
        return frames / float(frame_rate)

def get_content_duration(path:str) -> float:
    # Open the WAV file
    with wave.open(path, "rb") as audio_file:
        # Get total number of frames
        frames = audio_file.getnframes()
        # Get the frame rate (sampling rate)
        frame_rate = audio_file.getframerate()
        return frames / float(frame_rate)

def play_wavfile(path: str) -> int:
    target_path = Path(path).resolve()
    if not target_path.exists() or not target_path.is_file():
        # Using a logging framework here is recommended for production
        return 1
    try:
        # 2. Open the audio file using soundfile
        with soundfile.SoundFile(target_path) as wav_file:
            samplerate = wav_file.samplerate
            channels = wav_file.channels
            # 3. Get the default system speaker context
            default_speaker = soundcard.default_speaker()
            # 4. Initialize the playback stream matching file specifications
            with default_speaker.player(samplerate=samplerate, channels=channels) as player:
                # Use a standard buffer block size (e.g., 2048 frames) to optimize CPU/IO balance
                block_size = 2048
                # Stream blocks to the speaker device until EOF
                for block in wav_file.blocks(blocksize=block_size, dtype='float32'):
                    player.play(block)
        return 0
    except (RuntimeError, ValueError, TypeError):
        # Gracefully handle soundcard device failures, driver disconnects,
        # or corrupted audio file encodings.
        return 2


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


def record_pcm_16khz_mono(save_as: str, duration: float = 5.0) -> None:
    """
    Records audio from the default microphone, applies high-pass filtering,
    performs smooth non-stationary spectral noise tracking, and saves a
    consistent 16-bit PCM WAV file.

    Args:
        duration (float): Recording duration in seconds. Must be > 0.
        save_as (str): Target file path ending in .wav.
    """
    # 1. Validation Layer
    if duration <= 0:
        raise ValueError(f"Duration must be greater than zero. Got: {duration}")

    target_dir = os.path.dirname(os.path.abspath(save_as))
    if target_dir and not os.path.exists(target_dir):
        raise ValueError(f"Target directory does not exist: {target_dir}")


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




def _butter_highpass(cutoff: float, fs: float, order: int = 5):
    """Generates coefficients for a Butterworth high-pass filter."""
    nyq = 0.5 * fs
    normal_cutoff = cutoff / nyq
    b, a = butter(order, normal_cutoff, btype='high', analog=False)
    return b, a


def _apply_highpass_filter(data: numpy.ndarray, cutoff: float, fs: float) -> numpy.ndarray:
    """Applies a high-pass filter to remove low-end rumble and DC offset."""
    b, a = _butter_highpass(cutoff, fs, order=5)
    return lfilter(b, a, data)




def record_pcm_16_clean(save_as: str, duration: float = 5.0,sample_rate: int = 44100, channels: int = 1, noise_reduction_strength: float = 1.0) -> None:
    print("record_pcm_16_clean: start speaking")
    """
    Records audio from the default microphone, applies high-pass filtering,
    performs spectral noise reduction, and saves a polished 16-bit PCM WAV file.

    Args:
        duration (float): Recording duration in seconds. Must be > 0.
        save_as (str): Target file path ending in .wav.
        noise_reduction_strength (float): Subtraction coefficient (0.0 to 1.0).

    Raises:
        ValueError: If parameters or paths are invalid.
        RuntimeError: If hardware streaming or processing fails.
    """
    # 1. Validation Layer
    if duration <= 0:
        raise ValueError(f"Duration must be greater than zero. Got: {duration}")
    if not (0.0 <= noise_reduction_strength <= 1.0):
        raise ValueError("Noise reduction strength must be between 0.0 and 1.0")

    target_dir = os.path.dirname(os.path.abspath(save_as))
    if target_dir and not os.path.exists(target_dir):
        raise ValueError(f"Target directory does not exist: {target_dir}")


    try:
        # 3. Direct Hardware Capture
        total_samples = int(duration * sample_rate)
        # Note: We capture in float32 here because DSP algorithms (filters/STFT)
        # require decimal precision to avoid massive accumulation of rounding errors.
        audio_data = sounddevice.rec(
            total_samples,
            samplerate=sample_rate,
            channels=channels,
            dtype='int16',
            blocking=True
        )

        # Flatten array to 1D for structural processing
        audio_flat = audio_data.flatten()

        # 4. Phase 1 Restoration: DC Offset & Rumble Removal
        # Cuts out inaudible low-end sub-80Hz room rumble and microphone power hum
        restored_audio = _apply_highpass_filter(audio_flat, cutoff=80.0, fs=sample_rate)

        # 5. Phase 2 Restoration: Spectral Noise Subtraction
        # Uses stationary noise profiling over the captured data to cleanly mask steady noise
        cleaned_audio = noisereduce.reduce_noise(
            y=restored_audio,
            sr=sample_rate,
            prop_decrease=noise_reduction_strength,
            n_fft=1024,  # Frequency resolution balance
            win_length=1024,
            hop_length=512  # Smooth time-domain overlap
        )

        # 6. Safe Normalization & Quantization to 16-bit PCM
        # Peak normalization guards against digital clipping during matrix math
        max_val = numpy.max(numpy.abs(cleaned_audio))
        if max_val > 0:
            cleaned_audio = cleaned_audio / max_val

        audio_int16 = (cleaned_audio * 32767.0).astype(numpy.int16)
        raw_bytes = audio_int16.tobytes()
        print("record_pcm_16_clean: stop speaking")
        # 7. Low-Overhead File Serialization
        with wave.open(save_as, 'wb') as wav_file:
            wav_file.setnchannels(channels)
            wav_file.setsampwidth(2)  # 16-bit signed integer
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(raw_bytes)

    except sounddevice.PortAudioError as e:
        raise RuntimeError(f"PortAudio communication failed: {e}") from e
    except Exception as e:
        raise RuntimeError(f"Audio processing workflow broken: {e}") from e


def record_pcm_16_v2(save_as: str, duration: float = 5.0,sample_rate: int = 44100, channels: int = 1) -> None:
    """
    Records audio directly as 16-bit signed PCM from the default microphone
    and writes it to a WAV file. Optimized for Python 3.12 on Fedora 44.

    Args:
        duration (float): Recording duration in seconds. Must be > 0.
        save_as (str): Target file path ending in .wav.

    Raises:
        ValueError: If parameters or paths are invalid.
        RuntimeError: If device communication or file writing fails.
    """
    # 1. Proactive Sanity Checks
    if duration <= 0:
        raise ValueError(f"Duration must be greater than zero. Got: {duration}")

    target_dir = os.path.dirname(os.path.abspath(save_as))
    if target_dir and not os.path.exists(target_dir):
        raise ValueError(f"Target directory does not exist: {target_dir}")

    # 2. Audio Configuration

    try:
        # 3. Direct int16 Hardware/Subsystem Capture
        # Allocates a contiguous NumPy array with int16 structures natively.
        total_samples = int(duration * sample_rate)
        audio_data = sounddevice.rec(
            total_samples,
            samplerate=sample_rate,
            channels=channels,
            dtype='int16',
            blocking=True
        )

        # 4. Low-Overhead Direct File Write using native wave module
        # sounddevice returns a 2D array (samples, channels).
        # we convert it to raw continuous bytes for the wave layout.
        raw_bytes = audio_data.tobytes()

        with wave.open(save_as, 'wb') as wav_file:
            wav_file.setnchannels(channels)
            wav_file.setsampwidth(2)  # 2 bytes = 16 bits
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(raw_bytes)

    except sounddevice.PortAudioError as e:
        raise RuntimeError(
            f"PortAudio error on Fedora backend. Verify your pipewire-alsa layer "
            f"and default source configurations. Details: {e}"
        ) from e
    except Exception as e:
        raise RuntimeError(f"Failed to write audio package cleanly to storage: {e}") from e


def record_pcm_16(save_as: str, duration: float = 5.0,samplerate: int = 44100, channels: int = 1) -> None:
    """
    Captures audio from the default microphone and saves it as a 16-bit PCM WAV file.
    Parameters:
    - duration: Length of recording in seconds.
    - save_as: Output file path for the WAV file.
    - samplerate: Sampling frequency in Hz (default 44100).
    - channels: Number of audio channels (1 for mono, 2 for stereo).
    """

    num_samples = int(duration * samplerate)

    # Record audio into a NumPy array using 16-bit signed integers (-32768 to 32767)
    audio_data = sounddevice.rec(
        num_samples,
        samplerate=samplerate,
        channels=channels,
        dtype='int16',
        blocking=True
    )

    # Write the signed 16-bit PCM array directly to a standard compliant WAV file
    write(save_as, samplerate, audio_data)


def mute(mute_:bool=True,debug_enabled:bool=False) -> None:
    try:
        import alsaaudio
        # Open the default capture mixer ('Capture' usually routes to default mic)
        mixer = alsaaudio.Mixer(control='Capture', cardindex=-1)
        # Set the record/capture mute switch to 0 (Muted)
        # some hardware treats this as a toggle or uses setrec()
        mixer.setrec(0 if mute_ else 1)
        if debug_enabled: print(f"default microphone {"muted" if mute_ else "unmuted"} successfully via alsa.")
    except alsaaudio.ALSAAudioError as e:
        print(f"alsa control error: {e}")
        print("note: try changing control='capture' to control='master' or check audio permissions.")
        raise e




def get_default_speaker():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return soundcard.default_speaker()

def speak_data(data:numpy.ndarray, sample_rate, _post_play_wait_time:float=1.5):
    mute(True)
    play_audio_soundcard(data, sample_rate, _post_play_wait_time)
    time.sleep(_post_play_wait_time)
    mute(False)

#print_response
def play_audio_inference_data(data:tuple[Tensor|list,int,str],mute_:bool=True,print_response:bool=False):
    if print_response: print(data[2])
    play_audio_soundcard(data[0], data[1],mute_)



def play_audio_soundcard_no_mute(data:numpy.ndarray, sample_rate):
    _speaker = get_default_speaker()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with _speaker.player(samplerate=sample_rate) as ap:
            ap.play(data)

def play_audio_soundcard_tensor(data:torch.Tensor, sample_rate, _mute:bool=True):
    play_audio_soundcard(data.numpy(), sample_rate, _mute)


def play_audio_soundcard(data:numpy.ndarray, sample_rate, _mute:bool=True):
    if _mute: mute(True)
    _speaker = get_default_speaker()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with _speaker.player(samplerate=sample_rate) as ap:
            ap.play(data)
    if _mute: mute(False)
        #_speaker.play(data/numpy.max(numpy.abs(data)), samplerate=sample_rate)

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
            # 1. Check if `signal` is a formatted WAV container
            signal, parsed_sr = sf.read(BytesIO(raw_bytes), dtype="float32")
            sample_rate = parsed_sr
            was_wav_container = True
        except Exception:
            # 2. Fallback: treat as raw float32 PCM bytes
            signal = numpy.frombuffer(raw_bytes, dtype=numpy.float32).copy()

    signal = numpy.asarray(signal, dtype=numpy.float32).flatten()

    delay_samples = int(delay_seconds * sample_rate)
    echoed_signal = numpy.zeros(len(signal) + delay_samples, dtype=numpy.float32)
    echoed_signal[:len(signal)] += signal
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
    echoed_signal[:len(signal)] += signal
    echoed_signal[delay_samples:] += decay * signal
    max_val = numpy.max(numpy.abs(echoed_signal))
    if max_val > 1.0: echoed_signal /= max_val
    return echoed_signal

def shift_pitch(_tensor,sample_rate: int = 44100, bins_per_octave=12, n_steps=0)->numpy.ndarray:
    return  pitch_shift(_tensor, sr=sample_rate, bins_per_octave=bins_per_octave, n_steps=n_steps)

def apply_jarvis_vocal_chain(audio: numpy.ndarray, sample_rate: int) -> numpy.ndarray:
    """
    Applies professional-grade digital signal processing (DSP) to mimic the
    JARVIS AI vocal effect from the Marvel Cinematic Universe.

    Effects Chain:
    1. Subtle Compression (dynamic evening for an authoritative tone)
    2. Bandpass EQ Filtering (150Hz - 6000Hz futuristic speaker response)
    3. Flanger / Subtle Phase Modulation (metallic internal processor 'twang')
    4. Room Reverb / Early Reflections (adds physical suit/lab depth)

    Parameters:
    -----------
    audio : numpy.ndarray
        A 1D numpy float array normalized between -1.0 and 1.0.
    sample_rate : int
        The sampling rate of the audio file (e.g., 44100, 48000).

    Returns:
    --------
    numpy.ndarray
        The processed JARVIS-style vocal track.
    """
    # Ensure float inumpyut format and duplicate array memory
    out_audio = numpy.array(audio, dtype=numpy.float32)
    if len(out_audio) == 0:
        return out_audio

    # -----------------------------------------------------------------
    # STEP 1: SUBTLE COMPRESSION
    # -----------------------------------------------------------------
    # Evening the dynamics keeps the speech smooth, measured, and calm.
    # We use a soft-knee emulation threshold at 0.3 with a 3.0 ratio.
    threshold = 0.3
    ratio = 3.0
    abs_audio = numpy.abs(out_audio)
    mask = abs_audio > threshold
    if numpy.any(mask):
        out_audio[mask] = numpy.sign(out_audio[mask]) * (threshold + (abs_audio[mask] - threshold) / ratio)

    # -----------------------------------------------------------------
    # STEP 2: EQ AND FILTERING (Cascaded IIR Filter)
    # -----------------------------------------------------------------
    # High-pass cut (150Hz) trims bass mud, low-pass cut (6kHz) removes sibilance.
    # This emulates a highly advanced comms receiver system.
    def apply_comms_eq(data, low_f, high_f, fs):
        w_low = 2 * numpy.pi * low_f / fs
        w_high = 2 * numpy.pi * high_f / fs

        # High Pass Filter Stage
        hp_data = numpy.zeros_like(data)
        rc_hp = 1.0 / w_low
        alpha_hp = rc_hp / (rc_hp + (1.0 / fs))
        for i in range(1, len(data)):
            hp_data[i] = alpha_hp * (hp_data[i - 1] + data[i] - data[i - 1])

        # Low Pass Filter Stage
        lp_data = numpy.zeros_like(hp_data)
        rc_lp = 1.0 / w_high
        alpha_lp = (1.0 / fs) / (rc_lp + (1.0 / fs))
        for i in range(1, len(hp_data)):
            lp_data[i] = lp_data[i - 1] + alpha_lp * (hp_data[i] - lp_data[i - 1])

        return lp_data

    out_audio = apply_comms_eq(out_audio, 150.0, 6000.0, sample_rate)

    # -----------------------------------------------------------------
    # STEP 3: FLANGER / PHASE MODULATION
    # -----------------------------------------------------------------
    # A slow LFO sweeps between 0.8ms and 2.5ms to introduce micro-delay
    # comb filtering. This gives vocal transients an internal processor twang.
    lfo_rate = 0.5  # 0.5 cycles per second
    min_delay_ms = 0.8
    max_delay_ms = 2.5

    min_samples = int((min_delay_ms / 1000.0) * sample_rate)
    max_samples = int((max_delay_ms / 1000.0) * sample_rate)
    delay_range = max_samples - min_samples

    flanged_audio = numpy.copy(out_audio)
    for i in range(max_samples, len(out_audio)):
        # Low-frequency oscillator wave
        lfo = 0.5 * (1.0 + numpy.sin(2 * numpy.pi * lfo_rate * i / sample_rate))
        current_delay = min_samples + (lfo * delay_range)

        # Linear fractional delay interpolation
        delay_floor = int(numpy.floor(current_delay))
        delay_frac = current_delay - delay_floor

        idx_1 = i - delay_floor
        idx_2 = idx_1 - 1

        delayed_val = (1.0 - delay_frac) * out_audio[idx_1] + delay_frac * out_audio[idx_2]
        # Mix 75% original clean voice with 25% swept phase signal
        flanged_audio[i] = 0.75 * out_audio[i] + 0.25 * delayed_val

    out_audio = flanged_audio

    # -----------------------------------------------------------------
    # STEP 4: ROOM REVERB / EARLY AMBIENCE
    # -----------------------------------------------------------------
    # A sparse, multi-tap delay array simulates early physical reflections
    # inside a metallic room or an Iron Man helmet.
    reflection_times_ms = [12.0, 23.0, 37.0, 41.0]
    reflection_gains = [0.25, 0.18, 0.12, 0.08]

    reverb_signal = numpy.zeros_like(out_audio)
    for t_ms, gain in zip(reflection_times_ms, reflection_gains):
        delay_samples = int((t_ms / 1000.0) * sample_rate)
        if delay_samples < len(out_audio):
            reverb_signal[delay_samples:] += out_audio[:-delay_samples] * gain

    # Blend spatial reflections with the dry track (40% wet blend)
    out_audio = out_audio + 0.4 * reverb_signal

    # Peak normalization to prevent digital clipping (-1dB headroom ceiling)
    max_val = numpy.max(numpy.abs(out_audio))
    if max_val > 0:
        out_audio = (out_audio / max_val) * 0.89

    return out_audio



def to_robotic_voice(audio: numpy.ndarray, sample_rate: int = 44100) -> numpy.ndarray:
    """
    Processes speech audio to resemble the iconic J.A.R.V.I.S. AI signature.
    Combines an ultra-clean high-pass clarity filter, crisp high-mid presence,
    microscopic phase stabilization to iron out human vocal wavers, and a tight
    dual-tap digital micro-delay (chorus/doubling sheen) that emulates advanced
    holographic audio transmission hardware.

    Parameters:
    audio (numpy.ndarray): 1D float array of audio samples normalized between -1.0 and 1.0.
    sample_rate (int): The sampling rate of the input audio.

    Returns:
    numpy.ndarray: The polished J.A.R.V.I.S.-style digital AI voice output.
    """
    # Ensure float32 format and 1D array
    processed = audio.astype(numpy.float32).flatten()

    # --- 1. J.A.R.V.I.S. Signature EQ (Hi-Fi Clarity & High-Mid Presence) ---
    # Strip low-end mud and room resonance (cutoff at 150 Hz for an ultra-clean floor)
    b_hp, a_hp = scipy.signal.butter(4, 150 / (sample_rate / 2), btype='high')
    processed = scipy.signal.filtfilt(b_hp, a_hp, processed)

    # Sharp parametric peak at 3.4 kHz to inject crisp articulation and telemetric sheen
    f_center = 3400.0 * 2
    bandwidth = 1000.0 * 2
    low_cut = (f_center - bandwidth / 2) / (sample_rate / 2)
    high_cut = (f_center + bandwidth / 2) / (sample_rate / 2)
    b_bp, a_bp = scipy.signal.butter(2, [low_cut, high_cut], btype='bandpass')
    high_mid_resonance = scipy.signal.filtfilt(b_bp, a_bp, processed)

    # Apply high-mid excitation blend
    processed = processed + 0.8 * high_mid_resonance

    # Air band shelf filter (boost frequencies above 8 kHz for a smooth premium gloss)
    b_air, a_air = scipy.signal.butter(2, 8000 / (sample_rate / 2), btype='high')
    air_resonance = scipy.signal.filtfilt(b_air, a_air, processed)
    processed = processed + 0.4 * air_resonance

    # --- 2. Microscopic Pitch & Time Regularization (Mathematically Exact Delivery) ---
    # Phase Vocoder frame processing to anchor vocal pitch micro-wavers into a stable grid
    n_fft = 1024
    hop_length = 256

    frequencies, times, stft_matrix = scipy.signal.stft(
        processed, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop_length
    )

    magnitude = numpy.abs(stft_matrix)
    phase = numpy.angle(stft_matrix)

    # Smooth frequency magnitudes across time frames to create a highly measured cadence
    smoothed_magnitude = scipy.ndimage.gaussian_filter1d(magnitude, sigma=1.2, axis=1)
    magnitude = (0.5 * magnitude) + (0.5 * smoothed_magnitude)

    # Phase stabilization to reduce natural human vibrato while preserving speech contour
    phase_diff = numpy.diff(phase, axis=1)
    phase_diff_smoothed = scipy.ndimage.gaussian_filter1d(phase_diff, sigma=1.0, axis=1)

    new_phase = numpy.zeros_like(phase)
    new_phase[:, 0] = phase[:, 0]
    for t in range(1, phase.shape[1]):
        new_phase[:, t] = new_phase[:, t - 1] + phase_diff_smoothed[:, t - 1]

    modified_stft = magnitude * numpy.exp(1j * new_phase)

    _, processed = scipy.signal.istft(
        modified_stft, fs=sample_rate, numpyerseg=n_fft, noverlap=n_fft - hop_length
    )

    # Enforce exact structural frame length continuity
    if len(processed) > len(audio):
        processed = processed[:len(audio)]
    elif len(processed) < len(audio):
        processed = numpy.pad(processed, (0, len(audio) - len(processed)))

    # --- 3. Holographic Dual-Tap Delay (Interpreted AI Processor Aura) ---
    # Tap 1: Ultra-short 11ms micro-reflection (simulates real-time telemetry rendering)
    delay_samples_1 = int((11 / 1000.0) * sample_rate)
    delay_buffer_1 = numpy.zeros_like(processed)
    if len(processed) > delay_samples_1:
        delay_buffer_1[delay_samples_1:] = processed[:-delay_samples_1]

    # Tap 2: 24ms micro-reflection (adds wide holographic space without sounding like a wet echo)
    delay_samples_2 = int((24 / 1000.0) * sample_rate)
    delay_buffer_2 = numpy.zeros_like(processed)
    if len(processed) > delay_samples_2:
        delay_buffer_2[delay_samples_2:] = processed[:-delay_samples_2]

    # Balance spatial sheen with dry signal so premium human warmth still subtly breaks through
    processed = (0.75 * processed) + (0.15 * delay_buffer_1) + (0.10 * delay_buffer_2)

    # --- 4. Mastering Ceiling & Peak Normalization ---
    max_val = numpy.max(numpy.abs(processed))
    if max_val > 0:
        processed = processed / max_val

    return processed





def process_robotic_voice2(audio: numpy.ndarray, sample_rate: int = 44100) -> numpy.ndarray:
    """
    Processes speech audio to give it an articulate, mathematically exact,
    and distinct digital quality. Boosts processing intensity so the transformation
    is clearly audible compared to the original audio, while preserving core intelligibility.

    Parameters:
    audio (numpy.ndarray): 1D float array of audio samples normalized between -1.0 and 1.0.
    sample_rate (int): The sampling rate of the input audio.

    Returns:
    numpy.ndarray: The processed audio waveform.
    """
    # Ensure float32 format and 1D array
    processed = audio.astype(numpy.float32).flatten()

    # --- 1. EQ Processing (Aggressive Mud Stripping & High-Mid Presence) ---
    # Stronger high-pass filter (cutoff at 180 Hz) to completely strip low-end mud
    b_hp, a_hp = scipy.signal.butter(6, 180 / (sample_rate / 2), btype='high')
    processed = scipy.signal.filtfilt(b_hp, a_hp, processed)

    # Sharp peaking EQ boost at 3.2 kHz to emphasize speech articulation (crispness)
    f_center = 3200.0
    bandwidth = 800.0
    low_cut = (f_center - bandwidth / 2) / (sample_rate / 2)
    high_cut = (f_center + bandwidth / 2) / (sample_rate / 2)
    b_bp, a_bp = scipy.signal.butter(3, [low_cut, high_cut], btype='bandpass')
    high_mid_resonance = scipy.signal.filtfilt(b_bp, a_bp, processed)

    # Noticeable +6dB-like boost to guarantee an audible computer-clean quality shift
    processed = processed + 1.2 * high_mid_resonance

    # --- 2. Microscopic Pitch Shifting & Time-Correction (Robotization) ---
    # Phase Vocoder effect configured to iron out micro-wavers and stabilize pitches.
    n_fft = 1024
    hop_length = 256

    frequencies, times, stft_matrix = scipy.signal.stft(
        processed, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop_length
    )

    magnitude = numpy.abs(stft_matrix)
    phase = numpy.angle(stft_matrix)

    # Flatten the magnitude transitions aggressively along the time axis to create
    # a highly stabilized, measured, and mathematically exact delivery structure.
    # Higher sigma forces a strong digital containment over human vocal micro-variations.
    smoothed_magnitude = scipy.ndimage.gaussian_filter1d(magnitude, sigma=2.0, axis=1)
    magnitude = (0.3 * magnitude) + (0.7 * smoothed_magnitude)

    # Lock the phase to the dominant harmonic grids to remove natural human wavers
    # and achieve a clear digital/synthetic tracking signature.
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

    # Trim or pad to match the original signal frame length exactly
    if len(processed) > len(audio):
        processed = processed[:len(audio)]
    elif len(processed) < len(audio):
        processed = numpy.pad(processed, (0, len(audio) - len(processed)))

    # --- 3. Short Digital Delay (Tight Double Effect) ---
    # 15 millisecond delay creates a distinct internal processor "sheen"
    delay_ms = 15
    delay_samples = int((delay_ms / 1000.0) * sample_rate)

    delayed_signal = numpy.zeros_like(processed)
    if len(processed) > delay_samples:
        delayed_signal[delay_samples:] = processed[:-delay_samples]

    # Raised wet mix (30%) to ensure the tight doubling is clearly perceptible
    processed = (0.7 * processed) + (0.3 * delayed_signal)

    # --- 4. Final Safety Limiter & Normalization ---
    max_val = numpy.max(numpy.abs(processed))
    if max_val > 0:
        processed = processed / max_val

    return processed


def process_robotic_voice(audio: numpy.ndarray, sample_rate: int = 44100) -> numpy.ndarray:
    """
    Processes speech audio to give it an articulate, mathematically exact,
    and subtly enhanced digital quality while preserving core emotional warmth.

    Parameters:
    audio (numpy.ndarray): 1D float array of audio samples normalized between -1.0 and 1.0.
    sample_rate (int): The sampling rate of the input audio.

    Returns:
    numpy.ndarray: The processed audio waveform.
    """
    # Ensure float32 format and 1D array
    processed = audio.astype(numpy.float32).flatten()

    # --- 1. EQ Processing (Strip Low-End Mud & Boost High-Mids) ---
    # High-pass filter to clean up low-end rumble (cutoff at 100 Hz)
    b_hp, a_hp = scipy.signal.butter(4, 100 / (sample_rate / 2), btype='high')
    processed = scipy.signal.filtfilt(b_hp, a_hp, processed)

    # Peaking EQ to boost high-mids (around 3.5 kHz for clarity and precision)
    # Simulating a peaking filter using a 2nd-order Butterworth bandpass mixed back in
    f_center = 3500.0
    bandwidth = 1500.0
    low_cut = (f_center - bandwidth / 2) / (sample_rate / 2)
    high_cut = (f_center + bandwidth / 2) / (sample_rate / 2)
    b_bp, a_bp = scipy.signal.butter(2, [low_cut, high_cut], btype='bandpass')
    high_mid_resonance = scipy.signal.filtfilt(b_bp, a_bp, processed)

    # Blend the boost minimally (approx +2.5 dB boost) to maintain organic quality
    processed = processed + 0.3 * high_mid_resonance

    # --- 2. Microscopic Pitch Shifting & Time-Correction ---
    # Simulating pitch stabilization and time-regularization using a phase vocoder effect.
    # Short-Time Fourier Transform (STFT) window configuration
    n_fft = 2048
    hop_length = 512

    frequencies, times, stft_matrix = scipy.signal.stft(
        processed, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop_length
    )

    # Quantize magnitude and tighten phase variations to iron out micro-wavers
    # A subtle attraction toward expected phase paths stabilizes the delivery
    magnitude = numpy.abs(stft_matrix)
    phase = numpy.angle(stft_matrix)

    # Apply a micro-flattening threshold to variance across time windows
    smoothed_magnitude = scipy.ndimage.gaussian_filter1d(magnitude, sigma=0.5, axis=1)
    # Blend 85% original and 15% smoothed to keep micro-wavers minimal
    magnitude = (0.85 * magnitude) + (0.15 * smoothed_magnitude)

    # Reconstruct the STFT matrix
    modified_stft = magnitude * numpy.exp(1j * phase)

    _, processed = scipy.signal.istft(
        modified_stft, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop_length
    )

    # --- 3. Short Digital Delay (Tight Double Effect) ---
    # 12 millisecond delay creates a subtle internal processor feel without distinct echo
    delay_ms = 12
    delay_samples = int((delay_ms / 1000.0) * sample_rate)

    # Create the delayed signal buffer
    delayed_signal = numpy.zeros_like(processed)
    if len(processed) > delay_samples:
        delayed_signal[delay_samples:] = processed[:-delay_samples]

    # Wet/Dry mix: Keep the double very quiet (12% volume) so human warmth breaks through
    processed = (0.88 * processed) + (0.12 * delayed_signal)

    # --- 4. Final Safety Limiter ---
    # Prevent digital clipping and normalize output
    max_val = numpy.max(numpy.abs(processed))
    if max_val > 0:
        processed = processed / max_val

    return processed

def read_wav(wav_path: str):
    from RealtimeSTT.audio_recorder import AudioToTextRecorder
    """
    Reads a 1-channel, 44100 Hz, 16-bit PCM WAV file and transcribes it
    using the RealtimeSTT library with production safety guards.

    Args:
        wav_path (str): Absolute or relative filesystem path to the target WAV file.

    Returns:
        str: The transcribed text.

    Raises:
        FileNotFoundError: If the specified file does not exist.
        ValueError: If the WAV file metadata breaks format constraints.
    """
    if not os.path.exists(wav_path):
        import alsaaudio
        try:
            import soundcard as sc
        except Exception as e:
            print(e)

        try:
            import sounddevice as sd
        except Exception as e:
            print(f"Target WAV file not found: {wav_path}")
        raise FileNotFoundError(f"File not found: {wav_path}")

    # 1. Validate the WAV format layout constraints before loading into memory
    with wave.open(wav_path, 'rb') as wav_file:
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

        # Read the raw frame chunks into buffer
        raw_frames = wav_file.readframes(wav_file.getnframes())

    # 2. Initialize the AudioToTextRecorder.
    # We turn spinner off and explicitly set parameters to match the 44100 Hz ingestion target.
    recorder = None
    try:
        recorder = AudioToTextRecorder(
            #,  # Change to your preferred size/language model
            #,  # Bypasses hardware microphone search bindings
            #,  # Fine-tune VAD filtering threshold
            #  # Prevent excessive post-audio processing delays
            post_speech_silence_duration=2,
            silero_sensitivity=0.4,
            input_device_index=None,
            model="large-v1",
            language="en",
            use_microphone=False,  # Bypasses hardware microphone capture pipelines
            spinner=False,  # Suppress CLI artifacts in logs
            # FIX 1: Explicitly specify compute type to eliminate float16 fallback warning
            # Use "int8" or "float32" for optimized CPU processing
            compute_type="float32",
            # FIX 2: Mitigate buffer drops when feeding non-realtime file streams
            handle_buffer_overflow=False,  # Stops the pipeline from auto-discarding data
            allowed_latency_limit=2000,  # Expand internal queue ceilings drastically
            enable_realtime_transcription=True,  # Turn off overhead from micro-updates
            on_realtime_transcription_update=lambda transcription: print(transcription),

        )

        print(f"Injecting {len(raw_frames)} raw bytes into RealtimeSTT buffer...")

        # Feed the raw bytes explicitly into the internal audio processing queue
        recorder.feed_audio(raw_frames, original_sample_rate=sample_rate)
        # Extract transcribed content cleanly from the buffer state
        recorder.text(lambda t: print(t))
        #return transcription.strip()

    except Exception as e:
        print("An unhandled exception occurred during speech transcription pipeline processing.")
        raise e

    finally:
        # 3. Always guarantee execution of shutdown hooks to release thread pools & CUDA VRAM allocations
        if recorder is not None:
            try:
                recorder.shutdown()
            except Exception as shutdown_err:
                print(f"Error occurred during component shutdown lifecycle: {shutdown_err}")


print(colorama.Style.BRIGHT + colorama.Fore.BLUE + f"imported {basename(__file__,True)}")