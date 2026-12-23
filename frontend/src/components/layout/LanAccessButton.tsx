import { useEffect, useId, useMemo, useRef, useState, type FormEvent, type RefObject } from "react";
import { createPortal } from "react-dom";
import qrcode from "qrcode-generator";
import { useModalFocus } from "../../hooks/useModalFocus";
import { copyTextToClipboard } from "../../utils/clipboard";
import "./lan-access.css";

type LanCommand =
  "status" | "start" | "invite" | "approve" | "reject" | "revoke" | "rename" | "stop";
type LanPayload = { target?: string; id?: string; name?: string };

type LanInvitation = { url: string; expiresAt: string };
type PendingDevice = { id: string; name: string; code: string };
type LanDevice = { id: string; name: string; connected: boolean; lastSeenAt: string };

type LanStatus = {
  available: boolean;
  active: boolean;
  error?: string;
  expiresAt?: string;
  invitation?: LanInvitation | null;
  pending?: PendingDevice[];
  devices?: LanDevice[];
};

type LanApi = { lan_access(command: LanCommand, payload?: LanPayload): Promise<LanStatus> };

const DEFAULT_TARGET = "#/bilder";
const TITLE = "Auf anderem Gerät öffnen";
const timeFormat = new Intl.DateTimeFormat("de-DE", { timeStyle: "short" });

export function lanApi() {
  const api = (window as Window & { pywebview?: { api?: LanApi } }).pywebview?.api;
  return typeof api?.lan_access === "function" ? api : undefined;
}

function currentTarget(hash: string) {
  if (
    /^#\/(?:bilder\/foto\/[1-9]\d*|weltkarte(?:\/foto\/[1-9]\d*)?|gesichter-pruefen\/(?:verzeichnis|person\/[1-9]\d*))$/.test(
      hash,
    )
  ) {
    return hash;
  }
  return DEFAULT_TARGET;
}

function currentBrowserTarget() {
  return currentTarget(window.location.hash);
}

function timeLabel(value?: string) {
  const date = new Date(value ?? "");
  return Number.isFinite(date.getTime()) ? timeFormat.format(date) : undefined;
}

function qrImage(url: string) {
  const code = qrcode(0, "M");
  code.addData(url);
  code.make();
  return code.createDataURL(5, 20);
}

type SendCommand = (
  command: Exclude<LanCommand, "status">,
  payload?: LanPayload,
) => Promise<boolean>;

function DeviceList({
  devices,
  connected,
  busy,
  send,
}: {
  devices: LanDevice[];
  connected: number;
  busy: boolean;
  send: SendCommand;
}) {
  const [editing, setEditing] = useState<{ id: string; name: string }>();
  const heading = useId();

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const name = editing?.name.trim();
    if (!editing || !name) return;
    if (await send("rename", { id: editing.id, name })) setEditing(undefined);
  };

  return (
    <section className="lan-access__section" aria-labelledby={heading}>
      <h3 id={heading}>Verbundene Geräte</h3>
      <p>
        {connected} verbunden · {devices.length} gekoppelt
      </p>
      {!devices.length && <p>Es ist noch kein Gerät gekoppelt.</p>}
      <ul className="lan-access__devices">
        {devices.map((device) => {
          const lastSeen = timeLabel(device.lastSeenAt);
          return (
            <li key={device.id}>
              {editing?.id === device.id ? (
                <form className="lan-access__rename" onSubmit={(event) => void save(event)}>
                  <label>
                    Gerätename
                    <input
                      value={editing.name}
                      maxLength={60}
                      required
                      disabled={busy}
                      onChange={(event) => setEditing({ id: device.id, name: event.target.value })}
                    />
                  </label>
                  <div className="lan-access__actions">
                    <button
                      type="submit"
                      className="secondary-button"
                      disabled={busy || !editing.name.trim()}
                    >
                      Speichern
                    </button>
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={busy}
                      onClick={() => setEditing(undefined)}
                    >
                      Abbrechen
                    </button>
                  </div>
                </form>
              ) : (
                <>
                  <div className="lan-access__device-copy">
                    <strong>{device.name}</strong>
                    <span>
                      {device.connected
                        ? "Verbunden"
                        : lastSeen
                          ? `Zuletzt aktiv um ${lastSeen}`
                          : "Derzeit nicht verbunden"}
                    </span>
                  </div>
                  <div className="lan-access__actions">
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={busy}
                      aria-label={`${device.name} umbenennen`}
                      onClick={() => setEditing({ id: device.id, name: device.name })}
                    >
                      Umbenennen
                    </button>
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={busy}
                      aria-label={`${device.name} trennen`}
                      onClick={() => void send("revoke", { id: device.id })}
                    >
                      Gerät trennen
                    </button>
                  </div>
                </>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function LanDialog({
  status,
  target,
  busy,
  error,
  onClose,
  send,
  trigger,
}: {
  status?: LanStatus;
  target: string;
  busy: boolean;
  error: string;
  onClose: () => void;
  send: SendCommand;
  trigger: RefObject<HTMLButtonElement>;
}) {
  const dialog = useRef<HTMLElement>(null);
  const titleId = useId();
  const [openCurrentView, setOpenCurrentView] = useState(target !== DEFAULT_TARGET);
  const [copy, setCopy] = useState<{ url: string; error: boolean }>();
  const invitation = status?.invitation;
  const pending = status?.pending ?? [];
  const devices = status?.devices ?? [];
  const connected = devices.filter((entry) => entry.connected).length;
  const expiresAt = timeLabel(status?.expiresAt);
  const inviteExpiresAt = timeLabel(invitation?.expiresAt);
  const requestedTarget = openCurrentView ? target : DEFAULT_TARGET;
  const qrUrl = useMemo(() => {
    if (!invitation?.url) return undefined;
    try {
      return qrImage(invitation.url);
    } catch {
      return undefined;
    }
  }, [invitation?.url]);

  useModalFocus(dialog, onClose, true, true, undefined, undefined, trigger);

  const copyLink = async () => {
    if (!invitation?.url) return;
    try {
      await copyTextToClipboard(invitation.url);
      setCopy({ url: invitation.url, error: false });
    } catch {
      setCopy({ url: invitation.url, error: true });
    }
  };

  return createPortal(
    <div className="lan-access__overlay">
      <section
        ref={dialog}
        className="lan-access__dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <header className="lan-access__header">
          <h2 id={titleId}>{TITLE}</h2>
          <button type="button" className="secondary-button" onClick={onClose}>
            Schließen
          </button>
        </header>
        <div className="lan-access__body">
          {!status && !error && <p role="status">Verbindung wird geprüft …</p>}
          {error && (
            <p className="lan-access__error" role="alert">
              {error}
            </p>
          )}
          {status?.available === false && !error && (
            <p>Der WLAN-Zugang ist derzeit auf diesem Rechner nicht verfügbar.</p>
          )}
          {status && !status.active && (
            <>
              <p>
                Öffne Face Manager auf einem Handy oder Tablet im selben Heimnetz. Zugelassene
                Geräte sehen Fotos, Personennamen und Kartenorte der aktiven Bibliothek und können
                Favoriten ändern.
              </p>
              <p>
                Das Handy lädt die Verbindungsseite aus dem Internet. Face Manager überträgt die
                Bibliotheksdaten direkt zwischen deinen Geräten. Lass Face Manager auf diesem
                Rechner geöffnet.
              </p>
            </>
          )}
          {status?.active && (
            <p>
              Freigabe aktiv{expiresAt ? ` bis ${expiresAt} Uhr` : ""}. Neue Geräte brauchen deine
              Zustimmung.
            </p>
          )}
          <span className="lan-access__announcement" role="status">
            {pending.length > 0 ? "Neues Gerät möchte sich verbinden." : ""}
          </span>
          {pending.map((request, index) => (
            <section key={request.id} className="lan-access__section lan-access__request">
              <h3 data-initial-focus={index === 0 ? true : undefined} tabIndex={-1}>
                Neues Gerät verbinden?
              </h3>
              <p>
                {request.name} möchte zugreifen. Prüfe, ob auf deinem anderen Gerät derselbe Code
                erscheint.
              </p>
              <p className="lan-access__code" aria-label={`Vergleichscode ${request.code}`}>
                {request.code}
              </p>
              <p>
                Das Gerät kann Fotos, Personennamen und Kartenorte der gesamten aktiven Bibliothek
                sehen und Favoriten ändern.
              </p>
              <div className="lan-access__actions">
                <button
                  type="button"
                  className="neon-button"
                  disabled={busy}
                  onClick={() => void send("approve", { id: request.id })}
                >
                  Zulassen
                </button>
                <button
                  type="button"
                  className="secondary-button"
                  disabled={busy}
                  onClick={() => void send("reject", { id: request.id })}
                >
                  Ablehnen
                </button>
              </div>
            </section>
          ))}
          {invitation && !pending.length && (
            <section className="lan-access__section lan-access__invitation">
              <h3>Einladung zum Verbinden</h3>
              <p>
                Scanne den QR-Code mit der Handykamera oder öffne den Link im Browser. Erlaube den
                Zugriff auf das lokale Netzwerk, falls dein Browser danach fragt.
              </p>
              {qrUrl && (
                <img className="lan-access__qr" src={qrUrl} alt="QR-Code für diese Einladung" />
              )}
              {inviteExpiresAt && <p>Einladung gültig bis {inviteExpiresAt} Uhr</p>}
              <label className="lan-access__link">
                Einladungslink
                <input value={invitation.url} readOnly onFocus={(event) => event.target.select()} />
              </label>
              <button type="button" className="secondary-button" onClick={() => void copyLink()}>
                Link kopieren
              </button>
              <span role="status">
                {copy?.url === invitation.url &&
                  (copy.error
                    ? "Kopieren fehlgeschlagen. Du kannst den Link im Feld auswählen."
                    : "Link kopiert.")}
              </span>
            </section>
          )}
          {status?.available && !invitation && !pending.length && (
            <div className="lan-access__actions">
              {target !== DEFAULT_TARGET && (
                <label className="lan-access__target">
                  <input
                    type="checkbox"
                    checked={openCurrentView}
                    disabled={busy}
                    onChange={(event) => setOpenCurrentView(event.target.checked)}
                  />{" "}
                  Aktuelle Ansicht öffnen
                </label>
              )}
              <button
                type="button"
                className="neon-button"
                disabled={busy}
                onClick={() =>
                  void send(status.active ? "invite" : "start", { target: requestedTarget })
                }
              >
                {status.active
                  ? devices.length
                    ? "Weiteres Gerät verbinden"
                    : "Neue Einladung erstellen"
                  : "Freigabe starten"}
              </button>
            </div>
          )}
          {status?.active && (
            <>
              <DeviceList devices={devices} connected={connected} busy={busy} send={send} />
              <details className="lan-access__section">
                <summary>Verbindungsprobleme?</summary>
                <p>
                  Prüfe, ob beide Geräte im selben Heimnetz sind, die Verbindungsseite lädt und der
                  Browser auf das lokale Netzwerk zugreifen darf. Ein Gastnetz, ein VPN oder eine
                  Firewall kann die Geräte voneinander trennen.
                </p>
              </details>
              <footer className="lan-access__actions">
                <button
                  type="button"
                  className="secondary-button"
                  disabled={busy}
                  onClick={() => void send("stop")}
                >
                  Freigabe beenden
                </button>
              </footer>
            </>
          )}
        </div>
      </section>
    </div>,
    document.body,
  );
}

export default function LanAccessButton() {
  const [hasBridge, setHasBridge] = useState(() => Boolean(lanApi()));
  const [status, setStatus] = useState<LanStatus>();
  const [target, setTarget] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [readError, setReadError] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const mutating = useRef(false);
  const revision = useRef(0);
  const active = Boolean(status?.active);
  const open = target !== undefined;
  const connected = status?.devices?.filter((device) => device.connected).length ?? 0;
  const waiting = status?.pending?.length ?? 0;

  useEffect(() => {
    let cancelled = false;
    let reading = false;
    const refresh = async () => {
      const api = lanApi();
      if (!api) return;
      setHasBridge(true);
      if (reading || mutating.current) return;
      reading = true;
      const expectedRevision = revision.current;
      try {
        const next = await api.lan_access("status");
        if (!cancelled && expectedRevision === revision.current) {
          setStatus(next);
          setReadError(false);
        }
      } catch {
        if (!cancelled && expectedRevision === revision.current) setReadError(true);
      } finally {
        reading = false;
      }
    };
    void refresh();
    window.addEventListener("pywebviewready", refresh);
    const poll = active || open ? window.setInterval(refresh, 1500) : undefined;
    return () => {
      cancelled = true;
      window.removeEventListener("pywebviewready", refresh);
      window.clearInterval(poll);
    };
  }, [active, open]);

  useEffect(() => {
    if (!hasBridge) return;
    const openFromPhoto = (event: Event) => {
      const hash = (event as CustomEvent<unknown>).detail;
      if (typeof hash === "string") setTarget(currentTarget(hash));
    };
    window.addEventListener("face-manager:open-lan-access", openFromPhoto);
    return () => window.removeEventListener("face-manager:open-lan-access", openFromPhoto);
  }, [hasBridge]);

  const send: SendCommand = async (command, payload) => {
    const api = lanApi();
    if (!api || mutating.current) return false;
    mutating.current = true;
    revision.current += 1;
    setBusy(true);
    setError("");
    try {
      const next = await api.lan_access(command, payload);
      setStatus(next);
      setReadError(false);
      setError(next.error ?? "");
      return !next.error;
    } catch {
      setError("Die Aktion konnte nicht ausgeführt werden. Versuche es erneut.");
      return false;
    } finally {
      mutating.current = false;
      setBusy(false);
    }
  };

  if (!hasBridge) return null;
  const label = waiting
    ? `${TITLE}, neue Verbindungsanfrage`
    : active
      ? `${TITLE}, ${connected} verbunden`
      : TITLE;
  const statusError =
    status?.error ??
    (readError ? "Der Status konnte nicht gelesen werden. Face Manager versucht es erneut." : "");
  return (
    <>
      <button
        ref={trigger}
        className="theme-toggle lan-access-trigger"
        type="button"
        aria-haspopup="dialog"
        data-help-anchor="lan-access"
        aria-expanded={open}
        aria-label={label}
        title={label}
        data-active={active || undefined}
        onClick={() => {
          setError("");
          setTarget(currentBrowserTarget());
        }}
      >
        <span className="lan-access-trigger__phone" aria-hidden="true" />
        <span className="lan-access-trigger__label" aria-hidden="true">
          Geräte
        </span>
        {active && (
          <span className="lan-access-trigger__count" aria-hidden="true">
            {connected}
          </span>
        )}
        {waiting > 0 && (
          <span className="lan-access-trigger__request" aria-hidden="true">
            !
          </span>
        )}
      </button>
      <span className="lan-access__announcement" role="status">
        {waiting > 0 ? "Neues Gerät möchte sich mit Face Manager verbinden." : ""}
      </span>
      {target !== undefined && (
        <LanDialog
          key={target}
          status={status}
          target={target}
          busy={busy}
          error={error || statusError}
          onClose={() => setTarget(undefined)}
          send={send}
          trigger={trigger}
        />
      )}
    </>
  );
}
