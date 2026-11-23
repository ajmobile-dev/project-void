#!/usr/bin/env python

import boto3
ec2 = boto3.client('ec2', region_name='eu-south-2')

# Fetch all instances
reservations = ec2.describe_instances()['Reservations']


ec2_instances:dict[str,str] = {}

for reservation in reservations:
    instances = reservation['Instances']
    for instance in instances:
        instance_id = name = None
        for tag in instance['Tags']:
            if tag['Key'] == 'Name':
                ec2_instances[tag['Value']] = instance['InstanceId']


def get_instance_id(name:str) -> str: return ec2_instances[name]