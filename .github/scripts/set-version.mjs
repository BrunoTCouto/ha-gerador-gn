// Grava a versão da release no manifest.json da integração (o HACS e o HA leem dali).
import { readFileSync, writeFileSync } from "node:fs";

const version = process.argv[2];
if (!/^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$/.test(version ?? "")) {
  console.error(`versão inválida: ${version}`);
  process.exit(1);
}
const path = "custom_components/gerador_gn/manifest.json";
const manifest = JSON.parse(readFileSync(path, "utf8"));
manifest.version = version;
writeFileSync(path, JSON.stringify(manifest, null, 2) + "\n");
console.log(`${path}: version = ${version}`);
