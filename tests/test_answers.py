"""Questions put to the buyer when the photographs leave a record INCONCLUSIVE.

Decided with the owner on 2026-11-26 (knowledge base, buyer_questions). The
properties pinned here are the ones that keep a buyer's report from becoming
the first false accusation this project has made, or the first false clearance:

  - an answer can make a check FAIL and never makes one PASS
  - an answer only touches a check the photographs left UNKNOWN
  - the scope guards a photograph faces apply to an answer too
  - without the box in hand, nothing is listened to
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

import main as cli
import rules_engine
from rules_engine import (
    LETTERING_PARAMETER,
    REPORTED_SOURCE_PREFIX,
    RULES,
    STICKER_PARAMETER,
    evaluate,
)
from schema import BuyerAnswers, EvidenceStatus, Verdict, VisionExtraction

SAMPLES = Path(__file__).parent / "sample_data"
WEB_PUBLIC = Path(__file__).resolve().parent.parent / "web" / "public"

#: The shape most real listings take: the front of an opened USB-C box and the
#: case, nothing with fine print on it. No model number, so Tier 1 is open and
#: the record is INCONCLUSIVE whatever else is read.
FRONT_AND_CASE = {
    **json.loads((SAMPLES / "inconclusive_blurry.json").read_text()),
    "claimed_model_variant": "Pro 2 USB-C",
    "visible_panels": ["box_front", "case_exterior"],
}

#: A real Pro 3 number (apple-identify), so the product resolves as Pro 3.
PRO_3 = {**FRONT_AND_CASE, "claimed_model_variant": "Unknown", "extracted_model_number": "A3063"}

#: AirPods 4 is identified and declined, never graded on Pro packaging facts.
AIRPODS_4 = {**FRONT_AND_CASE, "claimed_model_variant": "Unknown", "extracted_model_number": "A3053"}

#: AirPods 5, added 2026-11-26. The owner: their boxes carry 2026.
AIRPODS_5 = {**FRONT_AND_CASE, "claimed_model_variant": "Unknown", "extracted_model_number": "A3531"}


def extraction(base: dict = FRONT_AND_CASE, **overrides) -> VisionExtraction:
    return VisionExtraction.model_validate({**base, **overrides})


def told(**fields) -> BuyerAnswers:
    return BuyerAnswers(has_item=True, **fields)


def row(report, parameter: str):
    for item in report.evidence_ledger:
        if item.parameter == parameter:
            return item
    return None


def question_ids(report) -> list[str]:
    return [question.id for question in report.questions]


@pytest.fixture
def with_reference(monkeypatch):
    """Pretend the owner has supplied the genuine lettering photograph."""
    monkeypatch.setitem(
        rules_engine._BUYER_QUESTIONS,
        "lettering",
        {**rules_engine._BUYER_QUESTIONS["lettering"], "reference_image": "/reference/sticker.jpg"},
    )


class TestWhatIsAsked:
    def test_an_inconclusive_record_asks_about_every_open_check_it_can(self):
        report = evaluate(extraction())
        assert report.summary_verdict is Verdict.INCONCLUSIVE
        assert question_ids(report) == [
            "serial_match", "seal", "serial_label_space", "copyright_year", "bottom_sticker",
            "lettering",
        ]

    def test_the_lettering_question_waits_for_a_reference_photograph(self, monkeypatch):
        # Comparing against nothing is a guess. Without the genuine sticker
        # close-up the question is not asked, and an answer to it is ignored.
        monkeypatch.setitem(
            rules_engine._BUYER_QUESTIONS,
            "lettering",
            {**rules_engine._BUYER_QUESTIONS["lettering"], "reference_image": None},
        )
        assert "lettering" not in question_ids(evaluate(extraction()))
        report = evaluate(extraction(), answers=told(lettering="different"))
        assert report.summary_verdict is Verdict.INCONCLUSIVE

    def test_the_shipped_reference_is_a_small_clean_photograph(self):
        """The first image of a real unit this project publishes. It must exist
        where the question points, carry no metadata (an iPhone original holds
        location), and stay light enough not to undo the page-weight work."""
        from PIL import Image

        reference = rules_engine._lettering_reference()
        assert reference and reference.startswith("/reference/")
        path = WEB_PUBLIC / reference.lstrip("/")
        assert path.exists(), f"the question points at {reference}, which is not in web/public"
        assert path.stat().st_size < 250_000
        with Image.open(path) as image:
            assert image.format == "JPEG"
            assert len(image.getexif()) == 0, "the published reference carries EXIF"
            assert "icc_profile" not in image.info and "xmp" not in image.info
            assert max(image.size) <= 1200

    def test_the_lettering_question_carries_its_reference(self, with_reference):
        question = next(q for q in evaluate(extraction()).questions if q.id == "lettering")
        assert question.image == "/reference/sticker.jpg"
        assert question.image_alt

    def test_a_genuine_record_asks_nothing(self):
        genuine = VisionExtraction.model_validate(
            json.loads((SAMPLES / "genuine_usbc.json").read_text())
        )
        report = evaluate(genuine)
        assert report.summary_verdict is not Verdict.INCONCLUSIVE
        assert report.questions == []

    def test_a_high_risk_record_asks_nothing(self):
        report = evaluate(extraction(serial_label_literal="(S)Serial No. XXXXXXXXXX"))
        assert report.summary_verdict is Verdict.HIGH_RISK_SUSPECTED
        assert report.questions == []

    def test_a_check_the_photographs_settled_is_not_asked_about(self):
        report = evaluate(extraction(serial_label_literal="(S) Serial No. XXXXXXXXXX"))
        assert row(report, "Serial Label Format").status is EvidenceStatus.PASS
        assert "serial_label_space" not in question_ids(report)

    def test_an_answered_question_is_not_asked_again(self):
        # "Can't tell" is an answer. Asking it again would loop a buyer who has
        # already looked and could not read it.
        report = evaluate(extraction(), answers=told(serial_match="same", seal="cant_tell"))
        assert "serial_match" not in question_ids(report)
        assert "seal" not in question_ids(report)
        assert "bottom_sticker" in question_ids(report)

    def test_every_question_offers_a_way_out(self, with_reference):
        for question in evaluate(extraction()).questions:
            values = {option.value for option in question.options}
            assert values & {"cant_tell", "cant_find"}, f"{question.id} forces an answer"

    def test_every_question_feeds_a_sourced_check(self, with_reference):
        sourced = {rule.parameter: rule.source for rule in RULES}
        sourced.update(rules_engine._REPORTED_ONLY_SOURCES)
        for question in evaluate(extraction()).questions:
            assert sourced.get(question.parameter, "").strip(), question.parameter

    def test_the_year_is_chosen_never_typed_and_never_in_the_future(self):
        question = next(q for q in evaluate(extraction()).questions if q.id == "copyright_year")
        years = [int(o.value) for o in question.options if o.value.isdigit()]
        assert years[0] == rules_engine._this_year()
        assert max(years) == rules_engine._this_year()
        assert min(years) == 2016  # AirPods 1, apple-identify
        assert question.options[-1].value == "cant_find"


class TestOneDirectionOnly:
    @pytest.mark.parametrize(
        "answers, parameter",
        [
            (dict(serial_match="different"), "Serial Cross-Match"),
            (dict(seal="plastic_no_tab"), "Packaging Seal Type"),
            (dict(serial_label_space="no_space"), "Serial Label Format"),
            (dict(copyright_year=2026), "Copyright Year Constraint"),  # owner: no 2026 Pro 2
            (dict(copyright_year=2021), "Copyright Year Constraint"),  # predates USB-C, 2023
            (dict(bottom_sticker="crooked"), STICKER_PARAMETER),
        ],
    )
    def test_each_flag_condemns_and_says_who_reported_it(self, answers, parameter):
        report = evaluate(extraction(), answers=told(**answers))
        item = row(report, parameter)
        assert item.status is EvidenceStatus.FAIL
        assert report.summary_verdict is Verdict.HIGH_RISK_SUSPECTED
        assert item.source.startswith(REPORTED_SOURCE_PREFIX)
        assert item.detail.startswith("You ")
        assert report.reported == [parameter]
        assert report.confidence_score == 0.85
        assert report.questions == []

    def test_the_lettering_flag_condemns_once_there_is_a_reference(self, with_reference):
        report = evaluate(extraction(), answers=told(lettering="different"))
        assert row(report, LETTERING_PARAMETER).status is EvidenceStatus.FAIL
        assert report.summary_verdict is Verdict.HIGH_RISK_SUSPECTED

    def test_no_answer_can_ever_pass_a_check(self, with_reference):
        # Every combination of every answer. Not one of them may turn an open
        # check into a PASS, or lift an INCONCLUSIVE record to GENUINE.
        baseline = evaluate(extraction())
        passed_before = {i.parameter for i in baseline.evidence_ledger if i.status is EvidenceStatus.PASS}
        fields = BuyerAnswers.model_fields
        choices = {
            name: [None, *fields[name].annotation.__args__[0].__args__]
            for name in ("serial_match", "seal", "serial_label_space", "bottom_sticker", "lettering")
        }
        choices["copyright_year"] = [None, "cant_find", 2016, 2023, 2025, 2026]
        names = list(choices)
        for combination in itertools.product(*(choices[name] for name in names)):
            report = evaluate(extraction(), answers=told(**dict(zip(names, combination))))
            passed = {i.parameter for i in report.evidence_ledger if i.status is EvidenceStatus.PASS}
            assert passed == passed_before, combination
            assert report.summary_verdict is not Verdict.GENUINE, combination

    def test_a_consistent_answer_is_recorded_and_leaves_the_check_open(self):
        report = evaluate(extraction(), answers=told(serial_match="same", copyright_year=2025))
        for parameter in ("Serial Cross-Match", "Copyright Year Constraint"):
            item = row(report, parameter)
            assert item.status is EvidenceStatus.UNKNOWN
            assert "cannot clear" in item.detail
            assert item.source.startswith(REPORTED_SOURCE_PREFIX)
        assert report.summary_verdict is Verdict.INCONCLUSIVE

    def test_an_opened_box_concludes_nothing_about_the_seal(self):
        report = evaluate(extraction(), answers=told(seal="opened"))
        assert row(report, "Packaging Seal Type").status is EvidenceStatus.UNKNOWN
        assert report.summary_verdict is Verdict.INCONCLUSIVE

    def test_a_box_with_no_bottom_sticker_is_not_accused(self):
        report = evaluate(extraction(), answers=told(bottom_sticker="no_sticker"))
        assert row(report, STICKER_PARAMETER).status is EvidenceStatus.UNKNOWN
        assert report.summary_verdict is Verdict.INCONCLUSIVE

    def test_cant_tell_changes_nothing(self):
        before = evaluate(extraction())
        after = evaluate(extraction(), answers=told(
            serial_match="cant_tell", seal="cant_tell", serial_label_space="cant_tell",
            copyright_year="cant_find", bottom_sticker="cant_tell",
        ))
        assert after.evidence_ledger == before.evidence_ledger
        assert after.reported == []


class TestWhatAnAnswerCannotTouch:
    def test_without_the_item_in_hand_nothing_is_listened_to(self):
        # A buyer reviewing a listing at a desk has nothing to answer from.
        answers = BuyerAnswers(has_item=False, serial_match="different", bottom_sticker="crooked")
        before = evaluate(extraction())
        after = evaluate(extraction(), answers=answers)
        assert after.evidence_ledger == before.evidence_ledger
        assert after.summary_verdict is Verdict.INCONCLUSIVE
        assert question_ids(after) == question_ids(before)

    def test_a_photograph_is_not_overruled_by_a_report(self):
        read = extraction(
            extracted_serial_number="ABCD1234EF",  # invented, right shape (CLAUDE.md rule 9)
            serial_case_lid="ABCD1234EF",
            visible_panels=["box_bottom_label", "case_lid_underside"],
        )
        report = evaluate(read, answers=told(serial_match="different"))
        assert row(report, "Serial Cross-Match").status is EvidenceStatus.PASS
        assert "Serial Cross-Match" not in report.reported

    def test_no_answers_means_the_ledger_it_always_was(self):
        report = evaluate(extraction())
        assert report.reported == []
        assert row(report, STICKER_PARAMETER) is None
        assert row(report, LETTERING_PARAMETER) is None
        assert [i.parameter for i in report.evidence_ledger] == [r.parameter for r in RULES]

    def test_a_check_failed_on_a_report_stops_asking_for_its_photograph(self):
        report = evaluate(extraction(), answers=told(serial_match="different"))
        assert not any("Serial Cross-Match" in step for step in report.next_steps)


class TestScope:
    def test_an_out_of_scope_product_is_not_accused_on_packaging(self):
        # The invariant this project has never broken: a counterfeit AirPods 4
        # and a genuine one look identical to Pro packaging rules.
        report = evaluate(extraction(AIRPODS_4), answers=told(
            seal="plastic_no_tab", bottom_sticker="crooked", copyright_year=2026,
        ))
        assert report.summary_verdict is not Verdict.HIGH_RISK_SUSPECTED
        assert row(report, STICKER_PARAMETER) is None

    def test_an_out_of_scope_product_is_not_asked_about_packaging(self, with_reference):
        ids = question_ids(evaluate(extraction(AIRPODS_4)))
        assert "seal" not in ids and "bottom_sticker" not in ids and "lettering" not in ids
        assert "copyright_year" not in ids

    def test_the_serial_questions_hold_for_any_apple_product(self):
        # Apple never repeats a serial and never ships a box whose label
        # disagrees with the case inside it, whatever the generation.
        report = evaluate(extraction(AIRPODS_4), answers=told(serial_match="different"))
        assert row(report, "Serial Cross-Match").status is EvidenceStatus.FAIL
        assert report.summary_verdict is Verdict.HIGH_RISK_SUSPECTED

    def test_a_genuine_airpods_5_box_printed_2026_is_not_accused(self):
        report = evaluate(extraction(AIRPODS_5), answers=told(copyright_year=2026))
        assert report.summary_verdict is not Verdict.HIGH_RISK_SUSPECTED

    def test_pro_3_is_asked_and_held_to_its_own_range(self):
        assert "bottom_sticker" in question_ids(evaluate(extraction(PRO_3)))
        report = evaluate(extraction(PRO_3), answers=told(copyright_year=2024))
        assert row(report, "Copyright Year Constraint").status is EvidenceStatus.FAIL


class TestTheAnswerFormat:
    def test_forms_post_years_as_strings(self):
        assert BuyerAnswers.model_validate({"copyright_year": "2025"}).copyright_year == 2025
        assert BuyerAnswers.model_validate({"copyright_year": ""}).copyright_year is None
        assert BuyerAnswers.model_validate({"copyright_year": "cant_find"}).copyright_year == "cant_find"

    def test_unknown_fields_are_refused(self):
        with pytest.raises(ValueError):
            BuyerAnswers.model_validate({"has_item": True, "verdict": "GENUINE"})

    def test_the_cli_rescoring_path_listens(self, tmp_path):
        ex = tmp_path / "extraction.json"
        ex.write_text(extraction().model_dump_json())
        answers = tmp_path / "answers.json"
        answers.write_text(told(bottom_sticker="crooked").model_dump_json())
        assert cli.main(["--extraction", str(ex), "--json"]) == 2
        assert cli.main(["--extraction", str(ex), "--answers", str(answers), "--json"]) == 1

    def test_answers_without_an_extraction_are_refused(self, tmp_path):
        answers = tmp_path / "answers.json"
        answers.write_text("{}")
        with pytest.raises(SystemExit):
            cli.main(["photo.jpg", "--answers", str(answers)])
