import time
import re
from urllib.parse import urljoin
from urllib.parse import urlparse, quote
import httpx
from bs4 import BeautifulSoup
from fastapi import HTTPException
from .config import settings
from .documents import parse
from .store import ingest
from .db import connection


def plain(html):
    return BeautifulSoup(html or "", "html.parser").get_text(" ", strip=True)


class Canvas:
    def __init__(self, token):
        if not settings.canvas_url or urlparse(settings.canvas_url).scheme != "https":
            raise HTTPException(503, "Configure an HTTPS Canvas instance")
        if not token:
            raise HTTPException(400, "Canvas token required for live records")
        self.token = token

    def get(self, path, params=None):
        url = path if path.startswith("https://") else settings.canvas_url + "/api/v1/" + path
        if urlparse(url).netloc != urlparse(settings.canvas_url).netloc or urlparse(url).scheme != "https":
            raise HTTPException(502, "Unsafe Canvas pagination URL")
        for attempt in range(3):
            try:
                with httpx.Client(timeout=30, follow_redirects=False) as client:
                    response = client.get(
                        url, params=params, headers={"Authorization": "Bearer " + self.token}
                    )
                if response.status_code == 429 or response.status_code >= 500:
                    if attempt < 2:
                        time.sleep(0.5 * (attempt + 1))
                        continue
                if response.status_code in (401, 403):
                    raise HTTPException(
                        502,
                        f"Canvas denied this request ({response.status_code}). Check token validity, scopes and course access.",
                    )
                response.raise_for_status()
                return response
            except httpx.HTTPError:
                raise HTTPException(
                    502, "Canvas request failed; check token, access and availability"
                ) from None

    def items(self, path, params=None):
        params = {"per_page": 100, **(params or {})}
        seen = set()
        for _ in range(100):
            if path in seen:
                raise HTTPException(502, "Canvas pagination loop")
            seen.add(path)
            response = self.get(path, params)
            yield from response.json()
            path = response.links.get("next", {}).get("url")
            if path and hasattr(response, "url"):
                path = urljoin(str(response.url), path)
            params = None
            if not path:
                return
        raise HTTPException(502, "Canvas pagination limit reached")

    def visible(self, resource):
        if resource["resource_type"] == "canvas_page":
            path = f"courses/{resource['canvas_course_id']}/pages/{quote(resource['canvas_resource_id'], safe='')}"
        else:
            path = f"courses/{resource['canvas_course_id']}/files/{resource['canvas_resource_id']}"
        obj = self.get(path).json()
        if (
            obj.get("locked_for_user", True)
            or obj.get("hidden_for_user", False)
            or obj.get("published") is False
        ):
            return False
        return bool(resource["source_updated_at"]) and obj.get("updated_at") == resource["source_updated_at"]

    def download(self, url):
        # Authenticate only the initial Canvas file endpoint. Redirects use signed URLs.
        allowed = {
            urlparse(settings.canvas_url).hostname,
            *(h.strip().lower() for h in settings.download_hosts.split(",") if h.strip()),
        }
        if settings.canvas_url == "https://canvas.umn.edu":
            # The storage endpoint can issue a second, signed CDN redirect.
            storage = "inst-fs-iad-prod.inscloudgate.net"
            allowed.update((storage, f"cdn.{storage}"))
        for hop in range(5):
            parsed = urlparse(url)
            # UMN uses a different CDN subdomain per file. Pin the observed
            # tenant and cluster, never a general wildcard or a user-supplied URL.
            cdn = settings.canvas_url == "https://canvas.umn.edu" and re.fullmatch(
                r"a4356-\d+\.cluster79\.canvas-user-content\.com", parsed.hostname or ""
            )
            if (
                parsed.scheme != "https"
                or (parsed.hostname not in allowed and not cdn)
                or parsed.username
                or parsed.password
                or parsed.port not in (None, 443)
            ):
                host = parsed.hostname or "(missing hostname)"
                raise HTTPException(
                    502,
                    f'Canvas download host "{host}" is not permitted. Configure this exact trusted hostname in CANVAS_DOWNLOAD_HOSTS and retry sync. HTTPS on port 443 is required.',
                )
            with httpx.Client(timeout=60, follow_redirects=False) as client:
                try:
                    headers = {}
                    if (
                        hop == 0
                        and parsed.netloc == urlparse(settings.canvas_url).netloc
                        and re.fullmatch(r"/(?:api/v1/)?(?:courses/\d+/)?files/\d+/download/?", parsed.path)
                    ):
                        headers["Authorization"] = "Bearer " + self.token
                    with client.stream("GET", url, headers=headers) as response:
                        if response.is_redirect:
                            url = urljoin(url, response.headers["location"])
                            continue
                        response.raise_for_status()
                        if "/login" in parsed.path:
                            raise HTTPException(502, "Canvas download requires authentication")
                        data = bytearray()
                        for block in response.iter_bytes():
                            data.extend(block)
                            if len(data) > settings.max_bytes:
                                raise HTTPException(413, "Canvas file too large")
                        return bytes(data)
                except httpx.HTTPError:
                    raise HTTPException(502, "Canvas file download failed") from None
        raise HTTPException(502, "Too many download redirects")


def sync(user, offering, course, token):
    with connection() as lock:
        lock.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            (f"canvas-sync:{user}:{offering}:{course}",),
        )
        return _sync(user, offering, course, token)


def _sync(user, offering, course, token):
    canvas = Canvas(token)
    canvas.get(f"courses/{course}")
    keys, results, errors = [], [], []
    for kind, endpoint in [("canvas_page", "pages"), ("canvas_file", "files")]:
        for obj in canvas.items(f"courses/{course}/{endpoint}"):
            cid = str(obj["url"] if kind == "canvas_page" else obj["id"])
            key = f"{settings.canvas_url}:{course}:{kind}:{cid}"
            if obj.get("published") is False or obj.get("hidden_for_user") or obj.get("locked_for_user"):
                continue
            name = obj.get("display_name", "")
            if kind == "canvas_file" and not name.lower().endswith((".pdf", ".pptx")):
                continue
            keys.append(key)
            try:
                if kind == "canvas_page":
                    page = canvas.get(f"courses/{course}/pages/{quote(cid, safe='')}").json()
                    if page.get("locked_for_user", True) or page.get("published") is False:
                        keys.remove(key)
                        continue
                    pages, title = [(1, plain(page.get("body")))], page["title"]
                    url = f"{settings.canvas_url}/courses/{course}/pages/{quote(cid, safe='')}"
                    updated = page.get("updated_at")
                else:
                    if obj.get("locked_for_user", True):
                        keys.remove(key)
                        continue
                    pages, title = parse(canvas.download(obj["url"]), name), name
                    url = f"{settings.canvas_url}/courses/{course}/files/{cid}"
                    updated = obj.get("updated_at")
                results.append(ingest(user, offering, key, title, kind, pages, url, course, cid, updated))
            except HTTPException as exc:
                errors.append({"resource": cid, "status": exc.status_code, "detail": exc.detail})
    if not errors:
        with connection() as conn:
            conn.execute(
                """DELETE FROM course_resources WHERE owner_id=%s AND offering_id=%s
                AND canvas_course_id=%s AND NOT(source_key=ANY(%s::text[]))""",
                (user, offering, course, keys),
            )
    return {"ingested": len(results), "errors": errors, "resources": results}


def structured(canvas, courses):
    import json

    facts = []
    for course in courses:
        for assignment in canvas.items(f"courses/{course}/assignments", {"include[]": "submission"}):
            if assignment.get("published") is False or assignment.get("locked_for_user", False):
                continue
            submission = assignment.get("submission") or {}
            facts.append(
                json.dumps(
                    {
                        "assignment": assignment["name"],
                        "course": course,
                        "due_at": assignment.get("due_at"),
                        "points_possible": assignment.get("points_possible"),
                        "score": submission.get("score"),
                        "grade": submission.get("grade"),
                        "state": submission.get("workflow_state"),
                        "feedback": [x.get("comment") for x in submission.get("submission_comments", [])],
                    }
                )
            )
            if len(facts) >= 100:
                return facts
    return facts
