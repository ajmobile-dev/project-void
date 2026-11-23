import ctypes
from ctypes import c_char_p, c_int

# Load alsa library
try:
    asound = ctypes.CDLL('libasound.so.2')
    # Define prototype for error handler: void (*handler)(const char *file, int line, const char *function, int err, const char *fmt, ...)
    ERROR_HANDLER_FUNC = ctypes.CFUNCTYPE(None, c_char_p, c_int, c_char_p, c_int, c_char_p)
    def py_error_handler(filename, line, function, err, fmt, *args):
        pass
    c_error_handler = ERROR_HANDLER_FUNC(py_error_handler)
    asound.snd_lib_error_set_handler(c_error_handler)
except Exception:
    pass  # Not a Linux/ALSA system or library not found


