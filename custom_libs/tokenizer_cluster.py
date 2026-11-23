from transformers import AutoTokenizer, PreTrainedTokenizerFast
#import time
#from multiprocessing import Pool


class TokenizerCluster:

    def __init__(self, id_or_path:str, pool_size:int):
        self.__index__:int=-1
        self.number_of_tokenizers = pool_size
        self._tokenizers:list[PreTrainedTokenizerFast] = [self.new_instance_of(id_or_path) for _ in range(pool_size)]
        # Create a lock object to synchronize access
        import threading
        self._lock = threading.Lock()

    def shutdown(self):
        self._tokenizers.clear()
        import gc
        gc.collect()

    def new_instance_of(self, id_or_path:str)->PreTrainedTokenizerFast:
        tokenizer:PreTrainedTokenizerFast = AutoTokenizer.from_pretrained(id_or_path, model_max_length=512)
        tokenizer.pad_token = tokenizer.eos_token
        return tokenizer

    def getCount(self) -> int:
        with self._lock: return len(self._tokenizers)


    def get(self)->PreTrainedTokenizerFast:
        # Use a context manager to automatically acquire and release the lock
        with self._lock:
            self.__index__ = int((self.__index__+1)) % len(self._tokenizers)
            return self._tokenizers[self.__index__]

    def __str__(self):
        with self._lock:
            return f"tokenizer_cluster.TokenizerCluster(::running [{len(self._tokenizers)}] tokenizers::)"

    # Technical representation for debugging
    def __repr__(self):
        return self.__str__()