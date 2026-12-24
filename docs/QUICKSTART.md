# Quickstart & Local Development

Get an independent EstCheck instance running and verified in under five minutes.

## Prerequisites

- **Python 3.11+** (`python3 --version`)
- **OpenSSL** *(optional)* — required only for RFC 3161 external timestamp queries and verification (`openssl version`)
- **Docker** *(optional)* — for containerized self-hosting

## 1. Install from source

```bash
git clone https://github.com/ultiwrite/estcheck-oss.git
cd estcheck-oss
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

This installs three console commands:
- `estcheck` — full ledger, observation, anchoring, custody, receipt, and server CLI (identical to `python3 ledger.py`)
- `estcheck-verify` — standalone clean-room export verifier (identical to `python3 verify_export.py`)
- `estcheck-mcp` — stdio Model Context Protocol server for AI agents

## 2. Verify without touching the network

```bash
# Run the complete 10-step offline verification walkthrough
python3 examples/quickstart_walkthrough.py

# Run the self-hosted REST API end-to-end client example
python3 examples/api_client.py

# Verify the bundled synthetic sample ledger export
estcheck-verify examples/sample-ledger/evidence-export.json \
  --public-key examples/sample-ledger/collector_public_key.pem

# Verify the bundled synthetic RFC 3161-timestamped evidence pack (stdlib only)
(cd offers/samples/estcheck-pack && python3 verify.py)
```

## 3. Run your own local node

Always point `ESTCHECK_HOME` to a dedicated data directory outside the repository:

```bash
export ESTCHECK_HOME="$HOME/.estcheck-local"
mkdir -p "$ESTCHECK_HOME"

# Generate an independent Ed25519 keypair and observe a domain
estcheck seed example.com

# Verify hash chain, signatures, and key custody
estcheck verify
estcheck key-status

# Publish a signed local head anchor
estcheck anchor

# Create a signed commitment and optionally obtain an RFC 3161 external timestamp
estcheck export --out "$ESTCHECK_HOME/evidence-export.json"
estcheck anchor-commit --export "$ESTCHECK_HOME/evidence-export.json"
# Optional (requires internet + openssl):
# estcheck anchor-stamp --tsa https://timestamp.sectigo.com

# Issue an API key and start the self-hosted HTTP API
estcheck key --label dev-agent --rate-limit 60
estcheck serve --host 127.0.0.1 --port 8080
```

## 4. Local development workflow

```bash
# Full regression test suite
python3 -m unittest discover -s tests -v

# Deterministic seeded fuzz tests
python3 -m unittest tests.test_fuzz -v

# OpenAPI route-parity check
python3 -m unittest tests.test_openapi -v

# Asset-boundary and secret-hygiene check
python3 ops/check_asset_boundary.py
```
