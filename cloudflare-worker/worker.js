/**
 * Cloudflare Worker: Telegram /ara webhook -> GitHub Actions workflow_dispatch (fast-flights)
 *
 * Required Worker Secrets / Env Vars:
 *   TELEGRAM_BOT_TOKEN       - Telegram Bot API token
 *   TELEGRAM_WEBHOOK_SECRET  - Secret token set via setWebhook (secret_token)
 *   ALLOWED_CHAT_ID          - Your numeric Telegram chat ID
 *   GITHUB_TOKEN             - Fine-grained PAT (Actions: Read and write)
 *   GITHUB_REPO              - "username/repo"
 *   GITHUB_REF               - Optional branch (defaults to "main")
 */

export default {
  async fetch(request, env) {
    if (request.method !== "POST") {
      return new Response("Method Not Allowed", { status: 405 });
    }

    if (
      !env.TELEGRAM_WEBHOOK_SECRET ||
      !env.TELEGRAM_BOT_TOKEN ||
      !env.ALLOWED_CHAT_ID ||
      !env.GITHUB_TOKEN ||
      !env.GITHUB_REPO
    ) {
      return new Response("Worker misconfigured", { status: 500 });
    }

    const secretHeader = request.headers.get("X-Telegram-Bot-Api-Secret-Token") || "";
    if (secretHeader !== env.TELEGRAM_WEBHOOK_SECRET) {
      return new Response("Unauthorized", { status: 401 });
    }

    let update;
    try {
      update = await request.json();
    } catch {
      return new Response("Bad Request", { status: 400 });
    }

    const message = update?.message;
    const text = (message?.text || "").trim();
    const chatId = message?.chat?.id;
    if (!text || chatId === undefined || chatId === null) {
      return new Response("OK", { status: 200 });
    }

    if (String(chatId) !== String(env.ALLOWED_CHAT_ID)) {
      return new Response("OK", { status: 200 });
    }

    if (!/^\/ara(@\w+)?(\s|$)/i.test(text)) {
      return new Response("OK", { status: 200 });
    }

    const ref = env.GITHUB_REF || "main";
    const ghUrl = `https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/track.yml/dispatches`;

    let replyText = "⚠️ GitHub Actions isteği ağ hatası verdi.";
    try {
      const ghResp = await fetch(ghUrl, {
        method: "POST",
        headers: {
          Accept: "application/vnd.github+json",
          Authorization: `Bearer ${env.GITHUB_TOKEN}`,
          "X-GitHub-Api-Version": "2022-11-28",
          "User-Agent": "thailand-flight-tracker-worker",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          ref,
          inputs: {
            source: "fast",
            force_summary: "true",
          },
        }),
      });
      replyText = ghResp.ok
        ? "⏳ Kotasız (fast-flights) tarama başlatıldı, özet 1–2 dk içinde gelecek."
        : `⚠️ GitHub Actions tetiklenemedi (HTTP ${ghResp.status}).`;
    } catch {
      replyText = "⚠️ GitHub Actions bağlantısı kurulamadı.";
    }

    try {
      await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          chat_id: chatId,
          text: replyText,
        }),
      });
    } catch {
      // Return 200 so Telegram does not retry /ara and re-trigger GitHub Actions.
    }

    return new Response("OK", { status: 200 });
  },
};
