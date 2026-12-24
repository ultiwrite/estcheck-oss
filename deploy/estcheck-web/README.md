# EstCheck Public Website (`estcheck-web`)

Cloudflare Workers Static Assets deployment for the public EstCheck website (`../../site/`).

## Local preview

Preview the static website locally without Wrangler:

```bash
python3 -m http.server -d ../../site 8080
```

Or preview with Wrangler:

```bash
npx wrangler dev
```

## Deploying to Cloudflare Workers

```bash
npx wrangler deploy
```

Attach your custom domain or zone routes (for example `estcheck.com/*` and `www.estcheck.com/*`) in your Cloudflare dashboard or a non-committed local override file. Never commit account IDs, zone IDs, or private API tokens to Git.
