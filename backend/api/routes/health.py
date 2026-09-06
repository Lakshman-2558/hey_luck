"""Health check route — liveness probe for local and future deployment."""

from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    """Return a simple status payload used by launchers and load balancers."""
    return {"status": "ok", "service": "hey-luck-backend"}
