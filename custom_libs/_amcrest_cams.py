#!/usr/bin/env python


from amcrest import (AmcrestCamera, ApiWrapper)


def getCamera(host:str,user:str,password:str)-> ApiWrapper :
    return AmcrestCamera(host=host , port=80, user=user, password=password).camera
