import os

from boto3 import client


def lambda_handler(event, context):
    cluster = os.getenv("CLUSTER")
    task_definition = os.getenv("TASK_DEFINITION")
    capacity_provider = os.getenv("CAPACITY_PROVIDER", 'FARGATE')
    subnets = os.getenv("SUBNETS", "").split(",")
    region_name = os.getenv("REGION_NAME")
    security_groups = os.getenv('SECURITY_GROUPS','').split(",")
    container_name = os.getenv('CONTAINER_NAME')
    ecs = client('ecs', region_name=region_name)
    print(os.environ)
    print(event)
    body=event
    if type(body) == dict:
        env_data = [body]
    else:
        env_data = body

    try:
        task_response = ecs.run_task(
            capacityProviderStrategy=[
                {
                    'capacityProvider': capacity_provider,
                    'weight': 1,
                    'base': 0
                },
            ],
            cluster=cluster,
            taskDefinition=task_definition,  # replace with your task definition name and revision
            count=1,
            platformVersion='1.4.0',
            networkConfiguration={
                'awsvpcConfiguration': {
                    'subnets': subnets,
                    'assignPublicIp': 'ENABLED',
                    'securityGroups': security_groups
                }
            },
            overrides={
                'containerOverrides': [
                    {
                        "name": container_name,
                        'environment': env_data
                    },
                ]
            },
        )
        print(task_response)
        failures = task_response.get("failures") or []
        if failures:
            response = ", ".join(str(failure.get("reason")) for failure in failures)
            status_code, status_description = 500, "500 Internal Server Error"
        else:
            response = "success"
            status_code, status_description = 200, "200 OK"
    except Exception as e:
        response = str(e)
        status_code, status_description = 500, "500 Internal Server Error"
        print(e)


    output = {
        "statusCode": status_code,
        "statusDescription": status_description,
        "isBase64Encoded": False,
        "headers": {
            "Content-Type": "text/html; charset=utf-8"
        },
        "body": response
    }
    return output
