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
  const notices = files
    .map(
      (f) =>
        `${f.name}\n${fs.readFileSync(path.join(directory, f.name), "utf8")}`,
    )
    .join("\n\n");
  sections.push(
    `\n${"=".repeat(72)}\n${pkg.name}@${pkg.version}\nLicense: ${JSON.stringify(pkg.license || "see upstream")}\nSource: ${repository || pkg.homepage || "see package registry"}\n\n${notices || "License text not included in package archive. Refer to the upstream source linked above."}`,
  );
}
fs.writeFileSync(
  path.join(root, "public", "third-party-notices.txt"),
  sections.join("\n").replaceAll("\r\n", "\n"),
);
