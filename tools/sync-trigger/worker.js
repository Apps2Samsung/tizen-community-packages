// Starts the "Sync Tizen Community Packages" workflow on a fixed clock.
//
// GitHub's own schedule drops most of the two-hourly runs (issue #409: about
// two a day actually start), so a Cloudflare Cron Trigger dispatches the
// workflow instead. The schedule in sync-packages.yml stays as a fallback; the
// workflow's concurrency group queues a double start, and a run that finds
// nothing new only costs the detect-changes job.
//
// Needs one secret, GITHUB_TOKEN: a fine-grained token for this repository
// only, with "Actions: read and write". Set it with
//   npx wrangler secret put GITHUB_TOKEN

const DISPATCH_URL =
  'https://api.github.com/repos/Apps2Samsung/tizen-community-packages' +
  '/actions/workflows/sync-packages.yml/dispatches';

async function dispatch(env) {
  const res = await fetch(DISPATCH_URL, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28',
      'User-Agent': 'sync-trigger-worker',
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ ref: 'main' }),
  });
  if (res.status !== 204) {
    // Thrown so the failed invocation shows up in the Worker's logs and
    // metrics. An expired token lands here as a 401.
    throw new Error(`dispatch failed: ${res.status} ${await res.text()}`);
  }
}

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(dispatch(env));
  },
  // No public endpoint: anyone could otherwise start runs by calling the URL.
  async fetch() {
    return new Response('Not found', { status: 404 });
  },
};
