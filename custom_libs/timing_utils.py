#!/usr/bin/env python
import re
import time
import numpy
from datetime import datetime, timezone
import sys
import requests
import pytz
from av import index
import colorama

datetime_formats = ["%B %d, %Y at %-I:%M:%S %p", "%-I:%M %p on %B %d, %Y","%I:%M:%S %p", "%I:%M:%S %p on %A, %B %d, %Y (%Z)"]
date_formats = ["%B %d, %Y", "%A %B %d, %Y"]
time_formats = ["%-I:%M:%S %p", "%I:%M:%S %p (%Z)"]

datetime_format = datetime_formats[-1]

from datetime import datetime, timezone


def format_unix_timestamp(timestamp: float) -> str:
    dt = datetime.fromtimestamp(timestamp, tz=timezone.utc)
    return dt.strftime("[Timestamp: %Y-%m-%d %H:%M:%S UTC]")

def get_llm_readable_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("[Timestamp: %Y-%m-%d %H:%M:%S UTC]")


def get_llm_readable_timestamp_cleaned() -> str:
    """The person's local time for the model, e.g. 'Tuesday, December 1, 2026, 10:26 PM EST' (void_time: their zone,
    a time server when reachable). Was UTC, which the model read out as local time (the wrong-time bug, 2026-12-01).
    Used by the get_the_time tool, v6's persona current_time and inference_utils timestamps."""
    try:
        import void_time
        return void_time.now_for_llm(wait=False)
    except Exception:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def llm_timestamp(text:str) -> str: return f"{get_llm_readable_timestamp()} {text}"

def split_time():
    _now = pytz.timezone('America/New_York').localize(datetime.now())
    return (_now.strftime("%I"), _now.strftime("%M"), _now.strftime("%S"), _now.strftime("%f"), _now.strftime("%p"),_now.strftime("%Z") )

def current_zone()-> str:
    _now = pytz.timezone('America/New_York').localize(datetime.now())
    return _now.strftime("%B")

def current_month()-> str:
    _now = pytz.timezone('America/New_York').localize(datetime.now())
    return _now.strftime("%B")

def current_day()-> str:
    _now = pytz.timezone('America/New_York').localize(datetime.now())
    return _now.strftime("%A")

def current_date()-> str:
    _now = pytz.timezone('America/New_York').localize(datetime.now())
    return _now.strftime("%d")

def current_year()-> str:
    _now = pytz.timezone('America/New_York').localize(datetime.now())
    return _now.strftime("%Y")


def current_time(index:int=0)-> str:
    _now = pytz.timezone('America/New_York').localize(datetime.now())
    return _now.strftime(time_formats[index]).lstrip('0')

def current_datetime()-> str:
    # 1. Create a timezone-aware datetime object
    _now = pytz.timezone('America/New_York').localize(datetime.now())
    return _now.strftime(datetime_format).lstrip('0')


# 1. Get the current time in UTC
# 2. Format to ISO 8601 with a 'Z' suffix
# Output: '2026-09-27T14:04:00Z'
def datetime_current_date_and_time() -> str: return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')

def filename_timestamp_timeformat()->str: return datetime.now().strftime("%-I.%M.%S.%p")
def filename_timestamp_dateformat()->str: return datetime.now().strftime("%Y-%m-%d")

def get_formated_timestamp()->str: return datetime.now().strftime("%Y-%m-%d_%H:%M:%S")
def format_date(_d:str, _f:str, _tformat:str="%A %B %d, %Y")->str:
    return datetime.strptime(_d, _f).strftime(_tformat)


def rmLeading_0_from_time(_time:str): return re.sub(r"\b0", "", _time, count=1)

def getTime()-> str: return current_datetime()

def timestamp()->str: return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def get_weather(): return requests.get("https://wttr.in/?format=1&u").text.strip()

def get_weather_forecast(location: str = "") -> str:
    todays_weather:str = None
    """
    Fetches weather data from wttr.in in JSON format and prints a clean,
    human-readable multi-day forecast.
    """
    # format=j1 enforces the machine-readable JSON format
    url = f"https://wttr.in/{location}?format=j1"

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
    }

    try:
        response = requests.get(url, headers=headers, timeout=10)
        response.raise_for_status()
        data = response.json()
    except requests.exceptions.RequestException as e:
        print(f"Error fetching weather data: {e}", file=sys.stderr)
        return
    except ValueError:
        print("Error: Received invalid JSON response from wttr.in", file=sys.stderr)
        return

    # Extract Location Info
    nearest_area = data.get("nearest_area", [{}])[0]
    city = nearest_area.get("areaName", [{}])[0].get("value", "Unknown Location")
    region = nearest_area.get("region", [{}])[0].get("value", "")
    country = nearest_area.get("country", [{}])[0].get("value", "")


    #print(f"{city}, {region} ({country})")

    # Display Current Conditions
    current = data.get("current_condition", [{}])[0]
    if current:
        temp_c = current.get("temp_C")
        temp_f = current.get("temp_F")
        feels_c = current.get("FeelsLikeC")
        feels_f = current.get("FeelsLikeF")
        weather_conditions = current.get("weatherDesc", [{}])[0].get("value", "N/A")
        humidity = current.get("humidity")
        wind_speed = current.get("windspeedKmph")
        wind_dir = current.get("winddir16Point")

        todays_weather:str = (
             f" location: {city}-{region}"
             f", condition:{weather_conditions}"
             f", temperature: {temp_c} celcius ({temp_f} fahrenheit)"
             f", feels like: {feels_c} celcius ({feels_f} fahrenheit)"
             f", humidity: {humidity}%"
             f", wind: {wind_speed} kilometers per hour from {wind_dir}"
                )

    # Display Multi-Day Forecast
    forecast_days = data.get("weather", [])
    if not forecast_days:
        print("\nNo forecast data found.")
        return

    forecast:list[str] = []
    for day in forecast_days:
        date = day.get("date", "Unknown Date")
        max_c = day.get("maxtempC")
        min_c = day.get("mintempC")
        max_f = day.get("maxtempF")
        min_f = day.get("mintempF")
        uv_index = day.get("uvIndex", "N/A")
        # Astronomy details
        astronomy = day.get("astronomy", [{}])[0]
        sunrise = rmLeading_0_from_time(astronomy.get("sunrise", "N/A"))
        sunset = rmLeading_0_from_time(astronomy.get("sunset", "N/A"))
        # Pull mid-day condition (Noon / index 4 typically represents 1200 hrs)
        mid_day_desc = None
        hourly_slots = day.get("hourly", [])
        if len(hourly_slots) >= 5:
            mid_day_desc = hourly_slots[4].get("weatherDesc", [{}])[0].get("value", "N/A")
        forecast.append(
            f"{format_date(date, "%Y-%m-%d" ):}"
            f", high temp: {max_c} celcius / {max_f} fahrenheit"
            f", low temp: {min_c} celcius / {min_f} fahrenheit"
            f", uv index: {uv_index}"
            f", sunrise: {sunrise}"
            f", sunset: {sunset}"
            f", midday sky: {mid_day_desc}"
            )

    _response:str = f"Todays' weather for {city}-{region}: {todays_weather}\nThree Day Forecast:\n-{'\n-'.join(forecast)}"
    return  _response.strip()



class runtimeObject():
    def __init__(self, start):
        self.end = time.time()
        self.minutes, self.seconds = divmod((self.end - start), 60)
        self.minutes = int(self.minutes)
        self.seconds = int(self.seconds)
    def less_than_seconds(self, value:int)->bool: return value < self.seconds
    def less_than_minutes(self, value:int)->bool: return value < self.minutes
    def more_than_seconds(self, value: int)->bool: return value > self.seconds
    def more_than_minutes(self, value: int)->bool: return value > self.minutes
    def toString(self):  return f"{self.minutes} minutes and {self.minutes} seconds"




def getruntime_min_sec(start)->tuple[int,int]: return divmod((time.time() - start), 60)

def getTotalRuntime(start,_message=None):
    end = time.time()
    minutes, seconds = divmod((end - start), 60)
    if _message: message = f"{_message} completed in {int(minutes)} minutes, {int(seconds)} seconds"
    else: message = f"{int(minutes)} minutes and {int(seconds)} seconds"
    return message


def printTotalRuntime(start,_message=None): print(getTotalRuntime(start,_message))

def print_runtime(start,_message):
    runtime_str = (colorama.Style.BRIGHT+colorama.Fore.LIGHTGREEN_EX + f"completed in {getTotalRuntime(start)}" + colorama.Style.RESET_ALL )
    print(_message,runtime_str)

