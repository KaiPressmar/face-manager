"""Cluster list endpoints, answered from encoded JSON with ETag revalidation."""

from fastapi import APIRouter, Request, Response

from . import library
from ..services.cluster_overview import cluster_overview_json, cluster_summaries_json
from ..services.person_suggestions import get_person_suggestion_epoch


def _json(request: Request, etag: str, body: bytes) -> Response:
    # Browsers revalidate with If-None-Match; an unchanged list costs no transfer or parsing.
    headers = {"ETag": etag, "Cache-Control": "no-cache"}
    match = request.headers.get("if-none-match", "")
    if etag in (candidate.strip().removeprefix("W/") for candidate in match.split(",")):
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type="application/json", headers=headers)


def create_clusters_overview_router():
    router = APIRouter(prefix="/api")

    @router.get("/clusters")
    def api_clusters(request: Request):
        """List compact cluster summaries for the sidebar."""
        etag, body = cluster_summaries_json()
        return _json(request, etag, body)

    @router.get("/clusters-overview")
    def api_clusters_overview(request: Request, first_cluster: bool = False):
        """Return the cluster-page bootstrap payload in a single round trip.

        The faces of the largest group are included only on request; the page
        loads them like any other group otherwise.
        """
        generation = library.get_generation()
        etag, body = cluster_overview_json(get_person_suggestion_epoch(), include_first_cluster=first_cluster)
        library.get_generation(generation)
        return _json(request, etag, body)

    return router
