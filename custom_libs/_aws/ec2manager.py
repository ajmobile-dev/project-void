#!/usr/bin/env python
from typing import Any
import boto3
from botocore.exceptions import BotoCoreError, ClientError


def create_fleet(count: int, image_id: str, ec2_type: str, max_price:str) -> dict[str, Any]:
    """Launches EC2 spot instances and returns the exact AWS response dictionary

    on success, or the AWS error dictionary on failure.
    """
    ec2_client = boto3.client("ec2", region_name="eu-south-2")

    try:
        response = ec2_client.run_instances(
            MinCount=count,
            MaxCount=count,
            ImageId=image_id,
            InstanceType=ec2_type,
            KeyName="instance-1",
            EbsOptimized=True,
            BlockDeviceMappings=[
                {
                    "DeviceName": "/dev/sda1",
                    "Ebs": {
                        "Encrypted": False,
                        "DeleteOnTermination": True,
                        "Iops": 3000,
                        "SnapshotId": "snap-0c35684850c03771d",
                        "VolumeSize": 500,
                        "VolumeType": "gp3",
                        "Throughput": 125,
                    },
                }
            ],
            NetworkInterfaces=[
                {
                    "AssociatePublicIpAddress": True,
                    "DeviceIndex": 0,
                    "Groups": ["sg-0f5d30c33abe713ee"],
                }
            ],
            TagSpecifications=[
                {
                    "ResourceType": "instance",
                    "Tags": [{"Key": "Name", "Value": "void"}],
                }
            ],
            InstanceMarketOptions={
                "MarketType": "spot",
                "SpotOptions": {
                    "InstanceInterruptionBehavior": "stop",
                    "MaxPrice": max_price,
                    "SpotInstanceType": "persistent",
                },
            },
            MetadataOptions={
                "HttpEndpoint": "enabled",
                "HttpPutResponseHopLimit": 2,
                "HttpTokens": "required",
            },
            PrivateDnsNameOptions={
                "HostnameType": "ip-name",
                "EnableResourceNameDnsARecord": True,
                "EnableResourceNameDnsAAAARecord": False,
            },
        )
        return response

    except ClientError as e:
        # e.response contains the exact error payload sent back by AWS
        # e.g., {'Error': {'Code': '...', 'Message': '...'}, 'ResponseMetadata': {...}}
        return e.response

    except BotoCoreError as e:
        # Handles local SDK/network errors that occur before reaching AWS
        return {"Error": {"Code": type(e).__name__, "Message": str(e)}}