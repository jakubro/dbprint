"""Detector behavior: the match threshold, small samples, and what counts as a sample.

Non-string driver values (uuid.UUID, Decimal, date) are pinned here too.
"""

from __future__ import annotations

import base64
import importlib.resources
import json
import uuid
from datetime import date
from decimal import Decimal
from typing import Any, ClassVar, get_args

import pytest

from dbprint.spec.distribution import PROSE
from dbprint.spec.looks_like import (
    NEAR_MISS_FLOOR,
    LooksLike,
    LooksLikeMatch,
    _assign,
    _match_prose,
    detect,
    detect_with_evidence,
)


class TestEnumAgreement:
    """The Python `Literal` and the JSON Schema enum are hand-maintained twins."""

    @staticmethod
    def _schema() -> dict[str, Any]:
        text = importlib.resources.files("dbprint.spec.v1").joinpath("statistics.schema.json")

        return json.loads(text.read_text())

    def test_the_literal_and_the_schema_enum_carry_the_same_values(self) -> None:
        schema_values = set(self._schema()["$defs"]["LooksLike"]["enum"])

        assert set(get_args(LooksLike)) == schema_values

    def test_the_prose_spelling_the_schema_exempts_is_the_one_the_code_names(self) -> None:
        exempt = self._schema()["$defs"]["ValueListUnlessProse"]["if"]["properties"]["inferred"]
        const = exempt["properties"]["looks_like"]["const"]

        assert const == PROSE
        assert PROSE in get_args(LooksLike)


# Sample size at which the threshold first admits a non-matching value (SPEC 4.1.3).
TOLERANCE_MIN_SAMPLES = 20


def _uuids(n: int) -> list[str]:
    """n distinct values matching the uuid pattern."""

    return [f"{i:08d}-0000-7000-8000-{i:012d}" for i in range(n)]


def _emails(n: int) -> list[str]:
    return [f"user{i}@example.com" for i in range(n)]


def _media_types(n: int) -> list[str]:
    registered = ["image/png", "image/jpeg", "application/pdf", "text/html", "video/mp4"]

    return [registered[i % len(registered)] for i in range(n)]


class TestSmallSamples:
    """Every sample is inspected; the threshold is the only gate (SPEC 4.1.3, SPEC 2.2.4)."""

    def test_non_strings_dilute_rather_than_vanish(self) -> None:
        """Counted in the denominator, stringified, not dropped before the tally (SPEC 4.1.3)."""

        values: list[object] = [*range(500), *_uuids(12)]

        assert detect(values) == "numeric_string"


class TestNonStringValues:
    """Every pattern is defined over a string (SPEC 4.1.1); a driver's native type is coerced."""

    def test_a_native_uuid_object_is_detected(self) -> None:
        """The format's flagship pattern, reachable on the type it is named after."""

        values: list[object] = [uuid.UUID(f"{i:08d}-0000-7000-8000-{i:012d}") for i in range(30)]

        assert detect(values) == "uuid"

    def test_a_decimal_column_is_detected_as_numeric_string(self) -> None:
        values: list[object] = [Decimal(f"{i}.50") for i in range(30)]

        assert detect(values) == "numeric_string"

    def test_a_homogeneous_date_column_is_detected_via_its_default_rendering(self) -> None:
        """A native `date`'s `str()` form is `YYYY-MM-DD`, which `iso8601_date` now defines."""

        values: list[object] = [date(2024, 1, (i % 28) + 1) for i in range(30)]

        assert detect(values) == "iso8601_date"

    def test_a_mixed_json_sample_does_not_report_the_string_minority(self) -> None:
        """SPEC 4.1.3's own worked example: a jsonb column sampled alongside stray URL strings."""

        objects: list[object] = [{"id": i, "kind": "object"} for i in range(950)]
        url_strings: list[object] = [f"https://example.com/{i}" for i in range(50)]

        assert detect(objects + url_strings) is None


class TestSampleSizeDoesNotChangeAVerdict:
    """A shape-uniform column reads the same whether it was sampled or not."""

    def test_a_sample_is_a_subset_and_reads_the_same(self) -> None:
        full = _emails(1000)

        assert detect(full) == detect(full[::25]) == "email"


def _repeat(value: str | bytes, n: int = TOLERANCE_MIN_SAMPLES + 10) -> list[str | bytes]:
    """A sample wide enough for the threshold to have room in it, all of one value."""

    return [value] * n


# Canonical sample per LooksLike value (SPEC 4.1.4 priority order).
# Coverage is asserted against get_args(LooksLike), so an unregistered pattern fails loudly.
_CANONICAL_SAMPLES: tuple[tuple[LooksLike, str | bytes], ...] = (
    ("uuid", "00000000-0000-7000-8000-000000000000"),
    ("email", "person@example.com"),
    ("url", "https://example.com/resource"),
    ("urn", "urn:isbn:0451450523"),
    ("content_type", "application/json"),
    ("ip", "192.0.2.1"),
    ("mac_address", "00:1b:63:84:45:e6"),
    ("country_code", "US"),
    ("currency_code", "EUR"),
    ("postal_code", "SW1A 1AA"),
    ("isbn", "9780306406157"),
    ("ean", "036000291452"),
    ("imei", "352099001761481"),
    ("card_number", "4111111111111111"),
    ("iban", "DE89370400440532013000"),
    ("bic", "DEUTDEFF500"),
    ("phone", "+15551234567"),
    ("timezone", "Europe/London"),
    ("json", '{"id": 1}'),
    ("hex", "1A2B3C"),
    (
        "jwt",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk",
    ),
    ("vin", "1HGCM82633A004352"),
    ("base64", "Y2Fub25pY2FsLXBheWxvYWQtMDE="),
    ("latlon", "51.5074,-0.1278"),
    ("iso8601_duration", "P1Y2M3DT4H5M6S"),
    ("iso8601_date", "2024-01-15"),
    ("iso8601_datetime", "2024-01-15T09:30:00Z"),
    ("numeric_string", "42"),
    # filename-shaped: the final dot-segment starts with a letter; semver outranks it.
    ("semver", "1.0.0-alpha.beta"),
    # filename-shaped once a directory is stripped; path outranks filename.
    ("path", "a/image.png"),
    # hostname-shaped; there is no dedicated pattern, so filename wins.
    ("filename", "db.internal.example"),
    ("prose", "the quick brown fox jumps over the lazy dog"),
    ("png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"),
    ("jpeg", b"\xff\xd8\xff\xe0\x00\x10JFIF"),
    ("gif", b"GIF89a\x01\x00\x01\x00"),
    ("pdf", b"%PDF-" + b"1.7\n%"),
    ("gzip", b"\x1f\x8b\x08\x00\x00\x00"),
    ("zip", b"PK\x03\x04\x14\x00"),
)


class TestSubsumptionMatrix:
    """One canonical sample per pattern; no higher-ranked pattern may steal it.

    `path` and `filename`'s samples also match a lower-ranked pattern (SPEC 4.1.4), so
    passing proves priority, not just a clean match.
    """

    @pytest.mark.parametrize(
        ("pattern", "sample"),
        _CANONICAL_SAMPLES,
        ids=[row[0] for row in _CANONICAL_SAMPLES],
    )
    def test_the_expected_claimant_wins(self, pattern: str, sample: str | bytes) -> None:
        assert detect(_repeat(sample)) == pattern, f"expected {pattern} to claim {sample!r}"


class TestProseIsTheFallthrough:
    def test_prose_mixed_with_urls_reaches_no_verdict(self) -> None:
        """Two shapes at half the sample each, and neither is what the column is."""

        sample = ["the quick brown fox jumps over the lazy dog"] * 15
        sample += ["https://example.com/some/path"] * 15

        assert detect(sample) is None


class TestFinancialIdentifiers:
    """The shapes carrying a checksum: `card_number` (Luhn) and `iban` (mod-97)."""

    def test_a_luhn_valid_order_id_column_does_not_reach_the_threshold(self) -> None:
        """~10% of a sequential-id column passes Luhn by chance; 0.10 cannot clear 0.95."""

        sample = [f"411111111100{i:04d}" for i in range(30)]
        assert sum(_assign(v) == "card_number" for v in sample) == 3
        assert detect(sample) is None


# isdigit()-true, isdecimal()-false: a superscript, a subscript, and a circled digit.
_HOSTILE_DIGITS = ("\u00b9", "\u2081", "\u2460")


class TestHostileCharacters:
    """isdigit()-true, isdecimal()-false codepoints must not reach `int()` and raise."""

    @pytest.mark.parametrize("digit", _HOSTILE_DIGITS)
    def test_a_hostile_digit_at_isbn10_length_does_not_raise(self, digit: str) -> None:
        assert detect(_repeat(f"030640615{digit}")) is None

    @pytest.mark.parametrize("digit", _HOSTILE_DIGITS)
    def test_a_hostile_digit_at_gtin13_length_does_not_raise(self, digit: str) -> None:
        assert detect(_repeat(f"400638133393{digit}")) is None


def _jwt(header: str, payload: str, signature: str = "sig") -> str:
    """Build a compact-serialization token from pre-encoded base64url segments."""

    return f"{header}.{payload}.{signature}"


class TestJwt:
    """RFC 7515 compact serialization; the header decode is the whole predicate."""

    _HS256_HEADER = "eyJhbGciOiJIUzI1NiJ9"  # {"alg":"HS256"}
    _NONE_HEADER = "eyJhbGciOiJub25lIn0"  # {"alg":"none"}
    _PAYLOAD = "eyJzdWIiOiIxIn0"  # {"sub":"1"}

    def test_a_signed_jwt_is_detected(self) -> None:
        assert detect(_repeat(_jwt(self._HS256_HEADER, self._PAYLOAD))) == "jwt"

    def test_an_unsecured_jwt_is_detected(self) -> None:
        """`alg: none` with an empty signature is RFC 7515's legal unsecured form."""

        assert detect(_repeat(_jwt(self._NONE_HEADER, self._PAYLOAD, ""))) == "jwt"

    def test_a_five_segment_jwe_is_not_detected(self) -> None:
        """A stated non-goal: JWE's compact serialization is a different shape.

        Segment lengths mirror a real RSA-OAEP/A128GCM JWE (RFC 7516 A.1), so a short final
        segment cannot make the value read as `filename` instead.
        """

        jwe = ".".join(
            [
                self._HS256_HEADER,
                "a" * 344,  # 2048-bit RSA-wrapped content-encryption key
                "b" * 16,  # 96-bit initialization vector
                "c" * 64,  # ciphertext
                "d" * 22,  # 128-bit authentication tag
            ],
        )

        assert detect(_repeat(jwe)) is None

    def test_a_header_without_alg_falls_through_to_filename(self) -> None:
        """A JSON header missing the required `alg` key declines `jwt`, same as `a.b.c`."""

        no_alg_header = "eyJ0eXAiOiJKV1QifQ"  # {"typ":"JWT"}

        assert detect(_repeat(_jwt(no_alg_header, self._PAYLOAD))) == "filename"


class TestIso8601DateAndDatetime:
    """A date or datetime stored as text: two values, since they cast differently."""

    @pytest.mark.parametrize("value", ["01/15/2024", "07/11/2025", "2025/11/07", "7/11/25"])
    def test_a_slash_separated_date_reports_nothing(self, value: str) -> None:
        """No pattern claims a slash date, so the honest verdict is none - never `path`."""

        assert detect_with_evidence(_repeat(value)) == LooksLikeMatch(None, 30, 0)

    def test_a_week_date_is_not_detected(self) -> None:
        """ISO 8601's own week-date form (year, week, weekday) - unclaimed either way."""

        week, weekday = 1, 1
        week_date = f"2024-W{week:02d}-{weekday}"

        assert detect(_repeat(week_date)) is None


class TestPathDoesNotSubsumeDenserPatterns:
    """`path` is only "no whitespace and a separator", which denser encodings satisfy."""

    def test_long_base64_is_not_a_path(self) -> None:
        """The slash is in base64's alphabet, so a long token almost always carries one."""

        import base64 as b64
        import random

        random.seed(11)
        values = [
            b64.b64encode(bytes(random.randrange(256) for _ in range(192))).decode()
            for _ in range(40)
        ]

        assert detect(values) == "base64"

    @pytest.mark.parametrize("value", ["3/4", "12/40/7", "/2025/11/07"])
    def test_a_chain_of_all_digit_segments_is_not_a_path(self, value: str) -> None:
        assert detect(_repeat(value)) != "path"


class TestDetectWithEvidence:
    """The draw size and the winning pattern's tally, beside the same verdict `detect` returns."""

    def test_unanimous_match_reports_the_full_sample_as_matched(self) -> None:
        values = _repeat("US")
        match = detect_with_evidence(values)

        assert match.pattern == "country_code"
        assert match.sampled == match.matched == len(values)

    def test_a_partial_match_reports_the_share_that_agreed(self) -> None:
        values = ["person@example.com"] * 96 + ["not-an-email"] * 4

        match = detect_with_evidence(values)

        assert match.pattern == "email"
        assert match.sampled == 100
        assert match.matched == 96

    def test_no_pattern_clearing_the_threshold_reports_no_matched_tally(self) -> None:
        values = [f"free text value {i}" for i in range(TOLERANCE_MIN_SAMPLES)]

        match = detect_with_evidence(values)

        assert match.pattern is None
        assert match.sampled == TOLERANCE_MIN_SAMPLES
        assert match.matched == 0

    def test_an_empty_sample_reports_nothing_sampled(self) -> None:
        match = detect_with_evidence([])

        assert match.pattern is None
        assert match.sampled == 0


class TestNearMiss:
    """The best-scoring pattern below the verdict threshold (SPEC 4.1.3), floor at 50%."""

    def test_a_mixed_column_reports_the_dominant_pattern_and_its_share(self) -> None:
        values = _emails(70) + [f"free text value {i}" for i in range(30)]

        match = detect_with_evidence(values)

        assert match.pattern is None
        assert match.candidate == "email"
        assert match.candidate_share == pytest.approx(0.7)

    def test_a_column_matching_nothing_above_the_floor_reports_no_candidate(self) -> None:
        """Five shapes at even shares: the best of them clears neither the verdict nor the floor."""

        values = (
            _emails(16) + _uuids(16) + _media_types(16) + ["10.0.0.1"] * 16 + ["2026-01-01"] * 16
        )

        match = detect_with_evidence(values)

        assert match.pattern is None
        assert match.candidate is None
        assert match.candidate_share is None

    def test_exactly_at_the_floor_reports_a_candidate(self) -> None:
        values = _emails(50) + [f"free text value {i}" for i in range(50)]

        match = detect_with_evidence(values)

        assert match.candidate == "email"
        assert match.candidate_share == pytest.approx(NEAR_MISS_FLOOR)

    def test_just_below_the_floor_reports_no_candidate(self) -> None:
        values = _emails(49) + [f"free text value {i}" for i in range(51)]

        match = detect_with_evidence(values)

        assert match.candidate is None
        assert match.candidate_share is None

    def test_a_tie_at_the_bar_follows_the_priority_order(self) -> None:
        """`uuid` outranks `email` (SPEC 4.1.4); an even split resolves to it, not by scan order."""

        values = _uuids(50) + _emails(50)

        match = detect_with_evidence(values)

        assert match.candidate == "uuid"
        assert match.candidate_share == pytest.approx(0.5)

    def test_a_verdict_carries_no_candidate(self) -> None:
        """The near-miss and the verdict are mutually exclusive - a winner is never also one."""

        match = detect_with_evidence(_emails(100))

        assert match.pattern == "email"
        assert match.candidate is None
        assert match.candidate_share is None

    def test_an_empty_sample_reports_no_candidate(self) -> None:
        match = detect_with_evidence([])

        assert match.candidate is None
        assert match.candidate_share is None
        assert match.matched == 0


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("abcdef12", "hex"),
        ("eyJhbGciOiJub25lIn0..sig", "filename"),
        ("eyJhbGciOiJub25lIn0.a+b.c", "filename"),
        ("QUJDREVGR0hJSktM", "base64"),
        ("QUJD-EVGR0hJSktM", "base64"),
        ("QUJDREVGR0hJSktMa", None),
        ("-90.0, -180.0", "latlon"),
        ("90.0, 180.0", "latlon"),
        ("90.5, 1.0", None),
        ("-90.5, 1.0", None),
        ("1.0, 180.5", None),
        ("1.0, -180.5", None),
        ("2024-01-02T03:04:05Z", "iso8601_datetime"),
        ("10.0.0.1/8", None),
        ("978 0 306 40615 7", "isbn"),
        ("96385074", "ean"),
        ("4111-1111-1111-1111", "card_number"),
        ("4012 8888 8888 1881 235", "card_number"),
        ("4012 8888 8888 1881 1230", None),
        ("NO9386011117947", "iban"),
        ("NO631111111111", None),
        ("GB69AAAA11111111111111111111111111", "iban"),
        ("GB16AAAA111111111111111111111111111", None),
        ("+12345678", "phone"),
        ("+1234567", None),
        ("+123456789012345", "phone"),
        ("+1234567890123456", None),
        ("(123) 456-7890", "phone"),
        ("123-456-789-012-345", "phone"),
        ("123-456-789-012-3456", None),
        ("this is a small test", "prose"),
        ("this is a test", None),
    ],
)
def test_a_single_value_at_each_matchers_boundary(value: str, expected: str | None) -> None:
    assert _assign(value) == expected


def test_a_value_every_structural_shape_rejects_can_still_be_refused_as_prose() -> None:
    assert _match_prose("this is 1 2 3 4 5 6 7 8 9 0") is True
    assert _match_prose("1 2 3 4 5 6 7 8 9 0") is False


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (["a@b.co", "zzz"], LooksLikeMatch(None, 2, 0, "email", 0.5, {"email": 1})),
        (
            ["a@b.co", "c@d.co", "zzz"],
            LooksLikeMatch(None, 3, 0, "email", 0.666667, {"email": 2}),
        ),
        (["zzz", "yyy"], LooksLikeMatch(None, 2, 0)),
    ],
)
def test_a_near_miss_carries_its_candidate_and_share(
    values: list[str],
    expected: LooksLikeMatch,
) -> None:
    assert detect_with_evidence(values) == expected


class TestTheTally:
    """`assigned` counts each sampled value once, for the pattern SPEC 4.1.4's priority gives it."""

    PANS: ClassVar[list[str]] = [
        "4111111111111111",
        "5500005555555559",
        "4012888888881881",
        "6011111111111117",
    ]

    def test_a_value_counts_for_one_pattern_only(self) -> None:
        pans = [*self.PANS, "378282246310005"]

        assert detect_with_evidence(pans).assigned == {"card_number": 5}

    def test_a_withheld_pattern_tallies_nothing(self) -> None:
        """Under five distinct values `card_number` is withheld (SPEC 4.1.3) before the count."""

        assert "card_number" not in detect_with_evidence(self.PANS).assigned


class TestAClosedPicklistIsNotProse:
    _LABELS = (
        "Sealed in foil and moved to the cold room",
        "Returned to the donor garden for regrowth",
        "Held back until the germination test is done",
    )

    def test_sentence_labels_repeated_across_many_rows_are_not_prose(self) -> None:
        assert detect(self._LABELS, classification="categorical", cardinality=3, rows=600) is None

    def test_the_same_sentences_each_on_one_row_are_still_prose(self) -> None:
        assert detect(self._LABELS, classification="categorical", cardinality=3, rows=3) == "prose"

    def test_a_text_column_of_sentences_is_still_prose(self) -> None:
        assert detect(self._LABELS, classification="text", cardinality=3, rows=600) == "prose"


class TestAWithheldCountryCodeIsNotAZone:
    """IANA keeps `GB` and `NZ` as zone aliases, the reason `country_code` outranks `timezone`."""

    @pytest.mark.parametrize("values", [["GB"], ["GB", "NZ"], ["GB", "US"]])
    def test_a_short_code_list_reports_no_zone(self, values: list[str]) -> None:
        assert detect_with_evidence(values) == LooksLikeMatch(None, len(values), 0)


_EQUALS = [
    pytest.param(
        lambda: detect(_emails(TOLERANCE_MIN_SAMPLES)),
        "email",
        id="TestSampleSizeDoesNotChangeAVerdict.test_uniform_shape_survives_any_sample_size",
    ),
    pytest.param(
        lambda: detect(_emails(100)),
        "email",
        id="TestSampleSizeDoesNotChangeAVerdict.test_uniform_shape_survives_any_sample_size",
    ),
    pytest.param(
        lambda: detect(_emails(1000)),
        "email",
        id="TestSampleSizeDoesNotChangeAVerdict.test_uniform_shape_survives_any_sample_size",
    ),
    pytest.param(
        lambda: detect(
            [
                base64.b64encode(f"payload-value-{i:04d}".encode()).decode()
                for i in range(TOLERANCE_MIN_SAMPLES)
            ],
        ),
        "base64",
        id="TestPriorityOrder.test_base64_above_the_length_floor_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("image/png")),
        "content_type",
        id="TestShapeDetectors.test_each_pattern_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("application/pdf")),
        "content_type",
        id="TestShapeDetectors.test_each_pattern_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("text/html; charset=utf-8")),
        "content_type",
        id="TestShapeDetectors.test_each_pattern_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("x-custom/thing")),
        "content_type",
        id="TestShapeDetectors.test_each_pattern_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("/var/log/app.log")),
        "path",
        id="TestShapeDetectors.test_each_pattern_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("a/image.png")),
        "path",
        id="TestShapeDetectors.test_each_pattern_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("./relative/file.txt")),
        "path",
        id="TestShapeDetectors.test_each_pattern_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("report.pdf")),
        "filename",
        id="TestShapeDetectors.test_each_pattern_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("archive.tar.gz")),
        "filename",
        id="TestShapeDetectors.test_each_pattern_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("the quick brown fox jumps over the lazy dog")),
        "prose",
        id="TestShapeDetectors.test_each_pattern_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("https://x.com/a/img.png")),
        "url",
        id="TestShapeOverlaps.test_the_highest_ranked_match_wins",
    ),
    pytest.param(
        lambda: detect(_repeat("image.png")),
        "filename",
        id="TestShapeOverlaps.test_the_highest_ranked_match_wins",
    ),
    pytest.param(
        lambda: detect(_repeat("192.168.1.1")),
        "ip",
        id="TestShapeOverlaps.test_the_highest_ranked_match_wins",
    ),
    pytest.param(
        lambda: detect(_repeat("1.5")),
        "numeric_string",
        id="TestShapeOverlaps.test_the_highest_ranked_match_wins",
    ),
    pytest.param(
        lambda: detect(_repeat("-42")),
        "numeric_string",
        id="TestShapeOverlaps.test_the_highest_ranked_match_wins",
    ),
    pytest.param(
        lambda: detect(_repeat("1.0.0-alpha.beta")),
        "semver",
        id="TestShapeOverlaps.test_the_highest_ranked_match_wins",
    ),
    pytest.param(
        lambda: detect(["the quick brown fox jumps over the lazy dog"] * 29 + ["placeholder"]),
        "prose",
        id="TestShapeThresholdBoundary.test_noise_below_the_tolerance_still_matches",
    ),
    pytest.param(
        lambda: detect(_repeat("US")),
        "country_code",
        id="TestLocaleBoundPatterns.test_iso_alpha2_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("gb")),
        "country_code",
        id="TestLocaleBoundPatterns.test_iso_alpha2_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("DE")),
        "country_code",
        id="TestLocaleBoundPatterns.test_iso_alpha2_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("JP")),
        "country_code",
        id="TestLocaleBoundPatterns.test_iso_alpha2_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("ZA")),
        "country_code",
        id="TestLocaleBoundPatterns.test_iso_alpha2_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("SW1A 1AA")),
        "postal_code",
        id="TestLocaleBoundPatterns.test_self_identifying_postal_codes_are_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("K1A 0B1")),
        "postal_code",
        id="TestLocaleBoundPatterns.test_self_identifying_postal_codes_are_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("1234 AB")),
        "postal_code",
        id="TestLocaleBoundPatterns.test_self_identifying_postal_codes_are_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("EC1A1BB")),
        "postal_code",
        id="TestLocaleBoundPatterns.test_self_identifying_postal_codes_are_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("EUR")),
        "currency_code",
        id="TestCurrencyCode.test_a_currency_code_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("USD")),
        "currency_code",
        id="TestCurrencyCode.test_a_currency_code_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("JPY")),
        "currency_code",
        id="TestCurrencyCode.test_a_currency_code_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("XAU")),
        "currency_code",
        id="TestCurrencyCode.test_metal_fund_and_test_codes_are_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("XDR")),
        "currency_code",
        id="TestCurrencyCode.test_metal_fund_and_test_codes_are_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("XXX")),
        "currency_code",
        id="TestCurrencyCode.test_metal_fund_and_test_codes_are_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("eur")),
        "currency_code",
        id="TestCurrencyCode.test_a_lowercase_currency_code_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("usd")),
        "currency_code",
        id="TestCurrencyCode.test_a_lowercase_currency_code_is_detected",
    ),
    pytest.param(
        lambda: detect(["de", "es", "it", "pt"] * 8),
        "country_code",
        id="TestCurrencyCode.test_overlapping_language_codes_still_report_country_code",
    ),
    pytest.param(
        lambda: detect(_repeat("Europe/London")),
        "timezone",
        id="TestTimezone.test_a_real_zone_name_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("America/New_York")),
        "timezone",
        id="TestTimezone.test_a_real_zone_name_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("America/Indiana/Knox")),
        "timezone",
        id="TestTimezone.test_a_real_zone_name_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("UTC")),
        "timezone",
        id="TestTimezone.test_a_real_zone_name_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("GMT")),
        "timezone",
        id="TestTimezone.test_a_real_zone_name_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("EST")),
        "timezone",
        id="TestTimezone.test_a_real_zone_name_is_detected",
    ),
    pytest.param(
        lambda: detect(["Europe/London", "America/New_York", "America/Indiana/Knox", "UTC"] * 8),
        "timezone",
        id="TestTimezone.test_a_mixed_column_of_every_form_still_clears_the_threshold",
    ),
    pytest.param(
        lambda: detect(_repeat("+15551234567")),
        "phone",
        id="TestPhone.test_e164_forms_are_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("+442079460958")),
        "phone",
        id="TestPhone.test_e164_forms_are_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("+1 (555) 123-4567")),
        "phone",
        id="TestPhone.test_e164_forms_are_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("+44 20 7946 0958")),
        "phone",
        id="TestPhone.test_e164_forms_are_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("(555) 123-4567")),
        "phone",
        id="TestPhone.test_national_separator_forms_are_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("555-123-4567")),
        "phone",
        id="TestPhone.test_national_separator_forms_are_detected",
    ),
    pytest.param(
        lambda: detect(["+15551234567"] * 15 + ["555-987-6543"] * 15),
        "phone",
        id="TestPhone.test_a_column_mixing_e164_and_national_still_clears_the_threshold",
    ),
    pytest.param(
        lambda: detect(_repeat("1.2.3")),
        "semver",
        id="TestPhone.test_a_version_string_is_not_a_phone",
    ),
    pytest.param(
        lambda: detect(_repeat("10.14.2")),
        "semver",
        id="TestPhone.test_a_version_string_is_not_a_phone",
    ),
    pytest.param(
        lambda: detect(_repeat("4111111111111111")),
        "card_number",
        id="TestFinancialIdentifiers.test_a_luhn_valid_pan_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("5500005555555559")),
        "card_number",
        id="TestFinancialIdentifiers.test_a_luhn_valid_pan_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("4111 1111 1111 1111")),
        "card_number",
        id="TestFinancialIdentifiers.test_a_luhn_valid_pan_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("DE89370400440532013000")),
        "iban",
        id="TestFinancialIdentifiers.test_a_valid_iban_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("FR1420041010050500013M02606")),
        "iban",
        id="TestFinancialIdentifiers.test_a_valid_iban_is_detected",
    ),
    pytest.param(
        lambda: detect(
            _repeat(
                " ".join(
                    "FR1420041010050500013M02606"[i : i + 4]
                    for i in range(0, len("FR1420041010050500013M02606"), 4)
                ),
            ),
        ),
        "iban",
        id="TestFinancialIdentifiers.test_a_spaced_iban_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("SEEDGB2L")),
        "bic",
        id="TestFinancialIdentifiers.test_a_valid_bic_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("DEUTDEFF500")),
        "bic",
        id="TestFinancialIdentifiers.test_a_valid_bic_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("9780306406157")),
        "isbn",
        id="TestBarcodes.test_an_isbn13_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("9791234567896")),
        "isbn",
        id="TestBarcodes.test_an_isbn13_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("0306406152")),
        "isbn",
        id="TestBarcodes.test_an_isbn10_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("0132350882")),
        "isbn",
        id="TestBarcodes.test_an_isbn10_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("4006381333931")),
        "ean",
        id="TestBarcodes.test_an_ean13_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("5901234123457")),
        "ean",
        id="TestBarcodes.test_an_ean13_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("1HGCM82633A004352")),
        "vin",
        id="TestVin.test_a_valid_vin_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("JH4TB2H26CC000000")),
        "vin",
        id="TestVin.test_a_valid_vin_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("5YJ3E1EA7HF000337")),
        "vin",
        id="TestVin.test_a_valid_vin_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("352099001761481")),
        "imei",
        id="TestImei.test_an_imei_with_an_allocated_rbi_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("490154203237518")),
        "imei",
        id="TestImei.test_an_imei_with_an_allocated_rbi_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")),
        "hex",
        id="TestHex.test_a_hex_digest_or_colour_code_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("5d41402abc4b2a76b9719d911017c592")),
        "hex",
        id="TestHex.test_a_hex_digest_or_colour_code_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("FF5733")),
        "hex",
        id="TestHex.test_a_hex_digest_or_colour_code_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("a3f9c2e")),
        "hex",
        id="TestHex.test_a_hex_digest_or_colour_code_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("00:1b:63:84:45:e6")),
        "mac_address",
        id="TestMacAddress.test_a_separated_mac_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("00-1B-63-84-45-E6")),
        "mac_address",
        id="TestMacAddress.test_a_separated_mac_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("51.5074,-0.1278")),
        "latlon",
        id="TestLatlon.test_a_coordinate_pair_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("-33.8688,151.2093")),
        "latlon",
        id="TestLatlon.test_a_coordinate_pair_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("51.5074, -0.1278")),
        "latlon",
        id="TestLatlon.test_a_coordinate_pair_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("urn:uuid:f81d4fae-7dec-11d0-a765-00a0c91e6bf6")),
        "urn",
        id="TestUrn.test_a_urn_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("urn:isbn:0451450523")),
        "urn",
        id="TestUrn.test_a_urn_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("P1Y2M3DT4H5M6S")),
        "iso8601_duration",
        id="TestIso8601Duration.test_a_valid_duration_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("PT30M")),
        "iso8601_duration",
        id="TestIso8601Duration.test_a_valid_duration_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("P4W")),
        "iso8601_duration",
        id="TestIso8601Duration.test_a_valid_duration_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("2024-01-15")),
        "iso8601_date",
        id="TestIso8601DateAndDatetime.test_an_iso_date_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("2019-12-31")),
        "iso8601_date",
        id="TestIso8601DateAndDatetime.test_an_iso_date_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("2024-01-15T09:30:00Z")),
        "iso8601_datetime",
        id="TestIso8601DateAndDatetime.test_an_iso_datetime_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("2024-01-15T09:30:00+02:00")),
        "iso8601_datetime",
        id="TestIso8601DateAndDatetime.test_an_iso_datetime_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("2024-01-15T09:30:00.123456Z")),
        "iso8601_datetime",
        id="TestIso8601DateAndDatetime.test_an_iso_datetime_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("2024-01-15T09:30:00")),
        "iso8601_datetime",
        id="TestIso8601DateAndDatetime.test_an_iso_datetime_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("2024-01-15 09:30:00")),
        "iso8601_datetime",
        id="TestIso8601DateAndDatetime.test_an_iso_datetime_is_detected",
    ),
    pytest.param(lambda: detect(_repeat("192.0.2.1")), "ip", id="TestIp.test_ipv4_is_detected"),
    pytest.param(lambda: detect(_repeat("10.0.0.7")), "ip", id="TestIp.test_ipv4_is_detected"),
    pytest.param(lambda: detect(_repeat("2001:db8::1")), "ip", id="TestIp.test_ipv6_is_detected"),
    pytest.param(lambda: detect(_repeat("fe80::1")), "ip", id="TestIp.test_ipv6_is_detected"),
    pytest.param(
        lambda: detect(["192.0.2.1"] * 7 + ["2001:db8::1"] * 3),
        "ip",
        id="TestIp.test_a_column_mixing_both_families_clears_the_threshold",
    ),
    pytest.param(
        lambda: detect(_repeat("0.11.4")),
        "semver",
        id="TestSemver.test_a_release_version_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("2.0.0-rc.1")),
        "semver",
        id="TestSemver.test_a_numeric_prerelease_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("1.2.3-0.3.7")),
        "semver",
        id="TestSemver.test_a_numeric_prerelease_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("1.0.0+build.abc")),
        "semver",
        id="TestSemver.test_an_alphabetic_prerelease_or_build_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("usr/local/bin")),
        "path",
        id="TestPathDoesNotSubsumeDenserPatterns.test_a_path_with_one_named_segment_is_still_a_path",
    ),
    pytest.param(
        lambda: detect(_repeat("images/2025/11/a.png")),
        "path",
        id="TestPathDoesNotSubsumeDenserPatterns.test_a_path_with_one_named_segment_is_still_a_path",
    ),
    pytest.param(
        lambda: detect(_repeat("v1/users")),
        "path",
        id="TestPathDoesNotSubsumeDenserPatterns.test_a_path_with_one_named_segment_is_still_a_path",
    ),
    pytest.param(
        lambda: detect([bytearray(b"GIF87a.."), memoryview(b"GIF89a.."), b"GIF89a.."]),
        "gif",
        id="TestBinaryContentKinds.test_each_driver_container_for_bytes_is_read",
    ),
    pytest.param(
        lambda: detect(["us", "ca", "pr", "vi"], column_name="country_code"),
        "country_code",
        id="TestClosedListsNeedMoreThanMembership.test_a_short_list_named_for_a_country_is_a_country_code",
    ),
    pytest.param(
        lambda: detect(["GB", "US", "AU"], column_name="provenance_country"),
        "country_code",
        id="TestClosedListsNeedMoreThanMembership.test_a_short_list_named_for_a_country_is_a_country_code",
    ),
    pytest.param(
        lambda: detect(["DE", "FR"], column_name="shipToCountry"),
        "country_code",
        id="TestClosedListsNeedMoreThanMembership.test_a_short_list_named_for_a_country_is_a_country_code",
    ),
    pytest.param(
        lambda: detect(
            ["4111111111111111", "5500005555555559", "6011111111111117", "3530111333300000"],
        ),
        "numeric_string",
        id="TestChecksumPatternsNeedADistinctSample.test_four_distinct_pans_are_not_enough",
    ),
    pytest.param(
        lambda: detect(
            [
                "4111111111111111",
                "5500005555555559",
                "6011111111111117",
                "3530111333300000",
                "4012888888881881",
            ],
        ),
        "card_number",
        id="TestChecksumPatternsNeedADistinctSample.test_five_distinct_pans_are_a_card_number",
    ),
    pytest.param(
        lambda: detect(
            ["9780306406157", "0132350882", "080442957X", "9781861972712", "0306406152"],
        ),
        "isbn",
        id="TestChecksumPatternsNeedADistinctSample.test_five_distinct_isbns_are_an_isbn",
    ),
    pytest.param(
        lambda: detect(
            [
                base64.b64encode(f'{{"reading": {i}, "unit": "C"}}'.encode()).decode()
                for i in range(20)
            ],
        ),
        "base64",
        id="TestOpaqueIdsAreNotBase64.test_an_encoded_json_payload_is_still_base64",
    ),
    pytest.param(
        lambda: detect(_uuids(12)),
        "uuid",
        id="TestSmallSamples.test_a_small_unanimous_column_is_detected",
    ),
    pytest.param(
        lambda: detect(_uuids(1)),
        "uuid",
        id="TestSmallSamples.test_a_single_value_column_is_detected",
    ),
    pytest.param(
        lambda: detect(list(range(500))),
        "numeric_string",
        id="TestSmallSamples.test_a_numeric_column_is_detected_once_stringified",
    ),
    pytest.param(
        lambda: detect([f"https://example.com/{i}" for i in range(50)]),
        "url",
        id="TestNonStringValues.test_that_same_url_minority_alone_still_reports_url",
    ),
    pytest.param(
        lambda: detect(_uuids(19) + ["unknown"]),
        "uuid",
        id="TestMatchThreshold.test_noise_within_tolerance_still_detects",
    ),
    pytest.param(
        lambda: detect(_uuids(TOLERANCE_MIN_SAMPLES)),
        "uuid",
        id="TestPriorityOrder.test_uuid_outranks_the_patterns_below_it",
    ),
    pytest.param(
        lambda: detect([str(i * 7) for i in range(TOLERANCE_MIN_SAMPLES)]),
        "numeric_string",
        id="TestPriorityOrder.test_numeric_strings_are_detected_when_nothing_above_matches",
    ),
    pytest.param(
        lambda: detect(_repeat("parcel-Handle-42XYab")),
        "base64",
        id="TestPriorityOrder.test_base64_url_safe_at_the_correct_length_is_detected",
    ),
    pytest.param(
        lambda: detect(["42"] * TOLERANCE_MIN_SAMPLES),
        "numeric_string",
        id="TestPriorityOrder.test_json_requires_a_structured_top_level",
    ),
    pytest.param(
        lambda: detect([f'{{"tier": {i}}}' for i in range(TOLERANCE_MIN_SAMPLES)]),
        "json",
        id="TestPriorityOrder.test_structured_json_is_detected",
    ),
    pytest.param(
        lambda: detect(_media_types(100)),
        "content_type",
        id="TestOverlapsInAMixedColumn.test_those_media_types_alone_still_report_content_type",
    ),
    pytest.param(
        lambda: detect(_repeat("https://example.com/a/very/long/path/segment/here")),
        "url",
        id="TestProseIsTheFallthrough.test_a_long_url_is_not_prose",
    ),
    pytest.param(
        lambda: detect(_repeat("90210")),
        "numeric_string",
        id="TestLocaleBoundPatterns.test_an_all_digit_zip_reports_numeric_string",
    ),
    pytest.param(
        lambda: detect(_repeat("Pacific/Auckland")),
        "timezone",
        id="TestTimezone.test_a_16_character_zone_name_outranks_base64",
    ),
    pytest.param(
        lambda: detect(_repeat("GB")),
        "country_code",
        id="TestTimezone.test_country_codes_still_outrank_timezone",
    ),
    pytest.param(
        lambda: detect(_repeat("europe/london")),
        "path",
        id="TestTimezone.test_a_lowercased_zone_name_is_not_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("5551234567")),
        "numeric_string",
        id="TestPhone.test_a_bare_digit_run_stays_numeric_string",
    ),
    pytest.param(
        lambda: detect(_repeat("2026-08-11")),
        "iso8601_date",
        id="TestPhone.test_an_iso_date_is_not_a_phone",
    ),
    pytest.param(
        lambda: detect(_repeat("+123456789012345")),
        "phone",
        id="TestPhone.test_a_15_digit_e164_number_outranks_base64",
    ),
    pytest.param(
        lambda: detect(_repeat("3782 822463 10005")),
        "card_number",
        id="TestPhone.test_a_card_number_outranks_phone",
    ),
    pytest.param(
        lambda: detect(_repeat("4111111111111112")),
        "numeric_string",
        id="TestFinancialIdentifiers.test_a_luhn_invalid_run_is_not_a_card_number",
    ),
    pytest.param(
        lambda: detect(_repeat("1111")),
        "numeric_string",
        id="TestFinancialIdentifiers.test_a_run_shorter_than_thirteen_digits_is_not_a_card_number",
    ),
    pytest.param(
        lambda: detect(_repeat("080442957X")),
        "isbn",
        id="TestBarcodes.test_an_isbn10_with_an_x_check_character_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("978-0-306-40615-7")),
        "isbn",
        id="TestBarcodes.test_a_hyphenated_isbn_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("9780306406158")),
        "numeric_string",
        id="TestBarcodes.test_an_isbn13_with_a_bad_check_digit_falls_through_to_numeric_string",
    ),
    pytest.param(
        lambda: detect(_repeat("0306406151")),
        "numeric_string",
        id="TestBarcodes.test_an_isbn10_with_a_bad_check_character_falls_through_to_numeric_string",
    ),
    pytest.param(
        lambda: detect(_repeat("036000291452")),
        "ean",
        id="TestBarcodes.test_a_upca_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("4006381333932")),
        "card_number",
        id="TestBarcodes.test_an_ean_with_a_bad_check_digit_falls_through_to_card_number",
    ),
    pytest.param(
        lambda: detect(_repeat("1M8GDM9AXKP042788")),
        "vin",
        id="TestVin.test_a_vin_with_an_x_check_digit_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("1hgcm82633a004352")),
        "vin",
        id="TestVin.test_a_lowercase_vin_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("356938035643809")),
        "imei",
        id="TestImei.test_an_imei_inside_jcbs_iin_band_is_still_detected_as_imei",
    ),
    pytest.param(
        lambda: detect(_repeat("378282246310005")),
        "card_number",
        id="TestImei.test_an_imei_column_and_an_amex_column_report_differently_in_the_same_run",
    ),
    pytest.param(
        lambda: detect(_repeat("601100000000050")),
        "card_number",
        id="TestImei.test_an_unallocated_rbi_falls_through_to_card_number",
    ),
    pytest.param(
        lambda: detect(_repeat("352099001761482")),
        "numeric_string",
        id="TestImei.test_a_luhn_invalid_run_is_not_an_imei",
    ),
    pytest.param(
        lambda: detect(_repeat("#FF5733")),
        "hex",
        id="TestHex.test_a_hash_prefixed_colour_code_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("550e8400e29b41d4a716446655440000")),
        "hex",
        id="TestHex.test_a_compact_uuid_is_detected_as_hex",
    ),
    pytest.param(
        lambda: detect(_repeat("12345678")),
        "numeric_string",
        id="TestHex.test_an_even_length_digit_id_is_not_hex",
    ),
    pytest.param(
        lambda: detect(_repeat("a.b.c")),
        "filename",
        id="TestJwt.test_a_dotted_non_jwt_token_is_not_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("YWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4eXo=")),
        "base64",
        id="TestJwt.test_an_opaque_base64_token_still_reports_base64",
    ),
    pytest.param(
        lambda: detect(_repeat("00-11-22-33-44-55")),
        "mac_address",
        id="TestMacAddress.test_an_all_digit_hyphenated_mac_outranks_phone",
    ),
    pytest.param(
        lambda: detect(_repeat("001b638445e6")),
        "hex",
        id="TestMacAddress.test_a_separatorless_mac_is_hex_instead",
    ),
    pytest.param(
        lambda: detect(_repeat("1.5,2.5")),
        "latlon",
        id="TestLatlon.test_two_small_decimals_are_a_stated_gap",
    ),
    pytest.param(
        lambda: detect(_repeat("urn:example:weather/today")),
        "urn",
        id="TestUrn.test_a_urn_with_a_slash_outranks_path",
    ),
    pytest.param(
        lambda: detect(_repeat("00000000-0000-7000-8000-000000000000")),
        "uuid",
        id="TestUrn.test_a_canonical_uuid_still_reports_uuid",
    ),
    pytest.param(
        lambda: detect(_repeat("https://example.com/a/very/long/path")),
        "url",
        id="TestUrn.test_an_https_link_still_reports_url",
    ),
    pytest.param(
        lambda: detect(_repeat("PT")),
        "country_code",
        id="TestIso8601Duration.test_a_bare_pt_is_claimed_by_country_code_first",
    ),
    pytest.param(
        lambda: detect(_repeat("20240115")),
        "numeric_string",
        id="TestIso8601DateAndDatetime.test_the_basic_form_stays_numeric_string",
    ),
    pytest.param(
        lambda: detect(_repeat("2024")),
        "numeric_string",
        id="TestIso8601DateAndDatetime.test_a_year_only_value_stays_numeric_string",
    ),
    pytest.param(
        lambda: detect(_repeat("::ffff:192.0.2.1")),
        "ip",
        id="TestIp.test_an_ipv4_mapped_ipv6_address_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("v1.2.3")),
        "semver",
        id="TestSemver.test_a_leading_v_is_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("1.2")),
        "numeric_string",
        id="TestSemver.test_a_two_part_version_stays_numeric_string",
    ),
    pytest.param(
        lambda: detect(_repeat("10.14")),
        "numeric_string",
        id="TestSemver.test_a_two_part_version_stays_numeric_string",
    ),
    pytest.param(
        lambda: detect(_repeat("example.com")),
        "filename",
        id="TestSemver.test_a_hostname_still_reports_filename",
    ),
    pytest.param(
        lambda: detect(_repeat("api.internal.net")),
        "filename",
        id="TestSemver.test_a_hostname_still_reports_filename",
    ),
    pytest.param(
        lambda: detect(_repeat("archive.tar")),
        "filename",
        id="TestSemver.test_a_filename_still_reports_filename",
    ),
    pytest.param(
        lambda: detect(_repeat("archive.zip")),
        "filename",
        id="TestSemver.test_an_extension_that_is_also_a_tld_still_reports_filename",
    ),
    pytest.param(
        lambda: detect(_repeat("clip.mov")),
        "filename",
        id="TestSemver.test_an_extension_that_is_also_a_tld_still_reports_filename",
    ),
    pytest.param(
        lambda: detect(_repeat("1.2.3.4")),
        "ip",
        id="TestSemver.test_a_four_part_dotted_run_reports_ip_not_semver",
    ),
    pytest.param(
        lambda: detect(_repeat('{"url":"https://x/y","n":1}')),
        "json",
        id="TestPathDoesNotSubsumeDenserPatterns.test_compact_json_carrying_a_url_is_not_a_path",
    ),
    pytest.param(
        lambda: detect(_repeat("report/42")),
        "path",
        id="TestPathDoesNotSubsumeDenserPatterns.test_an_all_digit_final_segment_is_still_a_path",
    ),
    pytest.param(
        lambda: detect(["us", "ca", "de", "fr", "gb", "jp", "au", "nz"]),
        "country_code",
        id="TestClosedListsNeedMoreThanMembership.test_eight_codes_need_no_name",
    ),
    pytest.param(
        lambda: detect(["1640000000002"]),
        "numeric_string",
        id="TestChecksumPatternsNeedADistinctSample.test_a_single_luhn_valid_epoch_is_a_numeric_string",
    ),
    pytest.param(
        lambda: detect(["c3BlY2ltZW4tcGhvdG8tMjA0", "c3BlY2ltZW4tcGhvdG8tMjA1"]),
        "base64",
        id="TestOpaqueIdsAreNotBase64.test_unpadded_letters_and_digits_that_decode_to_text_are_base64",
    ),
    pytest.param(
        lambda: detect(["UTC", "Europe/London", "America/New_York"]),
        "timezone",
        id="TestAWithheldCountryCodeIsNotAZone.test_a_real_zone_column_is_unchanged",
    ),
]
_IS = [
    pytest.param(
        lambda: detect(_uuids(TOLERANCE_MIN_SAMPLES - 2) + ["unknown", "deleted"]),
        None,
        id="TestMatchThreshold.test_noise_beyond_tolerance_detects_nothing",
    ),
    pytest.param(
        lambda: detect(_repeat("C:\\Users\\jane\\file.txt")),
        None,
        id="TestShapeDetectors.test_windows_paths_are_not_matched",
    ),
    pytest.param(
        lambda: detect(_repeat("\\\\server\\share\\file.txt")),
        None,
        id="TestShapeDetectors.test_windows_paths_are_not_matched",
    ),
    pytest.param(
        lambda: detect(_emails(90) + [f"example{i}.com" for i in range(10)]),
        None,
        id="TestOverlapsInAMixedColumn.test_a_column_of_addresses_does_not_report_filename",
    ),
    pytest.param(
        lambda: detect(_media_types(90) + [f"var/log/app{i}" for i in range(10)]),
        None,
        id="TestOverlapsInAMixedColumn.test_a_column_of_media_types_does_not_report_path",
    ),
    pytest.param(
        lambda: detect(["the quick brown fox jumps over the lazy dog"] * 28 + ["x", "y"]),
        None,
        id="TestShapeThresholdBoundary.test_noise_above_the_tolerance_does_not",
    ),
    pytest.param(
        lambda: detect(["CA", "NY", "TX", "FL", "WA", "OR", "NV", "UT", "OH", "KY"] * 3),
        None,
        id="TestLocaleBoundPatterns.test_a_column_of_state_codes_does_not_reach_the_threshold",
    ),
    pytest.param(
        lambda: detect(_repeat("USA")),
        None,
        id="TestCurrencyCode.test_an_alpha3_country_code_is_not_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("DEU")),
        None,
        id="TestCurrencyCode.test_an_alpha3_country_code_is_not_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("SVK")),
        None,
        id="TestCurrencyCode.test_an_alpha3_country_code_is_not_detected",
    ),
    pytest.param(
        lambda: detect(["en", "sk", "de", "fr"] * 8),
        None,
        id="TestCurrencyCode.test_mixed_language_codes_report_nothing",
    ),
    pytest.param(
        lambda: detect(["+15551234567"] * 9 + ["5551234567"]),
        None,
        id="TestPhone.test_a_mix_of_formatted_and_bare_clears_neither_threshold",
    ),
    pytest.param(
        lambda: detect([f"100000000000{i}" for i in range(30)]),
        None,
        id="TestBarcodes.test_a_sequential_id_column_reports_no_pattern",
    ),
    pytest.param(
        lambda: detect(_repeat("1HGCM82633I004352")),
        None,
        id="TestVin.test_i_o_and_q_are_not_matched",
    ),
    pytest.param(
        lambda: detect(_repeat("1HGCM82633O004352")),
        None,
        id="TestVin.test_i_o_and_q_are_not_matched",
    ),
    pytest.param(
        lambda: detect(_repeat("1HGCM82633Q004352")),
        None,
        id="TestVin.test_i_o_and_q_are_not_matched",
    ),
    pytest.param(
        lambda: detect(["2024-01-15"] * 18 + ["2024-01-15T09:30:00Z"] * 12),
        None,
        id="TestIso8601DateAndDatetime.test_a_mixed_date_and_datetime_column_reaches_no_verdict",
    ),
    pytest.param(
        lambda: detect(_repeat("10.0.0.0/8")),
        None,
        id="TestIp.test_a_cidr_block_is_not_an_address",
    ),
    pytest.param(
        lambda: detect(_repeat("192.168.1.0/24")),
        None,
        id="TestIp.test_a_cidr_block_is_not_an_address",
    ),
    pytest.param(
        lambda: detect(_repeat("2001:db8::/32")),
        None,
        id="TestIp.test_a_cidr_block_is_not_an_address",
    ),
    pytest.param(
        lambda: detect(["quarterly-report", "new-user-onboarding", "eu-vat-rules"] * 7),
        None,
        id="TestSemver.test_slugs_report_no_pattern",
    ),
    pytest.param(
        lambda: detect(["ne", "se"]),
        None,
        id="TestClosedListsNeedMoreThanMembership.test_a_short_code_list_with_no_country_word_reports_nothing",
    ),
    pytest.param(
        lambda: detect(["id"]),
        None,
        id="TestClosedListsNeedMoreThanMembership.test_a_short_code_list_with_no_country_word_reports_nothing",
    ),
    pytest.param(
        lambda: detect(["MC"]),
        None,
        id="TestClosedListsNeedMoreThanMembership.test_a_short_code_list_with_no_country_word_reports_nothing",
    ),
    pytest.param(
        lambda: detect(["lot_K4m9Tq2WxR7n", "seedlot_Hx7Rb3NdQ2pZ"]),
        None,
        id="TestOpaqueIdsAreNotBase64.test_vendor_prefixed_ids_are_not_base64",
    ),
    pytest.param(
        lambda: detect(_uuids(11) + ["unknown"]),
        None,
        id="TestSmallSamples.test_one_stray_value_is_enough_to_withhold_a_verdict",
    ),
    pytest.param(
        lambda: detect([]),
        None,
        id="TestSmallSamples.test_an_empty_sample_yields_nothing",
    ),
    pytest.param(
        lambda: detect(["dGVzdA=="] * TOLERANCE_MIN_SAMPLES),
        None,
        id="TestPriorityOrder.test_base64_requires_the_length_floor",
    ),
    pytest.param(
        lambda: detect(_repeat("abcdefghijklmnop")),
        None,
        id="TestPriorityOrder.test_base64_requires_a_case_mixture",
    ),
    pytest.param(
        lambda: detect(_repeat("ABCDEFGHIJKLMNOP")),
        None,
        id="TestPriorityOrder.test_base64_requires_a_case_mixture",
    ),
    pytest.param(
        lambda: detect(_repeat("parcel-Handle-42XY")),
        None,
        id="TestPriorityOrder.test_base64_url_safe_requires_real_padding",
    ),
    pytest.param(
        lambda: detect([f"free text value {i}" for i in range(TOLERANCE_MIN_SAMPLES)]),
        None,
        id="TestPriorityOrder.test_no_pattern_reaches_threshold",
    ),
    pytest.param(
        lambda: detect(["active", "inactive", "archived"] * 10),
        None,
        id="TestProseIsTheFallthrough.test_short_labels_are_not_prose",
    ),
    pytest.param(
        lambda: detect(_repeat("alpha beta gamma delta epsilon")),
        None,
        id="TestProseIsTheFallthrough.test_five_tokens_without_a_function_word_are_not_prose",
    ),
    pytest.param(
        lambda: detect(_repeat("en-US")),
        None,
        id="TestCurrencyCode.test_a_bcp47_tag_is_not_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("+02:00")),
        None,
        id="TestTimezone.test_a_utc_offset_is_not_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("123-45-6789")),
        None,
        id="TestPhone.test_a_us_ssn_is_not_a_phone",
    ),
    pytest.param(
        lambda: detect(_repeat("************1111")),
        None,
        id="TestFinancialIdentifiers.test_a_masked_pan_is_not_a_card_number",
    ),
    pytest.param(
        lambda: detect(_repeat("GB82WEST12345698765431")),
        None,
        id="TestFinancialIdentifiers.test_an_iban_with_a_bad_check_digit_is_not_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("AAAAZZXX")),
        None,
        id="TestFinancialIdentifiers.test_a_bic_with_an_unrecognised_country_is_not_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("1HGCM82633A004353")),
        None,
        id="TestVin.test_a_vin_with_a_bad_check_digit_is_not_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("1HGCM82633A00435")),
        None,
        id="TestVin.test_a_short_all_uppercase_run_reports_no_pattern",
    ),
    pytest.param(
        lambda: detect(_repeat("FF57")),
        None,
        id="TestHex.test_a_short_run_below_the_floor_is_not_hex",
    ),
    pytest.param(
        lambda: detect(_repeat("00:1b-63:84:45:e6")),
        None,
        id="TestMacAddress.test_a_mixed_separator_run_is_not_a_mac_address",
    ),
    pytest.param(
        lambda: detect(_repeat("148.5,17.1")),
        None,
        id="TestLatlon.test_an_out_of_range_pair_is_not_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("51.5074 -0.1278")),
        None,
        id="TestLatlon.test_a_space_separated_pair_is_not_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("P")),
        None,
        id="TestIso8601Duration.test_a_bare_p_is_not_a_duration",
    ),
    pytest.param(
        lambda: detect(_repeat("09:30:00")),
        None,
        id="TestIso8601DateAndDatetime.test_a_time_only_value_is_not_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("2024-02-31")),
        None,
        id="TestIso8601DateAndDatetime.test_an_impossible_calendar_date_is_not_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("192.0.2.1:8080")),
        None,
        id="TestIp.test_a_host_and_port_is_not_an_address",
    ),
    pytest.param(
        lambda: detect(_repeat("1.2.3.4, 5.6.7.8")),
        None,
        id="TestIp.test_a_forwarded_for_chain_is_not_an_address",
    ),
    pytest.param(
        lambda: detect(_repeat("[2001:db8::1]")),
        None,
        id="TestIp.test_a_bracketed_form_is_not_an_address",
    ),
    pytest.param(
        lambda: detect(_repeat("fe80::1%eth0")),
        None,
        id="TestIp.test_a_zoned_form_is_not_an_address",
    ),
    pytest.param(
        lambda: detect(_repeat("010.1.1.1")),
        None,
        id="TestIp.test_a_leading_zero_octet_is_not_detected",
    ),
    pytest.param(
        lambda: detect(_repeat("01.2.3")),
        None,
        id="TestSemver.test_a_leading_zero_component_is_not_detected",
    ),
    pytest.param(
        lambda: detect(["%PDF- report"] * 20),
        None,
        id="TestBinaryContentKinds.test_a_string_spelling_of_a_signature_is_never_a_binary_kind",
    ),
    pytest.param(
        lambda: detect([b"\x00\x01\x02\x03"] * 20),
        None,
        id="TestBinaryContentKinds.test_bytes_matching_no_signature_report_no_pattern",
    ),
    pytest.param(
        lambda: detect(["mQ3vLx8RtZp2KwNe", "Gk7hTz2QwN9bVr4X"]),
        None,
        id="TestOpaqueIdsAreNotBase64.test_letters_and_digits_that_decode_to_noise_are_not_base64",
    ),
]


@pytest.mark.parametrize(("call", "expected"), _EQUALS)
def test_detect_reads_each_value_as_expected(call: Any, expected: Any) -> None:
    assert call() == expected


@pytest.mark.parametrize(("call", "expected"), _IS)
def test_detect_reads_each_value_as_a_flag(call: Any, expected: Any) -> None:
    assert call() is expected
