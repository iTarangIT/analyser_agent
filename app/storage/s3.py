"""
S3 artifact upload — ORCHESTRATOR ONLY.

Reuses the CRM's bucket (AWS_S3_BUCKET). The kernel container never imports this
module and never holds AWS creds; uploads happen here after the kernel has produced
the local .ipynb. Objects are private; consumers get presigned URLs.
"""
from __future__ import annotations

import boto3

from app.config import get_settings


def _s3():
    s = get_settings()
    return boto3.client("s3", region_name=s.aws_region)


def _key_for(run_id: str, filename: str) -> str:
    s = get_settings()
    # analysis-runs/YYYY/MM is stamped by the caller via run metadata; keep flat+run_id here.
    return f"{s.s3_artifact_prefix}/{run_id}/{filename}"


def upload_notebook(run_id: str, local_path: str) -> str:
    s = get_settings()
    key = _key_for(run_id, "notebook.ipynb")
    _s3().upload_file(
        Filename=local_path,
        Bucket=s.aws_s3_bucket,
        Key=key,
        ExtraArgs={"ServerSideEncryption": "AES256", "ContentType": "application/x-ipynb+json"},
    )
    return key


def presigned_url(key: str, expires_seconds: int = 900) -> str:
    s = get_settings()
    return _s3().generate_presigned_url(
        "get_object",
        Params={"Bucket": s.aws_s3_bucket, "Key": key},
        ExpiresIn=expires_seconds,
    )
