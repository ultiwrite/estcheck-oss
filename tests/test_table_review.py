# SPDX-License-Identifier: Apache-2.0
"""`estcheck review`, notice lookup, and the lookups and removals it shares with older commands."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
HAS_SCIPY = importlib.util.find_spec("scipy") is not None
if HAS_SCIPY:
    from estcheck.aletheia import notices as nt
    from estcheck.aletheia import table_review as tr

RW_HEAD = "Record ID,OriginalPaperDOI,OriginalPaperPubMedID,RetractionDate,RetractionDOI,RetractionNature\n"


@unittest.skipUnless(HAS_SCIPY, "optional [aletheia] dependencies not installed")
class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def write(self, text, name="t.csv"):
        p = self.dir / name
        p.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return p

    def problems(self, text, measure=None, name="t.csv"):
        with self.assertRaises(tr.TableError) as cm:
            tr.load_table(self.write(text, name), measure)
        return "\n".join(cm.exception.problems)


class NoticeTests(Base):
    def n(self, kind, date):
        return nt.Notice(kind, date, None, "t")

    def test_kinds(self):
        for raw, want in {
            "Retraction": "retracted", "withdrawal": "retracted", "removal": "retracted",
            "partial_retraction": "partially_retracted", "Expression of concern": "expression_of_concern",
            "expression_of_concern": "expression_of_concern", "Correction": "corrected", "erratum": "corrected",
            "corrigendum": "corrected", "Reinstatement": "reinstated", "new_version": "other_notice", "": "other_notice",
        }.items():
            self.assertEqual(nt.notice_kind(raw), want, raw)

    def test_reinstatement_only_cancels_earlier_dated_notices(self):
        ret, back = self.n("retracted", "2020-01-01"), self.n("reinstated", "2021-01-01")
        self.assertEqual(nt.resolve_status([ret, back]), "reinstated")
        self.assertEqual(nt.resolve_status([ret, back, self.n("retracted", "2022-01-01")]), "retracted")
        self.assertEqual(nt.resolve_status([self.n("retracted", None), back]), "retracted")
        self.assertEqual(nt.resolve_status([ret, self.n("reinstated", None)]), "retracted")
        self.assertEqual(nt.resolve_status([self.n("retracted", "2021-01-01"), back]), "retracted")
        self.assertEqual(nt.resolve_status([self.n("corrected", "2020-01-01"), self.n("expression_of_concern", "2019-01-01")]), "expression_of_concern")
        self.assertEqual(nt.resolve_status([]), "no_notice_found")

    def test_retraction_watch_matching(self):
        p = self.write(RW_HEAD + '1,10.1/A,0,5/16/2019 0:00,10.1/n,Retraction\n2,unavailable,123,1/2/2020 0:00,,"Expression of concern"\n3,10.9/z,0,1/1/2026 0:00,,Retraction\n')
        rw = nt.load_retraction_watch(p, ["10.1/a"], ["123", "0"])
        self.assertEqual([(x.kind, x.date, x.notice_doi) for x in rw["by_doi"]["10.1/a"]], [("retracted", "2019-05-16", "10.1/n")])
        self.assertEqual(rw["by_pmid"]["123"][0].kind, "expression_of_concern")
        self.assertNotIn("0", rw["by_pmid"])  # PMID 0 means "none found" and must not match
        self.assertEqual((rw["records"], rw["latest_notice_date"]), (3, "2026-01-01"))
        with self.assertRaisesRegex(ValueError, "not a Retraction Watch CSV"):
            nt.load_retraction_watch(self.write("a,b\n1,2\n"), [], [])

    def test_crossref_answers_and_failures(self):
        body = {"message": {"updated-by": [{"DOI": "10.1/N", "type": "retraction", "source": "retraction-watch", "updated": {"date-parts": [[2023, 4, 2]]}}]}}
        hits, err = nt.crossref_notices("10.1/a", get_json=lambda _u: (200, body))
        self.assertIsNone(err)
        self.assertEqual(hits, [nt.Notice("retracted", "2023-04-02", "10.1/n", "crossref:retraction-watch")])
        self.assertEqual(nt.crossref_notices("10.1/a", get_json=lambda _u: (200, {"message": {}})), ([], None))
        for bad in ((404, None), (503, None), (200, None), (200, [])):
            hits, err = nt.crossref_notices("10.1/a", get_json=lambda _u, b=bad: b)
            self.assertIsNone(hits, bad)
            self.assertTrue(err)
        with mock.patch.object(nt, "_http_get_json", side_effect=OSError):
            self.assertIsNone(nt.crossref_notices("10.1/a", get_json=nt._http_get_json)[0])

    def test_doi_with_reserved_characters_is_escaped(self):
        seen = []
        nt.crossref_notices("10.1016/s0140-6736(20)1#x?y", get_json=lambda u: (seen.append(u), (404, None))[1])
        self.assertTrue(seen[0].endswith("10.1016%2Fs0140-6736%2820%291%23x%3Fy"))


class TableReadingTests(Base):
    def test_measure_is_never_guessed(self):
        self.assertIn("--measure", self.problems("study,effect,ci_lo,ci_hi\nA,1.2,1,1.5\nB,1.1,1,1.3\n"))
        self.assertEqual(tr.load_table(self.write("study,OR,lower,upper\nA,1.2,1,1.44\nB,1.1,1,1.21\n"))["measure"], "or")
        self.assertIn("does not match", self.problems("study,OR,lower,upper\nA,1.2,1,1.44\nB,1.1,1,1.21\n", "md"))
        self.assertIn("Several effect columns", self.problems("study,OR,RR,lower,upper\nA,1.2,1.1,1,1.5\n"))

    def test_every_bad_row_is_reported_and_stops_the_run(self):
        msg = self.problems(
            "study,OR,lower,upper,retraction_status\nGood 2001,0.7,0.5,0.98,\nTotal,0.7,0.6,0.8,\n,0.7,0.6,0.8,\n"
            "Out 2002,0.5,0.6,0.8,\nText 2003,n.s.,0.6,0.8,\nComma 2004,\"0,7\",0.6,0.8,\nNeg 2005,-0.3,-0.5,-0.1,\nOdd 2006,0.7,0.6,0.8,maybe\nEmpty 2007,,,,\n")
        for part in ("Row 3 (Total): looks like a pooled", "Row 4: no study name", "Row 5 (Out 2002): the estimate 0.5 is not inside",
                     "Row 6 (Text 2003): `OR` is not a number", "use a decimal point", "Row 8 (Neg 2005): odds ratios and their intervals must be above zero",
                     "Row 9 (Odd 2006): retraction status 'maybe'", "Row 10 (Empty 2007): no usable numbers"):
            self.assertIn(part, msg)
        self.assertNotIn("Good 2001", msg)

    def test_summary_rows_versus_study_names(self):
        for label in ("Total", "Subtotal (I2 = 5%)", "Overall", "Pooled estimate", "Random-effects model", "Grand total"):
            self.assertTrue(tr.SUMMARY_ROW_RE.match(label), label)
        for label in ("Totaro 2001", "Overallen 2003", "SUMMIT 2010", "Combined study 2001", "Fixed 2010", "Randomized 2009"):
            self.assertFalse(tr.SUMMARY_ROW_RE.match(label), label)

    def test_non_finite_zero_variance_and_short_tables(self):
        self.assertIn("not a number", self.problems("study,yi,vi\nA,nan,0.1\nB,1,0.1\n"))
        self.assertIn("above zero", self.problems("study,yi,vi\nA,1,0\nB,1,0.1\n"))
        self.assertIn("above zero", self.problems("study,yi,sei\nA,1,-0.2\nB,1,0.1\n"))
        self.assertIn("At least two studies", self.problems("study,yi,vi\nA,1,0.1\n"))
        self.assertIn("5 cells but the header has 3", self.problems("study,yi,vi\nA,1,0.1,x,y\nB,1,0.1\n"))
        self.assertIn("save the sheet as CSV", self.problems(b"PK", name="t.xlsx"))

    def test_metafor_and_meta_column_names(self):
        a = tr.load_table(self.write("author,year,ai,bi,ci,di\nA,2001,4,119,11,128\nB,2002,6,300,29,274\n"), "or")
        b = tr.load_table(self.write("study,event.e,n.e,event.c,n.c\nA 2001,4,123,11,139\nB 2002,6,306,29,303\n"), "or")
        self.assertEqual([(r.yi, r.vi) for r in a["records"]], [(r.yi, r.vi) for r in b["records"]])
        self.assertEqual(a["studies"][0]["label"], "A 2001")
        self.assertIn("group size", self.problems("study,ai,n1i,ci,n2i\nA,9,8,1,9\nB,1,8,1,9\n", "or"))
        self.assertIn("ambiguous", self.problems("study,effect,se\nA,1.2,0.1\nB,1.2,0.1\n", "or"))

    def test_encodings_separators_and_minus_signs(self):
        t = tr.load_table(self.write("\ufeffstudy;yi;vi\nMüller 2001;\u22120.5;0.1\nB 2002;-0.2;0.1\n"))
        self.assertEqual((t["studies"][0]["label"], t["records"][0].yi), ("Müller 2001", -0.5))
        t = tr.load_table(self.write("study\tyi\tvi\nMüller 2001\t1\t0.1\nB 2002\t2\t0.1\n".encode("cp1252")))
        self.assertEqual(t["studies"][0]["label"], "Müller 2001")

    def test_typing_error_warning_allows_for_rounding(self):
        t = tr.load_table(self.write("study,OR,lower,upper\nFine,0.7,0.5,1.0\nTypo,0.85,0.2,1.2\n"))
        self.assertEqual(len(t["warnings"]), 1)
        self.assertIn("Typo", t["warnings"][0])


class ReviewTests(Base):
    TABLE = "study,doi,OR,lower,upper\nA 2001,10.1/a,0.70,0.50,0.98\nB 2003,10.1/b,0.40,0.25,0.64\nC 2005,10.1/c,0.90,0.60,1.35\nD 2006,,0.80,0.50,1.28\n"

    def rw(self, *rows):
        return self.write(RW_HEAD + "".join(rows), "rw.csv")

    def test_published_example_matches_the_published_numbers(self):
        # README: PMC10754263:T7, -0.441665 -> -0.451574 after removing one retracted row.
        res = tr.review_table(ROOT / "examples/review/covid_outpatient_trials.csv", measure="or",
                              retractions_csv=ROOT / "examples/review/notices_excerpt.csv")
        self.assertEqual((res["pooled"]["all_rows"]["k"], res["pooled"]["all_rows"]["clusters"]), (60, 51))
        self.assertAlmostEqual(res["pooled"]["all_rows"]["reml"]["theta"], -0.441665, places=6)
        self.assertAlmostEqual(res["pooled"]["without_retracted"]["reml"]["theta"], -0.451574, places=6)
        self.assertEqual([s["label"] for s in res["studies"] if s["status"] == "retracted"], ["Metformin-TOGETHER35"])
        self.assertIn("0.640 (95% CI 0.524 to 0.782) becomes 0.633", tr.render_markdown(res))
        json.dumps(res, allow_nan=False)

    def test_unchecked_rows_are_never_called_clean(self):
        t = self.write(self.TABLE)
        plain = tr.render_markdown(tr.review_table(t))
        self.assertIn("Retractions were not looked up", plain)
        self.assertNotIn("no retraction or concern found", plain)

        res = tr.review_table(t, retractions_csv=self.rw("1,10.9/z,0,1/1/2020 0:00,,Retraction\n"))
        self.assertEqual([s["status"] for s in res["studies"]], ["no_notice_found"] * 3 + ["not_checked"])
        text = tr.render_markdown(res)
        self.assertIn("no retraction or concern found for the 3 rows checked", text)
        self.assertIn("1 row could not be looked up", text)

        down = tr.review_table(t, live=True, crossref=lambda _d: (None, "lookup failed (HTTP 503)"), pause=0)
        self.assertEqual(down["status_counts"], {"not_checked": 4})
        self.assertIn("4 rows could not be looked up", tr.render_markdown(down))

    def test_live_lookup_stops_after_repeated_failures_but_not_after_unknown_dois(self):
        rows = "study,doi,yi,vi\n" + "".join(f"S{i} 2001,10.1/{i},0.1,0.1\n" for i in range(6))
        calls = []
        tr.review_table(self.write(rows), live=True, pause=0, crossref=lambda d: (calls.append(d), (None, "lookup failed (X)"))[1])
        self.assertEqual(len(calls), 3)
        calls.clear()
        tr.review_table(self.write(rows), live=True, pause=0, crossref=lambda d: (calls.append(d), (None, "DOI not registered with Crossref"))[1])
        self.assertEqual(len(calls), 6)

    def test_retracted_concern_and_reinstated_rows(self):
        res = tr.review_table(self.write(self.TABLE), retractions_csv=self.rw(
            "1,10.1/b,0,1/1/2020 0:00,10.1/n,Retraction\n", "2,10.1/a,0,1/1/2021 0:00,,Expression of concern\n",
            "3,10.1/c,0,1/1/2019 0:00,,Retraction\n", "4,10.1/c,0,1/1/2020 0:00,,Reinstatement\n"))
        self.assertEqual([s["status"] for s in res["studies"]], ["expression_of_concern", "retracted", "reinstated", "not_checked"])
        self.assertEqual([res["pooled"][k]["k"] for k in ("all_rows", "without_retracted", "without_any_flagged")], [4, 3, 2])
        text = tr.render_markdown(res)
        self.assertIn("1 of 4 rows is retracted (B 2003); 1 of 4 rows has an expression of concern (A 2001)", text)

    def test_own_column_can_raise_but_not_lower_the_status(self):
        t = self.write("study,doi,yi,vi,retracted\nA 2001,10.1/a,1,0.1,no\nB 2002,10.1/b,2,0.1,yes\nC 2003,10.1/c,3,0.1,\n")
        res = tr.review_table(t, retractions_csv=self.rw("1,10.1/a,0,1/1/2020 0:00,,Retraction\n"))
        self.assertEqual([s["status"] for s in res["studies"]], ["retracted", "retracted", "no_notice_found"])

    def test_nothing_left_and_one_left(self):
        t = "study,yi,vi,retracted\nA 2001,1,0.1,yes\nB 2002,2,0.1,{}\nC 2003,3,0.1,yes\n"
        self.assertIn("nothing is left to pool", tr.render_markdown(tr.review_table(self.write(t.format("yes")))))
        one = tr.render_markdown(tr.review_table(self.write(t.format("no"))))
        self.assertIn("one study is left, 2.00 (95% CI 1.38 to 2.62)", one)

    def test_overlap_groups_and_single_study_tables(self):
        t = "study,doi,yi,vi\nA 2001 PFS,10.1/a,1,0.1\nA 2001 OS,https://doi.org/10.1/A,1.2,0.2\nB 2002,10.1/b,0.5,0.1\nC 2003,10.1/c,0.1,0.1\n"
        res = tr.review_table(self.write(t))
        self.assertEqual([[r["row"] for r in g["rows"]] for g in res["overlap_groups"]], [[2, 3]])
        self.assertTrue(res["pooled"]["all_rows"]["overlap_adjusted"]["estimable"])
        self.assertIn("2 rows belong to 1 group that share a study, so 4 rows count as 3 studies", tr.render_markdown(res))

        same = "study,doi,yi,vi\nA 2001 PFS,10.1/a,1,0.1\nA 2001 OS,10.1/a,1.2,0.2\n"
        text = tr.render_markdown(tr.review_table(self.write(same)))
        self.assertIn("all rows come from one study", text)
        self.assertIn("not estimable from one study", text)

    def test_like_is_compared_with_like_when_overlap_disappears(self):
        t = "study,doi,yi,vi,retracted\nA 2001 PFS,10.1/a,1,0.1,yes\nA 2001 OS,10.1/a,1.2,0.2,\nB 2002,10.1/b,0.5,0.1,\nC 2003,10.1/c,0.1,0.1,\n"
        res = tr.review_table(self.write(t))
        self.assertEqual(res["effect_of_removal"]["without_retracted"]["compared_with"], "hartung_knapp")

    def test_labels_cannot_inject_markup(self):
        t = 'study,yi,vi,retracted\n"<img src=x> | [x](http://e) `y`",1,0.1,yes\nB 2002,2,0.1,\nC 2003,2,0.1,\n'
        text = tr.render_markdown(tr.review_table(self.write(t)))
        self.assertNotIn("<img", text.replace("\\<img", ""))
        self.assertIn("\\| \\[x\\]", text)

    def test_cli_writes_files_and_uses_exit_codes(self):
        t, out, js = self.write(self.TABLE), self.dir / "r.md", self.dir / "r.json"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(tr.cli_dispatch(["review", str(t), "--out", str(out), "--json", str(js)]), 0)
        self.assertIn("## Short answer", out.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(js.read_text(encoding="utf-8"))["schema_version"], tr.SCHEMA_VERSION)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(tr.cli_dispatch(["review", str(self.dir / "missing.csv")]), 2)
            self.assertEqual(tr.cli_dispatch(["review", str(t), "--retractions", str(t)]), 2)
        self.assertIn("not a Retraction Watch CSV", err.getvalue())


class SharedCommandTests(Base):
    def test_reconstruct_removes_rows_marked_by_retraction_status(self):
        # `retraction_status` is the documented field; it used to be ignored and the row stayed in.
        from estcheck.aletheia.aletheia_ii.workflows import reconstruct_payload

        rows = [{"label": n, "yi": y, "vi": 0.04} for n, y in (("A 2001", -0.5), ("B 2003", -0.2), ("C 2005", -0.3))]
        rows[1]["retraction_status"] = "retracted"
        cf = reconstruct_payload(json.dumps({"studies": rows}))["counterfactual"]
        self.assertEqual((cf["removed_ids"], cf["k_counterfactual"]), (["s2"], 2))
        self.assertIsNone(reconstruct_payload(json.dumps({"studies": rows, "remove_ids": []}))["counterfactual"])

    def test_check_doi_fails_closed(self):
        from estcheck.aletheia.aletheia_ii import workflows as wf

        def run(crossref, openalex, doi="10.1/a", **kw):
            with mock.patch.object(wf.notices, "crossref_notices", return_value=crossref), \
                    mock.patch.object(wf, "_openalex_get", **openalex):
                return wf._check_doi_offline_or_live(doi, **kw)

        down, up = {"side_effect": OSError}, {"return_value": (200, {"id": "x/W1", "is_retracted": False})}
        res = run((None, "lookup failed"), down)
        self.assertEqual((res["ok"], res["status"]), (False, "not_checked"))
        self.assertEqual(run((None, "x"), {"return_value": (429, None)})["status"], "not_checked")
        self.assertEqual(run(([], None), down)["status"], "no_notice_found")
        self.assertEqual(run(([wf.notices.Notice("retracted", None, None, "t")], None), up)["status"], "retracted")
        self.assertEqual(run(([], None), {"return_value": (200, {"is_retracted": True})})["status"], "retracted")
        self.assertEqual(run(([], None), up, offline=True)["status"], "not_checked")
        self.assertEqual(run(([], None), up, doi="nonsense")["status"], "invalid_doi")

    def test_cached_active_status_is_not_evidence(self):
        from estcheck.aletheia.aletheia_ii import workflows as wf

        with mock.patch.object(wf, "_cached_doi_record", return_value={"retraction_status": "active"}):
            self.assertEqual(wf._check_doi_offline_or_live("10.1/a", offline=True)["status"], "not_checked")
        with mock.patch.object(wf, "_cached_doi_record", return_value={"retraction_status": "retracted"}):
            self.assertEqual(wf._check_doi_offline_or_live("10.1/a", offline=True)["status"], "retracted")


if __name__ == "__main__":
    unittest.main()
