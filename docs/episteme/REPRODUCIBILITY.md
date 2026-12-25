# Project EPISTEME — Independent Reproducibility Guide (Python, R, DuckDB & Offline Verification)

**Repository:** `https://github.com/ultiwrite/estcheck-oss`  
**License:** Apache-2.0 (Copyright 2026 DWS Offshore Fund)  
**External cost:** `$0.00` (100% public open-access sources and local compute)

This guide enables any external researcher or auditor — with zero relationship to EstCheck maintainers — to install EstCheck, reproduce the Project EPISTEME quantitative instruments, query the typed dependency graph in Python, R, or DuckDB, and independently verify the signed EstCheck cryptographic ledger offline.

---

## 1. Clean Installation

```bash
git clone https://github.com/ultiwrite/estcheck-oss.git
cd estcheck-oss
python3 -m venv .venv
source .venv/bin/activate
pip install ".[aletheia]"
```

Confirm CLI entry points and typed dependency schema:

```bash
estcheck --help
estcheck-aletheia episteme-schema
estcheck-aletheia episteme-validate
```

---

## 2. Minimal End-to-End Python Reproduction

```python
from estcheck.aletheia.episteme.metrics import (
    compute_corrected_covered_area_and_overlap,
    compute_effective_evidence_origin_diversity,
    compute_spof_and_counterfactual_resilience,
)

# Example: 10 papers where 8 rely exclusively on UK Biobank, 1 uses UKB + FinnGen, 1 uses NHANES
pub_origins = {f"PMC_PAPER_{i}": {"cohort:uk_biobank"} for i in range(8)}
pub_origins["PMC_PAPER_8"] = {"cohort:uk_biobank", "cohort:finngen"}
pub_origins["PMC_PAPER_9"] = {"cohort:nhanes"}

div = compute_effective_evidence_origin_diversity(pub_origins, n_bootstrap=400, seed=20261224)
spof = compute_spof_and_counterfactual_resilience(pub_origins)

print("Effective origin diversity D2:", div["effective_origin_diversity_D2"], "95% CI:", div["bootstrap_95ci"]["D2_inv_simpson"])
print("Apparent inflation ratio I2:", div["apparent_evidence_inflation_ratio_I2"])
print("Top-1 SPOF counterfactual collapse:", spof["counterfactual_removals"][0]["collapse_fraction"])
```

---

## 3. DuckDB Direct SQL Querying

After running Project Aletheia/EPISTEME ingestion into `aletheia.duckdb`, inspect the typed dependency tables directly with DuckDB:

```sql
-- Top evidence origins by confirmed publication dependency count
SELECT
    o.origin_id,
    o.origin_type,
    o.canonical_name,
    COUNT(DISTINCT e.src_id) AS dependent_publications,
    SUM(CASE WHEN e.dependency_state = 'CONFIRMED' THEN 1 ELSE 0 END) AS confirmed_edges
FROM episteme_dependency_edges e
JOIN episteme_evidence_origins o ON o.origin_id = e.dst_id
GROUP BY 1, 2, 3
ORDER BY dependent_publications DESC
LIMIT 20;

-- 6-class retraction citation-context breakdown (Campaign L)
SELECT
    context_class,
    COUNT(*) AS citing_contexts,
    ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2) AS share_pct
FROM episteme_citation_contexts
GROUP BY context_class
ORDER BY citing_contexts DESC;
```

---

## 4. R Integration (via `duckdb` + `jsonlite`)

```r
library(duckdb)
library(jsonlite)

# 1. Inspect published Episteme summary artifacts directly in R
episteme <- fromJSON("site/data/episteme_campaigns.json")
print(episteme$campaign_h_summary)

# 2. Query local DuckDB evidence-dependency graph directly from R
con <- dbConnect(duckdb::duckdb(), dbdir = "aletheia.duckdb", read_only = TRUE)
origins <- dbGetQuery(con, "
  SELECT dst_id AS origin_id, dependency_state, COUNT(*) AS n_edges
  FROM episteme_dependency_edges
  GROUP BY 1, 2
  ORDER BY n_edges DESC
  LIMIT 25
")
print(origins)
dbDisconnect(con, shutdown = TRUE)
```

---

## 5. Offline Cryptographic Verification (Zero Network Required)

Every empirical campaign summary and validation receipt published by Project EPISTEME is committed to an Ed25519-signed, SHA-256 hash-chained, RFC 6962 Merkle-anchored EstCheck ledger:

```bash
estcheck-verify site/data/episteme-ledger-export.json \
  --public-key site/data/episteme_public_key.pem
```

Expected result: `"ok": true` with full chain verification, v2 Ed25519 signature verification against the pinned public key, and RFC 6962 Merkle inclusion/root proof confirmation.

---

## 6. Durable Archiving (Zenodo, Software Heritage & OSF)

- `CITATION.cff` (CFF 1.2.0) is maintained at the repository root for machine-readable software citation.
- Linking the public GitHub repository to CERN **Zenodo** mints a persistent versioned DOI on every GitHub release and automatically triggers **Software Heritage** archival (`swh:1:rev:...`).
- Raw Retraction Watch CSV mirrors are **never** redistributed in this repository; users fetch upstream snapshots directly under each provider's published license (see `docs/aletheia/DATA_RIGHTS.md` and `DATA_RIGHTS_REVALIDATION.json`).
