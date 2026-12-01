"""`spec.statistics_matrix` must agree with the SPEC 2.2.3 field matrix it transcribes.

The engine and the conformance validator both read the module, so they can only agree with
each other, never with the specification - this is the one check against the markdown.
"""

from __future__ import annotations

import re

from dbprint.spec.statistics_matrix import FORBIDDEN_FIELDS, REQUIRED_FIELDS
from tests.spec._spec_markdown import matrix, matrix_classifications


_H1_RE = re.compile(r"^# ", re.MULTILINE)


# The column-field verdict forms of SPEC 2.2.3's legend, escaped to keep this file ASCII.
# "R (scoped)" is reached only by `rows_scanned` and is handled by name below.
_REQUIRED = "R"
_OPTIONAL = "O"
_O_PILCROW = "O\u00b6"  # OPTIONAL, and withheld when the column carries a redacted marker
_FORBIDDEN = "\u2014"  # the table's em-dash: MUST NOT emit
_R_DAGGER = "R\u2020"  # REQUIRED unless SPEC 2.2.3's dropped-bound footnote applies
_R_DOUBLE_DAGGER = "R\u2021"  # REQUIRED unless the prose-column footnote applies
_R_PILCROW = "R\u00b6"  # REQUIRED unless the column carries a redacted marker
_R_PILCROW_VBAR = "R\u00b6\u2016"  # both the pilcrow condition and the type-admission footnote
_R_REFERENCE_MARK = "R\u203b"  # REQUIRED unless the day-resolution footnote applies
_R_PILCROW_REFERENCE_MARK = "R\u00b6\u203b"  # both the redaction and the day-resolution footnote
_R_PILCROW_LOZENGE = "R\u00b6\u25ca"  # both the redaction and the no-bounded-value footnote
_R_LOZENGE = "R\u25ca"  # REQUIRED unless the column holds no value for the bounds to describe

# SPEC 2.2.3's footnote conditions: the flat row is REQUIRED and each reader subtracts the
# condition procedurally, so every footnote - alone or combined - maps to plain R's membership.
_REQUIRED_VERDICTS = frozenset(
    {
        _REQUIRED,
        _R_DAGGER,
        _R_DOUBLE_DAGGER,
        _R_PILCROW,
        _R_PILCROW_VBAR,
        _R_REFERENCE_MARK,
        _R_PILCROW_REFERENCE_MARK,
        _R_PILCROW_LOZENGE,
        _R_LOZENGE,
    },
)


# The module models a nested field at its container's name only, so a dotted field
# appears in neither REQUIRED_FIELDS nor FORBIDDEN_FIELDS.
def _is_nested(field: str) -> bool:
    return "." in field


def test_every_flat_field_agrees_with_the_module() -> None:
    field_matrix = matrix()
    classifications = matrix_classifications()

    for field, verdicts in field_matrix.items():
        if _is_nested(field) or field == "rows_scanned":
            continue

        for classification, verdict in zip(classifications, verdicts, strict=True):
            required = field in REQUIRED_FIELDS[classification]
            forbidden = field in FORBIDDEN_FIELDS[classification]
            where = f"{field!r} x {classification!r} (verdict {verdict!r})"

            assert not (required and forbidden), f"{where}: module marks both"

            if verdict in _REQUIRED_VERDICTS:
                assert required, f"{where}: markdown REQUIREs it, module does not"
            elif verdict == _FORBIDDEN:
                assert forbidden, f"{where}: markdown forbids it, module does not"
            elif verdict in {_OPTIONAL, _O_PILCROW}:
                assert not required and not forbidden, f"{where}: markdown says OPTIONAL"
            else:
                raise AssertionError(
                    f"{where}: unrecognized verdict - decide its module mapping and "
                    "extend this test before trusting it",
                )
