#!/usr/bin/env python3
"""Resolve public candidate tags. Does not assert deployment compatibility.

Run explicitly to refresh vendor/oai/images.lock.json; normal trials never refresh.
"""
import datetime
import json
from pathlib import Path
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
TAGS = {
    "mysql": "library/mysql:9.6",
    "oai-amf": "oaisoftwarealliance/oai-amf:v2.2.1",
    "oai-smf": "oaisoftwarealliance/oai-smf:v2.2.1",
    "oai-upf": "oaisoftwarealliance/oai-upf:v2.2.1",
    "oai-ext-dn": "oaisoftwarealliance/trf-gen-cn5g:latest",
    "oai-gnb": "oaisoftwarealliance/oai-gnb:develop",
    "oai-nr-ue": "oaisoftwarealliance/oai-nr-ue:develop",
}


def request(url, headers=None):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=60) as response:
        return response.headers, response.read()


def main():
    images = {}
    for service, tag in TAGS.items():
        repo, version = tag.split(":")
        query = urllib.parse.urlencode({"service": "registry.docker.io", "scope": f"repository:{repo}:pull"})
        _, raw = request("https://auth.docker.io/token?" + query)
        token = json.loads(raw)["token"]
        headers = {"Authorization": "Bearer " + token,
                   "Accept": ", ".join(["application/vnd.oci.image.index.v1+json", "application/vnd.oci.image.manifest.v1+json",
                                         "application/vnd.docker.distribution.manifest.list.v2+json",
                                         "application/vnd.docker.distribution.manifest.v2+json"])}
        received, raw = request(f"https://registry-1.docker.io/v2/{repo}/manifests/{version}", headers)
        manifest = json.loads(raw)
        digest = received["Docker-Content-Digest"]
        if "manifests" in manifest:
            matches = [m for m in manifest["manifests"] if m.get("platform", {}).get("architecture") == "amd64"
                       and m.get("platform", {}).get("os") == "linux"]
            if len(matches) != 1:
                raise RuntimeError(f"Cannot select a unique linux/amd64 image for {tag}")
            digest = matches[0]["digest"]
            _, raw = request(f"https://registry-1.docker.io/v2/{repo}/manifests/{digest}", headers)
            manifest = json.loads(raw)
        _, blob = request(f"https://registry-1.docker.io/v2/{repo}/blobs/{manifest['config']['digest']}", headers)
        metadata = json.loads(blob)
        images[service] = {"source_tag": tag, "reference": f"{repo}@{digest}",
                           "created": metadata.get("created"),
                           "labels": metadata.get("config", {}).get("Labels") or {}}
        print(f"{service}: {repo}@{digest}", flush=True)
    output = {"source_revision": "1c2f4d3c2e68181cdef9f426d161163147ad4b77",
              "resolved_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "validation": "candidate-not-yet-run", "images": images}
    (ROOT / "vendor/oai/images.lock.json").write_text(json.dumps(output, indent=2) + "\n")


if __name__ == "__main__":
    main()
