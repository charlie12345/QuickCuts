#!/usr/bin/env python3
"""Validate a QuickCuts SPDX 2.3 JSON SBOM against the SPDX 2.3 schema rules.

This is a dependency-free structural validator for the SPDX 2.3 JSON schema
fields QuickCuts emits.  It checks required fields, types, identifier syntax,
unique IDs, relationship types, and dangling references.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

SPDX_ID = re.compile(r"^SPDXRef-[A-Za-z0-9.-]+$")
RELATIONSHIP_TYPES = {
    "DESCRIBES", "DESCRIBED_BY", "CONTAINS", "CONTAINED_BY", "DEPENDS_ON",
    "DEPENDENCY_OF", "BUILT_FROM", "GENERATES", "GENERATED_FROM",
    "ANCESTOR_OF", "DESCENDANT_OF", "VARIANT_OF", "DISTRIBUTION_ARTIFACT",
    "PATCH_FOR", "PATCH_APPLIED", "COPY_OF", "FILE_ADDED", "FILE_DELETED",
    "FILE_MODIFIED", "EXPANDED_FROM_ARCHIVE", "DYNAMIC_LINK", "STATIC_LINK",
    "DATA_FILE_OF", "TEST_CASE_OF", "BUILD_TOOL_OF", "DEV_TOOL_OF",
    "TEST_OF", "TEST_TOOL_OF", "DOCUMENTATION_OF", "OPTIONAL_COMPONENT_OF",
    "METAFILE_OF", "PACKAGE_OF", "AMENDS", "PREREQUISITE_FOR",
    "HAS_PREREQUISITE", "REQUIREMENT_DESCRIPTION_FOR", "SPECIFICATION_FOR",
    "OTHER",
}


def validate_spdx_document(document: object) -> list[str]:
    errors: list[str] = []
    if not isinstance(document, dict):
        return ["document must be a JSON object"]

    def require_str(obj: dict, key: str, where: str) -> None:
        value = obj.get(key)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{where}: missing or invalid string field {key!r}")

    if document.get("spdxVersion") != "SPDX-2.3":
        errors.append("spdxVersion must be 'SPDX-2.3'")
    if document.get("dataLicense") != "CC0-1.0":
        errors.append("dataLicense must be 'CC0-1.0'")
    if document.get("SPDXID") != "SPDXRef-DOCUMENT":
        errors.append("document SPDXID must be 'SPDXRef-DOCUMENT'")
    for key in ("name", "documentNamespace"):
        require_str(document, key, "document")

    creation = document.get("creationInfo")
    if not isinstance(creation, dict):
        errors.append("creationInfo must be an object")
    else:
        created = creation.get("created")
        if not isinstance(created, str):
            errors.append("creationInfo.created must be a string")
        else:
            try:
                datetime.fromisoformat(created.replace("Z", "+00:00"))
            except ValueError:
                errors.append("creationInfo.created must be an ISO-8601 timestamp")
        creators = creation.get("creators")
        if not isinstance(creators, list) or not creators or not all(
            isinstance(item, str) and ":" in item for item in creators
        ):
            errors.append("creationInfo.creators must be a non-empty list of creator strings")

    ids: set[str] = {"SPDXRef-DOCUMENT"}
    packages = document.get("packages")
    if not isinstance(packages, list) or not packages:
        errors.append("packages must be a non-empty list")
        packages = []
    for index, package in enumerate(packages):
        where = f"packages[{index}]"
        if not isinstance(package, dict):
            errors.append(f"{where}: must be an object")
            continue
        spdx_id = package.get("SPDXID")
        if not isinstance(spdx_id, str) or not SPDX_ID.match(spdx_id):
            errors.append(f"{where}: invalid SPDXID {spdx_id!r}")
        elif spdx_id in ids:
            errors.append(f"{where}: duplicate SPDXID {spdx_id!r}")
        else:
            ids.add(spdx_id)
        for key in (
            "name", "downloadLocation", "licenseConcluded", "licenseDeclared",
            "copyrightText",
        ):
            require_str(package, key, where)
        if not isinstance(package.get("filesAnalyzed"), bool):
            errors.append(f"{where}: filesAnalyzed must be a boolean")

    relationships = document.get("relationships")
    if not isinstance(relationships, list) or not relationships:
        errors.append("relationships must be a non-empty list")
        relationships = []
    for index, rel in enumerate(relationships):
        where = f"relationships[{index}]"
        if not isinstance(rel, dict):
            errors.append(f"{where}: must be an object")
            continue
        for key in ("spdxElementId", "relatedSpdxElement"):
            value = rel.get(key)
            if not isinstance(value, str) or (
                value not in ids and value not in {"NONE", "NOASSERTION"}
            ):
                errors.append(f"{where}: invalid or dangling {key} {value!r}")
        rel_type = rel.get("relationshipType")
        if rel_type not in RELATIONSHIP_TYPES:
            errors.append(f"{where}: invalid relationshipType {rel_type!r}")

    annotations = document.get("annotations", [])
    if not isinstance(annotations, list):
        errors.append("annotations must be a list when present")
    else:
        for index, annotation in enumerate(annotations):
            where = f"annotations[{index}]"
            if not isinstance(annotation, dict):
                errors.append(f"{where}: must be an object")
                continue
            for key in ("annotationDate", "annotationType", "annotator", "comment"):
                require_str(annotation, key, where)
            if annotation.get("annotationType") not in {"REVIEW", "OTHER"}:
                errors.append(f"{where}: invalid annotationType")
            element_id = annotation.get("spdxElementId")
            if element_id is not None and element_id not in ids:
                errors.append(f"{where}: dangling spdxElementId")

    return errors


def validate_with_schema(document: object, schema_path: Path) -> list[str]:
    try:
        import jsonschema
    except ImportError:
        return ["jsonschema is required for --schema validation"]
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"cannot read SPDX schema: {exc}"]
    validator = jsonschema.Draft7Validator(schema)
    return [
        f"schema: {error.message} at {'/'.join(str(p) for p in error.absolute_path)}"
        for error in sorted(validator.iter_errors(document), key=lambda e: list(e.absolute_path))
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sbom", type=Path)
    parser.add_argument("--schema", type=Path)
    args = parser.parse_args(argv)
    try:
        document = json.loads(args.sbom.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"SPDX validation FAILED: {exc}", file=sys.stderr)
        return 1
    errors = validate_spdx_document(document)
    if args.schema:
        errors.extend(validate_with_schema(document, args.schema))
    if errors:
        print("SPDX validation FAILED:", file=sys.stderr)
        for error in errors:
            print(f"  {error}", file=sys.stderr)
        return 1
    print(f"SPDX validation passed: {args.sbom}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
