"""Whether the service answers, for the container's health check."""

from typing import TypedDict

from fastapi import APIRouter

router: APIRouter = APIRouter()


class Health(TypedDict):
    status: str


@router.get("/health")
def health() -> Health:
    return {"status": "ok"}
