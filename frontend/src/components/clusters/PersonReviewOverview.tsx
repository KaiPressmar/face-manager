import type { MouseEvent, ReactNode } from "react";
import type { ClusterNavigationTarget } from "../../App";
import { useApiResource } from "../../hooks/useApiResource";
import { useDelayedFlag } from "../../hooks/useDelayedFlag";
import { faceCropUrl, fetchAssignmentReview, fetchPersonSuggestions } from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";
import { changesPersonReview } from "../../utils/personEvents";
import { usePersonLabeler } from "../../utils/personNames";
import { navigationHash } from "../../utils/navigation";
import {
  countFlagged,
  foreignGroupSummary,
  isFlagged,
  OUTLIER_PAGE_SIZE,
} from "../../utils/personOutliers";
import { fetchPersonOutliers } from "../../utils/personOutliersApi";
import GlossaryHint from "../shared/GlossaryHint";
import { facesThatMightNotFit, REVIEW_TERMS } from "../shared/reviewTerms";
import { caseTitle } from "./assignmentReviewLabels";
import "./person-review-overview.css";

type Destination = Omit<ClusterNavigationTarget, "token">;
const PREVIEW_LIMIT = 3;

/** Only changes that can alter this person's previews reload them; the topics of the review worker always do. */
function refreshAfterClusterChange(topic: string, event?: { reason?: string }) {
  if (topic !== "clusters") return true;
  if (event?.reason === "database_import") return "reset" as const;
  return changesPersonReview(event?.reason);
}

/** One burst of events (an accept, its echo, the recomputation) loads each preview once. */
const BURST_MS = 600;

function ReviewLink({
  target,
  onNavigate,
  children,
  className,
}: {
  target: Destination;
  onNavigate: (target: Destination) => void;
  children: ReactNode;
  className?: string;
}) {
  function follow(event: MouseEvent<HTMLAnchorElement>) {
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey ||
      event.altKey
    )
      return;
    event.preventDefault();
    const scrollPane = event.currentTarget.closest<HTMLElement>(".page-content");
    onNavigate(target);
    scrollPane?.scrollTo({ top: 0 });
  }
  return (
    <a className={className} href={navigationHash({ page: "review", ...target })} onClick={follow}>
      {children}
    </a>
  );
}

function Crops({ ids }: { ids: number[] }) {
  return (
    <span className="person-review-overview__crops" aria-hidden="true">
      {ids.map((id) => (
        <img
          key={id}
          alt=""
          loading="lazy"
          src={faceCropUrl(id)}
          onError={(event) => {
            event.currentTarget.hidden = true;
          }}
        />
      ))}
    </span>
  );
}

/** Shown when a check keeps running longer than a moment; the earlier result stays visible meanwhile. */
const BACKGROUND_WAIT_TEXT =
  "Die Prüfung läuft noch im Hintergrund und kann bei großen Bibliotheken einige Minuten dauern.";

function PreviewState({
  error,
  waiting,
  refreshing,
  empty,
  retry,
}: {
  error: string;
  waiting: boolean;
  /** An earlier result exists and is being updated. */
  refreshing: boolean;
  empty: string;
  retry: () => void;
}) {
  const explain = useDelayedFlag(waiting);
  if (error)
    return (
      <p role="status">
        {error}{" "}
        <button type="button" className="secondary-button" onClick={retry}>
          Erneut laden
        </button>
      </p>
    );
  if (!waiting) return <p>{empty}</p>;
  // The explanation announces itself once, when it appears; the short wait stays silent.
  if (explain)
    return (
      <p role="status">
        {refreshing ? `${BACKGROUND_WAIT_TEXT} Bisher ohne Treffer.` : BACKGROUND_WAIT_TEXT}
      </p>
    );
  return <p>{refreshing ? "Hinweise werden aktualisiert …" : "Wird gesucht …"}</p>;
}

/** A note under a list that is shown from an earlier result while a newer check still runs. */
function UpdatingNote({ waiting }: { waiting: boolean }) {
  const explain = useDelayedFlag(waiting);
  return explain ? (
    <p className="person-review-overview__note" role="status">
      Wird im Hintergrund aktualisiert. Die gezeigten Einträge stammen aus der letzten Prüfung.
    </p>
  ) : null;
}

export default function PersonReviewOverview({
  personId,
  onNavigate,
}: {
  personId: number;
  onNavigate: (target: Destination) => void;
}) {
  const suggestions = useApiResource(
    `person-suggestions:${personId}`,
    (signal) => fetchPersonSuggestions(signal, { personId, limit: PREVIEW_LIMIT }),
    {
      topics: ["person-suggestions", "clusters"],
      shouldReload: refreshAfterClusterChange,
      debounceMs: BURST_MS,
    },
  );
  const findings = useApiResource(
    `assignment-findings:${personId}`,
    (signal) =>
      fetchAssignmentReview({ personId, includeArchive: false, limit: PREVIEW_LIMIT, signal }),
    {
      topics: ["assignment-review", "clusters"],
      shouldReload: refreshAfterClusterChange,
      debounceMs: BURST_MS,
    },
  );
  const outliers = useApiResource(
    `person-outliers-overview:${personId}`,
    (signal) => fetchPersonOutliers(personId, { limit: OUTLIER_PAGE_SIZE, signal }),
    {
      topics: ["person-suggestions", "clusters"],
      shouldReload: refreshAfterClusterChange,
      debounceMs: BURST_MS,
    },
  );
  const suggestionsWaiting = suggestions.loading || !!suggestions.data?.pending;
  const findingsWaiting = findings.loading || !!findings.data?.background_status?.pending;
  const outliersWaiting = outliers.loading || !!outliers.data?.pending;
  const flaggedFaces = (outliers.data?.items ?? []).filter(isFlagged);
  const flaggedCount = countFlagged(outliers.data?.items ?? []);
  // Only the first page is ranked here; when it is all flagged there may be more behind it.
  const flaggedMore =
    flaggedCount === OUTLIER_PAGE_SIZE && (outliers.data?.total ?? 0) > OUTLIER_PAGE_SIZE;
  const labelOf = usePersonLabeler();
  const foreignSummary = foreignGroupSummary(
    outliers.data?.foreign_group_count ?? 0,
    outliers.data?.foreign_face_count ?? 0,
    outliers.data ? labelOf(outliers.data.person_name) : "",
  );
  const proposals = (suggestions.data?.items ?? [])
    .filter((item) => item.person_id === personId)
    .slice(0, PREVIEW_LIMIT);
  const hints = (findings.data?.items ?? [])
    .filter(
      (item) =>
        item.person_id === personId &&
        item.kind !== "archive" &&
        item.kind !== "profile_comparison",
    )
    .slice(0, PREVIEW_LIMIT);
  const suggestionTarget = { reviewView: "suggestions", personId } as const;
  const findingTarget = { reviewView: "assignments", personId } as const;
  const outlierTarget = {
    reviewView: "assignments",
    personId,
    assignmentMode: "outliers",
  } as const;

  return (
    <div className="person-review-overview">
      <section aria-label="Passende Gesichter">
        <header>
          <span className="person-review-overview__title">
            <h2>Passende Gesichter</h2>
            <GlossaryHint term="suggestions" />
          </span>
          <ReviewLink target={suggestionTarget} onNavigate={onNavigate}>
            Alle Vorschläge
          </ReviewLink>
        </header>
        {proposals.length ? (
          <>
            <ul>
              {proposals.map((item) => (
                <li key={item.cluster_id}>
                  <ReviewLink
                    className="person-review-overview__item"
                    target={{
                      ...suggestionTarget,
                      proposal: { kind: "person", clusterId: item.cluster_id },
                    }}
                    onNavigate={onNavigate}
                  >
                    <Crops ids={item.preview_face_ids.slice(0, 2)} />
                    <span>
                      {countWithLabel(
                        item.face_ids.length,
                        "ähnliches Gesicht",
                        "ähnliche Gesichter",
                      )}
                    </span>
                  </ReviewLink>
                </li>
              ))}
            </ul>
            <UpdatingNote waiting={suggestionsWaiting} />
          </>
        ) : (
          <PreviewState
            error={suggestions.error}
            waiting={suggestionsWaiting}
            refreshing={suggestions.data !== undefined}
            empty="Keine passenden Gesichter vorgeschlagen."
            retry={suggestions.reload}
          />
        )}
      </section>
      <section aria-label={REVIEW_TERMS.possibleErrors.label}>
        <header>
          <span className="person-review-overview__title">
            <h2>{REVIEW_TERMS.possibleErrors.label}</h2>
            <GlossaryHint term="possibleErrors" />
          </span>
          <ReviewLink target={findingTarget} onNavigate={onNavigate}>
            {REVIEW_TERMS.allToReview.label}
          </ReviewLink>
        </header>
        {hints.length ? (
          <>
            <ul>
              {hints.map((item) => (
                <li key={item.id}>
                  <ReviewLink
                    className="person-review-overview__item"
                    target={{ ...findingTarget, assignmentCaseId: item.id }}
                    onNavigate={onNavigate}
                  >
                    <Crops ids={item.faces.slice(0, 2).map((face) => face.face_id)} />
                    <span>{caseTitle(item)}</span>
                  </ReviewLink>
                </li>
              ))}
            </ul>
            <UpdatingNote waiting={findingsWaiting} />
          </>
        ) : (
          <PreviewState
            error={findings.error}
            waiting={findingsWaiting}
            refreshing={findings.data !== undefined}
            empty={
              findings.data?.complete === false || findings.data?.comparison_limited
                ? "Im geprüften Teil wurden keine möglichen Fehler gefunden."
                : "Keine möglichen Fehler gefunden."
            }
            retry={findings.reload}
          />
        )}
      </section>
      <section aria-label={REVIEW_TERMS.faceFit.label}>
        <header>
          <span className="person-review-overview__title">
            <h2>{REVIEW_TERMS.faceFit.label}</h2>
            <GlossaryHint term="faceFit" />
          </span>
          <ReviewLink target={outlierTarget} onNavigate={onNavigate}>
            {REVIEW_TERMS.leastCertainFirst.label}
          </ReviewLink>
        </header>
        {flaggedFaces.length || foreignSummary ? (
          <>
            <ul>
              <li>
                <ReviewLink
                  className="person-review-overview__item"
                  target={outlierTarget}
                  onNavigate={onNavigate}
                >
                  <Crops ids={flaggedFaces.slice(0, 2).map((item) => item.face_id)} />
                  <span>
                    {foreignSummary
                      ? foreignSummary
                      : flaggedMore
                        ? `Mehr als ${facesThatMightNotFit(flaggedCount)}`
                        : facesThatMightNotFit(flaggedCount)}
                  </span>
                </ReviewLink>
              </li>
            </ul>
            <UpdatingNote waiting={outliersWaiting} />
          </>
        ) : (
          <PreviewState
            error={outliers.error}
            waiting={outliersWaiting}
            refreshing={outliers.data !== undefined}
            empty="Kein Gesicht fällt als unpassend auf."
            retry={outliers.reload}
          />
        )}
      </section>
    </div>
  );
}
