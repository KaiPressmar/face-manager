import type { MouseEvent, ReactNode } from "react";
import type { ClusterNavigationTarget } from "../../App";
import { useApiResource } from "../../hooks/useApiResource";
import { faceCropUrl, fetchAssignmentReview, fetchPersonSuggestions } from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";
import { navigationHash } from "../../utils/navigation";
import { caseTitle } from "./assignmentReviewLabels";
import "./person-review-overview.css";

type Destination = Omit<ClusterNavigationTarget, "token">;
const PREVIEW_LIMIT = 3;

function refreshAfterClusterChange(_: string, event?: { reason?: string }) {
  if (event?.reason === "database_import") return "reset" as const;
  return event?.reason !== "background_progress" && event?.reason !== "library_identity";
}

function ReviewLink({ target, onNavigate, children, className }: {
  target: Destination;
  onNavigate: (target: Destination) => void;
  children: ReactNode;
  className?: string;
}) {
  function follow(event: MouseEvent<HTMLAnchorElement>) {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const scrollPane = event.currentTarget.closest<HTMLElement>(".page-content");
    onNavigate(target);
    scrollPane?.scrollTo({ top: 0 });
  }
  return <a className={className} href={navigationHash({ page: "review", ...target })} onClick={follow}>{children}</a>;
}

function Crops({ ids }: { ids: number[] }) {
  return <span className="person-review-overview__crops" aria-hidden="true">
    {ids.map((id) => <img key={id} alt="" loading="lazy" src={faceCropUrl(id)}
      onError={(event) => { event.currentTarget.hidden = true; }} />)}
  </span>;
}

function PreviewState({ error, waiting, empty, retry }: {
  error: string;
  waiting: boolean;
  empty: string;
  retry: () => void;
}) {
  if (error) return <p role="status">{error} <button type="button" className="secondary-button" onClick={retry}>Erneut laden</button></p>;
  return <p role={waiting ? "status" : undefined}>{waiting ? "Wird gesucht …" : empty}</p>;
}

export default function PersonReviewOverview({ personId, onNavigate }: {
  personId: number;
  onNavigate: (target: Destination) => void;
}) {
  const suggestions = useApiResource(
    `person-suggestions:${personId}`,
    (signal) => fetchPersonSuggestions(signal, { personId, limit: PREVIEW_LIMIT }),
    { topics: ["person-suggestions", "clusters"], shouldReload: refreshAfterClusterChange, debounceMs: 200 },
  );
  const findings = useApiResource(
    `assignment-findings:${personId}`,
    (signal) => fetchAssignmentReview({ personId, includeArchive: false, limit: PREVIEW_LIMIT, signal }),
    { topics: ["assignment-review", "clusters"], shouldReload: refreshAfterClusterChange, debounceMs: 200 },
  );
  const proposals = (suggestions.data?.items ?? []).filter((item) => item.person_id === personId).slice(0, PREVIEW_LIMIT);
  const hints = (findings.data?.items ?? []).filter((item) => item.person_id === personId
    && item.kind !== "archive" && item.kind !== "profile_comparison").slice(0, PREVIEW_LIMIT);
  const suggestionTarget = { reviewView: "suggestions", personId } as const;
  const findingTarget = { reviewView: "assignments", personId } as const;

  return <div className="person-review-overview">
    <section aria-label="Passende Gesichter">
      <header><h2>Passende Gesichter</h2>
        <ReviewLink target={suggestionTarget} onNavigate={onNavigate}>Alle Vorschläge</ReviewLink>
      </header>
      {proposals.length ? <ul>
        {proposals.map((item) => <li key={item.cluster_id}>
          <ReviewLink className="person-review-overview__item"
            target={{ ...suggestionTarget, proposal: { kind: "person", clusterId: item.cluster_id } }} onNavigate={onNavigate}>
            <Crops ids={item.preview_face_ids.slice(0, 2)} />
            <span>{countWithLabel(item.face_ids.length, "ähnliches Gesicht", "ähnliche Gesichter")}</span>
          </ReviewLink>
        </li>)}
      </ul> : <PreviewState error={suggestions.error} waiting={suggestions.loading || !!suggestions.data?.pending}
        empty="Keine passenden Gesichter vorgeschlagen." retry={suggestions.reload} />}
    </section>
    <section aria-label="Auffällige Zuordnungen">
      <header><h2>Auffällige Zuordnungen</h2>
        <ReviewLink target={findingTarget} onNavigate={onNavigate}>Alle Prüfhinweise</ReviewLink>
      </header>
      {hints.length ? <ul>
        {hints.map((item) => <li key={item.id}>
          <ReviewLink className="person-review-overview__item"
            target={{ ...findingTarget, assignmentCaseId: item.id }} onNavigate={onNavigate}>
            <Crops ids={item.faces.slice(0, 2).map((face) => face.face_id)} />
            <span>{caseTitle(item)}</span>
          </ReviewLink>
        </li>)}
      </ul> : <PreviewState error={findings.error} waiting={findings.loading || !!findings.data?.background_status?.pending}
        empty={findings.data?.complete === false || findings.data?.comparison_limited
          ? "Im geprüften Teil sind keine Zuordnungen aufgefallen." : "Keine auffälligen Zuordnungen gefunden."}
        retry={findings.reload} />}
    </section>
  </div>;
}
