"""A client of the HTTP API of one Grist document.

Grist itself is out of reach; every request goes through the gate in front of
it. Who asks depends on the headers: a service sends the API key of its service
account, a script on the workstation the password of the break-glass address.
"""

import base64
import json
import urllib.error
import urllib.request
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.client import HTTPException
from typing import Literal, NotRequired, TypedDict

type Method = Literal["GET", "POST", "PATCH", "DELETE"]
type Json = None | bool | int | float | str | Sequence[Json] | Mapping[str, Json]
# What Grist stores in one cell. A list starts with a letter for its type.
type Cell = None | bool | int | float | str | list[Cell]

DEFAULT_DOCUMENT: str = "stammdaten"
TIMEOUT_SECONDS: int = 60
# The answers whose text comes from Grist or from our access rules. In every
# other one it may repeat what was sent, so it goes into `detail` only.
EXPLAINED: frozenset[int] = frozenset({401, 403, 404})


class StoredRecord(TypedDict):
    id: int
    # The columns are those of the table that was asked for.
    fields: dict[str, Cell]


class Records(TypedDict):
    records: list[StoredRecord]


class Applied(TypedDict):
    retValues: list[Json]


class Memo(TypedDict):
    text: str


class ErrorDetails(TypedDict):
    # The messages of the access rules in grist/schema.yml.
    memos: NotRequired[list[Memo]]


class ErrorBody(TypedDict):
    error: NotRequired[str]
    details: NotRequired[ErrorDetails]


class Document(TypedDict):
    id: str


class GristError(Exception):
    """A refused or failed request; the message never holds a field value."""

    def __init__(self, message: str, status: int = 0, detail: str = "") -> None:
        super().__init__(message)
        self.status: int = status
        self.detail: str = detail


def reason(body: bytes) -> str:
    try:
        error: ErrorBody = json.loads(body)
        memos = error.get("details", {}).get("memos", [])
        parts = [error.get("error", ""), *(memo["text"] for memo in memos)]
        return "; ".join(part for part in parts if part)
    except (ValueError, AttributeError):
        return body.decode(errors="replace")[:300]


def refused(request: str, status: int, body: bytes) -> GristError:
    detail = reason(body)
    explanation = f": {detail}" if status in EXPLAINED and detail else ""
    return GristError(f"Grist: {request}: HTTP {status}{explanation}", status, detail)


@contextmanager
def json_expected(path: str) -> Iterator[None]:
    """A login page in the place of Grist's answer is an error too."""
    try:
        yield
    except ValueError:
        raise GristError(f"Grist: {path}: the answer is not JSON") from None


@dataclass
class GristClient:
    url: str
    # Header name to value.
    credentials: Mapping[str, str] = field(repr=False)
    document: str = DEFAULT_DOCUMENT
    document_id: str | None = None

    def request(self, method: Method, path: str, body: Json = None) -> bytes:
        request = urllib.request.Request(
            f"{self.url}/api{path}",
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json", **self.credentials},
        )
        name = f"{method} {path}"
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                content: bytes = response.read()
                return content
        except urllib.error.HTTPError as error:
            raise refused(name, error.code, error.read()) from None
        except urllib.error.URLError as error:
            raise GristError(f"Grist at {self.url}: {name}: {error.reason}") from None
        except (OSError, HTTPException) as error:
            raise GristError(
                f"Grist at {self.url}: {name}: {type(error).__name__}"
            ) from None

    def in_document(self, method: Method, path: str, body: Json = None) -> bytes:
        """A request inside the document. Grist wants its long id there."""
        if self.document_id is None:
            by_name = f"/docs/{self.document}"
            with json_expected(by_name):
                found: Document = json.loads(self.request("GET", by_name))
            self.document_id = found["id"]
        return self.request(method, f"/docs/{self.document_id}{path}", body)

    def records(self, table: str) -> list[StoredRecord]:
        """Every row of a table; Grist answers with all of them at once."""
        path = f"/tables/{table}/records"
        with json_expected(path):
            found: Records = json.loads(self.in_document("GET", path))
        return found["records"]

    def apply(self, actions: Sequence[Json]) -> list[Json]:
        """Several changes that all happen or none does."""
        with json_expected("/apply"):
            applied: Applied = json.loads(self.in_document("POST", "/apply", actions))
        return applied["retValues"]


def service_client(
    url: str, api_key: str, document: str = DEFAULT_DOCUMENT
) -> GristClient:
    return GristClient(url, {"Authorization": f"Bearer {api_key}"}, document)


def break_glass_client(
    url: str, name: str, password: str, document: str = DEFAULT_DOCUMENT
) -> GristClient:
    """The owner of the document, by the password the break-glass address asks for."""
    login = base64.b64encode(f"{name}:{password}".encode()).decode()
    return GristClient(url, {"Authorization": f"Basic {login}"}, document)
