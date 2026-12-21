"""Syllabus: parses a syllabus into outcomes, weeks and assessments (spec 6.1, 9).

``extract`` reads uploaded pages with the LLM (issue #59); ``parse`` normalizes what the
API receives once the user has reviewed it.
"""

from app.syllabus.checks import SyllabusWarning, check_syllabus
from app.syllabus.classifier import (
    INPUT_TYPES,
    ClassificationResult,
    InputType,
    classify_syllabus_pages,
    default_guidance_message,
    extract_program_courses,
)
from app.syllabus.extract import NotASyllabus, SyllabusDraft, extract_syllabus
from app.syllabus.merge import merge_previous_syllabus_json
from app.syllabus.parse import (
    AssessmentItem,
    AssessmentMeta,
    CourseInfoBlock,
    Outcome,
    SyllabusBlocks,
    SyllabusParts,
    TextbookBlock,
    extract_topic_pages,
    parse_five_blocks,
    parse_syllabus,
)
from app.syllabus.preview import (
    GarbledSyllabus,
    InvalidSyllabusResponse,
    SyllabusPreview,
    SyllabusTooLong,
    preview_syllabus,
    validate_syllabus,
)
from app.syllabus.preview_validate import course_code_warning

__all__ = [
    "INPUT_TYPES",
    "AssessmentItem",
    "AssessmentMeta",
    "ClassificationResult",
    "CourseInfoBlock",
    "GarbledSyllabus",
    "InputType",
    "InvalidSyllabusResponse",
    "NotASyllabus",
    "Outcome",
    "SyllabusBlocks",
    "SyllabusDraft",
    "SyllabusParts",
    "SyllabusPreview",
    "SyllabusTooLong",
    "SyllabusWarning",
    "TextbookBlock",
    "check_syllabus",
    "classify_syllabus_pages",
    "course_code_warning",
    "default_guidance_message",
    "extract_program_courses",
    "extract_syllabus",
    "extract_topic_pages",
    "merge_previous_syllabus_json",
    "parse_five_blocks",
    "parse_syllabus",
    "preview_syllabus",
    "validate_syllabus",
]
