import { readdir, readFile, stat } from "node:fs/promises";
import path from "node:path";

const output = path.resolve("dist");
const base = (process.env.DOCS_BASE_PATH || "/").replace(/\/$/, "");
const site = "https://docs.invalid";

async function listFiles(directory) {
  const entries = await readdir(directory, { withFileTypes: true });
  const results = await Promise.all(entries.map((entry) => {
    const file = path.join(directory, entry.name);
    return entry.isDirectory() ? listFiles(file) : file;
  }));
  return results.flat();
}

const files = await listFiles(output);
const paths = new Set(files.map((file) => path.relative(output, file).split(path.sep).join("/")));
const pages = new Map(
  await Promise.all(
    files.filter((file) => file.endsWith(".html")).map(async (file) => {
      const relative = path.relative(output, file).split(path.sep).join("/");
      const html = await readFile(file, "utf8");
      return [relative, html];
    }),
  ),
);
const anchors = new Map(
  [...pages].map(([file, html]) => [file, new Set([...html.matchAll(/\bid="([^"]+)"/g)].map((hit) => hit[1]))]),
);
for (const required of ["index.html", "architecture/index.html", "processes/index.html", "development/index.html"]) {
  if (!pages.get(required)?.includes("OmkalityCraft")) {
    throw new Error(`Пропущена страница ${required}`);
  }
}

let checked = 0;
const errors = [];
for (const [file, html] of pages) {
  const page = new URL(`${base}/${file.replace(/index\.html$/, "")}`, site);
  for (const tag of html.matchAll(/<(?:a|script|link|img|astro-island)\b[^>]*>/g)) {
    for (const [, href] of tag[0].matchAll(/\b(?:href|src|component-url|renderer-url)="([^"]+)"/g)) {
      const url = new URL(href.replaceAll("&amp;", "&"), page);
      if (url.origin !== site) continue;
      if (base && url.pathname !== base && !url.pathname.startsWith(base + "/")) {
        errors.push(`${file} → ${href}: ресурс вне ${base}/`);
        continue;
      }
      const relative = decodeURIComponent(url.pathname.slice(base.length + 1));
      const target = paths.has(relative) ? relative : path.posix.join(relative, "index.html");
      if (!paths.has(target)) {
        errors.push(`${file} → ${href}: файла нет в сборке`);
      } else if (url.hash && pages.has(target) && !anchors.get(target).has(decodeURIComponent(url.hash.slice(1)))) {
        errors.push(`${file} → ${href}: якорь отсутствует`);
      }
      checked++;
    }
  }
}
if (errors.length) throw new Error(errors.join("\n"));

const bytes = (await Promise.all(files.map(async (file) => (await stat(file)).size)))
  .reduce((total, size) => total + size, 0);
const budget = 32 * 1024 * 1024;
if (bytes > budget) throw new Error(`Размер сайта ${bytes} превышает 32 МиБ`);
console.log(`Проверено ${pages.size} страниц и ${checked} локальных ссылок и ресурсов. Размер сайта ${bytes} байт.`);
