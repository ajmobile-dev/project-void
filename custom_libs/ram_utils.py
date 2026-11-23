import psutil



def _memory_object(): return psutil.virtual_memory()


def _avalable_memory(): return _memory_object().available

def _used_memory_percentage(): return _memory_object().available