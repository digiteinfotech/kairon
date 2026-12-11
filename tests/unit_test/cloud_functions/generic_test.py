import ujson as json
import os
from unittest.mock import patch

import moto
import pytest
from boto3 import client, resource
from moto.ec2 import utils as ec2_utils

from cloud_functions.aws import generic


@pytest.fixture(autouse=True, scope="session")
def setup():
    aws = moto.mock_aws()
    aws.start()
    ecs = client("ecs", region_name="us-east-1")
    ecs.create_cluster(
        clusterName="UploadEventCluster",
        tags=[
            {"key": "Cost", "value": "AI"},
        ],
        capacityProviders=[
            "FARGATE",
        ],
    )
    ec2_resource = resource("ec2", "us-east-1")
    response = ec2_resource.create_instances(
        ImageId="ami_id",
        MinCount=1,
        MaxCount=1,
        BlockDeviceMappings=[
            {
                "DeviceName": "/dev/sda1",
                "Ebs": {"VolumeSize": 50, "DeleteOnTermination": False},
            }
        ],
    )
    instance_id_document = json.dumps(
        ec2_utils.generate_instance_identity_document(response[0])
    )
    ecs.register_container_instance(
        cluster="UploadEventCluster", instanceIdentityDocument=instance_id_document
    )
    ecs.register_task_definition(
        family="kairon-task",
        taskRoleArn="arn:aws:iam::014936247795:role/ecsTaskExecutionRole",
        networkMode="awsvpc",
        containerDefinitions=[
            {
                "name": "kairon-task",
                "image": "digite/kairon-data-importer:latest",
                "cpu": 4096,
                "memory": 8192,
                "essential": True,
                "environment": [
                    {"name": "BOT", "value": "demo"},
                    {"name": "USER", "value": "demo"},
                    {"name": "IMPORT_DATA", "value": "demo"},
                    {"name": "OVERWRITE", "value": "demo"},
                ],
            },
        ],
        requiresCompatibilities=[
            "FARGATE",
        ],
        tags=[
            {"key": "Cost", "value": "AI"},
        ],
    )


def test_upload_event():
    os.environ["CONTAINER_NAME"] = "Test"
    os.environ[
        "CLUSTER"
    ] = "arn:aws:ecs:us-east-1:012345678910:cluster/UploadEventCluster"
    os.environ["TASK_DEFINITION"] = "kairon-task:1"
    os.environ["REGION_NAME"] = "us-east-1"
    os.environ["SECURITY_GROUPS"] = "sd-123456"
    os.environ["CONTAINER_NAME"] = "datat-upload"
    os.environ[
        "SUBNETS"
    ] = "subnet-037df6ee62a8ac427,subnet-07a5cf356523a41c0,subnet-0e31d40f5be383435,subnet-06387a0b324a0e2b7,subnet-00714fa410157b038,subnet-0cd859c4a6087cf3b"
    request = [
        {"name": "BOT", "value": "5f64a80453cb9f7074054c62"},
        {"name": "USER", "value": "upload_user"},
        {"name": "IMPORT_DATA", "value": "--import-data"},
        {"name": "OVERWRITE", "value": "--overwrite"},
    ]
    response = generic.lambda_handler(request, {})
    assert response["body"] == "success"
    del os.environ["CLUSTER"]
    del os.environ["TASK_DEFINITION"]
    del os.environ["SUBNETS"]
    del os.environ["CONTAINER_NAME"]


def test_upload_event_2():
    os.environ["CONTAINER_NAME"] = "Test"
    os.environ[
        "CLUSTER"
    ] = "arn:aws:ecs:us-east-1:012345678910:cluster/UploadEventCluster"
    os.environ["TASK_DEFINITION"] = "kairon-task:1"
    os.environ["REGION_NAME"] = "us-east-1"
    os.environ["SECURITY_GROUPS"] = "sd-123456"
    os.environ["CONTAINER_NAME"] = "data-upload"
    os.environ[
        "SUBNETS"
    ] = "subnet-037df6ee62a8ac427,subnet-07a5cf356523a41c0,subnet-0e31d40f5be383435,subnet-06387a0b324a0e2b7,subnet-00714fa410157b038,subnet-0cd859c4a6087cf3b"
    request = [
        {"name": "BOT", "value": "5f64a80453cb9f7074054c62"},
        {"name": "USER", "value": "upload_user"},
        {"name": "IMPORT_DATA", "value": ""},
        {"name": "OVERWRITE", "value": ""},
    ]
    response = generic.lambda_handler(request, {})
    assert response["body"] == "success"
    del os.environ["CLUSTER"]
    del os.environ["TASK_DEFINITION"]
    del os.environ["SUBNETS"]
    del os.environ["CONTAINER_NAME"]


@pytest.mark.parametrize("outcome,status,body", [
    ({"return_value": {"tasks": [{}], "failures": []}}, 200, "success"),
    ({"return_value": {"tasks": [], "failures": [{"reason": "RESOURCE:MEMORY"}]}}, 500, "RESOURCE:MEMORY"),
    ({"side_effect": RuntimeError("AccessDenied")}, 500, "AccessDenied"),
])
def test_a_task_that_did_not_start_is_reported_as_a_failure(outcome, status, body):
    with patch.object(generic, "client") as ecs:
        ecs.return_value.run_task.configure_mock(**outcome)
        response = generic.lambda_handler([{"name": "BOT", "value": "b"}], None)

    assert (response["statusCode"], response["body"]) == (status, body)
    overrides = ecs.return_value.run_task.call_args.kwargs["overrides"]["containerOverrides"][0]
    assert overrides["environment"] == [{"name": "BOT", "value": "b"}]
