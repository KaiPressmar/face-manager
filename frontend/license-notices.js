import { readdirSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";

const projectLicense = new URL("../LICENSE", import.meta.url);
const qrCodeLicense = {
  file: new URL("./licenses/qrcode-generator-2.0.4.LICENSE", import.meta.url),
  source:
    "https://github.com/kazuhikoarase/qrcode-generator/blob/83b7e8fe3fddd3b0368dbafd6ce56995bd25e3c8/LICENSE",
};
const noticeName = /^(licen[cs]e|copying|notice)(\..+)?$/i;
const require = createRequire(import.meta.url);

function packageRoot(moduleId) {
  if (moduleId.startsWith("\0vite/") || moduleId === "\0commonjsHelpers.js") {
    // Vite emits browser helpers from its own code and bundled CommonJS plugin.
    return dirname(require.resolve("vite/package.json"));
  }
  if (moduleId.startsWith("\0")) return null;
  const marker = "/node_modules/";
  const index = moduleId.lastIndexOf(marker);
  if (index === -1) return null;
  const packageStart = index + marker.length;
  const name = moduleId.slice(packageStart).match(/^(?:@[^/]+\/)?[^/]+(?=\/)/)?.[0];
  return name ? moduleId.slice(0, packageStart) + name : null;
}

function packageNotice(root) {
  const { name, version } = JSON.parse(readFileSync(join(root, "package.json"), "utf8"));
  const files = readdirSync(root, { withFileTypes: true })
    .filter((entry) => entry.isFile() && noticeName.test(entry.name))
    .map((entry) => entry.name)
    .sort();
  const label = `${name} ${version}`;

  const notices = files.map(
    (file) => `${file}\n\n${readFileSync(join(root, file), "utf8").trim()}`,
  );
  const hasLicense = files.some((file) => /^(licen[cs]e|copying)/i.test(file));
  if (!hasLicense && name === "qrcode-generator" && version === "2.0.4") {
    // This npm publication identifies the MIT license in its source header but omits the text.
    const text = readFileSync(qrCodeLicense.file, "utf8").trim();
    notices.unshift(`Source: ${qrCodeLicense.source}\n\n${text}`);
  } else if (!hasLicense) {
    throw new Error(`Missing license text for bundled frontend dependency ${label}`);
  }
  return [label, ...notices].join("\n\n");
}

export function frontendLicenseNotices() {
  return {
    name: "face-manager-frontend-licenses",
    apply: "build",
    generateBundle(_options, bundle) {
      const roots = new Set();
      for (const output of Object.values(bundle)) {
        if (output.type !== "chunk") continue;
        for (const id of output.moduleIds) {
          const root = packageRoot(id);
          if (root) roots.add(root);
        }
      }
      const notices = Array.from(roots, packageNotice).sort();
      const project = `Face Manager\n\n${readFileSync(projectLicense, "utf8").trim()}`;
      this.emitFile({
        type: "asset",
        fileName: "LICENSES.txt",
        source: [project, ...notices].join(`\n\n${"-".repeat(72)}\n\n`) + "\n",
      });
    },
  };
}
