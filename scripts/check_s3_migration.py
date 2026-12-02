"""Compare the catalog's referenced local PDFs and figures with a private S3 copy."""

import hashlib
import sys
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from researchos import storage, storage_s3
from researchos.config import get_settings
from researchos.db import session_factory
from researchos.errors import ApiError
from researchos.models import PaperVersion


def matches(key: str, expected: str | None = None, size: int | None = None) -> bool:
    try:
        local = storage.resolve(key)
        local_size = local.stat().st_size
        with local.open("rb") as source:
            local_hash = hashlib.file_digest(source, "sha256").hexdigest()
    except OSError:
        return False
    if (expected is not None and local_hash != expected) or (
        size is not None and local_size != size
    ):
        return False
    try:
        response = storage_s3.call("get_object", Key=key)
    except ApiError as exc:
        if exc.code == "file_missing":
            return False
        raise

    from botocore.exceptions import BotoCoreError

    body = response["Body"]
    digest = hashlib.sha256()
    try:
        if response["ContentLength"] != local_size:
            return False
        while chunk := body.read(storage.CHUNK_SIZE):
            digest.update(chunk)
        return digest.hexdigest() == local_hash
    except BotoCoreError as exc:
        raise ApiError(503, "storage_unavailable", "object read interrupted") from exc
    finally:
        body.close()


def main() -> int:
    if not get_settings().storage_s3_bucket:
        print("Set STORAGE_S3_BUCKET to the intended private destination.", file=sys.stderr)
        return 1
    checked = problems = 0
    try:
        with session_factory()() as db:
            query = select(PaperVersion).order_by(PaperVersion.id)
            for version in db.scalars(query).yield_per(50):
                checked += 1
                if not matches(version.storage_key, version.sha256, version.size_bytes):
                    print(f"PDF differs or is missing for version {version.id}", file=sys.stderr)
                    problems += 1
                for item in version.figures or []:
                    if item["file"]:
                        checked += 1
                        if not matches(item["file"]):
                            print(
                                f"Figure differs or is missing for version {version.id}",
                                file=sys.stderr,
                            )
                            problems += 1
    except ApiError as exc:
        print(f"Migration check could not continue ({exc.code}).", file=sys.stderr)
        return 1
    print(f"Checked {checked} objects, {problems} mismatches or missing objects")
    return int(problems != 0)


if __name__ == "__main__":
    sys.exit(main())
