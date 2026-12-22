#!/usr/bin/env python3
"""Static H3 Ref2VA format checks; this does not validate action fidelity or intent."""
import argparse
import json
from pathlib import Path
import re
import sys

FIELDS = (
    "subject_definitions", "summary", "retention_analysis",
    "detailed_description", "overall_soundscape", "non_diegetic_music",
)
FIELD_RE = re.compile(r"^(" + "|".join(FIELDS) + r"):[ \t]*", re.MULTILINE)
LABEL_RE = re.compile(r"<(?:Subject|Picture|Video|Audio) [1-9]\d*>")
CANDIDATE_RE = re.compile(r"<(?:subject|picture|video|audio|image)\b[^<>]*>", re.IGNORECASE)
SHOT_RE = re.compile(r"\[Shot ([1-9]\d*)\]")
TIME_RE = re.compile(r"At (\d{2}):([0-5]\d)\.(\d{3})\b")


def extract_prompt(text):
    if "subject_definitions:" not in text:
        return text.strip()
    if text.lstrip().startswith("subject_definitions:"):
        return text.strip()
    blocks = re.findall(r"^\x60\x60\x60(?:text)?[ \t]*\n(.*?)^\x60\x60\x60[ \t]*$", text, re.MULTILINE | re.DOTALL)
    matches = [block for block in blocks if block.lstrip().startswith("subject_definitions:")]
    if len(matches) != 1:
        raise ValueError("Expected one complete prompt, optionally in one Markdown text block")
    return matches[0].strip()


def validate_prompt(text, duration=None, single_shot=False):
    errors, warnings = [], []
    try:
        prompt = extract_prompt(text)
    except ValueError as error:
        return {"ok": False, "errors": [str(error)], "warnings": [], "detail_words": 0}
    fields = list(FIELD_RE.finditer(prompt))
    if [match[1] for match in fields] != list(FIELDS):
        return {"ok": False, "errors": ["Expected the six H3 fields once each, in the prescribed order"],
                "warnings": [], "detail_words": 0}
    if prompt[:fields[0].start()].strip():
        errors.append("Unexpected text before subject_definitions")
    sections = {
        match[1]: prompt[match.end():fields[index + 1].start() if index + 1 < len(fields) else len(prompt)].strip()
        for index, match in enumerate(fields)
    }
    for name, value in sections.items():
        if not value:
            errors.append("Empty section: " + name)
    for candidate in CANDIDATE_RE.findall(prompt):
        if not LABEL_RE.fullmatch(candidate):
            errors.append("Noncanonical reference label: " + candidate)
    if re.search(r"@(?:视频|图片|音频)\s*\d+", prompt):
        errors.append("UI @ mentions are not canonical H3 model labels")
    definitions = sections["subject_definitions"]
    declared = re.findall(r"^<Subject ([1-9]\d*)>", definitions, re.MULTILINE)
    if len(declared) != len(set(declared)):
        errors.append("A Subject is defined more than once")
    for number in set(re.findall(r"<Subject ([1-9]\d*)>", prompt)) - set(declared):
        errors.append("Undefined Subject " + number)
    known_media = set(re.findall(r"<(?:Picture|Video|Audio) [1-9]\d*>", definitions))
    for name, value in sections.items():
        if name == "subject_definitions":
            continue
        for label in set(re.findall(r"<(?:Picture|Video|Audio) [1-9]\d*>", value)) - known_media:
            errors.append("Unintroduced source " + label + " in " + name)
    summary = sections["summary"]
    if not re.match(r"^\[[^\]\n]+\]", summary):
        errors.append("summary must begin with a bracketed task type")
    if "\n\n" in summary:
        errors.append("summary must be one short paragraph")
    if re.search(r"\(S\d+(?:,S\d+)*\)", sections["retention_analysis"]):
        errors.append("Speaker IDs do not belong in retention_analysis")
    detail = sections["detailed_description"]
    shots = list(SHOT_RE.finditer(detail))
    if not shots:
        errors.append("Missing opening [Shot 1]")
    else:
        numbers = [int(match[1]) for match in shots]
        if numbers != list(range(1, len(shots) + 1)):
            errors.append("Shot numbers must begin at 1 and be sequential")
        if not detail[:shots[0].start()].strip():
            errors.append("Establish the Ref2VA visual style before [Shot 1]")
        first_tail = detail[shots[0].end():].lstrip()
        if re.match(r"(?:At\s+)?\d{1,2}:\d{2}|At\s+\d", first_tail):
            errors.append("[Shot 1] must not carry a timestamp or time range")
        if single_shot and len(shots) != 1:
            errors.append("The requested single shot has additional shot markers")
        previous_cut = 0.0
        for shot in shots[1:]:
            cut = TIME_RE.match(detail[shot.end():].lstrip())
            if not cut:
                errors.append("Later shots require At MM:SS.mmm")
                continue
            seconds = int(cut[1]) * 60 + int(cut[2]) + int(cut[3]) / 1000
            if seconds <= previous_cut or (duration is not None and seconds >= duration):
                errors.append("Cut times must increase strictly inside the target duration")
            previous_cut = seconds
    if duration is not None:
        if not 4 <= duration <= 15:
            errors.append("H3 target duration must be within 4-15 seconds")
        for event in TIME_RE.finditer(detail):
            seconds = int(event[1]) * 60 + int(event[2]) + int(event[3]) / 1000
            if not 0 <= seconds < duration:
                errors.append("Event timestamp is outside the active target timeline")
    plain_detail = re.sub(r"<[^>]+>|\[Shot \d+\]", " ", detail)
    word_count = len(re.findall(r"[A-Za-z]+(?:[-'][A-Za-z]+)*", plain_detail))
    if not 350 <= word_count <= 500:
        warnings.append("Generation descriptions normally use 350-500 English words; found " + str(word_count))
    return {"ok": not errors, "errors": errors, "warnings": warnings, "detail_words": word_count,
            "note": "Static formatting only. Review the requested action source, phase boundaries, looping and duration separately."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prompt", type=Path, help="UTF-8 prompt text or a Markdown file containing one prompt")
    parser.add_argument("--duration", type=float, help="Requested target duration in seconds")
    parser.add_argument("--single-shot", action="store_true")
    args = parser.parse_args()
    try:
        report = validate_prompt(args.prompt.read_text(encoding="utf-8-sig"), args.duration, args.single_shot)
    except OSError as error:
        report = {"ok": False, "errors": [str(error)], "warnings": []}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
