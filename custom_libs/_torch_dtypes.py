#!/usr/bin/env python
import inspect
import logging
import sys
import warnings

with (warnings.catch_warnings()):
    warnings.simplefilter("ignore")
    import torch
    torch._logging.set_logs(all=logging.ERROR)
    torch.backends.cuda.enable_mem_efficient_sdp(False)
    torch.backends.cuda.enable_flash_sdp(False)

dtypes:dict[str, torch.dtype] = {
    member[0]:member[1]
    for member in inspect.getmembers(sys.modules["torch"],
                                     predicate=lambda obj: not(inspect.isroutine(obj)) and isinstance(obj, torch.dtype)
                                     )
                                }