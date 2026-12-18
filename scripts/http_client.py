#!/usr/bin/env python3
"""Small dependency-free HTTP and GHCR helpers used by release jobs."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping

USER_AGENT = "1CatRT-docker-release-tools/1"
MANIFEST_ACCEPT = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)


class HttpStatusError(RuntimeError):
    def __init__(self, status: int, url: str, body: str):
        super().__init__(f"HTTP {status} for {url}: {body[:500]}")
        self.status = status


def request_bytes(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    method: str = "GET",
    data: bytes | None = None,
    timeout: int = 60,
) -> tuple[int, Mapping[str, str], bytes]:
    request_headers = {"User-Agent": USER_AGENT}
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(
        url,
        data=data,
        headers=request_headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, dict(response.headers.items()), response.read()
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise HttpStatusError(exc.code, url, body) from exc


def github_request(
    url: str,
    token: str,
    *,
    method: str = "GET",
    payload: Mapping[str, Any] | None = None,
    accept: str = "application/vnd.github+json",
) -> tuple[int, Mapping[str, str], bytes]:
    data = None
    headers = {
        "Accept": accept,
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    return request_bytes(url, headers=headers, method=method, data=data)


def github_json(
    url: str,
    token: str,
    *,
    method: str = "GET",
    payload: Mapping[str, Any] | None = None,
    accept: str = "application/vnd.github+json",
) -> Any:
    _, _, body = github_request(
        url,
        token,
        method=method,
        payload=payload,
        accept=accept,
    )
    return json.loads(body.decode("utf-8"))


class RegistryClient:
    """Minimal OCI Distribution client with anonymous and authenticated GHCR tokens."""

    def __init__(
        self,
        image: str,
        *,
        username: str | None = None,
        token: str | None = None,
    ):
        parts = image.split("/", 1)
        if len(parts) != 2 or "." not in parts[0] or not parts[1]:
            raise ValueError(f"invalid registry image reference {image!r}")
        self.image = image
        self.registry, self.repository = parts
        self.username = username
        self.token = token
        self._tokens: dict[str, str] = {}

    def _bearer(self, scope: str) -> str:
        if scope in self._tokens:
            return self._tokens[scope]
        query = urllib.parse.urlencode({"service": self.registry, "scope": scope})
        url = f"https://{self.registry}/token?{query}"
        headers: dict[str, str] = {}
        if self.username and self.token:
            encoded = base64.b64encode(f"{self.username}:{self.token}".encode()).decode("ascii")
            headers["Authorization"] = f"Basic {encoded}"
        _, _, body = request_bytes(url, headers=headers)
        payload = json.loads(body.decode("utf-8"))
        bearer = payload.get("token") or payload.get("access_token")
        if not isinstance(bearer, str) or not bearer:
            raise RuntimeError("registry token endpoint returned no token")
        self._tokens[scope] = bearer
        return bearer

    def _request(
        self,
        method: str,
        path: str,
        *,
        accept: str | None = None,
        scope_action: str = "pull",
        allow_404: bool = False,
        data: bytes | None = None,
        content_type: str | None = None,
    ) -> tuple[int, Mapping[str, str], bytes] | None:
        scope = f"repository:{self.repository}:{scope_action}"
        bearer = self._bearer(scope)
        headers = {"Authorization": f"Bearer {bearer}"}
        if accept:
            headers["Accept"] = accept
        if content_type:
            headers["Content-Type"] = content_type
        url = f"https://{self.registry}/v2/{self.repository}/{path}"
        try:
            return request_bytes(url, headers=headers, method=method, data=data)
        except HttpStatusError as exc:
            if allow_404 and exc.status == 404:
                return None
            raise

    def manifest(self, reference: str) -> tuple[str, Mapping[str, str], bytes] | None:
        quoted = urllib.parse.quote(reference, safe="")
        response = self._request(
            "GET",
            f"manifests/{quoted}",
            accept=MANIFEST_ACCEPT,
            allow_404=True,
        )
        if response is None:
            return None
        _, headers, body = response
        digest = headers.get("Docker-Content-Digest") or headers.get("docker-content-digest")
        if not isinstance(digest, str):
            raise RuntimeError(f"registry did not return Docker-Content-Digest for {reference}")
        return digest, headers, body

    def digest(self, reference: str) -> str | None:
        response = self.manifest(reference)
        return None if response is None else response[0]

    def put_manifest(
        self,
        reference: str,
        body: bytes,
        media_type: str,
    ) -> str:
        """Store exact manifest bytes under a tag and return their digest."""
        expected = f"sha256:{hashlib.sha256(body).hexdigest()}"
        quoted_reference = urllib.parse.quote(reference, safe="")
        self._request(
            "PUT",
            f"manifests/{quoted_reference}",
            scope_action="pull,push",
            data=body,
            content_type=media_type,
        )
        stored = self.digest(reference)
        if stored != expected:
            raise RuntimeError(
                f"manifest PUT for {reference} stored {stored}, expected {expected}"
            )
        return expected

    def delete_manifest(self, digest: str) -> bool:
        """Delete one manifest by digest; return False when it is already absent."""
        quoted_digest = urllib.parse.quote(digest, safe=":")
        response = self._request(
            "DELETE",
            f"manifests/{quoted_digest}",
            scope_action="pull,push",
            allow_404=True,
        )
        return response is not None

    def copy_manifest(self, source_reference: str, target_reference: str) -> str:
        """Copy a manifest byte-for-byte to another tag so its digest stays identical."""
        source = self.manifest(source_reference)
        if source is None:
            raise KeyError(source_reference)
        digest, headers, body = source
        media_type = headers.get("Content-Type") or headers.get("content-type")
        if not isinstance(media_type, str) or not media_type:
            raise RuntimeError(f"registry returned no Content-Type for {source_reference}")
        copied = self.put_manifest(target_reference, body, media_type)
        if copied != digest:
            raise RuntimeError(
                f"byte-for-byte retag changed digest: {source_reference}={digest}, "
                f"{target_reference}={copied}"
            )
        return digest

    def blob_json(self, digest: str) -> dict[str, Any]:
        response = self._request("GET", f"blobs/{urllib.parse.quote(digest, safe=':')}")
        if response is None:
            raise RuntimeError(f"blob {digest} is missing")
        _, _, body = response
        return json.loads(body.decode("utf-8"))

    def resolved_manifest(self, reference: str) -> tuple[str, dict[str, Any]]:
        response = self.manifest(reference)
        if response is None:
            raise KeyError(reference)
        digest, _, body = response
        document = json.loads(body.decode("utf-8"))
        if "manifests" in document:
            selected = None
            for candidate in document["manifests"]:
                platform = candidate.get("platform", {})
                if platform.get("os") == "linux" and platform.get("architecture") == "amd64":
                    selected = candidate
                    break
            if selected is None:
                raise RuntimeError(f"{reference} has no linux/amd64 manifest")
            nested_digest = selected["digest"]
            nested = self.manifest(nested_digest)
            if nested is None:
                raise RuntimeError(f"nested manifest {nested_digest} is missing")
            _, _, nested_body = nested
            return digest, json.loads(nested_body.decode("utf-8"))
        return digest, document

    def config_and_labels(self, reference: str) -> tuple[str, dict[str, Any], dict[str, str]]:
        manifest_digest, document = self.resolved_manifest(reference)
        config_digest = document.get("config", {}).get("digest")
        if not isinstance(config_digest, str):
            raise RuntimeError(f"{reference} manifest has no config digest")
        config = self.blob_json(config_digest)
        labels = config.get("config", {}).get("Labels") or {}
        if not isinstance(labels, dict):
            raise RuntimeError(f"{reference} config labels are not an object")
        return manifest_digest, config, {str(key): str(value) for key, value in labels.items()}

    def tags(self) -> list[str]:
        tags: list[str] = []
        last: str | None = None
        while True:
            query = {"n": "1000"}
            if last:
                query["last"] = last
            response = self._request(
                "GET",
                f"tags/list?{urllib.parse.urlencode(query)}",
                allow_404=True,
            )
            if response is None:
                return tags
            _, _, body = response
            page = json.loads(body.decode("utf-8")).get("tags") or []
            if not page:
                return tags
            tags.extend(page)
            if len(page) < 1000:
                return tags
            last = page[-1]


def registry_from_env(image: str) -> RegistryClient:
    return RegistryClient(
        image,
        username=os.environ.get("GHCR_USERNAME"),
        token=os.environ.get("GHCR_TOKEN"),
    )
