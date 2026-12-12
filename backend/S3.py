from pathlib import Path

import boto3
from botocore.config import Config

from config import settings

# One S3 client for the whole app. path-style addressing is what Supabase expects.
_s3 = boto3.client(
    "s3",
    endpoint_url=settings.s3_endpoint,
    region_name=settings.s3_region,
    aws_access_key_id=settings.s3_access_key_id,
    aws_secret_access_key=settings.s3_secret_access_key,
    config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
)


def make_key(doc_id: str, filename: str) -> str:
    """Object name in the bucket: <doc_id>.<ext>. Built from the id and extension only,
    so the user's filename (spaces, symbols) never becomes part of the storage path,
    and no extra DB column is needed to find the file again."""
    return f"{doc_id}{Path(filename).suffix.lower()}"


def upload_file(local_path: str, key: str, content_type: str) -> None:
    _s3.upload_file(local_path, settings.s3_bucket, key, ExtraArgs={"ContentType": content_type})


def get_object(key: str) -> dict:
    """Returns the S3 response; the file bytes are in ["Body"]. Raises ClientError if missing."""
    return _s3.get_object(Bucket=settings.s3_bucket, Key=key)


def delete_file(key: str) -> None:
    _s3.delete_object(Bucket=settings.s3_bucket, Key=key)