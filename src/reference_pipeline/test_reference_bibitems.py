"""Regression tests for reference fields with TeX and .bbl bibliography markup."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from .extraction.citation_extractor import extract_citation_keys_from_text
from .extraction.papers_bib_loader import parse_papers_bib_file
from .exporting.reference_exporter import export_bibtex
from .extraction.reference_extractor import extract_bibitems
from .processing.reference_parser import _parse_aas_journal_reference, parse_reference
from .processing.reference_quality import reference_field_issues


BIBITEMS = r"""\begin{thebibliography}{5}
\bibitem[BLNN]{BLNN} I. Biswas, Fatima Laytimi, D. S. Nagraj and Werner Nahm,
On Anti-ample Vector Bundles and Nef and Big Vector Bundles,
\emph{*Jour. Geom. Phy.*} {\bf 203} (2024).
\bibitem[BS]{BS} I. Biswas and S. Subramanian,
Parabolic ample bundles III: Numerically effective vector bundles,
\emph{Proc. Indian Acad. Sci. (Math. Sci.)} {\bf 109} (1999), 41--46.
\bibitem[Brenner et~al.(2019)Brenner, Eldredge, and Freund]{Brenner2019}
M.~P. Brenner, J.~D. Eldredge, and J.~B. Freund,
\x60\x60Perspective on machine learning for advancing
fluid mechanics,'' \textit{*Phys. Rev. Fluids*} \textbf{**4**}(10), 100501 (2019).
\bibitem{BLNN_marked}
Indranil Biswas, Fatima Laytimi, D.~S. Nagaraj, and Werner Nahm,
\emph{On anti-ample vector bundles and nef and big vector bundles},
J. Geom. Phys. \textbf{203} (2024), Paper No. 105273, 6.
\bibitem{Frolov:1999fv}
A.~V.~Frolov, \x60\x60Continuous selfsimilarity breaking in critical collapse,''
Phys. Rev. D \textbf{61}, 084006 (2000)
%doi:10.1103/PhysRevD.61.084006
%[arXiv:gr-qc/9908046 [gr-qc]].
\end{thebibliography}""".replace(r"\x60", chr(96))


class BibitemFieldTests(TestCase):
    def test_author_title_and_publication_fields(self):
        # Run identical content through both normal source entry points.
        with TemporaryDirectory() as directory:
            for suffix in ("tex", "bbl"):
                with self.subTest(source=suffix):
                    path = Path(directory) / f"references.{suffix}"
                    path.write_text(BIBITEMS, encoding="utf-8")
                    refs = {r["citation_key"]: parse_reference(r) for r in extract_bibitems(path)}
                    blnn = refs["BLNN"]
                    self.assertEqual(blnn["authors"], ["I. Biswas", "Fatima Laytimi", "D. S. Nagraj", "Werner Nahm"])
                    self.assertEqual(blnn["title"], "On Anti-ample Vector Bundles and Nef and Big Vector Bundles")
                    self.assertEqual((blnn["journal"], blnn["volume"], blnn["year"]),
                                     ("Jour. Geom. Phy.", "203", 2024))
                    self.assertIsNone(blnn.get("pages"))
                    self.assertEqual(refs["BS"]["pages"], "41--46")

                    brenner = refs["Brenner2019"]
                    self.assertEqual(brenner["authors"], ["M. P. Brenner", "J. D. Eldredge", "J. B. Freund"])
                    self.assertEqual(brenner["title"], "Perspective on machine learning for advancing fluid mechanics")
                    self.assertEqual((brenner["journal"], brenner["volume"], brenner["number"], brenner["pages"]),
                                     ("Phys. Rev. Fluids", "4", "10", "100501"))

                    marked = refs["BLNN_marked"]
                    self.assertEqual(marked["title"], "On anti-ample vector bundles and nef and big vector bundles")
                    self.assertEqual((marked["journal"], marked["pages"]), ("J. Geom. Phys.", "105273"))
                    self.assertIsNone(marked.get("number"))

                    frolov = refs["Frolov:1999fv"]
                    self.assertEqual((frolov["doi"], frolov["arxiv_id"]),
                                     ("10.1103/PhysRevD.61.084006", "gr-qc/9908046"))
                    self.assertFalse(any(reference_field_issues(frolov).values()))

    def test_report_identifies_missing_and_mixed_fields(self):
        quote = chr(96) * 2
        issues = reference_field_issues({
            "title": None, "year": 2024, "pages": "2024", "journal": "emphJour. Geom. Phy.",
            "author_text": f"I. Biswas, {quote}A title that was put in the wrong field,''",
            "raw_content": f"I. Biswas, {quote}A title that was put in the wrong field,'' (2024)",
        })
        self.assertEqual(issues["missing"], ["title", "authors"])
        self.assertCountEqual(issues["suspicious"], ["title_in_authors", "invalid_journal", "year_in_pages"])

    def test_four_digit_issue_before_publication_year(self):
        quote = chr(96) * 2
        raw = rf"N.~E. Huang, {quote}An empirical study,'' \textit{{Proc. R. Soc. A}} \textbf{{454}}(1971), 903--995 (1998)."
        result = parse_reference({"raw_content": raw})
        self.assertEqual((result["volume"], result["number"], result["pages"], result["year"]),
                         ("454", "1971", "903--995", 1998))

    def test_bibtex_braced_values_with_literal_quotes(self):
        text = """
@article{first,
  title = {A literal " quote in {a group}},
  url = {http://example.org/a."}
}
@article(second,
  title = "{A protected " quote} in a quoted field",
  note = {A parenthesis ) stays inside braces}
)
@misc{third, title = {Third}}
"""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "references.bib"
            path.write_text(text, encoding="utf-8")
            refs = parse_papers_bib_file(path)
        self.assertEqual([ref["citation_key"] for ref in refs], ["first", "second", "third"])
        self.assertEqual(refs[0]["title"], 'A literal " quote in {a group}')
        self.assertEqual(refs[1]["title"], '{A protected " quote} in a quoted field')

    def test_export_can_be_read_after_incomplete_latex_field(self):
        refs = [
            {"canonical_key": "broken", "title": "Text ending in a backslash\\", "author_text": r"J. Author \{Team\}"},
            {"canonical_key": "next", "title": "Following citation"},
        ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "references.bib"
            export_bibtex(refs, path)
            reloaded = parse_papers_bib_file(path)
        self.assertEqual(len(reloaded), 2)
        self.assertEqual(reloaded[0]["title"], "Text ending in a backslash")
        self.assertEqual(reloaded[0]["author_text"], r"J. Author \{Team\}")

    def test_loader_resumes_at_the_next_bibtex_entry(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "references.bib"
            path.write_text("@article{broken, title={Missing brace\n@misc{next, title={Valid}}\n", encoding="utf-8")
            stats = {}
            records = parse_papers_bib_file(path, stats=stats)
        self.assertEqual(stats["entries_malformed"], 1)
        self.assertEqual([ref["citation_key"] for ref in records], ["next"])

    def test_tex_accents_are_not_title_delimiters(self):
        raw = r'M. G{\"u}rses and C. {\c S}ent{\"u}rk, \emph{Journal Name} \textbf{47} (2022).'
        result = parse_reference({"raw_content": raw})
        self.assertIsNone(result["title"])
        self.assertEqual(result["year"], 2022)

    def test_bibliography_bounds_exclude_ieee_biography(self):
        text = r"""
\begin{document}
\bibliography{reference}
\begin{IEEEbiography}{Example Author}
Example Author received a degree in 2025. She is currently pursuing a Ph.D.
\end{IEEEbiography}
\begin{itemize}
\item One prose item mentions 2024 and vol. 5.
\item Another prose item mentions 2025 and should not become a reference.
\end{itemize}
\end{document}
"""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "merged.tex"
            path.write_text(text, encoding="utf-8")
            self.assertEqual(extract_bibitems(path), [])

    def test_title_first_lists_and_italic_title_with_plain_venue(self):
        text = r"""
\chapter{EBES bibliography}
\begin{itemize}
\item
Event-based simulation of single-photon beam splitters and Mach-Zehnder interferometers,
K. De Raedt, H. De Raedt, and K. Michielsen, Europhys. Lett. 69, 861 -- 867 (2005).
\href{https://doi.org/10.48550/arXiv.quant-ph/0501141}{DOI}
\end{itemize}
\chapter{Other text}
\begin{itemize}
\item Not in the bibliography, vol. 4 (2024).
\end{itemize}
"""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "merged.tex"
            path.write_text(text, encoding="utf-8")
            refs = [parse_reference(r) for r in extract_bibitems(path)]
        self.assertEqual(len(refs), 1)
        self.assertTrue(refs[0]["title"].startswith("Event-based simulation"))
        self.assertEqual(refs[0]["authors"], ["K. De Raedt", "H. De Raedt", "K. Michielsen"])
        self.assertEqual(refs[0]["journal"], "Europhys. Lett.")
        self.assertEqual(refs[0]["arxiv_id"], "quant-ph/0501141")

        bcs = parse_reference({"raw_content": r"""A. Ber, V. Chilin, F. Sukochev,
{\it Continuous derivations on algebras of locally measurable operators are inner},
Proc. Lond. Math. Soc. 109(1) (2014), 65--89."""})
        self.assertEqual(bcs["authors"], ["A. Ber", "V. Chilin", "F. Sukochev"])
        self.assertTrue(bcs["title"].startswith("Continuous derivations"))
        self.assertEqual((bcs["journal"], bcs["volume"], bcs["number"], bcs["pages"]),
                         ("Proc. Lond. Math. Soc.", "109", "1", "65--89"))

    def test_ambiguous_text_does_not_supply_guessed_metadata(self):
        result = parse_reference({"raw_content": "An unidentified passage about research in 2025."})
        self.assertFalse(result["authors"])
        self.assertIsNone(result["title"])
        self.assertIsNone(result["year"])

    def test_plain_bibitem_with_volume_year_and_article_number(self):
        raw = (
            "Andrada A. and Tocachier A., Harmonic Complex Structures and Special Hermitian "
            "Metrics on Products of Sasakian Manifolds, 34(2024) article number 181."
        )
        result = parse_reference({"citation_key": "andrada", "raw_content": raw})
        self.assertEqual(result["entry_type"], "article")
        self.assertEqual(result["authors"], ["Andrada A.", "Tocachier A."])
        self.assertEqual(
            result["title"],
            "Harmonic Complex Structures and Special Hermitian Metrics on Products of Sasakian Manifolds",
        )
        self.assertEqual((result["volume"], result["year"], result["pages"]), ("34", 2024, "181"))
        self.assertIsNone(result.get("journal"))
        self.assertIsNone(result.get("number"))

        ambiguous = parse_reference({"raw_content": "Research summary, 34(2024) article number 181."})
        self.assertFalse(ambiguous["authors"])
        self.assertIsNone(ambiguous.get("title"))

    def test_unmarked_bibitems_use_publication_tail_to_split_fields(self):
        cases = [
            (
                r'R. G\"{o}mez, Deep Learning, J. Math. Soc. 29 (1992), 55--66.',
                (["R. G\u00f6mez"], "Deep Learning", "J. Math. Soc.", "29", None, 1992, "55--66"),
            ),
            (
                r"Taylor, B.and C. L\'opez, Stability, noise and free boundaries, Ann. Appl. Math. (2) XIII (2005), no. 3, article no. 49, 12 pp.",
                (["Taylor, B.", "C. L\u00f3pez"], "Stability, noise and free boundaries",
                 "Ann. Appl. Math. (2)", "XIII", "3", 2005, "49"),
            ),
            (
                r"M. Smith and Anna Lee, New bounds for matrix kernels, Acta Stat., {\bf 18}, 113--124 (2003).",
                (["M. Smith", "Anna Lee"], "New bounds for matrix kernels",
                 "Acta Stat.", "18", None, 2003, "113--124"),
            ),
        ]
        fields = ("authors", "title", "journal", "volume", "number", "year", "pages")
        for raw, expected in cases:
            with self.subTest(citation=raw):
                result = parse_reference({"raw_content": raw})
                self.assertEqual(tuple(result.get(field) for field in fields), expected)

        book = parse_reference({"raw_content": r"D. Li, Introduction to kernel methods, ESI Lectures in applied mathematics, (2021)."})
        self.assertEqual((book["entry_type"], book["series"], book["title"], book["year"]),
                         ("book", "ESI Lectures in applied mathematics", "Introduction to kernel methods", 2021))

        preprint = parse_reference({"raw_content": "B. Ng, Error estimates for transport equations, https://arxiv.org/abs/2403.11223."})
        self.assertEqual((preprint["title"], preprint["arxiv_id"], preprint["year"]),
                         ("Error estimates for transport equations", "2403.11223", None))

    def test_bibitem_author_year_title_and_publication_variants(self):
        fields = ("authors", "year", "title", "journal", "volume", "number", "pages")
        cases = [
            (
                "White JM, Park R (2018b) Bus signals in the U.S. Systems, Signals and Control 12(S2):S14--S21",
                (["White JM", "Park R"], 2018, "Bus signals in the U.S.",
                 "Systems, Signals and Control", "12", "S2", "S14--S21"),
            ),
            (
                "Ahmed A et al. (2022) Is urban demand changing? Regional Science Review 28:120,309",
                (["Ahmed A", "others"], 2022, "Is urban demand changing?",
                 "Regional Science Review", "28", None, "120,309"),
            ),
            (
                "Taylor J and Smith P (2017). Impact of parking costs in the U.K.",
                (["Taylor J", "Smith P"], 2017, "Impact of parking costs in the U.K.", None, None, None, None),
            ),
        ]
        for raw, expected in cases:
            with self.subTest(citation=raw):
                result = parse_reference({"raw_content": raw})
                self.assertEqual(tuple(result.get(field) for field in fields), expected)

        organization = parse_reference({
            "raw_content": r"{Research and Data Centre} (2020) {Mobility and access in Montr\'eal}. Open Archive (distributor).",
        })
        self.assertEqual(organization["authors"], ["Research and Data Centre"])
        self.assertEqual(organization["author_text"], "{Research and Data Centre}")
        self.assertEqual(organization["title"], "Mobility and access in Montr\u00e9al")
        self.assertEqual(organization["note"], "Open Archive (distributor).")

        report = parse_reference({"raw_content": "Garcia S (2013) Quantifying changes in traffic. Tech. rep., Open Transport Lab"})
        self.assertEqual((report["entry_type"], report["institution"]), ("techreport", "Open Transport Lab"))
        self.assertEqual(report["title"], "Quantifying changes in traffic")

        incomplete = parse_reference({"raw_content": "Garcia S (2013) An unknown title. An undelimited second sentence."})
        self.assertIsNone(incomplete["title"])
        self.assertEqual(incomplete["authors"], ["Garcia S"])

    def test_titleless_journals_and_marked_book_imprints(self):
        for raw, authors, journal, volume, number, pages, year in (
            (
                r"C. M. Lee and R. Ng, Am. J. Phys. \textbf{72}, 88 (2004).",
                ["C. M. Lee", "R. Ng"], "Am. J. Phys.", "72", None, "88", 2004,
            ),
            (
                r"A. Burns, P. Watt and F. Ali, Phys. Rev. D {\bf 88}, 040001 (2013); Erratum in Phys. Rev. D {\bf 90}, 012300 (2014).",
                ["A. Burns", "P. Watt", "F. Ali"], "Phys. Rev. D", "88", None, "040001", 2013,
            ),
            (
                r"O. Gen\c{c}, Prog. Theor. Exp. Phys. \textbf{2020}, 4 043E02 (2020).",
                ["O. Gen\u00e7"], "Prog. Theor. Exp. Phys.", "2020", "4", "043E02", 2020,
            ),
        ):
            with self.subTest(citation=raw):
                ref = parse_reference({"raw_content": raw})
                self.assertIsNone(ref["title"])
                self.assertEqual(
                    (ref["authors"], ref["journal"], ref["volume"], ref.get("number"), ref["pages"], ref["year"]),
                    (authors, journal, volume, number, pages, year),
                )
                if "Erratum" in raw:
                    self.assertTrue(ref["note"].startswith("Erratum in"))

        book = parse_reference({
            "raw_content": r"N. Harper, \textit{*Methods in Classical Dynamics*} (Example Press, Boston, 2008).",
        })
        self.assertEqual(
            (book["entry_type"], book["authors"], book["title"], book["publisher"], book["address"], book["year"]),
            ("book", ["N. Harper"], "Methods in Classical Dynamics", "Example Press", "Boston", 2008),
        )

    def test_bibliography_author_names_can_use_simple_accent_aliases(self):
        tex = r"""
\def\accentI{\'{\i}}
\def\notanaccent{Multiple words}
\begin{document}
\begin{thebibliography}{1}
\bibitem{example} T. Rub\accentI n and A. Chen, J. Phys. {\bf 55}, 203 (2004).
\end{thebibliography}
\end{document}
"""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.tex"
            path.write_text(tex, encoding="utf-8")
            raw, = extract_bibitems(path)
        self.assertEqual(set(raw["accent_aliases"]), {"accentI"})
        result = parse_reference(raw)
        self.assertEqual(result["authors"], ["T. Rub\u00edn", "A. Chen"])
        self.assertIn(r"\accentI", result["raw_content"])

    def test_latex_bibliography_macros_use_declared_journal_and_century(self):
        tex = r"""
\newcommand{\journalold}[3]{{\it Phys. Rev.} {\bf D{#1}} (19{#3}) {#2}}
\newcommand{\journalnew}[3]{{\it Prog. Theor. Phys.} {\bf #1} #2 (20{#3})}
\newcommand{\archivepaper}[1]{{\tt hep-ph/#1}}
\begin{document}
\begin{thebibliography}{4}
\bibitem{old} J. Doe and K. Rice, \journalold{9}{3320}{74},
\journalnew{110}{791}{03}.
\bibitem{preprint} S. Kato, \archivepaper{9901312}.
\bibitem{issue} H. Li and V. Jones, Transport under constraints,
Int. Math. Res. Not. (2023), No. 22, 19546--19591.
\bibitem{year-last} K. Rice, Notes on transport, J. Math. Soc. Japan 20, 151-165, 1968.
\end{thebibliography}
\end{document}
"""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.tex"
            path.write_text(tex, encoding="utf-8")
            refs = {raw["citation_key"]: parse_reference(raw) for raw in extract_bibitems(path)}
        article = refs["old"]
        self.assertEqual(article["authors"], ["J. Doe", "K. Rice"])
        self.assertFalse(article.get("title"))
        self.assertEqual((article["journal"], article["volume"], article["pages"], article["year"]),
                         ("Phys. Rev. D", "9", "3320", 1974))
        self.assertIn("Prog. Theor. Phys. 110, 791 (2003)", article["note"])
        self.assertEqual(refs["preprint"]["arxiv_id"], "hep-ph/9901312")
        self.assertEqual((refs["issue"]["title"], refs["issue"]["number"], refs["issue"]["pages"]),
                         ("Transport under constraints", "22", "19546--19591"))
        self.assertEqual((refs["year-last"]["title"], refs["year-last"]["pages"], refs["year-last"]["year"]),
                         ("Notes on transport", "151-165", 1968))

    def test_plainnat_inverted_authors_number_range_and_edited_container(self):
        raw = r"""Mu{\~n}oz, C., Weber, Th., and Roy, I.-H.
\newblock Simulating the model.
\newblock \emph{Example Letters}, 297\penalty0 (1-4):\penalty0 201--211, 2005."""
        result = parse_reference({"raw_content": raw})
        self.assertEqual(result["authors"], ["Mu\u00f1oz, C.", "Weber, Th.", "Roy, I.-H."])
        self.assertEqual(result["title"], "Simulating the model")
        self.assertEqual((result["journal"], result["volume"], result["number"], result["pages"], result["year"]),
                         ("Example Letters", "297", "1-4", "201--211", 2005))

        chapter = parse_reference({"raw_content": r"""Mu{\~n}oz, C. and Roy, I.-H.
\newblock Interactions between fields.
\newblock In T. Bui, editor, \emph{Stochastic Modelling}, pages 24--36. Springer, 2024."""})
        self.assertEqual((chapter["entry_type"], chapter["booktitle"], chapter["editor"], chapter["pages"]),
                         ("incollection", "Stochastic Modelling", "T. Bui", "24--36"))
        self.assertEqual((chapter["publisher"], chapter["year"]), ("Springer", 2024))

    def test_year_before_volume_and_page_in_marked_article(self):
        raw = r"""Garcia, C.; G{\aa}rd, H. N. A measurement of $\pi$.
\textit{*Example Letters*} \textbf{**1998**}, \textit{*58*}, 0426."""
        result = parse_reference({"raw_content": raw})
        self.assertEqual(result["authors"], ["Garcia, C.", "G\u00e5rd, H. N."])
        self.assertEqual(result["title"], r"A measurement of $\pi$")
        self.assertEqual((result["journal"], result["year"], result["volume"], result["pages"]),
                         ("Example Letters", 1998, "58", "0426"))

    def test_mixed_title_quotes_and_conference_year_before_pages(self):
        raw = r"""J.-L. Wu and J. Shiu, \x60\x60A study of coding\u201d in
\emph{22nd Int. Conf. on Example Methods}, 2019, pp. 1215--1225."""
        raw = raw.replace(r"\x60", chr(96)).replace(r"\u201d", chr(0x201D))
        result = parse_reference({"raw_content": raw})
        self.assertEqual(result["title"], "A study of coding")
        self.assertEqual(result["authors"], ["J.-L. Wu", "J. Shiu"])
        self.assertEqual((result["entry_type"], result["booktitle"], result["year"], result["pages"]),
                         ("inproceedings", "22nd Int. Conf. on Example Methods", 2019, "1215--1225"))

        article = parse_reference({"raw_content": raw.replace(
            "in\n\\emph{22nd Int. Conf. on Example Methods}, 2019, pp. 1215--1225.",
            "\\emph{Example Transactions}, vol. 7, no. 4, pp. 10--21, 2019.",
        )})
        self.assertEqual((article["entry_type"], article["journal"], article["title"]),
                         ("article", "Example Transactions", "A study of coding"))

    def test_manual_prose_keeps_numbered_and_anchored_entries(self):
        tex = r"""
\section*{References}
\begin{hangparas}{.5cm}{1}
\hypertarget{study}{}Williams, J. A., and Chen, H. (2025, July). A study of rough surfaces.
\emph{Journal of Materials, 13}(4), 554. \url{https://doi.org/10.0000/example}
{2.} Greene, M. P. 2018. Morphology of coated channels. Surface Science, 36(7 Pt B), 670-687.e10.
\end{hangparas}
\textbf{Study Supplementary Materials}
\hypertarget{supp}{}Jones, B. 2021. Appendix material. Example Journal 1, 2.
"""
        with TemporaryDirectory() as directory:
            tex_path = Path(directory) / "sample.tex"
            tex_path.write_text(tex, encoding="utf-8")
            refs = {raw["citation_key"]: parse_reference(raw) for raw in extract_bibitems(tex_path)}
        self.assertEqual(set(refs), {"study", "2"})
        study = refs["study"]
        self.assertEqual(study["authors"], ["Williams, J. A.", "Chen, H."])
        self.assertEqual((study["title"], study["year"]), ("A study of rough surfaces", 2025))
        self.assertEqual((study["journal"], study["volume"], study["number"], study["pages"]),
                         ("Journal of Materials", "13", "4", "554"))
        self.assertEqual((refs["2"]["number"], refs["2"]["pages"]), ("7 Pt B", "670-687.e10"))

    def test_manual_custom_list_preserves_item_boundaries(self):
        tex = r"""
\section*{References}
\begin{hangref}
\item Doe, Jane, and John Yu. \x60\x60A numerical simulation.'' \textit{Research Journal} 12.3 (2024): 16.
\item Liu, M. (2023). An experimental study. \emph{Physical Letters} 21, 30--38.
\end{hangref}
"""
        with TemporaryDirectory() as directory:
            tex_path = Path(directory) / "sample.tex"
            tex_path.write_text(tex.replace(r"\x60", chr(96)), encoding="utf-8")
            first, second = (parse_reference(raw) for raw in extract_bibitems(tex_path))
        self.assertEqual(first["authors"], ["Doe, Jane", "John Yu"])
        self.assertEqual((first["title"], first["volume"], first["number"], first["pages"], first["year"]),
                         ("A numerical simulation", "12", "3", "16", 2024))
        self.assertEqual((second["title"], second["pages"]), ("An experimental study", "30--38"))

    def test_marked_journal_with_year_before_volume_and_locators(self):
        cases = (
            (r"A. Lee, B. Hu, Matrix Methods, with Examples, \emph{Example Letters}, "
             r"2021, 495: Paper No. 124770.", "Matrix Methods, with Examples", "124770", None),
            (r"A. Lee; B. Hu; An analysis on $C^*$-algebras; \textit{{Example} Letters}; "
             r"2021; 495(3): 808--842.", r"An analysis on $C^*$-algebras", "808--842", "3"),
        )
        for raw, title, pages, number in cases:
            with self.subTest(raw=raw):
                result = parse_reference({"raw_content": raw})
                self.assertEqual((result["entry_type"], result["title"], result["authors"]),
                                 ("article", title, ["A. Lee", "B. Hu"]))
                self.assertEqual((result["journal"], result["year"], result["volume"], result.get("number"), result["pages"]),
                                 ("Example Letters", 2021, "495", number, pages))

    def test_marked_book_with_spelled_edition_series_and_imprint(self):
        raw = (r"A. Lee, \emph{Methods in Mathematical Analysis}; third edition; "
               r"Studies in Mathematics; vol. 42; Example Academic Press; 2020.")
        result = parse_reference({"raw_content": raw})
        self.assertEqual((result["entry_type"], result["title"], result["authors"]),
                         ("book", "Methods in Mathematical Analysis", ["A. Lee"]))
        self.assertEqual((result["edition"], result["series"], result["volume"], result["publisher"], result["year"]),
                         ("3", "Studies in Mathematics", "42", "Example Academic Press", 2020))
        self.assertFalse(result.get("journal"))

    def test_aas_bbl_reads_literal_journal_and_macro_with_article_number(self):
        bibliography = r"""
\begin{thebibliography}{}
\providecommand{\dodoi}[1]{doi:\href{http://doi.org/#1}{#1}}
\bibitem[Lee(2010)]{literal}
{Lee}, G.~K., \& {Shen}, H. 2010, Astron. Lett., 36, 269
\bibitem[Omar(2026)]{macro}
{Omar}, J. 2026{\natexlab{a}}, \pasa, 43, e002, \dodoi{10.1017/example.2025.123}
\bibitem[Omar(2026)]{repeat}
---. 2026{\natexlab{b}}, \apj, 10, L4
\end{thebibliography}
"""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bbl"
            path.write_text(bibliography, encoding="utf-8")
            first, second, third = extract_bibitems(path)
        literal, macro = parse_reference(first), parse_reference(second)
        repeated = parse_reference(third, previous_reference=macro)
        self.assertEqual((literal["authors"], literal["journal"], literal["volume"], literal["pages"], literal["year"]),
                         (["Lee, G. K.", "Shen, H."], "Astron. Lett.", "36", "269", 2010))
        self.assertFalse(literal["title"])
        self.assertEqual((macro["authors"], macro["journal"], macro["volume"], macro["pages"], macro["year"], macro["doi"]),
                         (["Omar, J."], "Publications of the Astronomical Society of Australia",
                          "43", "e002", 2026, "10.1017/example.2025.123"))
        self.assertEqual(repeated["authors"], macro["authors"])
        self.assertFalse(parse_reference({**third, "source_file": "other.bbl"}, previous_reference=macro)["authors"])

    def test_colon_after_inverted_authors_separates_title_and_proceedings(self):
        raw = (
            r'Anjos, A., El~Shafey, L., G\"unther, M., Marcel, S.: Bob: a toolbox for researchers. '
            r'In: Multimedia Systems Conference. pp. 456--473. Springer (Oct 2012), '
            r'\url{https://example.org/paper.pdf}'
        )
        ref = parse_reference({"raw_content": raw})
        self.assertEqual(ref["authors"], ["Anjos, A.", "El Shafey, L.", "G\u00fcnther, M.", "Marcel, S."])
        self.assertEqual((ref["title"], ref["booktitle"], ref["entry_type"]),
                         ("Bob: a toolbox for researchers", "Multimedia Systems Conference", "inproceedings"))
        self.assertEqual((ref["pages"], ref["publisher"], ref["year"], ref["url"]),
                         ("456--473", "Springer", 2012, "https://example.org/paper.pdf"))

    def test_colon_byline_keeps_preprint_metadata_and_long_author_list(self):
        byline = ", ".join(["Lee, S.Y.", "Shen, H."] * 17)
        ref = parse_reference({"raw_content": byline + r", et~al.: Vision model: technical report."
                               r" CoRR \textbf{abs/2502.13923} (2025). \doi{10.48550/arXiv.2502.13923}"})
        self.assertEqual(len(ref["authors"]), 35)
        self.assertEqual(ref["authors"][-1], "others")
        self.assertEqual((ref["title"], ref["journal"], ref["year"], ref["arxiv_id"], ref["doi"]),
                         ("Vision model: technical report", "CoRR", 2025, "2502.13923", "10.48550/arXiv.2502.13923"))

    def test_colon_byline_keeps_editors_separate_and_reads_journal_locators(self):
        papers = [
            parse_reference({"raw_content": r"Lee, S.Y.: A long title? In: Yu, A., Lin, B. (eds.) "
                             r"Example Symposium. pp. 10--12 (2023)"}),
            parse_reference({"raw_content": r"Chen, H.: A study of models. Example Journal 12(3), 8--14 (2020)"}),
        ]
        proceeding, journal = papers
        self.assertEqual((proceeding["authors"], proceeding["editor"], proceeding["title"]),
                         (["Lee, S.Y."], "Yu, A. and Lin, B.", "A long title?"))
        self.assertEqual((journal["journal"], journal["volume"], journal["number"], journal["pages"]),
                         ("Example Journal", "12", "3", "8--14"))

    def test_aas_fallback_keeps_undotted_initials(self):
        parsed = parse_reference({
            "raw_content": r"Lee, GK, \& Shen, H, et al. 2010, \apj, 36, 269",
            "aas_bibliography": True,
        })
        self.assertTrue(parsed["authors"])
        self.assertEqual((parsed["journal"], parsed["year"], parsed["volume"], parsed["pages"]),
                         ("The Astrophysical Journal", 2010, "36", "269"))

    def test_aas_fallback_rejects_long_author_title_prefix(self):
        authors = ", ".join(["Lee, S.Y.", "Shen, H."] * 20)
        raw = (f"{authors}: Data for the next generation. In: Yu, A., Lin, B. (eds.) "
               "Proceedings of the 2023, Example Track, 1, 2")
        self.assertIsNone(_parse_aas_journal_reference(raw, aas_bibliography=True))

    def test_declared_bibitem_aliases_preserve_keys_and_title_only_entries(self):
        tex = r"""
\newcommand{\nc}{\newcommand}
\nc{\entryref}{\bibitem}
\let\bi=\bibitem
\newcommand{\unrelated}{\begin{itemize}}
\begin{document}
\bi{outside} This is outside the bibliography.
\begin{thebibliography}{3}
\entryref[One]{one} A.\,Sample and B.\>Roth, {\it Numerical methods for linear models}.
\bi[Two]{two} C. Chen, {\it A solution to the model},
J. London Math. Soc. (2), {\bf 109} (2024), no. 4, Paper No. e12884, 22p.
\bi{three} A. Sample, {\it Approaches to the model},
The Ramanujan Journal, {\bf 48} (3), 2019, 655--683.
\unrelated{ignored} This command has a different definition.
\end{thebibliography}
\end{document}
"""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.tex"
            path.write_text(tex, encoding="utf-8")
            refs = {raw["citation_key"]: parse_reference(raw) for raw in extract_bibitems(path)}
        self.assertEqual(list(refs), ["one", "two", "three"])
        self.assertEqual(refs["one"]["title"], "Numerical methods for linear models")
        self.assertEqual(refs["one"]["authors"], ["A. Sample", "B. Roth"])
        self.assertIsNone(refs["one"]["year"])
        self.assertEqual((refs["two"]["year"], refs["two"]["number"], refs["two"]["pages"]),
                         (2024, "4", "e12884"))
        self.assertEqual((refs["three"]["year"], refs["three"]["pages"]), (2019, "655--683"))

    def test_formatted_heading_keeps_numbered_references_and_skips_toc(self):
        tex = r"""
\begin{document}
\noindent{References} \hfill 50
\begin{itemize}
\item Body list containing example material from 2020.
\end{itemize}
{\large \bf References}
[1] A. Lee, \textit{An additive problem}, Example Journal, {\bf 106} (2003), 85--104.
\noindent \lbrack 2] B. Lee, \textit{Class numbers}, Example Journal, {\bf 51(99)} (2008), 213--217.
\clearpage\appendixDivider{Appendices}
[3] S. Wu, \textit{An appendix item}, Example Journal 9 (2001), 12--22.
\end{document}
"""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.tex"
            path.write_text(tex, encoding="utf-8")
            refs = {raw["citation_key"]: parse_reference(raw) for raw in extract_bibitems(path)}
        self.assertEqual(list(refs), ["1", "2"])
        self.assertEqual((refs["1"]["title"], refs["1"]["year"], refs["1"]["pages"]),
                         ("An additive problem", 2003, "85--104"))
        self.assertEqual((refs["2"]["volume"], refs["2"]["number"], refs["2"]["pages"]),
                         ("51", "99", "213--217"))

    def test_citation_wrappers_and_pandoc_citeproc_resolve_source_keys(self):
        text = r"""
\newcommand{\sources}[1]{\citep{#1}}
This paragraph links to \sources{first,second} and \citeproc{ref-third}{Third et al.}
"""
        self.assertEqual(extract_citation_keys_from_text(text), ({"first", "second", "third"}, False))

    def test_titleless_bibliography_keeps_et_al_out_of_title(self):
        reference = parse_reference({"raw_content":
            r"Y. Chen, Z. Yu, et al., Example Journal {\bf 721}, 267 (2010)."})
        self.assertFalse(reference["title"])
        self.assertEqual(reference["authors"], ["Y. Chen", "Z. Yu", "others"])
        self.assertEqual((reference["journal"], reference["year"], reference["pages"]),
                         ("Example Journal", 2010, "267"))

    def test_plainnat_blocks_separate_citation_roles_and_keep_urls(self):
        bibliography = r"""
\begin{thebibliography}{7}
\bibitem[Ray(2024)]{article}
Jamie Ray, Amira Khan, et~al.
\newblock In the lab: how new instruments change observations.
\newblock \emph{{AMS} Letters}, 8\penalty0 (2):\penalty0 90--99, November 2024{\natexlab{a}}.
\bibitem[FN(2011)]{film}
Fire and night.
\newblock Motion picture, 2011.
\newblock UK: Example Pictures.
\bibitem[FTC(2021)]{court}
{Example Cases, No. 46-1234 (Court of Example, Dec. 8, 2021)}, 2021.
\bibitem[{Open Archive}(2023)]{manual}
\emph{Connection: V1 Manual}.
\newblock Example Incorporated, Boston, MA, 2023.
\newblock URL \url{https://example.org/~archive/Basics%20v1.pdf?x=1&y=2}. % ordinary comment after URL
\newblock Accessed: 2025-10-01.
\bibitem[Plato(c. 385 BCE)]{ancient}
Plato.
\newblock \emph{Republic}.
\newblock c. 385 BCE.
\newblock Original work in Greek.
\bibitem[Rice(1998)]{no-title}
J. Rice.
\newblock {\em Journal of Physics}, 10(3):5--10, 1998.
\newblock URL \url{https://example.org/other}.
\bibitem[AML(2022)]{code}
Example association code of ethics (2022), section 3.1., 2022.
\end{thebibliography}
"""
        with TemporaryDirectory() as temp:
            path = Path(temp) / "bibliography.bbl"
            path.write_text(bibliography, encoding="utf-8")
            parsed = {r["citation_key"]: parse_reference(r) for r in extract_bibitems(path)}

        article = parsed["article"]
        self.assertEqual(article["authors"], ["Jamie Ray", "Amira Khan", "others"])
        self.assertEqual(article["title"], "In the lab: how new instruments change observations")
        self.assertEqual((article["journal"], article["volume"], article["number"], article["pages"], article["year"]),
                         ("AMS Letters", "8", "2", "90--99", 2024))
        self.assertEqual((parsed["film"]["title"], parsed["film"]["authors"], parsed["film"]["year"]),
                         ("Fire and night", [], 2011))
        self.assertIn("No. 46-1234", parsed["court"]["title"])
        self.assertEqual(parsed["manual"]["publisher"], "Example Incorporated")
        self.assertEqual(parsed["manual"]["url"], "https://example.org/~archive/Basics%20v1.pdf?x=1&y=2")
        self.assertEqual(parsed["manual"]["year"], 2023)
        self.assertNotIn("ordinary comment", parsed["manual"]["raw_content"])
        self.assertEqual(parsed["ancient"]["authors"], ["Plato"])
        self.assertIsNone(parsed["ancient"]["year"])
        self.assertIn("385 BCE", parsed["ancient"]["note"])
        self.assertIsNone(parsed["no-title"].get("title"))
        self.assertEqual(parsed["no-title"]["journal"], "Journal of Physics")
        self.assertEqual((parsed["code"]["title"], parsed["code"]["note"]),
                         ("Example association code of ethics", "section 3.1."))
