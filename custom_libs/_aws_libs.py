#!/usr/bin/env python



def is_on(ec2_client, instance_id)->bool: return ec2_instance_status(ec2_client, instance_id).lower() == "running"
def is_off(ec2_client, instance_id)->bool: return ec2_instance_status(ec2_client, instance_id).lower() == "stopped"


def get_ec2_type(ec2_client, instance_id):
    response = ec2_client.describe_instances(InstanceIds=[instance_id])
    return response["Reservations"][0]["Instances"][0]["InstanceType"]



def ec2_instance_status(ec2_client, instance_id):
    try:
        response = ec2_client.describe_instances(InstanceIds=[instance_id])
        # Parse the state from the response JSON
        instance_data = response['Reservations'][0]['Instances'][0]
        state = instance_data['State']['Name']
        return state
    except Exception as e: print(f"error fetching instance state: {e}")