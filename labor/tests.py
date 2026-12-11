import base64
from pathlib import Path

import hl7
from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from labor.models import (
    HL7Result,
    Laboratory,
    LabOrder,
    LabOrderCounter,
    LocationToLab,
    OrderStatus,
    ResultMapping,
    TestProfile,
)
from labor.service import (
    EmbeddedDocument,
    _normalize_segments,
    _store_documents,
    _unescape_hl7_text,
    extract_embedded_documents,
    parse_hl7_to_db,
)
from sure.cases import get_case_tests_with_latest_results
from sure.models import (
    Case,
    Questionnaire,
    Test,
    TestCategory,
    TestKind,
    TestResult,
    TestResultOption,
    Visit,
    VisitNote,
    VisitStatus,
)
from tenants.models import Location, Tenant


class ParseHl7ToDbTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="owner", password="pw")
        self.tenant = Tenant.objects.create(name="Tenant", owner=self.owner)
        self.location = Location.objects.create(tenant=self.tenant, name="Center A")

        self.case = Case.objects.create(id="7273738", location=self.location)
        self.questionnaire = Questionnaire.objects.create(name="Q")
        self.visit = Visit.objects.create(
            case=self.case, questionnaire=self.questionnaire
        )

        self.laboratory = Laboratory.objects.create(name="Lab A")
        self.counter = LabOrderCounter.objects.create(
            nr_kreis="9610",
            base_number="0001297740",
            last_index=44,
        )
        LocationToLab.objects.create(
            labor=self.laboratory,
            location=self.location,
            client_code="TEAMW",
            nr_kreis="9610",
        )

        self.order = LabOrder.objects.create(
            visit=self.visit,
            lab_order_counter=self.counter,
            order_number="96100001297784",
        )

        category = TestCategory.objects.create(number=900, name="Lab")
        self.kind_hiv = TestKind.objects.create(
            category=category,
            number=901,
            name="HIV PCR",
        )
        self.kind_serology = TestKind.objects.create(
            category=category,
            number=902,
            name="Serology",
        )
        self.kind_pcr = TestKind.objects.create(
            category=category,
            number=903,
            name="CT/GO PCR",
        )

        self.opt_negative = TestResultOption.objects.create(
            test_kind=self.kind_hiv,
            label="Negative",
        )
        self.opt_positive = TestResultOption.objects.create(
            test_kind=self.kind_pcr,
            label="Positive",
        )
        self.opt_serology = TestResultOption.objects.create(
            test_kind=self.kind_serology,
            label="Low",
        )

        self.profile_hiv = TestProfile.objects.create(
            laboratory=self.laboratory,
            test_kind=self.kind_hiv,
            profile_name="Infektionserkrankungen (HIV)",
            profile_code="34",
        )
        self.profile_serology = TestProfile.objects.create(
            laboratory=self.laboratory,
            test_kind=self.kind_serology,
            profile_name="Infektserologie",
            profile_code="35",
            fallback_result_option=self.opt_serology,
        )
        self.profile_pcr = TestProfile.objects.create(
            laboratory=self.laboratory,
            test_kind=self.kind_pcr,
            profile_name="Molekularbiologie (PCR)",
            profile_code="53",
        )

        # Exact text mappings expected in the sample file.
        ResultMapping.objects.create(
            profile=self.profile_hiv,
            result_text="negativ",
            result_option=self.opt_negative,
        )
        ResultMapping.objects.create(
            profile=self.profile_pcr,
            result_text="positiv",
            result_option=self.opt_positive,
        )

        # Intentionally no mapping for value "0.8" to verify fallback behavior.
        ResultMapping.objects.create(
            profile=self.profile_serology,
            result_text="<1.0",
            result_option=self.opt_serology,
        )

    def _load_sample_hl7(self):
        """Returns the sample exactly as retrieve_results delivers it.

        Read as bytes and decoded, so the file's CRLF separators survive as-is
        instead of being folded by universal newlines. parse_hl7_to_db is
        responsible for normalizing them.
        """
        sample_path = Path(__file__).resolve().parents[0] / "bsp_result.hl7"
        return sample_path.read_bytes().decode("utf-8")

    def test_parse_hl7_to_db_imports_mappings_and_profile_fallback(self):
        content = self._load_sample_hl7()

        lab_result = parse_hl7_to_db(content)

        self.order.refresh_from_db()

        self.assertEqual(lab_result.order, self.order)
        self.assertEqual(lab_result.visit, self.visit)
        self.assertEqual(lab_result.content, _normalize_segments(content))
        self.assertNotIn("\n", lab_result.content)
        self.assertEqual(self.order.status, OrderStatus.COMPLETED)

        # One HIV result + one serology fallback + two PCR results.
        self.assertEqual(TestResult.objects.count(), 4)

        test_hiv = Test.objects.get(visit=self.visit, test_kind=self.kind_hiv)
        test_serology = Test.objects.get(visit=self.visit, test_kind=self.kind_serology)
        test_pcr = Test.objects.get(visit=self.visit, test_kind=self.kind_pcr)

        self.assertEqual(test_hiv.results.count(), 1)
        self.assertEqual(test_serology.results.count(), 1)
        self.assertEqual(test_pcr.results.count(), 2)

        hiv_result = test_hiv.results.first()
        self.assertIsNotNone(hiv_result)
        if hiv_result is None:
            self.fail("Expected HIV result to be created")
        self.assertEqual(hiv_result.result_option, self.opt_negative)
        self.assertEqual(hiv_result.note, "negativ")
        self.assertIn(
            "HIV1-RNA wurde nicht nachgewiesen",
            hiv_result.note_lab,
        )

        pcr_notes = list(test_pcr.results.values_list("note", flat=True).order_by("id"))
        self.assertEqual(pcr_notes, ["positiv", "positiv"])

        serology_result = test_serology.results.first()
        self.assertIsNotNone(serology_result)
        if serology_result is None:
            self.fail("Expected serology fallback result to exist")
        self.assertEqual(serology_result.result_option, self.opt_serology)
        self.assertEqual(serology_result.note, "0.8")

        last_pcr_result = test_pcr.results.order_by("id").last()
        self.assertIsNotNone(last_pcr_result)
        if last_pcr_result is None:
            self.fail("Expected last PCR result to exist")
        self.assertEqual(last_pcr_result.note_lab, "Zufallsbefund")

        notes = list(
            VisitNote.objects.filter(visit=self.visit).values_list("note", flat=True)
        )
        self.assertEqual(len(notes), 2)
        self.assertIn("Lab Note (HIV-1 quantitativ (RNA) - PCR)", notes[0])
        self.assertIn("Lab Note (Neisseria gonorrhoeae (DNA))", notes[1])

    def test_parse_hl7_to_db_accepts_lf_and_crlf_separators(self):
        """The lab ships CRLF; other senders ship bare LF. Both must ingest."""
        crlf = self._load_sample_hl7()
        lf = crlf.replace("\r\n", "\n")

        for label, content in (("CRLF", crlf), ("LF", lf)):
            with self.subTest(separator=label):
                TestResult.objects.all().delete()
                Test.objects.filter(visit=self.visit).delete()
                VisitNote.objects.filter(visit=self.visit).delete()

                parse_hl7_to_db(content)

                self.assertEqual(TestResult.objects.count(), 4)

    def test_parse_hl7_to_db_keeps_deleted_tests_deleted(self):
        """A result arriving for a test the consultant deleted is stored on that
        test, but must not resurrect it -- a visit log flags the situation."""
        deleted_test = Test.objects.create(
            visit=self.visit,
            test_kind=self.kind_hiv,
        )
        deleted_test.mark_deleted(user=self.owner)

        parse_hl7_to_db(self._load_sample_hl7())

        deleted_test.refresh_from_db()
        self.assertIsNotNone(deleted_test.deleted_at)
        self.assertEqual(deleted_test.results.count(), 1)
        # No duplicate was created next to the deleted one.
        self.assertEqual(
            Test.all_objects.filter(visit=self.visit, test_kind=self.kind_hiv).count(),
            1,
        )

        log = self.visit.logs.filter(
            action__startswith="Received lab result for deleted test"
        ).get()
        self.assertIn("HIV PCR", log.action)

    def test_parse_hl7_to_db_sets_visit_status(self):
        """Ingestion parks the visit for review; it never marks it publishable."""
        parse_hl7_to_db(self._load_sample_hl7())

        self.visit.refresh_from_db()
        self.assertEqual(self.visit.status, VisitStatus.RESULTS_INGESTED)
        self.assertNotEqual(self.visit.status, VisitStatus.RESULTS_SENT)

    def test_parse_hl7_to_db_rejects_non_result_messages(self):
        """Our own OML orders land in the results directory; they must not
        be ingested as results and silently complete the order."""
        order_path = Path(__file__).resolve().parents[0] / "bsp_order.hl7"
        content = order_path.read_bytes().decode("utf-8")

        with self.assertRaises(ValueError) as ctx:
            parse_hl7_to_db(content)

        self.assertIn("expected ORU", str(ctx.exception))

        self.order.refresh_from_db()
        self.visit.refresh_from_db()
        self.assertNotEqual(self.order.status, OrderStatus.COMPLETED)
        self.assertNotEqual(self.visit.status, VisitStatus.RESULTS_RECORDED)
        self.assertNotEqual(self.visit.status, VisitStatus.RESULTS_INGESTED)
        self.assertEqual(TestResult.objects.count(), 0)

    def test_unescape_hl7_text_turns_br_escapes_into_newlines(self):
        """The lab puts \\.br\\ inside OBX-5 values, not only in NTE segments."""
        raw = (
            "Crescita abbondante di Actinotignum schaalii\\.br\\ "
            "Crescita moderata di Streptococcus anginosus\\.br\\\\.br\\"
            "S=Sensibel, R=Resistent\\.br\\"
        )

        unescaped = _unescape_hl7_text(raw)

        self.assertEqual(
            unescaped,
            "Crescita abbondante di Actinotignum schaalii\n "
            "Crescita moderata di Streptococcus anginosus\n\n"
            "S=Sensibel, R=Resistent\n",
        )
        # No stray backslashes or half-eaten escapes left behind.
        self.assertNotIn("\\", unescaped)
        self.assertNotIn(".br", unescaped)

    def test_unescape_hl7_text_handles_missing_closing_backslash(self):
        self.assertEqual(_unescape_hl7_text("erste\\.brzweite"), "erste\nzweite")

    def test_unescape_hl7_text_leaves_plain_values_untouched(self):
        for value in ("negativ", "0.8", ">1000000 germi/ml", "<1.0"):
            with self.subTest(value=value):
                self.assertEqual(_unescape_hl7_text(value), value)

    def test_normalize_segments_drops_blank_segments(self):
        normalized = _normalize_segments("MSH|^~\\&|A\n\nPID|1\r\n\r\nORC|NW|1\n")

        self.assertEqual(normalized, "MSH|^~\\&|A\rPID|1\rORC|NW|1")


IN_MEMORY_STORAGE = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


@override_settings(STORAGES=IN_MEMORY_STORAGE)
class EmbeddedDocumentTests(TestCase):
    """MDM^T02 messages carry the report as a base64 PDF instead of results."""

    def setUp(self):
        self.owner = User.objects.create_user(username="doc_owner", password="pw")
        self.tenant = Tenant.objects.create(name="Tenant Doc", owner=self.owner)
        self.location = Location.objects.create(tenant=self.tenant, name="Center Doc")
        self.case = Case.objects.create(id="9184722", location=self.location)
        self.questionnaire = Questionnaire.objects.create(name="Q Doc")
        self.visit = Visit.objects.create(
            case=self.case, questionnaire=self.questionnaire
        )

        self.laboratory = Laboratory.objects.create(name="Lab Doc")
        self.counter = LabOrderCounter.objects.create(
            nr_kreis="9611",
            base_number="0001297740",
            last_index=59,
        )
        LocationToLab.objects.create(
            labor=self.laboratory,
            location=self.location,
            client_code="TEAMW",
            nr_kreis="9611",
        )
        # The sample only names our order number inside the document file name;
        # its ORC-2 carries the laboratory's own number.
        self.order = LabOrder.objects.create(
            visit=self.visit,
            lab_order_counter=self.counter,
            order_number="96100001297799",
        )

    def _load_sample_hl7(self):
        sample_path = Path(__file__).resolve().parents[0] / "bsp_document.hl7"
        return sample_path.read_bytes().decode("utf-8")

    def test_extract_embedded_documents_returns_named_pdf(self):
        h = hl7.parse(_normalize_segments(self._load_sample_hl7()))

        documents = extract_embedded_documents(h)

        self.assertEqual(len(documents), 1)
        self.assertEqual(
            documents[0].filename,
            "XXWPET.ANONYM_SUF-91FK6GJ__96100001297799__Y260668679.pdf",
        )
        self.assertTrue(documents[0].content.startswith(b"%PDF-"))

    def test_parse_hl7_to_db_attaches_document_to_visit(self):
        lab_result = parse_hl7_to_db(self._load_sample_hl7())

        self.assertEqual(lab_result.order, self.order)

        document = self.visit.documents.get()
        self.assertTrue(document.hidden)
        self.assertIsNone(document.user)
        self.assertEqual(document.document.read()[:5], b"%PDF-")

    def test_parse_hl7_to_db_leaves_status_untouched_for_documents(self):
        """A report PDF accompanies the results, it does not replace them."""
        parse_hl7_to_db(self._load_sample_hl7())

        self.visit.refresh_from_db()
        self.order.refresh_from_db()
        self.assertNotEqual(self.visit.status, VisitStatus.RESULTS_RECORDED)
        self.assertNotEqual(self.visit.status, VisitStatus.RESULTS_INGESTED)
        self.assertNotEqual(self.order.status, OrderStatus.COMPLETED)
        self.assertEqual(TestResult.objects.count(), 0)

    def test_parse_hl7_to_db_does_not_duplicate_redelivered_documents(self):
        content = self._load_sample_hl7()

        parse_hl7_to_db(content)
        parse_hl7_to_db(content)

        self.assertEqual(self.visit.documents.count(), 1)

    def test_parse_hl7_to_db_rejects_document_without_matching_order(self):
        self.order.delete()

        with self.assertRaises(ValueError) as ctx:
            parse_hl7_to_db(self._load_sample_hl7())

        self.assertIn("Lab order not found", str(ctx.exception))

    def test_result_message_attaches_embedded_report(self):
        """An ORU may carry the report inline; it must not become a result."""
        pdf = b"%PDF-1.5\n" + b"0" * 200
        encoded = base64.b64encode(pdf).decode("ascii")
        content = "\r".join(
            [
                "MSH|^~\\&|LX|TEAMW|LTW||20260303112942||ORU^R01|1|P|2.4||||||8859/1",
                "PID|1|SUF-iar9ar7|9184722^^^^^TEAMW||ANONYM^SUF-IAR9AR7||19970101|M",
                "ORC|NW|96100001297799|Y26019305734^LX|Y260193057^LX|CM",
                f"OBX|1|ED|REPORT^Befund^LX||^application^PDF^Base64^{encoded}|||||||F",
            ]
        )

        parse_hl7_to_db(content)

        self.assertEqual(TestResult.objects.count(), 0)
        document = self.visit.documents.get()
        self.assertEqual(document.name, "lab_report_1.pdf")
        self.assertEqual(document.document.read(), pdf)

    def test_documents_are_stored_under_unique_keys(self):
        """The storage key must not depend on the name the lab or user chose."""
        other_case = Case.objects.create(id="9184723", location=self.location)
        other_visit = Visit.objects.create(
            case=other_case, questionnaire=self.questionnaire
        )
        documents = [EmbeddedDocument(filename="Report.PDF", content=b"%PDF-1.5")]

        (first,) = _store_documents(self.visit, documents)
        (second,) = _store_documents(other_visit, documents)

        self.assertEqual(first.name, "Report.PDF")
        self.assertEqual(first.filename, "Report.PDF")
        self.assertRegex(
            str(first.document.name),
            rf"^visit_documents/{self.visit.pk}/[0-9a-f]{{32}}\.pdf$",
        )
        self.assertRegex(
            str(second.document.name),
            rf"^visit_documents/{other_visit.pk}/[0-9a-f]{{32}}\.pdf$",
        )
        self.assertNotEqual(first.document.name, second.document.name)


class GroupedResultProfileTests(TestCase):
    """The lab groups analyses under department OBRs (26 Hormone, 35
    Infektserologie). Each OBX must still reach its own test kind, matched on
    the OBX-3 code via TestProfile.result_label.
    """

    #: OBX-3 code -> (test kind name, OBR department code it arrives under)
    ANALYSES = [
        ("HCGS", "beta-hCG", "26"),
        ("HIVDUO", "HIV Ag/Ak", "34"),
        ("HIV1SQ", "HIV-1 RNA", "34"),
        ("AHA", "Hepatitis A", "35"),
        ("HBSAG", "Hepatitis B HBsAg", "35"),
        ("AHBC", "Hepatitis B anti-HBc", "35"),
        ("AHBSI", "Hepatitis B anti-HBs", "35"),
        ("AHC", "Hepatitis C", "35"),
        ("CMT", "Lues VDRL", "35"),
        ("TRES", "Lues TP Screen", "35"),
        ("CHTPCR", "Chlamydia trachomatis", "53"),
        ("GOPCR", "Neisseria gonorrhoeae", "53"),
    ]

    def setUp(self):
        self.owner = User.objects.create_user(username="owner3", password="pw")
        self.tenant = Tenant.objects.create(name="Tenant3", owner=self.owner)
        self.location = Location.objects.create(tenant=self.tenant, name="Center C")
        self.case = Case.objects.create(id="9182736", location=self.location)
        self.questionnaire = Questionnaire.objects.create(name="Q3")
        self.visit = Visit.objects.create(
            case=self.case, questionnaire=self.questionnaire
        )
        self.laboratory = Laboratory.objects.create(name="Lab C")
        self.counter = LabOrderCounter.objects.create(
            nr_kreis="9611", base_number="0001297740", last_index=0
        )
        LocationToLab.objects.create(
            labor=self.laboratory,
            location=self.location,
            client_code="XXWPET",
            nr_kreis="9611",
        )
        self.order = LabOrder.objects.create(
            visit=self.visit,
            lab_order_counter=self.counter,
            order_number="96100001297799",
        )

        category = TestCategory.objects.create(number=910, name="Lab C")
        self.kinds = {}
        for number, (code, name, _department) in enumerate(self.ANALYSES, start=910):
            kind = TestKind.objects.create(category=category, number=number, name=name)
            self.kinds[code] = kind
            option = TestResultOption.objects.create(test_kind=kind, label="Erfasst")
            TestProfile.objects.create(
                laboratory=self.laboratory,
                test_kind=kind,
                profile_name=name,
                # The code we send when ordering, not the one the lab returns.
                profile_code=f"order-{code}",
                result_label=code,
                fallback_result_option=option,
            )

    def _load(self):
        path = Path(__file__).resolve().parents[0] / "bsp_result_grouped.hl7"
        return path.read_bytes().decode("utf-8")

    def test_every_analysis_reaches_its_own_test_kind(self):
        parse_hl7_to_db(self._load())

        self.assertEqual(Test.objects.filter(visit=self.visit).count(), 12)
        self.assertEqual(TestResult.objects.count(), 12)

        for code, name, _department in self.ANALYSES:
            with self.subTest(analysis=code):
                test = Test.objects.get(visit=self.visit, test_kind=self.kinds[code])
                self.assertEqual(test.results.count(), 1)

    def test_department_grouping_does_not_collapse_results(self):
        """The seven Infektserologie analyses must not share one test kind."""
        parse_hl7_to_db(self._load())

        serology = [c for c, _n, d in self.ANALYSES if d == "35"]
        kinds = {self.kinds[c].pk for c in serology}

        self.assertEqual(len(serology), 7)
        self.assertEqual(
            Test.objects.filter(visit=self.visit, test_kind__pk__in=kinds).count(), 7
        )

    def test_values_are_stored_verbatim(self):
        parse_hl7_to_db(self._load())

        expected = {
            "HCGS": "<5",
            "HIVDUO": "negativ",
            "HIV1SQ": "0",
            "AHA": "120.0",
            "AHBSI": "15",
            "CMT": "1:0",
            "GOPCR": "negativ",
        }
        for code, value in expected.items():
            with self.subTest(analysis=code):
                test = Test.objects.get(visit=self.visit, test_kind=self.kinds[code])
                self.assertEqual(test.results.get().note, value)

    def test_numeric_values_are_recorded_without_being_interpreted(self):
        """A number carries no verdict, so it must not reach the client.

        The system may map text the lab already decided ("negativ"), but it may
        not read 120.0 and conclude anything. The unassessed values keep the
        profile's fallback option, which is information_by_sms=False, and that
        blocks client release until a professional records a real result.
        """
        parse_hl7_to_db(self._load())

        hep_a = Test.objects.get(visit=self.visit, test_kind=self.kinds["AHA"])
        result = hep_a.results.get()

        self.assertEqual(result.note, "120.0")
        self.assertFalse(result.result_option.information_by_sms)

        # The client sees nothing at all while any result is unassessed.
        self.assertFalse(
            get_case_tests_with_latest_results(self.visit, filter_client=True).exists()
        )

    def test_exact_text_mapping_is_still_applied(self):
        """Mapping a value the lab already assessed is allowed."""
        negative = TestResultOption.objects.create(
            test_kind=self.kinds["HIVDUO"], label="Negativ", information_by_sms=True
        )
        ResultMapping.objects.create(
            profile=TestProfile.objects.get(result_label="HIVDUO"),
            result_text="negativ",
            result_option=negative,
        )

        parse_hl7_to_db(self._load())

        hiv = Test.objects.get(visit=self.visit, test_kind=self.kinds["HIVDUO"])
        self.assertEqual(hiv.results.get().result_option, negative)

    def test_notes_attach_to_the_preceding_analysis(self):
        parse_hl7_to_db(self._load())

        hep_a = Test.objects.get(visit=self.visit, test_kind=self.kinds["AHA"])
        anti_hbs = Test.objects.get(visit=self.visit, test_kind=self.kinds["AHBSI"])

        self.assertIn("Impfschutz vorhanden", hep_a.results.get().note_lab)
        self.assertIn("Keine weiteren Kontrollen", anti_hbs.results.get().note_lab)


from unittest.mock import MagicMock, patch

from django.core.exceptions import ValidationError
from django.utils import timezone
from pydantic import ValidationError as SchemaValidationError

from labor.models import FTPConnection, ImlementationChoices
from labor.schema import MIN_BIRTH_YEAR, PatientDataSchema
from labor.service import generate_hl7_order
from labor.tasks import (
    MAX_PROCESSING_ATTEMPTS,
    process_results,
    retrieve_results_task,
)
from labor.team_w import upload_order


class HL7OrderGenerationAndUploadTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="owner2", password="pw")
        self.tenant = Tenant.objects.create(name="Tenant2", owner=self.owner)
        self.location = Location.objects.create(tenant=self.tenant, name="Center B")
        self.case = Case.objects.create(id="1234567", location=self.location)
        self.questionnaire = Questionnaire.objects.create(name="Q2")
        self.visit = Visit.objects.create(
            case=self.case, questionnaire=self.questionnaire
        )
        self.laboratory = Laboratory.objects.create(name="Lab B")
        self.counter = LabOrderCounter.objects.create(
            nr_kreis="9610",
            base_number="0001297740",
            last_index=1,
        )
        LocationToLab.objects.create(
            labor=self.laboratory,
            location=self.location,
            client_code="TEAMW",
            nr_kreis="9610",
        )
        category = TestCategory.objects.create(number=800, name="Lab2")
        self.kind = TestKind.objects.create(
            category=category,
            number=801,
            name="Test Kind 1",
        )
        Test.objects.create(visit=self.visit, test_kind=self.kind)

        self.profile = TestProfile.objects.create(
            laboratory=self.laboratory,
            test_kind=self.kind,
            profile_name="Profile 1",
            profile_code="100",
            materials=["Serum", "EDTA"],
            material_codes=["S", "E"],
        )

        FTPConnection.objects.create(
            laboratory=self.laboratory,
            host="ftp.example.com",
            user="user",
            password="password",
            upload_directory="/upload",
            results_directory="/results",
        )

    def test_spm_segment_has_no_linebreaks(self):
        patient_data = PatientDataSchema(
            birth_year="1990",
            sex="M",
            note="",
        )
        order = generate_hl7_order(self.visit, patient_data)
        lines = order.content.split("\n")

        spm_lines = [line for line in lines if line.startswith("SPM|")]
        self.assertEqual(len(spm_lines), 2)
        # Verify SPM|2| segment specifically has no internal linebreaks
        spm_2 = spm_lines[1]
        self.assertTrue(spm_2.startswith("SPM|2|"))
        self.assertNotIn("\r", spm_2)
        self.assertNotIn("\n", spm_2)
        self.assertIn("E^EDTA", spm_2)

    def test_separators_in_patient_data_are_escaped(self):
        patient_data = PatientDataSchema(
            birth_year=1990,
            sex="F",
            note="line one\r\nORC|NW|999^a&b~c\\d",
        )

        order = generate_hl7_order(self.visit, patient_data)
        lines = order.content.split("\n")

        # Nothing the user typed may open a segment of its own.
        self.assertEqual(
            [line[:3] for line in lines],
            ["MSH", "PID", "PV1", "ORC", "OBR", "SPM", "SPM", "NTE"],
        )
        self.assertEqual(
            lines[-1],
            "NTE|1||line one\\.br\\ORC\\F\\NW\\F\\999\\S\\a\\T\\b\\R\\c\\E\\d",
        )
        # The order keeps the note as it was typed.
        self.assertEqual(order.note, patient_data.note)

    def test_plain_patient_data_is_unchanged(self):
        patient_data = PatientDataSchema(birth_year=1990, sex="M", note="nüchtern")

        order = generate_hl7_order(self.visit, patient_data)
        lines = order.content.split("\n")

        pid = lines[1].split("|")
        self.assertEqual(pid[7], "19900101")
        self.assertEqual(pid[8], "M")
        self.assertEqual(lines[-1], "NTE|1||nüchtern")

    def test_sex_must_be_an_hl7_code(self):
        # Free text reached the lab as "man", "male" or "123" and came back as
        # "O" or even "F"; only the codes of HL7 table 0001 are accepted.
        for sex in ("M", "F", "O", "U"):
            with self.subTest(sex=sex):
                PatientDataSchema(birth_year=1990, sex=sex)
        for sex in ("m", "man", "male", "123", "", "M|x"):
            with self.subTest(sex=sex), self.assertRaises(SchemaValidationError):
                PatientDataSchema.model_validate({"birth_year": 1990, "sex": sex})

    def test_birth_year_must_be_plausible(self):
        # "200" for "2000" was sent as the date 2000101, which the lab read
        # as 1 October 2000.
        this_year = timezone.localdate().year
        PatientDataSchema(birth_year=MIN_BIRTH_YEAR, sex="F")
        PatientDataSchema(birth_year=this_year, sex="F")
        for year in (0, 120, 200, 1234, MIN_BIRTH_YEAR - 1, this_year + 1):
            with self.subTest(year=year), self.assertRaises(SchemaValidationError):
                PatientDataSchema(birth_year=year, sex="F")

    def test_profile_clean_raises_validation_error_on_newlines(self):
        invalid_profile = TestProfile(
            laboratory=self.laboratory,
            profile_name="Invalid Profile",
            profile_code="101",
            materials=["Serum\nSerum"],
            material_codes=["E\nE"],
        )
        with self.assertRaises(ValidationError) as ctx:
            invalid_profile.clean()

        self.assertIn("material_codes", ctx.exception.message_dict)
        self.assertIn("materials", ctx.exception.message_dict)
        self.assertIn(
            "comma-separated without line breaks",
            ctx.exception.message_dict["material_codes"][0],
        )

    @patch("labor.team_w.WindowsFTP_TLS")
    def test_upload_order_uses_hl7_extension(self, mock_ftp_class):
        mock_ftp_instance = MagicMock()
        mock_ftp_class.return_value.__enter__.return_value = mock_ftp_instance

        upload_order("MSH|...", self.laboratory)

        mock_ftp_instance.storbinary.assert_called_once()
        stor_arg = mock_ftp_instance.storbinary.call_args[0][0]
        self.assertTrue(
            stor_arg.startswith("STOR order_"),
            f"Expected command to start with STOR order_, got {stor_arg}",
        )
        self.assertTrue(
            stor_arg.endswith(".hl7"),
            f"Expected command to end with .hl7, got {stor_arg}",
        )
        self.assertFalse(
            stor_arg.endswith(".txt"),
            f"Command should not end with .txt, got {stor_arg}",
        )


class ProcessResultsRetryTests(TestCase):
    """A permanently unprocessable message must stop consuming every run."""

    def setUp(self):
        self.laboratory = Laboratory.objects.create(name="Lab R")

    def _pending(self, content="not a valid hl7 message"):
        return HL7Result.objects.create(content=content, laboratory=self.laboratory)

    def test_failure_counts_up_and_keeps_the_result_pending(self):
        result = self._pending()

        process_results()

        result.refresh_from_db()
        self.assertEqual(result.attempts, 1)
        self.assertIsNone(result.processed_at)
        self.assertIn("Attempt 1:", result.logs)

    def test_processing_stops_after_the_attempt_limit(self):
        result = self._pending()

        for _ in range(MAX_PROCESSING_ATTEMPTS + 3):
            process_results()

        result.refresh_from_db()
        self.assertEqual(result.attempts, MAX_PROCESSING_ATTEMPTS)
        self.assertTrue(result.is_abandoned)
        self.assertIn("Giving up after", result.logs)
        # The log must not keep growing once we have given up.
        self.assertEqual(result.logs.count("Attempt "), MAX_PROCESSING_ATTEMPTS)

    def test_abandoned_results_are_skipped_by_later_runs(self):
        result = self._pending()
        result.attempts = MAX_PROCESSING_ATTEMPTS
        result.save(update_fields=["attempts"])

        process_results()

        result.refresh_from_db()
        self.assertEqual(result.attempts, MAX_PROCESSING_ATTEMPTS)

    def test_retry_after_reset_processes_again(self):
        """What the admin action does: clear the counter and try once more."""
        result = self._pending()
        for _ in range(MAX_PROCESSING_ATTEMPTS):
            process_results()

        result.attempts = 0
        result.save(update_fields=["attempts"])
        process_results()

        result.refresh_from_db()
        self.assertEqual(result.attempts, 1)

    @patch("labor.tasks.retrieve_results_team_w")
    def test_retrieving_results_processes_them(self, retrieve):
        self.laboratory.implementation = ImlementationChoices.TEAM_W
        self.laboratory.save()
        retrieve.side_effect = lambda laboratory: self._pending()

        with patch("labor.tasks.parse_hl7_to_db") as parse:
            retrieve_results_task(self.laboratory.pk)

        parse.assert_called_once()
        self.assertIsNotNone(HL7Result.objects.get().processed_at)

    def test_successful_result_is_marked_processed(self):
        with patch("labor.tasks.parse_hl7_to_db") as parse:
            parse.return_value = None
            result = self._pending()

            process_results()

        result.refresh_from_db()
        self.assertIsNotNone(result.processed_at)
        self.assertEqual(result.attempts, 0)
        self.assertFalse(result.is_abandoned)
