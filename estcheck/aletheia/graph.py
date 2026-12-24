# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Temporal multilayer scientific graph construction and historical snapshot projection."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from estcheck.aletheia.schema import AletheiaStore


@dataclass
class TemporalMultilayerGraph:
    """In-memory sparse representation of a historical (<= as_of_year) multilayer graph.

    Explicitly separates six structural layers:
      1. Directed publication & author citation graphs
      2. Undirected weighted coauthorship graph (with year sets)
      3. Researcher-institution historical affiliation map (+ ROR parent/successor lineage)
      4. Publishing venue & editorial relationship map
      5. Funding award & shared artifact/dataset map
      6. Documented research-integrity notice map
    """

    as_of_year: int | None
    publications: dict[str, dict[str, Any]] = field(default_factory=dict)
    researchers: dict[str, dict[str, Any]] = field(default_factory=dict)
    institutions: dict[str, dict[str, Any]] = field(default_factory=dict)
    venues: dict[str, dict[str, Any]] = field(default_factory=dict)
    integrity_notices: dict[str, list[dict[str, Any]]] = field(default_factory=lambda: defaultdict(list))

    # Layer 1: Citations (pub -> pub, and projected researcher -> researcher with year breakdown)
    pub_cites: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    pub_cited_by: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    author_cites: dict[str, dict[str, int]] = field(default_factory=lambda: defaultdict(lambda: defaultdict(int)))
    author_cited_by: dict[str, dict[str, int]] = field(default_factory=lambda: defaultdict(lambda: defaultdict(int)))
    author_cite_years: dict[tuple[str, str], list[int]] = field(default_factory=lambda: defaultdict(list))

    # Layer 2: Authorship & Coauthorship
    pub_authors: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    author_pubs: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    coauthor_weights: dict[str, dict[str, int]] = field(default_factory=lambda: defaultdict(lambda: defaultdict(int)))
    coauthor_years: dict[tuple[str, str], set[int]] = field(default_factory=lambda: defaultdict(set))

    # Layer 3: Affiliations & Institutional lineage
    author_inst_years: dict[str, dict[str, set[int]]] = field(default_factory=lambda: defaultdict(lambda: defaultdict(set)))
    inst_authors: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    inst_relations: dict[str, list[tuple[str, str]]] = field(default_factory=lambda: defaultdict(list))

    # Layer 4: Venues & Editorial relationships
    author_venue_counts: dict[str, dict[str, int]] = field(default_factory=lambda: defaultdict(lambda: defaultdict(int)))
    venue_editors: dict[str, list[dict[str, Any]]] = field(default_factory=lambda: defaultdict(list))
    author_editorial_venues: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))

    # Layer 5: Funding & Shared Artifacts
    pub_awards: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    author_awards: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    pub_artifacts: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    artifact_pubs: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))

    def summary(self) -> dict[str, Any]:
        cit_edges = sum(len(v) for v in self.pub_cites.values())
        auth_cit_edges = sum(len(v) for v in self.author_cites.values())
        coauth_pairs = sum(len(v) for v in self.coauthor_weights.values()) // 2
        aff_links = sum(len(v) for v in self.author_inst_years.values())
        ed_links = sum(len(v) for v in self.venue_editors.values())
        fund_links = sum(len(v) for v in self.pub_awards.values())
        art_links = sum(len(v) for v in self.pub_artifacts.values())
        return {
            "as_of_year": self.as_of_year,
            "publications": len(self.publications),
            "researchers": len(self.researchers),
            "institutions": len(self.institutions),
            "venues": len(self.venues),
            "pub_citation_edges": cit_edges,
            "author_citation_edges": auth_cit_edges,
            "coauthor_pairs": coauth_pairs,
            "affiliation_links": aff_links,
            "editorial_links": ed_links,
            "funding_links": fund_links,
            "artifact_links": art_links,
            "integrity_noticed_publications": len(self.integrity_notices),
        }


def build_temporal_graph(
    store: AletheiaStore,
    *,
    as_of_year: int | None = None,
    pub_ids_filter: set[str] | None = None,
    researcher_ids_filter: set[str] | None = None,
    min_confidence: float = 0.0,
) -> TemporalMultilayerGraph:
    """Materialize a temporal multilayer graph snapshot bounded strictly to <= as_of_year."""
    g = TemporalMultilayerGraph(as_of_year=as_of_year)
    con = store.con

    # Active reversible merge map (source_id -> canonical_id)
    merge_rows = con.execute(
        """
        SELECT entity_type, source_id, canonical_id
        FROM entity_resolution_merges
        WHERE reverted_at IS NULL AND state IN ('CONFIRMED', 'PROBABLE')
        """
    ).fetchall()
    r_map = {src: dst for et, src, dst in merge_rows if et == "researcher"}
    i_map = {src: dst for et, src, dst in merge_rows if et == "institution"}

    def canon_r(rid: str | None) -> str | None:
        if not rid:
            return None
        seen = set()
        cur = rid
        while cur in r_map and cur not in seen:
            seen.add(cur)
            cur = r_map[cur]
        return cur

    def canon_i(iid: str | None) -> str | None:
        if not iid:
            return None
        seen = set()
        cur = iid
        while cur in i_map and cur not in seen:
            seen.add(cur)
            cur = i_map[cur]
        return cur

    use_pfilt = pub_ids_filter is not None
    if use_pfilt:
        try:
            import pyarrow as pa  # type: ignore

            con.register("_aletheia_pfilt", pa.table({"pub_id": list(pub_ids_filter or ())}))
        except ImportError:
            con.execute("CREATE OR REPLACE TEMP TABLE _aletheia_pfilt (pub_id VARCHAR)")
            con.executemany("INSERT INTO _aletheia_pfilt VALUES (?)", [(p,) for p in (pub_ids_filter or ())])

    try:
        pub_conds: list[str] = []
        if as_of_year is not None:
            pub_conds.append(f"(p.pub_year IS NULL OR p.pub_year <= {int(as_of_year)})")
        pub_join = " JOIN _aletheia_pfilt pf ON pf.pub_id = p.pub_id" if use_pfilt else ""
        pub_where = (" WHERE " + " AND ".join(pub_conds)) if pub_conds else ""

        active_venue_ids: set[str] = set()
        for row in con.execute(
            f"""
            SELECT p.pub_id, p.doi, p.title, p.pub_year, p.pub_date, p.work_type, p.venue_id, p.publisher_id,
                   p.primary_domain, p.primary_field, p.primary_subfield, p.cited_by_count,
                   p.referenced_works_count, p.fwci, p.is_retracted, p.is_oa
            FROM publications p{pub_join}{pub_where}
            """
        ).fetchall():
            pid = row[0]
            if row[6]:
                active_venue_ids.add(row[6])
            g.publications[pid] = {
                "pub_id": pid,
                "doi": row[1],
                "title": row[2],
                "pub_year": row[3],
                "pub_date": row[4],
                "work_type": row[5],
                "venue_id": row[6],
                "publisher_id": row[7],
                "primary_domain": row[8],
                "primary_field": row[9],
                "primary_subfield": row[10],
                "cited_by_count": int(row[11] or 0),
                "referenced_works_count": int(row[12] or 0),
                "fwci": row[13],
                "is_retracted": bool(row[14]),
                "is_oa": bool(row[15]),
            }

        # Authorships FIRST so we know the exact active researcher & institution set for filtered subgraphs!
        auth_conds: list[str] = []
        if as_of_year is not None:
            auth_conds.append(f"(ea.pub_year IS NULL OR ea.pub_year <= {int(as_of_year)})")
        auth_join = " JOIN _aletheia_pfilt pf ON pf.pub_id = ea.pub_id" if use_pfilt else ""
        auth_where = (" WHERE " + " AND ".join(auth_conds)) if auth_conds else ""

        active_rids: set[str] = set()
        active_iids: set[str] = set()
        auth_raw_rows = con.execute(
            f"""
            SELECT ea.pub_id, ea.researcher_id, ea.author_position, ea.is_corresponding,
                   ea.raw_author_name, ea.institution_id, ea.raw_affiliation, ea.pub_year
            FROM edges_authorship ea{auth_join}{auth_where}
            """
        ).fetchall()

        for pub_id, raw_rid, _pos, _corr, _raw_name, raw_iid, _raw_aff, pyear in auth_raw_rows:
            if pub_id not in g.publications:
                continue
            rid = canon_r(raw_rid)
            if not rid:
                continue
            if researcher_ids_filter is not None and rid not in researcher_ids_filter:
                continue
            active_rids.add(rid)
            if raw_rid != rid:
                active_rids.add(raw_rid)
            if rid not in g.pub_authors[pub_id]:
                g.pub_authors[pub_id].append(rid)
            g.author_pubs[rid].add(pub_id)
            vid = g.publications[pub_id].get("venue_id")
            if vid:
                g.author_venue_counts[rid][vid] += 1
            iid = canon_i(raw_iid)
            if iid:
                active_iids.add(iid)
                if pyear is not None:
                    g.author_inst_years[rid][iid].add(int(pyear))
                else:
                    g.author_inst_years[rid].setdefault(iid, set())
                g.inst_authors[iid].add(rid)

        # Register active researcher filter in DuckDB when scoped so we never load 2.5M researchers unnecessarily
        use_rfilt = use_pfilt or (researcher_ids_filter is not None)
        scoped_rids = active_rids if use_pfilt else set(researcher_ids_filter or ())
        if use_rfilt and scoped_rids:
            try:
                import pyarrow as pa  # type: ignore

                con.register("_aletheia_rfilt", pa.table({"researcher_id": list(scoped_rids)}))
            except ImportError:
                con.execute("CREATE OR REPLACE TEMP TABLE _aletheia_rfilt (researcher_id VARCHAR)")
                con.executemany("INSERT INTO _aletheia_rfilt VALUES (?)", [(r,) for r in scoped_rids])

        if use_rfilt and not scoped_rids:
            r_rows = []
            aff_rows = []
        else:
            r_join = " JOIN _aletheia_rfilt rf ON rf.researcher_id = r.researcher_id" if use_rfilt else ""
            r_rows = con.execute(
                f"""
                SELECT r.researcher_id, r.canonical_name, r.orcid, r.identity_state, r.resolution_confidence,
                       r.first_pub_year, r.last_pub_year, r.works_count, r.primary_field
                FROM researchers r{r_join}
                """
            ).fetchall()
            aff_join = " JOIN _aletheia_rfilt rf ON rf.researcher_id = af.researcher_id" if use_rfilt else ""
            aff_where = f" WHERE (af.start_year IS NULL OR af.start_year <= {int(as_of_year)})" if as_of_year is not None else ""
            aff_rows = con.execute(
                f"SELECT af.researcher_id, af.institution_id, af.start_year, af.end_year FROM edges_affiliation af{aff_join}{aff_where}"
            ).fetchall()

        for row in r_rows:
            rid = canon_r(row[0])
            if not rid:
                continue
            if researcher_ids_filter is not None and rid not in researcher_ids_filter:
                continue
            if float(row[4] or 0.0) < min_confidence:
                continue
            g.researchers[rid] = {
                "researcher_id": rid,
                "canonical_name": row[1],
                "orcid": row[2],
                "identity_state": row[3],
                "resolution_confidence": float(row[4] or 0.0),
                "first_pub_year": row[5],
                "last_pub_year": row[6],
                "works_count": int(row[7] or 0),
                "primary_field": row[8],
            }

        # Ensure every author in g.author_pubs has a researcher entry
        for pub_id, raw_rid, _pos, _corr, _raw_name, _raw_iid, _raw_aff, pyear in auth_raw_rows:
            if pub_id not in g.publications:
                continue
            rid = canon_r(raw_rid)
            if rid and rid in g.author_pubs and rid not in g.researchers:
                g.researchers[rid] = {
                    "researcher_id": rid,
                    "canonical_name": _raw_name or rid,
                    "orcid": None,
                    "identity_state": "PROBABLE",
                    "resolution_confidence": 0.75,
                    "first_pub_year": pyear,
                    "last_pub_year": pyear,
                    "works_count": len(g.author_pubs[rid]),
                    "primary_field": g.publications[pub_id].get("primary_field"),
                }

        # Explicit affiliation history edges (e.g. from ORCID / author history)
        for raw_rid, raw_iid, sy, ey in aff_rows:
            rid = canon_r(raw_rid)
            iid = canon_i(raw_iid)
            if not rid or not iid:
                continue
            if researcher_ids_filter is not None and rid not in researcher_ids_filter:
                continue
            active_iids.add(iid)
            if sy is not None:
                end_y = int(ey) if ey is not None else (int(as_of_year) if as_of_year is not None else int(sy))
                if as_of_year is not None:
                    end_y = min(end_y, int(as_of_year))
                for yr in range(int(sy), max(int(sy), end_y) + 1):
                    g.author_inst_years[rid][iid].add(yr)
            else:
                g.author_inst_years[rid].setdefault(iid, set())
            g.inst_authors[iid].add(rid)

        # Load institutional lineage relationships (and include connected target institutions!)
        for src_i, dst_i, rtype in con.execute(
            "SELECT src_institution_id, dst_institution_id, relation_type FROM edges_institution_rel"
        ).fetchall():
            s_id = canon_i(src_i)
            d_id = canon_i(dst_i)
            if not s_id or not d_id or s_id == d_id:
                continue
            if use_pfilt and s_id not in active_iids and d_id not in active_iids:
                continue
            g.inst_relations[s_id].append((d_id, rtype))
            active_iids.add(s_id)
            active_iids.add(d_id)

        # Load institutions metadata (scoped to active_iids when filtered!)
        for row in con.execute(
            "SELECT institution_id, ror_id, canonical_name, country_code, inst_type, city, status FROM institutions"
        ).fetchall():
            iid = canon_i(row[0])
            if not iid:
                continue
            if use_pfilt and iid not in active_iids:
                continue
            g.institutions[iid] = {
                "institution_id": iid,
                "ror_id": row[1],
                "canonical_name": row[2],
                "country_code": row[3],
                "inst_type": row[4],
                "city": row[5],
                "status": row[6],
            }

        # Load venues metadata (scoped to active_venue_ids when filtered!)
        for row in con.execute(
            "SELECT venue_id, issn_l, display_name, venue_type, publisher_id, publisher_name, is_oa, is_in_doaj FROM venues"
        ).fetchall():
            if use_pfilt and row[0] not in active_venue_ids:
                continue
            g.venues[row[0]] = {
                "venue_id": row[0],
                "issn_l": row[1],
                "display_name": row[2],
                "venue_type": row[3],
                "publisher_id": row[4],
                "publisher_name": row[5],
                "is_oa": bool(row[6]),
                "is_in_doaj": bool(row[7]),
            }

        # Coauthorships computed from pub_authors (capped for hyper-consortium papers > 50 authors)
        for pid, authors in g.pub_authors.items():
            pyear = g.publications[pid].get("pub_year")
            if len(authors) < 2 or len(authors) > 50:
                continue
            for idx in range(len(authors)):
                u = authors[idx]
                for jdx in range(idx + 1, len(authors)):
                    v = authors[jdx]
                    if u == v:
                        continue
                    g.coauthor_weights[u][v] += 1
                    g.coauthor_weights[v][u] += 1
                    if pyear is not None:
                        pair = (u, v) if u < v else (v, u)
                        g.coauthor_years[pair].add(int(pyear))

        # Citations (strictly <= as_of_year)
        cit_join = (
            " JOIN _aletheia_pfilt pf1 ON pf1.pub_id = ec.citing_pub_id JOIN _aletheia_pfilt pf2 ON pf2.pub_id = ec.cited_pub_id"
            if use_pfilt
            else ""
        )
        cit_where = f" WHERE (ec.citing_year IS NULL OR ec.citing_year <= {int(as_of_year)})" if as_of_year is not None else ""
        cit_rows = con.execute(
            f"SELECT ec.citing_pub_id, ec.cited_pub_id, ec.citing_year FROM edges_citation ec{cit_join}{cit_where}"
        ).fetchall()
    finally:
        if use_pfilt:
            try:
                con.unregister("_aletheia_pfilt")
            except Exception:
                pass
        try:
            con.unregister("_aletheia_rfilt")
        except Exception:
            pass

    for citing_p, cited_p, cyear in cit_rows:
        if citing_p not in g.publications or cited_p not in g.publications:
            continue
        if citing_p == cited_p:
            continue
        g.pub_cites[citing_p].add(cited_p)
        g.pub_cited_by[cited_p].add(citing_p)
        c_authors = g.pub_authors.get(citing_p, ())
        t_authors = g.pub_authors.get(cited_p, ())
        if len(c_authors) <= 25 and len(t_authors) <= 25:
            for u in c_authors:
                for v in t_authors:
                    g.author_cites[u][v] += 1
                    g.author_cited_by[v][u] += 1
                    if cyear is not None:
                        g.author_cite_years[(u, v)].append(int(cyear))

    # Editorial links (strictly <= as_of_year)
    ed_where = f" WHERE (start_year IS NULL OR start_year <= {int(as_of_year)})" if as_of_year is not None else ""
    for raw_rid, vid, role_type, sy, ey, ev_ref in con.execute(
        f"SELECT researcher_id, venue_id, role_type, start_year, end_year, evidence_ref FROM edges_editorial{ed_where}"
    ).fetchall():
        rid = canon_r(raw_rid)
        if not rid or not vid:
            continue
        g.venue_editors[vid].append(
            {
                "researcher_id": rid,
                "role_type": role_type,
                "start_year": sy,
                "end_year": ey,
                "evidence_ref": ev_ref,
            }
        )
        g.author_editorial_venues[rid].add(vid)

    # Funding links
    fund_where = f" WHERE (pub_year IS NULL OR pub_year <= {int(as_of_year)})" if as_of_year is not None else ""
    for pid, aid, fid in con.execute(
        f"SELECT pub_id, award_id, funder_id FROM edges_funding{fund_where}"
    ).fetchall():
        if pid not in g.publications:
            continue
        key = aid or fid
        if not key:
            continue
        g.pub_awards[pid].add(key)
        for rid in g.pub_authors.get(pid, ()):
            g.author_awards[rid].add(key)

    # Shared artifact / dataset links
    art_where = f" WHERE (pub_year IS NULL OR pub_year <= {int(as_of_year)})" if as_of_year is not None else ""
    for pid, art_id in con.execute(
        f"SELECT pub_id, artifact_id FROM edges_artifact_share{art_where}"
    ).fetchall():
        if pid not in g.publications:
            continue
        g.pub_artifacts[pid].add(art_id)
        g.artifact_pubs[art_id].add(pid)

    # Integrity notices (strictly <= as_of_year when notice_year is present — zero hindsight leakage!)
    int_where = f" WHERE (notice_year IS NULL OR notice_year <= {int(as_of_year)})" if as_of_year is not None else ""
    for row in con.execute(
        f"""
        SELECT notice_id, pub_id, original_doi, notice_nature, reason_raw, reason_category,
               original_year, notice_year, notice_date, is_misconduct_indicator, is_honest_error_only
        FROM integrity_notices{int_where}
        """
    ).fetchall():
        pid = row[1]
        if pid and pid in g.publications:
            g.integrity_notices[pid].append(
                {
                    "notice_id": row[0],
                    "original_doi": row[2],
                    "notice_nature": row[3],
                    "reason_raw": row[4],
                    "reason_category": row[5],
                    "original_year": row[6],
                    "notice_year": row[7],
                    "notice_date": row[8],
                    "is_misconduct_indicator": bool(row[9]),
                    "is_honest_error_only": bool(row[10]),
                }
            )

    return g
