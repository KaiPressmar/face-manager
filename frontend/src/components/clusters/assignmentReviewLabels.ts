import type { AssignmentReviewCase } from "../../utils/api";

export const assignmentReviewKinds = {
  archive: [
    "Frühere Aussortierung",
    "Eine Sicherung enthält für denselben Gesichtsausschnitt einen früheren Archivstatus.",
  ],
  same_photo: [
    "Mehrfach auf demselben Foto",
    "Mehrere Gesichter desselben Fotos sind derselben Person zugeordnet. Prüfe die Ausschnitte im Foto.",
  ],
  similar_name: [
    "Ähnliche Personennamen",
    "Die Namen ähneln sich und die Vergleichsbilder zeigen Ähnlichkeiten. Prüfe vor Änderungen beide Profile.",
  ],
  outlier: [
    "Ungewöhnliches Gesicht in einer Gruppe",
    "Das Gesicht weicht von den Vergleichsgesichtern ab. Licht, Perspektive oder Alter können das erklären.",
  ],
  recurrence: [
    "Wiederholte Korrekturen",
    "Bei ähnlichen Ausschnitten gab es frühere Korrekturen. Prüfe die aktuelle Zuordnung im Foto.",
  ],
  weak_pair: [
    "Zweiergruppe mit wenig Vergleichsmaterial",
    "Diese Gruppe enthält zwei ähnliche Aufnahmen. Weitere Vergleichsfotos in der Gruppe fehlen.",
  ],
  unnamed_copy_conflict: [
    "Getrennte Gesichter auf demselben Foto",
    "Die getrennten Ausschnitte liegen in derselben unbenannten Gruppe. Öffne die Originalfotos oder prüfe die Gruppe.",
  ],
  profile_comparison: [
    "Unterschiedliche Aufnahmen im Profil",
    "Beide Teilgruppen gehören zum selben Profil. Die Aufnahmen können dieselbe Person in unterschiedlichen Jahren oder aus anderen Blickwinkeln zeigen.",
  ],
} as const;

export function caseTitle(item: AssignmentReviewCase) {
  switch (item.reason_code) {
    case "conflicting_backup_evidence":
      return "Widersprüchlicher Sicherungshinweis";
    case "unusual_cluster":
      return "Ungewöhnliche Gesichtsgruppe";
    case "mixed_cluster_pair":
      return "Zwei ungewöhnliche Gesichter in einer Gruppe";
    case "distinct_faces_exact_photo_copies":
      return "Getrennte Gesichter auf Kopien desselben Fotos";
    case "distinct_faces_unnamed_exact_copies":
      return "Getrennte Gesichter auf Kopien desselben Fotos";
    case "trusted_profile_conflict":
      return "Möglicher Widerspruch zu bestätigten Referenzen";
    default:
      return assignmentReviewKinds[item.kind][0];
  }
}

export function caseQuestion(item: AssignmentReviewCase): string {
  switch (item.kind) {
    case "archive":
      return "Früheren Archivstatus wiederherstellen?";
    case "same_photo":
      return "Zeigen die Ausschnitte dieselbe Person?";
    case "similar_name":
    case "profile_comparison":
      return "Ist das dieselbe Person?";
    case "outlier":
    case "recurrence":
      return "Passt dieses Gesicht zur Person?";
    case "weak_pair":
    case "unnamed_copy_conflict":
      return "Gehören diese Gesichter zusammen?";
  }
}
