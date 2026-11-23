#!/usr/bin/env python



class rest_speaker_service_client():
    def send(self,url:str, payload:dict):
        import requests
        requests.post(url, json=payload)

'''
url = "http://zeus:40080/speak"
payload={
    "text": "This automatically formats as JSON and adds the application/json header"
    , "voice": "alba"
}

rest_speaker_service_client().send(url, payload)
'''