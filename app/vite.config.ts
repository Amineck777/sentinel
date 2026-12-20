import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig, loadEnv, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

/**
 * 開発サーバー専用: 手元の VRM を /__avatar/model.vrm で返す。
 * モデルは配布規約上リポジトリに入れられない(ADR 0109)ので、場所だけを
 * app/.env.local の SENTINEL_AVATAR_VRM(またはシェルの環境変数)で教える。
 */
function localAvatarModel(modelPath: string | undefined): Plugin {
  return {
    name: "sentinel-local-avatar-model",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use("/__avatar/model.vrm", (_req, res) => {
        if (!modelPath || !fs.existsSync(modelPath)) {
          res.statusCode = 404;
          res.end("SENTINEL_AVATAR_VRM is not set or the file does not exist");
          return;
        }
        res.setHeader("Content-Type", "model/gltf-binary");
        res.setHeader("Cache-Control", "no-store");
        fs.createReadStream(modelPath).pipe(res);
      });
    },
  };
}

/**
 * 開発サーバー専用: 手元のモーションフォルダ(.vrma・.fbx)を /__avatar/motions/ で返す(ADR 0121 PR5)。
 * 場所は app/.env.local の SENTINEL_AVATAR_MOTIONS。index.json はフォルダ直下の一覧と motions.yaml の中身
 * (Tauri の list_avatar_motions と同じ形)。ファイル名に区切り文字を含むものは返さない
 */
function localMotions(dir: string | undefined): Plugin {
  const isMotion = (n: string) => /\.(vrma|fbx)$/i.test(n);
  return {
    name: "sentinel-local-motions",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use("/__avatar/motions/", (req, res) => {
        if (!dir || !fs.existsSync(dir)) {
          res.statusCode = 404;
          res.end("SENTINEL_AVATAR_MOTIONS is not set or the folder does not exist");
          return;
        }
        const name = decodeURIComponent((req.url ?? "/").replace(/^\//, "").split("?")[0]);
        if (name === "index.json") {
          const files = fs
            .readdirSync(dir)
            .filter((n) => isMotion(n) && fs.statSync(path.join(dir, n)).isFile())
            .sort();
          const map = path.join(dir, "motions.yaml");
          const mapping = fs.existsSync(map) ? fs.readFileSync(map, "utf8") : null;
          res.setHeader("Content-Type", "application/json");
          res.end(JSON.stringify({ dir, files, mapping }));
          return;
        }
        const file = path.join(dir, name);
        if (!isMotion(name) || /[\\/:]/.test(name) || !fs.existsSync(file)) {
          res.statusCode = 404;
          res.end("not found");
          return;
        }
        res.setHeader("Cache-Control", "no-store");
        fs.createReadStream(file).pipe(res);
      });
    },
  };
}

// Tauri開発時もViteをそのまま使う(実装方針 §1: ブラウザ/Tauri両立)
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, fileURLToPath(new URL(".", import.meta.url)), "SENTINEL_");
  return {
    plugins: [
      react(),
      localAvatarModel(env.SENTINEL_AVATAR_VRM),
      localMotions(env.SENTINEL_AVATAR_MOTIONS),
    ],
    server: { port: 5173, strictPort: true },
    clearScreen: false,
    build: {
      rollupOptions: {
        // チャット画面・アバター窓・記憶の窓・起動画面(ADR 0127)の4ページ構成
        input: {
          main: fileURLToPath(new URL("index.html", import.meta.url)),
          avatar: fileURLToPath(new URL("avatar.html", import.meta.url)),
          memory: fileURLToPath(new URL("memory.html", import.meta.url)),
          splash: fileURLToPath(new URL("splash.html", import.meta.url)),
        },
      },
    },
  };
});
