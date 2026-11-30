import json
import os
from dotenv import load_dotenv
import boto3 #s3 lib of python
from botocore.config import Config

load_dotenv()
def get_client():
    return boto3.client(
        "s3",
        endpoint_url=os.environ["S3_ENDPOINT"],
        aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
        region_name="us-east-1",
        config=Config(s3={"addressing_style": "path"})
    )
def put_json(bucket: str, key: str, data):
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    get_client().put_object(
        Bucket=bucket,
        Key=key,
        Body=body,
        ContentType="application/json"
    )
