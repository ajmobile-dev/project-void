from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
#from webdriver_manager.chrome import ChromeDriverManager

# Replace with the actual path to your chromedriver.exe
chrome_driver_path = "/python/selenium/chrome-linux64/chrome"

user_data_path="_chrome"

# Create a Service object
service = Service()

# 1. Initialize Options
options = Options()
options.browser_version="148.0.7778.96"
# 2. Add Arguments

options.add_argument("--no-sandbox")
options.add_argument(f"--user-data-dir={user_data_path}")
options.add_argument("--disable-infobars")  # Runs without a GUI
options.add_argument("--start-maximized") # Opens window maximized

# 3. Initialize Driver with Options
#driver = webdriver.Chrome(service=service)
driver = webdriver.Chrome( options=options)
driver.get("https://www.google.com")
driver.quit()


import sys
sys.exit(0)
print("Driver Version:", driver.capabilities['chrome']['chromedriverVersion'].split(' ')[0])
# 2. Navigate to a URL
driver.get("https://www.google.com")

# 3. Interact with elements
search_box = driver.find_element(By.NAME, "q")
search_box.send_keys("Python Selenium")
search_box.send_keys(Keys.RETURN)

# 4. Verify results
assert "Selenium" in driver.title

# 5. Close the session
driver.quit()
