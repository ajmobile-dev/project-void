def getNycCctvCams():
    import requests
    json_data_url="https://webcams.nyctmc.org/api/cameras"
    response = requests.get(json_data_url)
    if response.status_code == 200: return response.json()
    else: return None