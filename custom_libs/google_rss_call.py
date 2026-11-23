#!/usr/bin/env python
import json
import urllib.parse
import feedparser



topics:list[str] = ["WORLD", "NATION", "BUSINESS", "TECHNOLOGY", "ENTERTAINMENT", "SPORTS", "SCIENCE", "HEALTH"]

def fetch_google_news(query: str, max_items: int = 5):
    encoded_query = urllib.parse.quote_plus(query)
    url = f"https://news.google.com/rss/search?q={encoded_query}&hl=en-US&gl=US&ceid=US:en"
    return feedparser.parse(url).entries[:max_items]


def fetch(url: str, max_items: int = 5):
    return feedparser.parse(url).entries[:max_items]

def feed(topic,max_items: int = 10):
    feed = feedparser.parse(f"https://news.google.com/rss/headlines/section/topic/{topic.upper()}?hl=en-US&gl=US&ceid=US:en").entries[:max_items]
    return json.loads( json.dumps(feed, indent=16) )


if __name__ == "__main__":

    for topic in topics:
        feed(topic)

"""
Top Stories: [https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en](https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en)

By Major Topic: [https://news.google.com/rss/headlines/section/topic/TECHNOLOGY?hl=en-US&gl=US&ceid=US:en](https://news.google.com/rss/headlines/section/topic/TECHNOLOGY?hl=en-US&gl=US&ceid=US:en) (Valid topics in all caps: WORLD, NATION, BUSINESS, TECHNOLOGY, ENTERTAINMENT, SPORTS, SCIENCE, HEALTH).

By Location: [https://news.google.com/rss/headlines/section/geo/New%20York?hl=en-US&gl=US&ceid=US:en](https://news.google.com/rss/headlines/section/geo/New%20York?hl=en-US&gl=US&ceid=US:en) (Replace New%20York with your URL-encoded city, state, or country).

By Search Query: [https://news.google.com/rss/search?q=artificial+intelligence&hl=en-US&gl=US&ceid=US:en](https://news.google.com/rss/search?q=artificial+intelligence&hl=en-US&gl=US&ceid=US:en)

Custom Google News Page: Browse to any topic or section on news.google.com and insert /rss right after the domain (for example, changing [https://news.google.com/topics/CAAq](https://news.google.com/topics/CAAq)... to [https://news.google.com/rss/topics/CAAq](https://news.google.com/rss/topics/CAAq)...)
"""
                      
