import json
import os
from dotenv import load_dotenv
import boto3 #s3 lib of python
from botocore.config import Config

def put_json(bucket: str, key: str, data):
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    boto3.client("s3").put_object(
        Bucket=bucket,
        Key=key,
        Body=body,
        ContentType="application/json"
    )