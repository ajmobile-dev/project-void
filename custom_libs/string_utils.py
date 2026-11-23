#!/usr/bin/env python
import re
import string


#replace_regex:list[str] = [r"^\w+\s*,\s*",  rf"^{target_word}(?=[.,!?:;])"]
TEXT_NOT_FOUND:int = -1_00000
def remove_punctuations(text)->str:
    return text.translate(str.maketrans("", "", string.punctuation)).strip()

def split_text(text)->list[str]: return remove_punctuations(text).split(" ")

def split_text_to_lower(text)->list[str]: return list( map(lambda t: t.lower().strip() ,split_text(text)) )

def find_index_of(target:str, text:str) -> int:
    words:list[str] = split_text_to_lower(text)
    try: return words.index(target.lower().strip())
    except ValueError: return TEXT_NOT_FOUND

def remove_prefix_keyword(kw:str,text:str)->str:
    return re.sub(rf"^{kw}\s?,?\.?\s*", "", text.lower().strip()).strip().capitalize()