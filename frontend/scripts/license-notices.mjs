import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
const root = fileURLToPath(new URL("..", import.meta.url));
const lock = JSON.parse(
  fs.readFileSync(path.join(root, "package-lock.json"), "utf8"),
);
const sections = [
  "PACS frontend — third-party runtime notices\nGenerated from package-lock.json. See each upstream source for additional notices.\n",
];
const supplemental = {
  "@cornerstonejs/core@5.19.4": ["cornerstone-mit.txt"],
  "@cornerstonejs/metadata@5.19.4": ["cornerstone-mit.txt"],
  "@cornerstonejs/tools@5.19.4": ["cornerstone-mit.txt"],
  "@cornerstonejs/utils@5.19.4": ["cornerstone-mit.txt"],
  "@cornerstonejs/codec-libjpeg-turbo-8bit@1.2.7": [
    "codecs-mit.txt",
    "libjpeg-turbo-attribution.txt",
    "libjpeg-turbo-LICENSE.md",
    "libjpeg-turbo-README.ijg",
  ],
  "@cornerstonejs/codec-openjpeg@1.3.6": ["codecs-mit.txt", "openjpeg-LICENSE.txt"],
  "@cornerstonejs/codec-libjxl@1.1.1": [
    "codecs-mit.txt",
    "libjxl-LICENSE.txt",
    "libjxl-PATENTS.txt",
    "brotli-LICENSE.txt",
    "highway-LICENSE.txt",
    "skcms-LICENSE.txt",
  ],
  "loglevel@1.9.2": ["loglevel-LICENSE-MIT.txt"],
  "seedrandom@3.0.5": ["seedrandom-LICENSE-MIT.txt"],
};
for (const [relative, info] of Object.entries(lock.packages)) {
  if (!relative || info.dev) continue;
  const directory = path.join(root, relative),
    manifest = path.join(directory, "package.json");
  if (!fs.existsSync(manifest)) continue;
  const pkg = JSON.parse(fs.readFileSync(manifest, "utf8"));
  const repository =
    typeof pkg.repository === "string" ? pkg.repository : pkg.repository?.url;
  const files = fs
    .readdirSync(directory, { withFileTypes: true })
    .filter(
      (f) =>
        f.isFile() &&
        /^(licen[cs]e|copying|copyright|notice)(\..*)?$/i.test(f.name),
    );
  const id = `${pkg.name}@${pkg.version}`;
  const notices = [
    ...files.map((f) => path.join(directory, f.name)),
    ...(supplemental[id] ?? []).map((file) => path.join(root, "licenses", file)),
  ]
    .map((file) => `${path.basename(file)}\n${fs.readFileSync(file, "utf8")}`)
    .join("\n\n");
  sections.push(
    `\n${"=".repeat(72)}\n${id}\nLicense: ${JSON.stringify(pkg.license || "see upstream")}\nSource: ${repository || pkg.homepage || "see package registry"}\n\n${notices || "License text not included in package archive. Refer to the upstream source linked above."}`,
  );
}
fs.writeFileSync(
  path.join(root, "public", "third-party-notices.txt"),
  sections.join("\n").replaceAll("\r\n", "\n"),
);
