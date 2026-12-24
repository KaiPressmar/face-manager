import { useEffect, useRef, useState } from "react";
import { ActionButton } from "../shared/ActionButton";
import DialogFrame from "../shared/DialogFrame";
import {
  acceptPersonSuggestionsWithHistory,
  faceCropUrl,
  fetchLibraryIdentity,
  fetchPersonSuggestion,
  type PersonSuggestion,
} from "../../utils/api";
import { faceLabelText } from "../../utils/faceLabels";
import { listPersons } from "../../utils/personNames";
import PersonAssignment, { type PersonOption } from "../clusters/PersonAssignment";
import type { NavigateToFaceGroup } from "./FaceOverlay";
import type { GalleryImage } from "./FullscreenImageGallery";
import ManualFaceEditor from "./ManualFaceEditor";
import { prepareCorrection, saveGalleryFace } from "./galleryFaceActions";

type Target = { name: string; id?: number; proposal?: PersonSuggestion };

export default function GalleryFaceEditor({
  image,
  face,
  canAdjust = true,
  onClose,
  onSaved,
  onNavigateToCluster,
}: {
  image: GalleryImage;
  canAdjust?: boolean;
  face: GalleryImage["faces"][number];
  onClose: () => void;
  onSaved: (message: string) => void;
  onNavigateToCluster: NavigateToFaceGroup;
}) {
  const openGroup = () => {
    if (face.cluster_id === null) return;
    onClose();
    onNavigateToCluster(
      face.cluster_id,
      face.person_name,
      face.review_status === "active" ? undefined : face.review_status,
      undefined,
      image.id,
    );
  };
  const [people, setPeople] = useState<PersonOption[]>();
  const [libraryId, setLibraryId] = useState<string>();
  const [adjustment, setAdjustment] = useState<Awaited<ReturnType<typeof prepareCorrection>>>();
  const [preparing, setPreparing] = useState(false);
  const [proposal, setProposal] = useState<PersonSuggestion>();
  const uncertain = proposal && (proposal.proposal_kind === "hint" || !proposal.recommended);
  const [attempt, retry] = useState(0);
  const [failed, setFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [pending, setPending] = useState<Target | "unknown">();
  const cancel = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    setFailed(false);
    void fetchLibraryIdentity(controller.signal)
      .then((id) => {
        if (!controller.signal.aborted) setLibraryId(id);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    void listPersons()
      .then((persons) => {
        if (!controller.signal.aborted) setPeople(persons);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    if (
      !libraryId ||
      face.person_name ||
      face.cluster_id === null ||
      face.review_status !== "active"
    )
      return;
    const controller = new AbortController();
    void fetchPersonSuggestion(face.cluster_id, controller.signal, libraryId)
      .then((item) => {
        if (!controller.signal.aborted && item?.face_ids.includes(face.id)) setProposal(item);
      })
      .catch(() => {
        /* Optional, manual assignment remains available. */
      });
    return () => controller.abort();
  }, [libraryId, face]);

  async function adjustFrame() {
    if (!libraryId || preparing) return;
    setError("");
    setPreparing(true);
    try {
      setAdjustment(await prepareCorrection(image, face, libraryId));
    } catch (failure) {
      setError(
        failure instanceof Error ? failure.message : "Der Rahmen konnte nicht geladen werden.",
      );
    } finally {
      setPreparing(false);
    }
  }

  useEffect(() => {
    setError("");
    if (pending) cancel.current?.focus();
  }, [pending]);

  async function save() {
    if (!pending || !libraryId || saving) return;
    setSaving(true);
    setError("");
    const target = pending === "unknown" ? undefined : pending;
    try {
      if (target?.proposal) {
        const { cluster_id, person_id, proposal_token } = target.proposal;
        const result = await acceptPersonSuggestionsWithHistory([
          {
            cluster_id,
            person_id,
            proposal_token,
            face_ids: [face.id],
            scope: "detail",
          },
        ]);
        if (result.accepted_count !== 1)
          throw new Error("Der Vorschlag konnte nicht übernommen werden.");
      } else {
        await saveGalleryFace(
          image,
          face,
          libraryId,
          target ? "assign_person" : "mark_unknown_person",
          target,
        );
      }
      onSaved(target ? `Gesicht „${target.name}“ zugewiesen` : "Als unbekannt markiert");
    } catch (failure) {
      setError(
        failure instanceof Error
          ? failure.message
          : "Die Änderung konnte nicht gespeichert werden.",
      );
      setSaving(false);
    }
  }

  return (
    <>
      <div
        className="manual-face-backdrop"
        aria-hidden={adjustment ? true : undefined}
        onMouseDown={(event) => {
          if (event.target === event.currentTarget && !saving) onClose();
          // Keep the inline results in place until the pressed button receives its click.
          if (
            event.target instanceof Element &&
            event.target.closest("button") &&
            event.currentTarget.querySelector('[role="combobox"][aria-expanded="true"]')
          )
            event.preventDefault();
        }}
      >
        <DialogFrame
          title="Dieses Gesicht bearbeiten"
          className="manual-face-dialog gallery-face-editor"
          busy={saving}
          deferEscape={(target) =>
            target instanceof HTMLElement &&
            target.matches('[role="combobox"][aria-expanded="true"]')
          }
          onClose={pending ? () => setPending(undefined) : onClose}
          headerActions={
            <ActionButton variant="quiet" icon="close" disabled={saving} onClick={onClose}>
              Schließen
            </ActionButton>
          }
        >
          <div className="manual-face-content">
            <div className="gallery-face-summary">
              <img src={faceCropUrl(face.id)} alt="" />
              <div>
                <strong>{faceLabelText(face)}</strong>
                <small>{image.filename}</small>
              </div>
            </div>
            <div hidden={!!pending}>
              {proposal && (
                <div className="gallery-face-proposal" data-uncertain={uncertain}>
                  {proposal.reference_face_ids?.[0] && (
                    <img src={faceCropUrl(proposal.reference_face_ids[0])} alt="Vergleichsfoto" />
                  )}
                  <div>
                    <small>{uncertain ? "Unsicherer Vorschlag" : "Vorschlag"}</small>
                    <strong>{proposal.person_name}</strong>
                  </div>
                  <ActionButton
                    icon="check"
                    disabled={preparing}
                    onClick={() => setPending({ name: proposal.person_name, proposal })}
                  >
                    Vorschlag übernehmen
                  </ActionButton>
                </div>
              )}
              {proposal && <p>Andere Person auswählen</p>}
              <PersonAssignment
                people={people ?? []}
                peopleStatus={failed ? "error" : libraryId && people ? "ready" : "loading"}
                faceCount={1}
                busy={saving || preparing}
                wholeGroup={false}
                currentPersonName={face.person_name ?? undefined}
                onRetry={() => retry(attempt + 1)}
                onAssign={(name, id) => setPending({ name, id: id ?? undefined })}
              />
              <div className="manual-face-actions">
                {canAdjust && (
                  <ActionButton
                    icon="drawArea"
                    disabled={!libraryId}
                    aria-busy={preparing}
                    onClick={(event) => {
                      event.currentTarget.focus({ preventScroll: true });
                      void adjustFrame();
                    }}
                  >
                    {preparing ? "Rahmen wird geladen …" : "Rahmen bearbeiten"}
                  </ActionButton>
                )}
                {face.review_status !== "unknown_person" && (
                  <ActionButton
                    icon="unknown"
                    disabled={!libraryId || preparing}
                    onClick={() => setPending("unknown")}
                  >
                    Als unbekannt markieren
                  </ActionButton>
                )}
              </div>
              {error && !pending && <p role="alert">{error}</p>}
              {face.cluster_id !== null && (
                <div className="gallery-group-link">
                  <ActionButton
                    variant="quiet"
                    icon={face.review_status === "active" ? "people" : "archive"}
                    onClick={openGroup}
                  >
                    {face.review_status === "active" ? "Gesichtsgruppe öffnen" : "Im Archiv öffnen"}
                  </ActionButton>
                  <small>Alle Gesichter dieser Gruppe ansehen und gemeinsam bearbeiten</small>
                </div>
              )}
            </div>
            {pending && (
              <>
                <p>
                  {pending === "unknown"
                    ? "Dieses Gesicht als unbekannt ins Archiv verschieben?"
                    : pending.id || pending.proposal
                      ? `Dieses Gesicht „${pending.name}“ zuweisen?`
                      : `„${pending.name}“ neu anlegen und dieses Gesicht zuweisen?`}
                  {face.person_name &&
                    ` Die bisherige Zuordnung zu „${face.person_name}“ wird aufgehoben.`}{" "}
                  Andere Gesichter bleiben unverändert.
                </p>
                {error && <p role="alert">{error}</p>}
                <div className="manual-face-actions">
                  <ActionButton
                    icon="back"
                    ref={cancel}
                    disabled={saving}
                    onClick={() => setPending(undefined)}
                  >
                    Zurück
                  </ActionButton>
                  <ActionButton
                    variant="primary"
                    icon="check"
                    disabled={saving}
                    onClick={() => void save()}
                  >
                    {saving ? "Wird gespeichert …" : "Änderung speichern"}
                  </ActionButton>
                </div>
              </>
            )}
          </div>
        </DialogFrame>
      </div>
      {adjustment && (
        <ManualFaceEditor
          {...adjustment}
          onClose={() => setAdjustment(undefined)}
          onCorrected={() => onSaved("Gesichtsrahmen gespeichert")}
        />
      )}
    </>
  );
}
