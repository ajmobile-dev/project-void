#!/usr/bin/env python
import requests
from urllib.parse import urlencode

from bs4 import BeautifulSoup

def urlencode_text(text)->str: return urlencode(text)
def get_request(url)-> requests.Response: return requests.get(url)

def get_content(url)-> str: return get_request(url).text