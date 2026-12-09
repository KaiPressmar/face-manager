"""HTTP endpoint that starts a full re-clustering."""

from fastapi import APIRouter


def create_reclustering_router(safe_cluster_mutation, idle_recluster_scheduler, schedule_full_recluster):
    router = APIRouter()

    @router.post("/api/clusters/recluster")
    @safe_cluster_mutation
    def api_recluster_clusters():
        """Schedule a full rebuild including each person's internal subclusters.

        The request is always accepted: if an import currently holds the writer the
        task is queued and starts on its own once the import finishes.
        """
        idle_recluster_scheduler.clear()
        task = schedule_full_recluster("manual_recluster")
        status = task.get("status") if task else "noop"
        return {"scheduled": task is not None, "status": status, "task": task}

    return router
