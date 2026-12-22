export interface LanSession {
  state: "authorized";
  target: string;
  expiresAt: string;
  resumeToken?: string;
}

export type LanPairing = LanSession | { state: "pending"; code: string };

export interface LanPhoto {
  id: number;
  filename: string;
  captured_at: string | null;
  is_favorite: boolean;
  people: Array<{ id: number; name: string }>;
}

export interface LanPerson {
  id: number;
  name: string;
  photo_count: number;
  photo_id: number | null;
}

export interface LanPage<T> {
  items: T[];
  has_more: boolean;
}

export interface LanInvitation {
  host: string;
  port: number;
  pin: string;
  token: string;
}

type LanEndpoint = Omit<LanInvitation, "token">;

type LanRequest = {
  method?: "GET" | "POST" | "PUT" | "DELETE";
  body?: Record<string, unknown>;
  signal?: AbortSignal;
};

const MAX_FRAME_HEADER = 1024;
const MAX_FRAME_BYTES = 2 * 1024 * 1024 + MAX_FRAME_HEADER;
const REQUEST_TIMEOUT = 15_000;
const PARALLEL_PREVIEWS = 4;
const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8", { fatal: true });

export class LanRequestError extends Error {
  constructor(readonly status: number) {
    super(`WLAN-Zugriff: ${status}`);
  }
}

export function sessionEnded(error: unknown): boolean {
  return (
    error instanceof LanRequestError &&
    (error.status === 401 || error.status === 403 || error.status === 410)
  );
}

function isPrivateIPv4(host: string) {
  const octets = host.split(".");
  if (
    octets.length !== 4 ||
    octets.some((value) => !/^(?:0|[1-9]\d{0,2})$/.test(value) || Number(value) > 255)
  )
    return false;
  const [first, second] = octets.map(Number);
  return (
    first === 10 ||
    (first === 172 && second >= 16 && second <= 31) ||
    (first === 192 && second === 168)
  );
}

export function parseInvitation(fragment: string): LanInvitation | null {
  const params = new URLSearchParams(fragment.replace(/^#/, ""));
  const fields = ["einladung", "host", "port", "pin"];
  if (
    Array.from(params.keys()).length !== fields.length ||
    fields.some((field) => params.getAll(field).length !== 1)
  )
    return null;
  const [token, host, portString, pin] = fields.map((field) => params.get(field) ?? "");
  const port = Number(portString);
  if (
    !/^[\w-]{43}$/.test(token) ||
    !isPrivateIPv4(host) ||
    !/^[1-9]\d{0,4}$/.test(portString) ||
    port > 65535 ||
    !/^[a-f\d]{64}$/i.test(pin)
  )
    return null;
  return { token, host, port, pin };
}

function abortable<T>(operation: Promise<T>, signal: AbortSignal): Promise<T> {
  if (signal.aborted) {
    void operation.catch(() => {});
    return Promise.reject(signal.reason);
  }
  return new Promise((resolve, reject) => {
    const abort = () => reject(signal.reason);
    signal.addEventListener("abort", abort, { once: true });
    void operation.then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
  });
}

function withTimeout(signal?: AbortSignal) {
  const deadline = AbortSignal.timeout(REQUEST_TIMEOUT);
  return signal ? AbortSignal.any([signal, deadline]) : deadline;
}

async function readFrame(reader: ReadableStreamDefaultReader<Uint8Array>, signal: AbortSignal) {
  const chunks: Uint8Array[] = [];
  let length = 0;
  while (true) {
    const { done, value } = await abortable(reader.read(), signal);
    if (done) break;
    length += value.byteLength;
    if (length > MAX_FRAME_BYTES) throw new Error("Die Geräteantwort ist zu groß.");
    chunks.push(value);
  }
  const frame = new Uint8Array(length);
  let offset = 0;
  for (const chunk of chunks) {
    frame.set(chunk, offset);
    offset += chunk.byteLength;
  }
  const end = frame.indexOf(10);
  if (end < 1 || end >= MAX_FRAME_HEADER) throw new Error("Die Geräteantwort ist ungültig.");
  const { status, contentType } = JSON.parse(decoder.decode(frame.subarray(0, end))) as {
    status?: unknown;
    contentType?: unknown;
  };
  if (typeof status !== "number" || !Number.isInteger(status) || status < 200 || status > 599) {
    throw new Error("Die Geräteantwort ist ungültig.");
  }
  if (status >= 300) throw new LanRequestError(status);
  return { status, contentType, bytes: frame.subarray(end + 1) };
}

export class LanClient {
  private isOpen = true;
  private readonly previewQueues = Array.from({ length: PARALLEL_PREVIEWS }, () =>
    Promise.resolve(),
  );
  private nextPreviewQueue = 0;
  readonly closed: Promise<boolean>;

  private constructor(private readonly transport: WebTransport) {
    this.closed = transport.closed.then(
      (info) => {
        this.isOpen = false;
        return info?.closeCode === 410;
      },
      () => {
        this.isOpen = false;
        return false;
      },
    );
  }

  static async connect(
    { host, port, pin }: LanEndpoint,
    abortSignal: AbortSignal,
  ): Promise<LanClient> {
    abortSignal.throwIfAborted();
    const fingerprint = Uint8Array.from(pin.match(/.{2}/g) ?? [], (byte) =>
      Number.parseInt(byte, 16),
    );
    const transport = new WebTransport(`https://${host}:${port}/lan`, {
      requireUnreliable: true,
      serverCertificateHashes: [{ algorithm: "sha-256", value: fingerprint }],
    });
    const client = new LanClient(transport);
    try {
      await abortable(transport.ready, withTimeout(abortSignal));
      return client;
    } catch (error) {
      client.close();
      throw error;
    }
  }

  get open() {
    return this.isOpen;
  }

  close() {
    if (!this.isOpen) return;
    this.isOpen = false;
    this.transport.close();
  }

  private async exchange(
    path: string,
    { method = "GET", body, signal: abortSignal }: LanRequest = {},
  ) {
    if (!this.isOpen) throw new Error("Die Verbindung wurde getrennt.");
    const signal = withTimeout(abortSignal);
    signal.throwIfAborted();
    const opening = this.transport.createBidirectionalStream().then((stream) => {
      if (signal.aborted) {
        void stream.writable.abort().catch(() => {});
        void stream.readable.cancel().catch(() => {});
        signal.throwIfAborted();
      }
      return stream;
    });
    const stream = await abortable(opening, signal);
    const writer = stream.writable.getWriter();
    const reader = stream.readable.getReader();
    try {
      const message = encoder.encode(JSON.stringify({ method, path: `/api/lan/${path}`, body }));
      await abortable(writer.write(message), signal);
      await abortable(writer.close(), signal);
      return await readFrame(reader, signal);
    } finally {
      if (signal.aborted) void writer.abort().catch(() => {});
      void reader.cancel().catch(() => {});
      writer.releaseLock();
      reader.releaseLock();
    }
  }

  async request<T>(path: string, init?: LanRequest): Promise<T> {
    const { status, contentType, bytes } = await this.exchange(path, init);
    if (status === 204) return undefined as T;
    if (typeof contentType !== "string" || contentType.split(";", 1)[0] !== "application/json") {
      throw new Error("Die Geräteantwort enthält keine Bibliotheksdaten.");
    }
    return JSON.parse(decoder.decode(bytes)) as T;
  }

  async preview(id: number, size: "grid" | "screen", signal: AbortSignal): Promise<Blob> {
    signal.throwIfAborted();
    const queue = this.nextPreviewQueue;
    this.nextPreviewQueue = (queue + 1) % PARALLEL_PREVIEWS;
    const request = this.previewQueues[queue].then(() =>
      this.exchange(`library/photos/${id}/preview?size=${size}`, { signal }),
    );
    this.previewQueues[queue] = request.then(
      () => {},
      () => {},
    );
    const { contentType, bytes } = await abortable(request, signal);
    if (contentType !== "image/jpeg" || !bytes.length)
      throw new Error("Die Fotovorschau ist ungültig.");
    return new Blob([bytes], { type: "image/jpeg" });
  }
}
