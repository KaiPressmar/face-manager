import type { UbuntuInstallResult } from "../../utils/api";

const OUTCOMES = {
  pending:
    "Für diesen Installationsversuch wurde noch kein Abschluss gemeldet. Prüfe das Terminal.",
  installed: "APT hat die Installation abgeschlossen.",
  shutdown_timeout: "Face Manager hat sich vor Ablauf der Wartezeit nicht geschlossen.",
  checksum_failed: "Das Installationspaket konnte im Terminal nicht verifiziert werden.",
  apt_failed: "APT konnte das Paket nicht installieren oder die Installation wurde abgebrochen.",
} satisfies Record<UbuntuInstallResult["status"], string>;

export default function UbuntuUpdateOutcome({ result }: { result?: UbuntuInstallResult | null }) {
  if (!result) return null;
  const failed = result.status !== "installed" && result.status !== "pending";
  return (
    <p role={failed ? "alert" : "status"}>
      Letzter Ubuntu-Installationsversuch für Version {result.version}. {OUTCOMES[result.status]}{" "}
      {result.status === "apt_failed" && `APT-Status ${result.exit_code}.`}
    </p>
  );
}
