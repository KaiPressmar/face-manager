"""Cluster list endpoints, answered from encoded JSON with ETag revalidation and opt-in gzip."""

from fastapi import APIRouter, Request

from . import library
from ..services.cluster_overview import cluster_overview_json, cluster_summaries_json
from ..services.http_compress import json_response
from ..services.person_suggestions import get_person_suggestion_epoch


def create_clusters_overview_router():
    router = APIRouter(prefix="/api")

    @router.get("/clusters")
    def api_clusters(request: Request):
        """List compact cluster summaries for the sidebar."""
        return json_response(request, cluster_summaries_json())

    @router.get("/clusters-overview")
    def api_clusters_overview(request: Request, first_cluster: bool = False):
        """Return the cluster-page bootstrap payload in a single round trip.

        The faces of the largest group are included only on request; the page
        loads them like any other group otherwise.
        """
        generation = library.get_generation()
        encoded = cluster_overview_json(get_person_suggestion_epoch(), include_first_cluster=first_cluster)
        library.get_generation(generation)
        return json_response(request, encoded)

    return router
