import logging

import librosa
import numpy
import numpy as np
import scipy.signal
import scipy.ndimage
from librosa.effects import pitch_shift

logger = logging.getLogger('pocket_tts')
logger.setLevel(level=logging.ERROR)
logging.disable()

from pocket_tts import TTSModel, export_model_state

tts_model = TTSModel.load_model()


def get_audio_state(reference_audio_path:str):
    return tts_model.get_state_for_audio_prompt(audio_conditioning=reference_audio_path)

def export(model_state, destination_path:str):
    return export_model_state(model_state=model_state, dest=destination_path)



def to_speech(_voice, _speech) -> (numpy.ndarray, int):
    global tts_model
    voice_state = tts_model.get_state_for_audio_prompt(_voice)
    _tensor: numpy.ndarray = tts_model.generate_audio(model_state=voice_state,
                                                      text_to_generate=_speech).detach().numpy()
    #_tensor: numpy.ndarray = pitch_shift(_tensor, sr=tts_model.sample_rate, bins_per_octave=12, n_steps=0)
    #_tensor = add_echo(_tensor, tts_model.sample_rate, 0)
    # _tensor = _tensor.astype(numpy.int16)
    return _tensor, tts_model.sample_rate

def shift_pitch(_tensor,sample_rate: int = 44100, bins_per_octave=12, n_steps=0)->numpy.ndarray:
    return  pitch_shift(_tensor, sr=tts_model.sample_rate, bins_per_octave=bins_per_octave, n_steps=n_steps)

def add_echo(_tensor, sample_rate, delay_seconds=0.06, decay=.29):
    delay_samples = int(delay_seconds * sample_rate)
    echoed_signal = np.zeros(len(_tensor) + delay_samples)
    echoed_signal[:len(_tensor)] += _tensor
    echoed_signal[delay_samples:] += decay * _tensor
    max_val = np.max(np.abs(echoed_signal))
    if max_val > 1.0: echoed_signal /= max_val
    return echoed_signal


def to_robotic_voice(audio: np.ndarray, sample_rate: int = 44100) -> np.ndarray:
    """
    Processes speech audio to resemble the iconic J.A.R.V.I.S. AI signature.
    Combines an ultra-clean high-pass clarity filter, crisp high-mid presence,
    microscopic phase stabilization to iron out human vocal wavers, and a tight
    dual-tap digital micro-delay (chorus/doubling sheen) that emulates advanced
    holographic audio transmission hardware.

    Parameters:
    audio (np.ndarray): 1D float array of audio samples normalized between -1.0 and 1.0.
    sample_rate (int): The sampling rate of the input audio.

    Returns:
    np.ndarray: The polished J.A.R.V.I.S.-style digital AI voice output.
    """
    # Ensure float32 format and 1D array
    processed = audio.astype(np.float32).flatten()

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

    magnitude = np.abs(stft_matrix)
    phase = np.angle(stft_matrix)

    # Smooth frequency magnitudes across time frames to create a highly measured cadence
    smoothed_magnitude = scipy.ndimage.gaussian_filter1d(magnitude, sigma=1.2, axis=1)
    magnitude = (0.5 * magnitude) + (0.5 * smoothed_magnitude)

    # Phase stabilization to reduce natural human vibrato while preserving speech contour
    phase_diff = np.diff(phase, axis=1)
    phase_diff_smoothed = scipy.ndimage.gaussian_filter1d(phase_diff, sigma=1.0, axis=1)

    new_phase = np.zeros_like(phase)
    new_phase[:, 0] = phase[:, 0]
    for t in range(1, phase.shape[1]):
        new_phase[:, t] = new_phase[:, t - 1] + phase_diff_smoothed[:, t - 1]

    modified_stft = magnitude * np.exp(1j * new_phase)

    _, processed = scipy.signal.istft(
        modified_stft, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop_length
    )

    # Enforce exact structural frame length continuity
    if len(processed) > len(audio):
        processed = processed[:len(audio)]
    elif len(processed) < len(audio):
        processed = np.pad(processed, (0, len(audio) - len(processed)))

    # --- 3. Holographic Dual-Tap Delay (Interpreted AI Processor Aura) ---
    # Tap 1: Ultra-short 11ms micro-reflection (simulates real-time telemetry rendering)
    delay_samples_1 = int((11 / 1000.0) * sample_rate)
    delay_buffer_1 = np.zeros_like(processed)
    if len(processed) > delay_samples_1:
        delay_buffer_1[delay_samples_1:] = processed[:-delay_samples_1]

    # Tap 2: 24ms micro-reflection (adds wide holographic space without sounding like a wet echo)
    delay_samples_2 = int((24 / 1000.0) * sample_rate)
    delay_buffer_2 = np.zeros_like(processed)
    if len(processed) > delay_samples_2:
        delay_buffer_2[delay_samples_2:] = processed[:-delay_samples_2]

    # Balance spatial sheen with dry signal so premium human warmth still subtly breaks through
    processed = (0.75 * processed) + (0.15 * delay_buffer_1) + (0.10 * delay_buffer_2)

    # --- 4. Mastering Ceiling & Peak Normalization ---
    max_val = np.max(np.abs(processed))
    if max_val > 0:
        processed = processed / max_val

    return processed





def process_robotic_voice2(audio: np.ndarray, sample_rate: int = 44100) -> np.ndarray:
    """
    Processes speech audio to give it an articulate, mathematically exact,
    and distinct digital quality. Boosts processing intensity so the transformation
    is clearly audible compared to the original audio, while preserving core intelligibility.

    Parameters:
    audio (np.ndarray): 1D float array of audio samples normalized between -1.0 and 1.0.
    sample_rate (int): The sampling rate of the input audio.

    Returns:
    np.ndarray: The processed audio waveform.
    """
    # Ensure float32 format and 1D array
    processed = audio.astype(np.float32).flatten()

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

    magnitude = np.abs(stft_matrix)
    phase = np.angle(stft_matrix)

    # Flatten the magnitude transitions aggressively along the time axis to create
    # a highly stabilized, measured, and mathematically exact delivery structure.
    # Higher sigma forces a strong digital containment over human vocal micro-variations.
    smoothed_magnitude = scipy.ndimage.gaussian_filter1d(magnitude, sigma=2.0, axis=1)
    magnitude = (0.3 * magnitude) + (0.7 * smoothed_magnitude)

    # Lock the phase to the dominant harmonic grids to remove natural human wavers
    # and achieve a clear digital/synthetic tracking signature.
    phase_diff = np.diff(phase, axis=1)
    phase_diff_smoothed = scipy.ndimage.gaussian_filter1d(phase_diff, sigma=1.5, axis=1)

    new_phase = np.zeros_like(phase)
    new_phase[:, 0] = phase[:, 0]
    for t in range(1, phase.shape[1]):
        new_phase[:, t] = new_phase[:, t - 1] + phase_diff_smoothed[:, t - 1]

    modified_stft = magnitude * np.exp(1j * new_phase)

    _, processed = scipy.signal.istft(
        modified_stft, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop_length
    )

    # Trim or pad to match the original signal frame length exactly
    if len(processed) > len(audio):
        processed = processed[:len(audio)]
    elif len(processed) < len(audio):
        processed = np.pad(processed, (0, len(audio) - len(processed)))

    # --- 3. Short Digital Delay (Tight Double Effect) ---
    # 15 millisecond delay creates a distinct internal processor "sheen"
    delay_ms = 15
    delay_samples = int((delay_ms / 1000.0) * sample_rate)

    delayed_signal = np.zeros_like(processed)
    if len(processed) > delay_samples:
        delayed_signal[delay_samples:] = processed[:-delay_samples]

    # Raised wet mix (30%) to ensure the tight doubling is clearly perceptible
    processed = (0.7 * processed) + (0.3 * delayed_signal)

    # --- 4. Final Safety Limiter & Normalization ---
    max_val = np.max(np.abs(processed))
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
