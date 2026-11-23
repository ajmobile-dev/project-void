#!/usr/bin/env python
import json

from bs4 import BeautifulSoup, Tag
from timing_utils import *
from google_weather_call import *
from google_rss_call import *
from news1010wins import *
import urllib.parse
import feedparser

def local_news():
    global topics
    _news:dict[str,list] = {}
    _news.setdefault("LOCAL_NEWS",fetch_1010wins_local_news())
    return _news


def top_stories():
    global topics
    _news:dict[str,list] = {}
    _news.setdefault("LOCAL_NEWS",fetch_1010wins_local_news())
    for topic in topics:
        _news.setdefault(topic, feed(topic))
    return _news




def get_the_time()->dict: return {"current_time" : get_llm_readable_timestamp_cleaned() }

def get_weather(city_state:str):
    return get_city_weather(city_state, os.environ.get("GOOGLE_SERVICES_SPI_KEY"), units="IMPERIAL")
