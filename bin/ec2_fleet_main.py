#!/usr/bin/env python
import json

from _aws import ec2manager

types:list[tuple] = [
     ("g5.xlarge", "0.6")
    ,("g5.2xlarge", "0.7")
    ,("g5.4xlarge", "0.9")
    ,("g5.8xlarge", "1.2")
    ,("g6e.xlarge", "1.5")
    ,("g7e.2xlarge", "0.6")



]


for type in types[-1]:
    print(type)
    #print(ec2manager.create_fleet(2,"ami-061cf0e5d514163c8",type[0],type[1]))

