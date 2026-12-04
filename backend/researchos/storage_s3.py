"""Private object storage through Boto3. Operators provision the bucket and credentials."""

from functools import lru_cache

from researchos.config import get_settings
from researchos.errors import ApiError


@lru_cache(maxsize=4)
def _client(endpoint: str, region: str):
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=endpoint or None,
        region_name=region,
        config=Config(
            connect_timeout=3,
            read_timeout=5,
            retries={"mode": "standard", "total_max_attempts": 2},
            s3={"addressing_style": "path"},
        ),
    )


def call(operation: str, **kwargs):
    settings = get_settings()
    if not settings.storage_s3_bucket:
        raise ApiError(503, "storage_unavailable", "object storage bucket is not configured")

    try:
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            client = _client(settings.storage_s3_endpoint, settings.storage_s3_region)
            return getattr(client, operation)(Bucket=settings.storage_s3_bucket, **kwargs)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if operation == "get_object" and code in {"NoSuchKey", "NotFound", "404"}:
                raise ApiError(
                    410, "file_missing", "the stored file is no longer available"
                ) from exc
            raise ApiError(503, "storage_unavailable", "object storage is unavailable") from exc
        except (BotoCoreError, ValueError) as exc:
            raise ApiError(503, "storage_unavailable", "object storage is unavailable") from exc
    except ImportError as exc:
        raise ApiError(503, "storage_unavailable", "install the S3 storage extra") from exc


def remove_prefix(prefix: str) -> bool:
    """Delete up to one page. The caller retains the cleanup job until all pages are removed."""
    objects = call("list_objects_v2", Prefix=prefix, MaxKeys=1000)
    keys = [{"Key": item["Key"]} for item in objects.get("Contents", [])]
    if keys and call("delete_objects", Delete={"Objects": keys, "Quiet": True}).get("Errors"):
        raise ApiError(503, "storage_unavailable", "object cleanup failed")
    return not objects.get("IsTruncated", False)
