export type NativeSaveResult = { status: "saved" | "cancelled" | "error"; message?: string };

export function pngBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    const unreadable = () =>
      reject(new Error("Das PNG konnte nicht zum Speichern vorbereitet werden."));
    reader.onerror = unreadable;
    reader.onload = () => {
      const data = typeof reader.result === "string" ? reader.result.split(",", 2)[1] : undefined;
      if (data) resolve(data);
      else unreadable();
    };
    reader.readAsDataURL(blob);
  });
}

export function downloadFile(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
}
