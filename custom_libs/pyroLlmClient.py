#!/usr/bin/env python3


import queue
import threading
import contextlib
import numpy as np
import sounddevice as sd
from _shell import silence_annoying_logging
from pywhispercpp.model import Model
from _shell import *
from core import *

