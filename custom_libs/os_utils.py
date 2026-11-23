#!/usr/bin/env python

import time
from datetime import datetime
import os
_pid = os.getpid()


def terminate(code:int): os._exit(code)