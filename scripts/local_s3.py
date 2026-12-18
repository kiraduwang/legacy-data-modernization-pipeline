"""In-memory S3 stand-in shared by the demo and the tests."""

import io


class LocalS3:
    def __init__(self, objects: dict[tuple[str, str], bytes]):
        self.objects = dict(objects)

    def get_object(self, Bucket: str, Key: str) -> dict[str, io.BytesIO]:
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def put_object(self, Bucket: str, Key: str, Body: bytes, ContentType: str) -> None:
        self.objects[(Bucket, Key)] = Body
