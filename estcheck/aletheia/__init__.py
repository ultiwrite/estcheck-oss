# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""EstCheck Project Aletheia — Scientific Network Integrity & Credibility Dependency Auditing.

Independently implemented open-source metascience infrastructure built on standard
bibliometrics, multilayer network science, temporal graph analysis, public scholarly
registries (OpenAlex CC0, Crossref, ROR CC0, ORCID, Retraction Watch, PubMed/PMC,
NIH RePORTER, NSF, DataCite, OpenCitations), and EstCheck cryptographic ledger
commitments.
"""

__all__ = [
    "ALETHEIA_SCHEMA_VERSION",
    "IDENTITY_STATES",
    "CANDIDATE_STATES",
]

ALETHEIA_SCHEMA_VERSION = "estcheck.aletheia.network.v1"

IDENTITY_STATES = (
    "CONFIRMED",
    "PROBABLE",
    "POSSIBLE",
    "UNRESOLVED",
    "REJECTED",
)

CANDIDATE_STATES = (
    "OBSERVED",
    "STRUCTURAL_SIGNAL",
    "INVESTIGATIVE_LEAD",
    "ENTITY_RESOLUTION_REQUIRED",
    "ADDITIONAL_EVIDENCE_REQUIRED",
    "REPRODUCED_OBSERVATION",
    "PUBLICATION_READY",
    "PUBLISHED",
    "EXPLAINED",
    "CORRECTED",
    "WITHDRAWN",
)
