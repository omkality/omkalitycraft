import react from "@astrojs/react";
import starlight from "@astrojs/starlight";
import { defineConfig } from "astro/config";
import { LikeC4VitePlugin } from "likec4/vite-plugin";

export default defineConfig({
  site: process.env.DOCS_SITE_URL || "http://localhost:4321",
  base: process.env.DOCS_BASE_PATH || "/",
  output: "static",
  server: { host: "127.0.0.1", port: 4321 },
  vite: { plugins: [LikeC4VitePlugin({ workspace: "architecture" })] },
  integrations: [
    react(),
    starlight({
      title: "OmkalityCraft",
      description: "Архитектура лаунчера, игровых серверов и инструментов владельца.",
      favicon: "/favicon.png",
      defaultLocale: "root",
      locales: { root: { label: "Русский", lang: "ru" } },
      social: [
        { icon: "github", label: "GitHub", href: "https://github.com/omkality/omkalitycraft" },
      ],
      customCss: ["./src/styles/site.css"],
      sidebar: [
        { label: "Обзор", slug: "index" },
        { label: "Архитектура", slug: "architecture" },
        { label: "Процессы", slug: "processes" },
        { label: "Разработка", slug: "development" },
      ],
    }),
  ],
});
