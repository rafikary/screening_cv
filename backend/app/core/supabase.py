from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

import httpx

from app.core.settings import Settings


class SupabaseStorageError(RuntimeError):
    pass


class SupabaseStorageAdapter:
    """Server-only adapter for private Supabase Storage buckets."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.base_url = (settings.supabase_url or "").rstrip("/")
        self.storage_url = f"{self.base_url}/storage/v1" if self.base_url else ""

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.settings.supabase_service_role_key)

    def _headers(self, content_type: str | None = None) -> dict[str, str]:
        if not self.configured:
            raise SupabaseStorageError("Supabase Storage is not configured")
        headers = {
            "apikey": self.settings.supabase_service_role_key or "",
            "Authorization": f"Bearer {self.settings.supabase_service_role_key}",
        }
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    async def health(self) -> dict[str, object]:
        if not self.configured:
            return {"status": "not_configured", "configured": False}

        try:
            async with httpx.AsyncClient(
                timeout=self.settings.supabase_storage_timeout_seconds
            ) as client:
                response = await client.get(
                    f"{self.storage_url}/bucket", headers=self._headers()
                )
                response.raise_for_status()
                buckets = response.json()
            if not self._required_buckets_are_private(buckets):
                return {"status": "error", "configured": True}
            return {"status": "ok", "configured": True}
        except (httpx.HTTPError, ValueError):
            return {"status": "error", "configured": True}

    def _required_buckets_are_private(self, buckets: Any) -> bool:
        if not isinstance(buckets, list):
            return False
        by_name = {
            bucket.get("name"): bucket
            for bucket in buckets
            if isinstance(bucket, Mapping) and bucket.get("name")
        }
        required_names = {
            self.settings.supabase_candidate_bucket,
            self.settings.supabase_vacancy_bucket,
            self.settings.supabase_artifact_bucket,
        }
        return all(
            name in by_name and by_name[name].get("public") is False
            for name in required_names
        )

    async def upload(
        self,
        bucket: str,
        path: str,
        content: bytes,
        *,
        content_type: str = "application/octet-stream",
        upsert: bool = False,
    ) -> None:
        headers = self._headers(content_type)
        headers["x-upsert"] = "true" if upsert else "false"
        url = self._object_url(bucket, path)
        try:
            async with httpx.AsyncClient(
                timeout=self.settings.supabase_storage_timeout_seconds
            ) as client:
                response = await client.post(url, headers=headers, content=content)
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseStorageError("Supabase Storage upload failed") from exc

    async def download(self, bucket: str, path: str) -> bytes:
        try:
            async with httpx.AsyncClient(
                timeout=self.settings.supabase_storage_timeout_seconds
            ) as client:
                response = await client.get(
                    self._object_url(bucket, path), headers=self._headers()
                )
                response.raise_for_status()
                return response.content
        except httpx.HTTPError as exc:
            raise SupabaseStorageError("Supabase Storage download failed") from exc

    async def delete(self, bucket: str, path: str) -> None:
        try:
            async with httpx.AsyncClient(
                timeout=self.settings.supabase_storage_timeout_seconds
            ) as client:
                response = await client.request(
                    "DELETE",
                    f"{self.storage_url}/object/{quote(bucket, safe='')}",
                    headers=self._headers("application/json"),
                    json={"prefixes": [path.lstrip("/")]},
                )
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseStorageError("Supabase Storage delete failed") from exc

    async def create_signed_url(
        self, bucket: str, path: str, expires_in: int | None = None
    ) -> str:
        expiry = expires_in or self.settings.supabase_signed_url_ttl_seconds
        try:
            async with httpx.AsyncClient(
                timeout=self.settings.supabase_storage_timeout_seconds
            ) as client:
                response = await client.post(
                    f"{self.storage_url}/object/sign/{quote(bucket, safe='')}",
                    headers=self._headers("application/json"),
                    json={"expiresIn": expiry, "paths": [path.lstrip("/")]},
                )
                response.raise_for_status()
                payload: Any = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise SupabaseStorageError(
                "Supabase Storage signed URL creation failed"
            ) from exc

        if isinstance(payload, list) and payload:
            signed_url = payload[0].get("signedURL") or payload[0].get("signedUrl")
        elif isinstance(payload, Mapping):
            signed_url = payload.get("signedURL") or payload.get("signedUrl")
        else:
            signed_url = None
        if not signed_url:
            raise SupabaseStorageError("Supabase Storage returned no signed URL")
        return str(signed_url)

    def _object_url(self, bucket: str, path: str) -> str:
        bucket_part = quote(bucket, safe="")
        path_part = quote(path.lstrip("/"), safe="/")
        return f"{self.storage_url}/object/{bucket_part}/{path_part}"
