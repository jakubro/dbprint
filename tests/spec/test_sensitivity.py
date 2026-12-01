"""Sensitivity detection: a recall-biased axis with the opposite error budget to looks_like."""

from __future__ import annotations

import importlib.resources
import json
from typing import Any, ClassVar, get_args

import pytest

from dbprint.spec.sensitivity import (
    _NAME_DISQUALIFIED_HEADS,
    _STRONG_NAME_TOKENS,
    _THING_NAME_TOKENS,
    _WEAK_NAME_TOKENS,
    Sensitivity,
    detect,
    names_credential,
    with_published_secrets,
)
from tests._secrets import ALNUM, FORMATS, jwt, pick


_PEOPLE = ["Ada Lovelace", "Grace Hopper", "Alan Turing", "Karen Sparck Jones"]
_COMPANIES = ["Acme Inc", "Globex Corporation", "Initech LLC", "Umbrella Group"]
_STREETS = ["221B Baker Street", "1600 Pennsylvania Avenue", "10 Downing Street"]


class TestEnumAgreement:
    """The Python `Literal` and the JSON Schema enum are hand-maintained twins."""

    def test_the_literal_and_the_schema_enum_carry_the_same_values(self) -> None:
        text = importlib.resources.files("dbprint.spec.v1").joinpath("statistics.schema.json")
        schema = json.loads(text.read_text())
        schema_values = set(schema["$defs"]["Sensitivity"]["enum"])

        assert set(get_args(Sensitivity)) == schema_values


class TestPostalAddress:
    @pytest.mark.parametrize("column", ["email_address", "ip_address", "mac_address"])
    def test_an_address_shaped_word_that_is_not_one_is_not_flagged(self, column: str) -> None:
        """The disqualifying head keeps the tail anchor off words that only end in `address`."""

        assert detect(column, _STREETS) != "postal_address"


class TestCredentialNames:
    """Framework secret columns end in `token` or `secret`, or spell `password` another way."""

    @pytest.mark.parametrize(
        "column",
        [
            "password_digest",
            "reset_password_token",
            "confirmation_token",
            "unlock_token",
            "remember_token",
            "api_token",
            "id_token",
            "bearer_token",
            "webhook_secret",
            "otp_secret",
            "oauth_token_secret",
            "passwd",
            "pwd",
            "password_salt",
            "aws_secret_access_key",
            "next_page_token",
            "rememberToken",
        ],
    )
    def test_the_name_alone_is_enough(self, column: str) -> None:
        assert detect(column, [pick(ALNUM, 20)]) == "credential"
        assert names_credential(column)

    def test_a_bare_weak_word_is_no_credential_name(self) -> None:
        assert not names_credential("token")
        assert not names_credential("secret")


class TestCredentialValues:
    """One sampled value in a recognised secret format flags the column, whatever its name."""

    @pytest.mark.parametrize("name", sorted(FORMATS))
    def test_a_neutral_name_holding_one_format(self, name: str) -> None:
        values = [FORMATS[name](), "pending", "n/a"]

        assert detect("payload", values) == "credential"


class TestDemographic:
    @pytest.mark.parametrize(
        "column",
        [
            "Ethnicity",
            "self_reported_race",
            "memberReligion",
            "SEXUAL_ORIENTATION",
            "declared-gender-identity",
        ],
    )
    def test_an_unambiguous_column_name_is_enough(self, column: str) -> None:
        assert detect(column, []) == "demographic"


class TestOnlineIdentifier:
    def test_an_internal_key_is_not_flagged(self) -> None:
        """The decisive exclusion: flagging these puts a rule over every foreign key."""

        for column in ("user_id", "customer_id", "account_id"):
            assert detect(column, ["1", "2"]) is None

    def test_a_session_token_is_not_flagged_here(self) -> None:
        """A session token is `credential` first; this rules out `online_identifier`, not None."""

        assert detect("session_token", []) != "online_identifier"


class TestShapeShares:
    """SPEC 4.4.4: a category's shapes reach it at half the draw, counted together."""

    ADDRESSES: ClassVar[list[str]] = [f"keeper{i}@seedbank.example" for i in range(10)]
    PHONES: ClassVar[list[str]] = [f"+44 7700 900{i:03d}" for i in range(10)]

    def test_nine_addresses_in_ten_are_contact(self) -> None:
        values = [*self.ADDRESSES[:9], "n/a"]

        assert detect("relay", values, assigned={"email": 9}) == "contact"

    def test_addresses_and_phones_add(self) -> None:
        values = [*self.ADDRESSES[:5], *self.PHONES[:5]]

        assert detect("relay", values, assigned={"email": 5, "phone": 5}) == "contact"

    @pytest.mark.parametrize(("addresses", "expected"), [(5, "contact"), (4, None)])
    def test_half_the_draw_is_the_bar(self, addresses: int, expected: str | None) -> None:
        values = [*self.ADDRESSES[:addresses], *["n/a"] * (10 - addresses)]

        assert detect("relay", values, assigned={"email": addresses}) == expected

    def test_a_value_that_is_no_string_holds_no_address(self) -> None:
        values = [address.encode() for address in self.ADDRESSES]

        assert detect("relay", values, assigned={}) is None


class TestWithPublishedSecrets:
    """The fold agrees with `detect` as if the published key had been drawn into the sample."""

    @pytest.mark.parametrize(
        ("name", "values"),
        [
            ("first_name", ["Ada Lovelace", "Grace Hopper"]),
            ("street_address", _STREETS),
            ("latitude", ["51.5"]),
            ("dob", ["1990-01-01"]),
            ("ssn", ["123-45-6789"]),
            ("iban", ["x"]),
            ("api_key", ["x"]),
            ("diagnosis", ["x"]),
            ("ethnicity", ["x"]),
            ("salary", ["x"]),
            ("email", ["x"]),
            ("ip_address", ["x"]),
            ("notes", ["x"]),
        ],
    )
    def test_a_published_key_follows_the_chain_detect_runs(
        self,
        name: str,
        values: list[str],
    ) -> None:
        key = FORMATS["sk_live"]()

        assert with_published_secrets(detect(name, values), [key]) == detect(name, [*values, key])

    def test_no_secret_leaves_the_verdict(self) -> None:
        assert with_published_secrets("contact", ["pending", 7, None]) == "contact"
        assert with_published_secrets(None, ["pending"]) is None

    def test_only_a_string_can_hold_a_secret(self) -> None:
        assert with_published_secrets(None, [12, None, b"x", [FORMATS["sk_live"]()]]) is None


class TestValueCorroborationBoundaries:
    def test_an_address_column_of_non_street_values_is_not_an_address(self) -> None:
        assert detect("street", ["n/a", "hello world"]) != "postal_address"
        assert detect("street", ["12 Main"]) == "postal_address"

    @pytest.mark.parametrize(
        ("value", "person"),
        [
            ("Ada King Lovelace", True),
            ("Ada Byron King Lovelace", False),
            ("Madonna", False),
            ("Acme Inc.", False),
        ],
    )
    def test_a_person_is_two_or_three_capitalized_tokens(self, value: str, person: bool) -> None:
        assert (detect("name", [value]) == "personal_name") is person


class TestTokenRuns:
    @pytest.mark.parametrize(
        "column",
        ["company_full_name", "site_display_name", "company_display_name"],
    )
    @pytest.mark.parametrize(
        "values",
        [
            ["Lakeside Botanical Society", "Granite Ridge Arboretum"],
            ["Ada Lovelace", "Alan Turing"],
        ],
        ids=["organisations", "people"],
    )
    def test_a_vetoed_thing_name_is_not_judged_again_by_the_name_it_ends_in(
        self,
        column: str,
        values: list[str],
    ) -> None:
        assert detect(column, values) is None


class TestAPersonAttachedToAThing:
    def test_no_organisation_word_vetoes_a_person_token(self) -> None:
        missed = [
            f"{head}_{token}"
            for head in sorted(_NAME_DISQUALIFIED_HEADS)
            for tokens, values in ((_STRONG_NAME_TOKENS, []), (_WEAK_NAME_TOKENS, _PEOPLE))
            for token in sorted(tokens - _THING_NAME_TOKENS)
            if detect(f"{head}_{token}", values) != "personal_name"
        ]

        assert missed == []


_ORGANISATIONS = [
    "Lakeside Botanical Society",
    "Granite Ridge Arboretum",
    "Northfield Seed Library",
]


_EQUALS = [
    pytest.param(
        lambda: detect("FirstName", ["X", "?", "--"]),
        "personal_name",
        id="TestPersonalName.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("billing_last_name", ["X", "?", "--"]),
        "personal_name",
        id="TestPersonalName.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("CUSTOMER_SURNAME", ["X", "?", "--"]),
        "personal_name",
        id="TestPersonalName.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("curator-full-name", ["X", "?", "--"]),
        "personal_name",
        id="TestPersonalName.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("legalGivenName", ["X", "?", "--"]),
        "personal_name",
        id="TestPersonalName.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("parcel_recipient", ["X", "?", "--"]),
        "personal_name",
        id="TestPersonalName.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("customer_first_name", ["Jane Doe", "John Smith", "Ada Lovelace"]),
        "personal_name",
        id="TestPersonalName.test_a_prefixed_or_suffixed_strong_token_is_still_unambiguous",
    ),
    pytest.param(
        lambda: detect("billing_first_name", ["J.", "A."]),
        "personal_name",
        id="TestPersonalName.test_a_prefixed_or_suffixed_strong_token_is_still_unambiguous",
    ),
    pytest.param(
        lambda: detect("user_last_name", ["Lovelace"]),
        "personal_name",
        id="TestPersonalName.test_a_prefixed_or_suffixed_strong_token_is_still_unambiguous",
    ),
    pytest.param(
        lambda: detect("Latitude", []),
        "geolocation",
        id="TestGeolocation.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("pickup_lat", []),
        "geolocation",
        id="TestGeolocation.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("dropoffLng", []),
        "geolocation",
        id="TestGeolocation.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("store-longitude", []),
        "geolocation",
        id="TestGeolocation.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("GPS", []),
        "geolocation",
        id="TestGeolocation.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("venue_geohash", []),
        "geolocation",
        id="TestGeolocation.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("DateOfBirth", []),
        "date_of_birth",
        id="TestDateOfBirth.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("member_dob", []),
        "date_of_birth",
        id="TestDateOfBirth.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("PATIENT_BIRTH_DATE", []),
        "date_of_birth",
        id="TestDateOfBirth.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("applicant-birthday", []),
        "date_of_birth",
        id="TestDateOfBirth.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("bornOn", []),
        "date_of_birth",
        id="TestDateOfBirth.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("SSN", ["X", "?", "--"]),
        "national_id",
        id="TestNationalId.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("employee_tax_id", ["X", "?", "--"]),
        "national_id",
        id="TestNationalId.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("holderPassportNumber", ["X", "?", "--"]),
        "national_id",
        id="TestNationalId.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("customer-nino", ["X", "?", "--"]),
        "national_id",
        id="TestNationalId.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("tax_id", ["X", "?", "--"]),
        "national_id",
        id="TestNationalId.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("DriversLicense", ["X", "?", "--"]),
        "national_id",
        id="TestNationalId.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("sin", ["123-45-6789"] * 10),
        "national_id",
        id="TestNationalId.test_ordinary_words_need_corroboration_too",
    ),
    pytest.param(
        lambda: detect("tin", ["123-45-6789"] * 10),
        "national_id",
        id="TestNationalId.test_ordinary_words_need_corroboration_too",
    ),
    pytest.param(
        lambda: detect("IBAN", []),
        "financial_account",
        id="TestFinancialAccount.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("payout_bank_account_number", []),
        "financial_account",
        id="TestFinancialAccount.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("cardNumber", []),
        "financial_account",
        id="TestFinancialAccount.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("billing-credit-card", []),
        "financial_account",
        id="TestFinancialAccount.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("stored_cvv", []),
        "financial_account",
        id="TestFinancialAccount.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("Password", []),
        "credential",
        id="TestCredential.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("user_password_hash", []),
        "credential",
        id="TestCredential.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("partnerApiKey", []),
        "credential",
        id="TestCredential.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("OAUTH_REFRESH_TOKEN", []),
        "credential",
        id="TestCredential.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("signing-private-key", []),
        "credential",
        id="TestCredential.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("appClientSecret", []),
        "credential",
        id="TestCredential.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("payload", [jwt(), "note one", "note two", "note three"]),
        "credential",
        id="TestCredentialValues.test_a_jwt_among_ordinary_values",
    ),
    pytest.param(
        lambda: detect(
            "field_notes",
            [f"rotated after the audit: {FORMATS['ghp']()} (old one revoked)"],
        ),
        "credential",
        id="TestCredentialValues.test_a_key_pasted_into_prose",
    ),
    pytest.param(
        lambda: detect("Diagnosis", []),
        "health",
        id="TestHealth.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("primary_diagnosis_code", []),
        "health",
        id="TestHealth.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("patientAllergies", []),
        "health",
        id="TestHealth.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("BLOOD_TYPE", []),
        "health",
        id="TestHealth.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("current-medication", []),
        "health",
        id="TestHealth.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("icd10Code", []),
        "health",
        id="TestHealth.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("Salary", []),
        "employment",
        id="TestEmployment.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("employee_annual_salary", []),
        "employment",
        id="TestEmployment.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("hourlyWage", []),
        "employment",
        id="TestEmployment.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("GROSS_PAY", []),
        "employment",
        id="TestEmployment.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("sales-commission", []),
        "employment",
        id="TestEmployment.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("quarterly_bonus", []),
        "employment",
        id="TestEmployment.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("msisdn", ["447700900123"]),
        "contact",
        id="TestContact.test_an_industry_name_carries_it",
    ),
    pytest.param(
        lambda: detect("cell", ["447700900123"]),
        "contact",
        id="TestContact.test_an_industry_name_carries_it",
    ),
    pytest.param(
        lambda: detect("tel", ["447700900123"]),
        "contact",
        id="TestContact.test_an_industry_name_carries_it",
    ),
    pytest.param(
        lambda: detect("IpAddress", []),
        "online_identifier",
        id="TestOnlineIdentifier.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("last_login_ip", []),
        "online_identifier",
        id="TestOnlineIdentifier.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("deviceId", []),
        "online_identifier",
        id="TestOnlineIdentifier.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("MAC_ADDRESS", []),
        "online_identifier",
        id="TestOnlineIdentifier.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("ga_cookie_id", []),
        "online_identifier",
        id="TestOnlineIdentifier.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect("web-visitor-id", []),
        "online_identifier",
        id="TestOnlineIdentifier.test_an_unambiguous_column_name_is_enough",
    ),
    pytest.param(
        lambda: detect(
            "relay",
            [f"keeper{i}@seedbank.example, steward{i}@seedbank.example" for i in range(10)],
            assigned={},
        ),
        "contact",
        id="TestShapeShares.test_an_address_inside_a_value_counts",
    ),
    pytest.param(
        lambda: detect("relay", [f"Seed Keeper <keeper{i}@x.org>" for i in range(10)], assigned={}),
        "contact",
        id="TestShapeShares.test_an_address_inside_a_value_counts",
    ),
    pytest.param(
        lambda: detect(
            "remote",
            [f"v{i}" for i in range(10)],
            assigned={"ip": 3, "mac_address": 2},
        ),
        "online_identifier",
        id="TestShapeShares.test_a_category_s_shapes",
    ),
    pytest.param(
        lambda: detect("ref", [f"v{i}" for i in range(10)], assigned={"iban": 3, "card_number": 2}),
        "financial_account",
        id="TestShapeShares.test_a_category_s_shapes",
    ),
    pytest.param(
        lambda: detect("spot", [f"v{i}" for i in range(10)], assigned={"latlon": 5}),
        "geolocation",
        id="TestShapeShares.test_a_category_s_shapes",
    ),
    pytest.param(
        lambda: detect("payload", [f"v{i}" for i in range(10)], assigned={"jwt": 6}),
        "credential",
        id="TestShapeShares.test_a_category_s_shapes",
    ),
    pytest.param(
        lambda: detect("token", [f"v{i}" for i in range(10)], assigned={"hex": 6}),
        "credential",
        id="TestShapeShares.test_a_category_s_shapes",
    ),
    pytest.param(
        lambda: detect("content_hash", [f"v{i}" for i in range(10)], assigned={"hex": 10}),
        None,
        id="TestShapeShares.test_a_category_s_shapes",
    ),
    pytest.param(
        lambda: detect("first_name", ["DE89370400440532013000"], assigned={"iban": 1}),
        "personal_name",
        id="TestDetectionChain.test_an_earlier_category_outranks_a_later_shape",
    ),
    pytest.param(
        lambda: detect("first_name", ["a@b.com"], assigned={"email": 1}),
        "personal_name",
        id="TestDetectionChain.test_an_earlier_category_outranks_a_later_shape",
    ),
    pytest.param(
        lambda: detect("street_address", ["12 Kew Road", "a@b.com"], assigned={"email": 1}),
        "postal_address",
        id="TestDetectionChain.test_an_earlier_category_outranks_a_later_shape",
    ),
    pytest.param(
        lambda: detect("latitude", ["a@b.com"], assigned={"email": 1}),
        "geolocation",
        id="TestDetectionChain.test_an_earlier_category_outranks_a_later_shape",
    ),
    pytest.param(
        lambda: detect("dob", ["a@b.com"], assigned={"email": 1}),
        "date_of_birth",
        id="TestDetectionChain.test_an_earlier_category_outranks_a_later_shape",
    ),
    pytest.param(
        lambda: detect("ssn", ["a@b.com"], assigned={"email": 1}),
        "national_id",
        id="TestDetectionChain.test_an_earlier_category_outranks_a_later_shape",
    ),
    pytest.param(
        lambda: detect("card_number", ["a.b.c"], assigned={"jwt": 1}),
        "financial_account",
        id="TestDetectionChain.test_an_earlier_category_outranks_a_later_shape",
    ),
    pytest.param(
        lambda: detect("api_key", ["a@b.com"], assigned={"email": 1}),
        "credential",
        id="TestDetectionChain.test_an_earlier_category_outranks_a_later_shape",
    ),
    pytest.param(
        lambda: detect("salary", ["a@b.com"], assigned={"email": 1}),
        "employment",
        id="TestDetectionChain.test_an_earlier_category_outranks_a_later_shape",
    ),
    pytest.param(
        lambda: detect("device_id", ["a@b.com"], assigned={"email": 1}),
        "contact",
        id="TestDetectionChain.test_an_earlier_category_outranks_a_later_shape",
    ),
    pytest.param(
        lambda: detect("customer_ssn", []),
        "national_id",
        id="TestTailAnchorReachesEveryTierButWeakCredentials.test_a_previously_unreachable_compound_now_reports_its_category",
    ),
    pytest.param(
        lambda: detect("primary_iban", []),
        "financial_account",
        id="TestTailAnchorReachesEveryTierButWeakCredentials.test_a_previously_unreachable_compound_now_reports_its_category",
    ),
    pytest.param(
        lambda: detect("admin_password", []),
        "credential",
        id="TestTailAnchorReachesEveryTierButWeakCredentials.test_a_previously_unreachable_compound_now_reports_its_category",
    ),
    pytest.param(
        lambda: detect("patient_diagnosis", []),
        "health",
        id="TestTailAnchorReachesEveryTierButWeakCredentials.test_a_previously_unreachable_compound_now_reports_its_category",
    ),
    pytest.param(
        lambda: detect("employee_ethnicity", []),
        "demographic",
        id="TestTailAnchorReachesEveryTierButWeakCredentials.test_a_previously_unreachable_compound_now_reports_its_category",
    ),
    pytest.param(
        lambda: detect("employee_salary", []),
        "employment",
        id="TestTailAnchorReachesEveryTierButWeakCredentials.test_a_previously_unreachable_compound_now_reports_its_category",
    ),
    pytest.param(
        lambda: detect("store_latitude", []),
        "geolocation",
        id="TestTailAnchorReachesEveryTierButWeakCredentials.test_a_previously_unreachable_compound_now_reports_its_category",
    ),
    pytest.param(
        lambda: detect("employee_date_of_birth", []),
        "date_of_birth",
        id="TestTailAnchorReachesEveryTierButWeakCredentials.test_a_previously_unreachable_compound_now_reports_its_category",
    ),
    pytest.param(
        lambda: detect("user_ip", []),
        "online_identifier",
        id="TestTailAnchorReachesEveryTierButWeakCredentials.test_a_previously_unreachable_compound_now_reports_its_category",
    ),
    pytest.param(
        lambda: detect("full_name", []),
        "personal_name",
        id="TestTokenRuns.test_an_unvetoed_thing_name_keeps_its_tier",
    ),
    pytest.param(
        lambda: detect("display_name", ["Ada Lovelace", "Alan Turing"]),
        "personal_name",
        id="TestTokenRuns.test_an_unvetoed_thing_name_keeps_its_tier",
    ),
    pytest.param(
        lambda: detect("curator_display_name", ["Ada Lovelace", "Alan Turing"]),
        "personal_name",
        id="TestTokenRuns.test_an_unvetoed_thing_name_keeps_its_tier",
    ),
    pytest.param(
        lambda: detect("project_owner", _PEOPLE),
        "personal_name",
        id="TestAPersonAttachedToAThing.test_a_person_word_under_an_organisation_word_is_flagged",
    ),
    pytest.param(
        lambda: detect("report_author", _PEOPLE),
        "personal_name",
        id="TestAPersonAttachedToAThing.test_a_person_word_under_an_organisation_word_is_flagged",
    ),
    pytest.param(
        lambda: detect("event_contact", _PEOPLE),
        "personal_name",
        id="TestAPersonAttachedToAThing.test_a_person_word_under_an_organisation_word_is_flagged",
    ),
    pytest.param(
        lambda: detect("campaign_recipient", _PEOPLE),
        "personal_name",
        id="TestAPersonAttachedToAThing.test_a_person_word_under_an_organisation_word_is_flagged",
    ),
    pytest.param(
        lambda: detect("account_contact_name", []),
        "personal_name",
        id="TestAPersonAttachedToAThing.test_a_strong_person_token_under_an_organisation_word_needs_no_sample",
    ),
    pytest.param(
        lambda: detect("vendor_first_name", []),
        "personal_name",
        id="TestAPersonAttachedToAThing.test_a_strong_person_token_under_an_organisation_word_needs_no_sample",
    ),
    pytest.param(
        lambda: detect("team_surname", []),
        "personal_name",
        id="TestAPersonAttachedToAThing.test_a_strong_person_token_under_an_organisation_word_needs_no_sample",
    ),
    pytest.param(
        lambda: detect("email", [], classification="text"),
        "contact",
        id="TestBooleansCarryNoCategory.test_a_real_contact_column_is_unchanged",
    ),
    pytest.param(
        lambda: detect("phone_number", [], classification="text"),
        "contact",
        id="TestBooleansCarryNoCategory.test_a_real_contact_column_is_unchanged",
    ),
    pytest.param(
        lambda: detect("display_name", _PEOPLE),
        "personal_name",
        id="TestOrganisationNames.test_a_real_name_column_is_unchanged",
    ),
    pytest.param(
        lambda: detect("applicant_name", _PEOPLE),
        "personal_name",
        id="TestOrganisationNames.test_a_real_name_column_is_unchanged",
    ),
    pytest.param(
        lambda: detect("curator_name", _PEOPLE),
        "personal_name",
        id="TestOrganisationNames.test_a_real_name_column_is_unchanged",
    ),
    pytest.param(
        lambda: detect("salary", []),
        "employment",
        id="TestCompanyMoneyIsNotEmployment.test_a_persons_pay_is_unchanged",
    ),
    pytest.param(
        lambda: detect("hourly_wage", []),
        "employment",
        id="TestCompanyMoneyIsNotEmployment.test_a_persons_pay_is_unchanged",
    ),
    pytest.param(
        lambda: detect("sales_rep_commission", []),
        "employment",
        id="TestCompanyMoneyIsNotEmployment.test_a_persons_pay_is_unchanged",
    ),
    pytest.param(
        lambda: detect("employee_bonus", []),
        "employment",
        id="TestCompanyMoneyIsNotEmployment.test_a_persons_pay_is_unchanged",
    ),
    pytest.param(
        lambda: detect("net_pay", []),
        "employment",
        id="TestCompanyMoneyIsNotEmployment.test_a_persons_pay_is_unchanged",
    ),
    pytest.param(
        lambda: detect("ssn", []),
        "national_id",
        id="TestCompanyIdentifiersAreNotNationalIds.test_a_persons_identifier_is_unchanged",
    ),
    pytest.param(
        lambda: detect("passport_number", []),
        "national_id",
        id="TestCompanyIdentifiersAreNotNationalIds.test_a_persons_identifier_is_unchanged",
    ),
    pytest.param(
        lambda: detect("national_insurance_number", []),
        "national_id",
        id="TestCompanyIdentifiersAreNotNationalIds.test_a_persons_identifier_is_unchanged",
    ),
    pytest.param(
        lambda: detect("employee_tax_id", []),
        "national_id",
        id="TestCompanyIdentifiersAreNotNationalIds.test_a_persons_identifier_is_unchanged",
    ),
    pytest.param(
        lambda: detect("firstName", []),
        "personal_name",
        id="TestPersonalName.test_camel_case_and_hyphens_normalize",
    ),
    pytest.param(
        lambda: detect("first-name", []),
        "personal_name",
        id="TestPersonalName.test_camel_case_and_hyphens_normalize",
    ),
    pytest.param(
        lambda: detect("name", _PEOPLE),
        "personal_name",
        id="TestPersonalName.test_an_ambiguous_column_of_people_is_flagged",
    ),
    pytest.param(
        lambda: detect("street_address", _STREETS),
        "postal_address",
        id="TestPostalAddress.test_a_street_column_is_flagged",
    ),
    pytest.param(
        lambda: detect("billing_address", []),
        "postal_address",
        id="TestPostalAddress.test_an_address_column_with_no_sample_is_still_flagged",
    ),
    pytest.param(
        lambda: detect("customer_address", _STREETS),
        "postal_address",
        id="TestPostalAddress.test_a_prefixed_address_token_is_flagged",
    ),
    pytest.param(
        lambda: detect("payload", ["51.5074,-0.1278"], assigned={"latlon": 1}),
        "geolocation",
        id="TestGeolocation.test_a_latlon_shaped_value_carries_it_whatever_the_name_is",
    ),
    pytest.param(
        lambda: detect("dateOfBirth", []),
        "date_of_birth",
        id="TestDateOfBirth.test_camel_case_and_hyphens_normalize",
    ),
    pytest.param(
        lambda: detect("date-of-birth", []),
        "date_of_birth",
        id="TestDateOfBirth.test_camel_case_and_hyphens_normalize",
    ),
    pytest.param(
        lambda: detect("ssn", ["123-45-6789"]),
        "national_id",
        id="TestNationalId.test_a_dashed_ssn_is_flagged_by_name_alone",
    ),
    pytest.param(
        lambda: detect("ssn", ["123456789"]),
        "national_id",
        id="TestNationalId.test_a_bare_ssn_is_flagged_by_name_alone",
    ),
    pytest.param(
        lambda: detect("id_number", ["123-45-6789"] * 10),
        "national_id",
        id="TestNationalId.test_a_corroborated_id_number_is_flagged",
    ),
    pytest.param(
        lambda: detect("ref", ["DE89370400440532013000"], assigned={"iban": 1}),
        "financial_account",
        id="TestFinancialAccount.test_an_iban_shaped_value_carries_it_whatever_the_name_is",
    ),
    pytest.param(
        lambda: detect("ref", ["4111111111111111"], assigned={"card_number": 1}),
        "financial_account",
        id="TestFinancialAccount.test_a_pan_shaped_value_carries_it_whatever_the_name_is",
    ),
    pytest.param(
        lambda: detect("card_number", []),
        "financial_account",
        id="TestFinancialAccount.test_a_numeric_card_column_is_flagged_by_name_alone",
    ),
    pytest.param(
        lambda: detect("account_number", ["DE89370400440532013000"], assigned={"iban": 1}),
        "financial_account",
        id="TestFinancialAccount.test_a_corroborated_account_number_is_flagged",
    ),
    pytest.param(
        lambda: detect("payload", ["a.b.c"], assigned={"jwt": 1}),
        "credential",
        id="TestCredential.test_the_jwt_shape_carries_it_whatever_the_name_is",
    ),
    pytest.param(
        lambda: detect("token", ["a.b.c"], assigned={"jwt": 1}),
        "credential",
        id="TestCredential.test_a_weak_name_corroborated_by_jwt_is_flagged",
    ),
    pytest.param(
        lambda: detect("key", ["9f86d081884c7d65"], assigned={"hex": 1}),
        "credential",
        id="TestCredential.test_a_weak_name_corroborated_by_hex_is_flagged",
    ),
    pytest.param(
        lambda: detect("payload", [f"Authorization: Bearer {jwt()}"]),
        "credential",
        id="TestCredentialValues.test_a_jwt_inside_an_authorization_header",
    ),
    pytest.param(
        lambda: detect("full_name", ["Ada Lovelace", FORMATS["sk_live"]()]),
        "personal_name",
        id="TestCredentialValues.test_an_earlier_category_keeps_its_column",
    ),
    pytest.param(
        lambda: detect("email", [FORMATS["bcrypt"]()]),
        "credential",
        id="TestCredentialValues.test_a_later_category_loses_its_column",
    ),
    pytest.param(
        lambda: detect("diagnosis_notes", ["patient reports mild symptoms"], assigned={"prose": 1}),
        "health",
        id="TestHealth.test_a_prose_notes_column_still_carries_it",
    ),
    pytest.param(
        lambda: detect("blood_type", []),
        "health",
        id="TestDemographic.test_a_health_only_rule_leaves_demographic_columns_reachable",
    ),
    pytest.param(
        lambda: detect("ethnicity", []),
        "demographic",
        id="TestDemographic.test_a_health_only_rule_leaves_demographic_columns_reachable",
    ),
    pytest.param(
        lambda: detect("annual_salary", ["50000", "62500"]),
        "employment",
        id="TestEmployment.test_a_text_typed_salary_column_is_still_flagged",
    ),
    pytest.param(
        lambda: detect("primary", ["a@b.com"], assigned={"email": 1}),
        "contact",
        id="TestContact.test_the_email_shape_carries_it",
    ),
    pytest.param(
        lambda: detect("contact_field", ["+1 (555) 123-4567"], assigned={"phone": 1}),
        "contact",
        id="TestContact.test_the_phone_shape_carries_it",
    ),
    pytest.param(
        lambda: detect("phone_number", ["555 0100"]),
        "contact",
        id="TestContact.test_a_contact_column_name_carries_it",
    ),
    pytest.param(
        lambda: detect("work_phone", ["5551234567"]),
        "contact",
        id="TestContact.test_a_prefixed_contact_token_with_no_shape_to_fall_back_on_is_flagged",
    ),
    pytest.param(
        lambda: detect("card_number", ["a@b.com"], assigned={"email": 1}),
        "financial_account",
        id="TestContact.test_financial_account_outranks_a_contact_shape",
    ),
    pytest.param(
        lambda: detect("remote", ["203.0.113.42"], assigned={"ip": 1}),
        "online_identifier",
        id="TestOnlineIdentifier.test_the_ip_shape_carries_it_whatever_the_name_is",
    ),
    pytest.param(
        lambda: detect("hw_addr", ["02:00:00:00:00:01"], assigned={"mac_address": 1}),
        "online_identifier",
        id="TestOnlineIdentifier.test_the_mac_address_shape_carries_it_whatever_the_name_is",
    ),
    pytest.param(
        lambda: detect("name", [5, "  ", None, "Ada Lovelace"]),
        "personal_name",
        id="TestValueCorroborationBoundaries.test_a_non_string_or_blank_value_corroborates_nothing",
    ),
    pytest.param(
        lambda: detect("name", ["Ada Lovelace", "acme"]),
        "personal_name",
        id="TestValueCorroborationBoundaries.test_half_the_sample_is_enough",
    ),
    pytest.param(
        lambda: detect("street", ["12 Main St", "n/a"]),
        "postal_address",
        id="TestValueCorroborationBoundaries.test_half_the_sample_is_enough",
    ),
    pytest.param(
        lambda: detect("tin", ["123-45-6789", "x"]),
        "national_id",
        id="TestValueCorroborationBoundaries.test_half_the_sample_is_enough",
    ),
    pytest.param(
        lambda: detect("__first_name__", []),
        "personal_name",
        id="TestTokenRuns.test_separators_at_either_end_are_dropped",
    ),
    pytest.param(
        lambda: detect("brand_x_name", ["Ada Lovelace", "Alan Turing"]),
        "personal_name",
        id="TestTokenRuns.test_only_the_token_before_the_run_can_disqualify",
    ),
    pytest.param(
        lambda: detect("project_owner", ["Lakeside Botanical Society"]),
        "personal_name",
        id="TestAPersonAttachedToAThing.test_organisation_values_under_a_person_word_are_flagged_for_recall",
    ),
    pytest.param(
        lambda: detect("opted_in_email", [], classification="text"),
        "contact",
        id="TestBooleansCarryNoCategory.test_the_same_name_on_a_text_column_still_reads_its_tail",
    ),
    pytest.param(
        lambda: detect("name", _PEOPLE, table="curators"),
        "personal_name",
        id="TestOrganisationNames.test_a_bare_name_in_a_table_of_people_still_corroborates",
    ),
    pytest.param(
        lambda: detect("first_name", ["?"], table="sites"),
        "personal_name",
        id="TestOrganisationNames.test_a_strong_name_token_needs_no_values",
    ),
]
_IS = [
    pytest.param(
        lambda: detect("company_name", _PEOPLE),
        None,
        id="TestPersonalName.test_a_disqualified_head_is_not_flagged_even_with_people_shaped_values",
    ),
    pytest.param(
        lambda: detect("product_name", _PEOPLE),
        None,
        id="TestPersonalName.test_a_disqualified_head_is_not_flagged_even_with_people_shaped_values",
    ),
    pytest.param(
        lambda: detect("username", _PEOPLE),
        None,
        id="TestPersonalName.test_the_three_names_the_tail_anchor_exists_to_refuse_stay_unmatched",
    ),
    pytest.param(
        lambda: detect("filename", _PEOPLE),
        None,
        id="TestPersonalName.test_the_three_names_the_tail_anchor_exists_to_refuse_stay_unmatched",
    ),
    pytest.param(
        lambda: detect("hostname", _PEOPLE),
        None,
        id="TestPersonalName.test_the_three_names_the_tail_anchor_exists_to_refuse_stay_unmatched",
    ),
    pytest.param(
        lambda: detect("id_number", [str(i) for i in range(1, 100000)][:50]),
        None,
        id="TestNationalId.test_an_internal_id_number_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("sin", ["not-an-ssn"] * 10),
        None,
        id="TestNationalId.test_ordinary_words_need_corroboration_too",
    ),
    pytest.param(
        lambda: detect("tin", ["not-an-ssn"] * 10),
        None,
        id="TestNationalId.test_ordinary_words_need_corroboration_too",
    ),
    pytest.param(
        lambda: detect("id_number", [f"{'000'}-45-6789"] * 10),
        None,
        id="TestNationalId.test_an_ssn_shaped_invalid_area_does_not_corroborate",
    ),
    pytest.param(
        lambda: detect("id_number", [f"{'666'}-45-6789"] * 10),
        None,
        id="TestNationalId.test_an_ssn_shaped_invalid_area_does_not_corroborate",
    ),
    pytest.param(
        lambda: detect("id_number", [f"{'900'}-45-6789"] * 10),
        None,
        id="TestNationalId.test_an_ssn_shaped_invalid_area_does_not_corroborate",
    ),
    pytest.param(
        lambda: detect("id_number", [f"{'999'}-45-6789"] * 10),
        None,
        id="TestNationalId.test_an_ssn_shaped_invalid_area_does_not_corroborate",
    ),
    pytest.param(
        lambda: detect("bic", ["SEEDGB2L"], assigned={"bic": 1}),
        None,
        id="TestFinancialAccount.test_institution_identifiers_are_refused",
    ),
    pytest.param(
        lambda: detect("swift_code", ["SEEDGB2L"], assigned={"bic": 1}),
        None,
        id="TestFinancialAccount.test_institution_identifiers_are_refused",
    ),
    pytest.param(
        lambda: detect("sort_code", ["SEEDGB2L"], assigned={"bic": 1}),
        None,
        id="TestFinancialAccount.test_institution_identifiers_are_refused",
    ),
    pytest.param(
        lambda: detect("routing_number", ["SEEDGB2L"], assigned={"bic": 1}),
        None,
        id="TestFinancialAccount.test_institution_identifiers_are_refused",
    ),
    pytest.param(
        lambda: detect("token_type", ["bearer"], assigned={}),
        None,
        id="TestCredentialNames.test_an_ordinary_name_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("secret_question", ["first pet"], assigned={}),
        None,
        id="TestCredentialNames.test_an_ordinary_name_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("token", ["alpha", "beta"], assigned={}),
        None,
        id="TestCredentialNames.test_an_ordinary_name_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("secret", ["north", "south"], assigned={}),
        None,
        id="TestCredentialNames.test_an_ordinary_name_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("content_hash", ["9f86d081884c7d65"], assigned={"hex": 1}),
        None,
        id="TestCredentialNames.test_an_ordinary_name_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("cache_key", ["9f86d081884c7d65"], assigned={"hex": 1}),
        None,
        id="TestCredentialNames.test_an_ordinary_name_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("condition", ["A", "B"]),
        None,
        id="TestHealth.test_an_ordinary_operational_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("treatment", ["A", "B"]),
        None,
        id="TestHealth.test_an_ordinary_operational_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("procedure", ["A", "B"]),
        None,
        id="TestHealth.test_an_ordinary_operational_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("status", ["A", "B"]),
        None,
        id="TestHealth.test_an_ordinary_operational_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("gender", ["a", "b"]),
        None,
        id="TestDemographic.test_a_common_breakdown_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("sex", ["a", "b"]),
        None,
        id="TestDemographic.test_a_common_breakdown_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("nationality", ["a", "b"]),
        None,
        id="TestDemographic.test_a_common_breakdown_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("country", ["a", "b"]),
        None,
        id="TestDemographic.test_a_common_breakdown_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("language", ["a", "b"]),
        None,
        id="TestDemographic.test_a_common_breakdown_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("performance_rating", ["a", "b"]),
        None,
        id="TestEmployment.test_an_adjacent_hr_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("termination_reason", ["a", "b"]),
        None,
        id="TestEmployment.test_an_adjacent_hr_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("manager_notes", ["a", "b"]),
        None,
        id="TestEmployment.test_an_adjacent_hr_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("job_title", ["a", "b"]),
        None,
        id="TestEmployment.test_an_adjacent_hr_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("department", ["a", "b"]),
        None,
        id="TestEmployment.test_an_adjacent_hr_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("total", ["99.99"]),
        None,
        id="TestEmployment.test_ordinary_money_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("amount", ["99.99"]),
        None,
        id="TestEmployment.test_ordinary_money_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("price", ["99.99"]),
        None,
        id="TestEmployment.test_ordinary_money_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("cell_count", ["4211"]),
        None,
        id="TestContact.test_a_contact_token_as_a_leading_rather_than_trailing_run_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("mobile_app_version", ["4211"]),
        None,
        id="TestContact.test_a_contact_token_as_a_leading_rather_than_trailing_run_is_not_flagged",
    ),
    pytest.param(
        lambda: detect(
            "field_notes",
            [*[f"sent to keeper{i}@seedbank.example" for i in range(3)], *["dried"] * 7],
            assigned={},
        ),
        None,
        id="TestShapeShares.test_prose_mentioning_an_address_now_and_then_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("total_amount", ["1", "2", "3"]),
        None,
        id="TestNothingDetected.test_an_ordinary_column_reports_nothing",
    ),
    pytest.param(
        lambda: detect("created_at", ["1", "2", "3"]),
        None,
        id="TestNothingDetected.test_an_ordinary_column_reports_nothing",
    ),
    pytest.param(
        lambda: detect("status", ["1", "2", "3"]),
        None,
        id="TestNothingDetected.test_an_ordinary_column_reports_nothing",
    ),
    pytest.param(
        lambda: detect("row_count", ["1", "2", "3"]),
        None,
        id="TestNothingDetected.test_an_ordinary_column_reports_nothing",
    ),
    pytest.param(
        lambda: detect("id", ["1", "2", "3"]),
        None,
        id="TestNothingDetected.test_an_ordinary_column_reports_nothing",
    ),
    pytest.param(
        lambda: detect("user_id", ["1", "2", "3"]),
        None,
        id="TestNothingDetected.test_an_ordinary_column_reports_nothing",
    ),
    pytest.param(
        lambda: detect("order_id", ["1", "2", "3"]),
        None,
        id="TestNothingDetected.test_an_ordinary_column_reports_nothing",
    ),
    pytest.param(
        lambda: detect("display_name", ["Acme Inc."]),
        None,
        id="TestTokenRuns.test_an_unvetoed_thing_name_keeps_its_tier",
    ),
    pytest.param(
        lambda: detect("supplier_name", ["Lakeside Botanical Society", "Acme Inc"]),
        None,
        id="TestAPersonAttachedToAThing.test_the_thing_s_own_name_stays_vetoed",
    ),
    pytest.param(
        lambda: detect("site_name", ["North Field", "Glasshouse 2"]),
        None,
        id="TestAPersonAttachedToAThing.test_the_thing_s_own_name_stays_vetoed",
    ),
    pytest.param(
        lambda: detect("status_name", ["Active", "Retired"]),
        None,
        id="TestAPersonAttachedToAThing.test_the_thing_s_own_name_stays_vetoed",
    ),
    pytest.param(
        lambda: detect("company_full_name", ["Acme Ltd", "Initech Llc"]),
        None,
        id="TestAPersonAttachedToAThing.test_the_thing_s_own_name_stays_vetoed",
    ),
    pytest.param(
        lambda: detect("opted_in_email", ["true", "false"], classification="boolean"),
        None,
        id="TestBooleansCarryNoCategory.test_a_boolean_named_for_what_it_toggles_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("prefers_phone", ["true", "false"], classification="boolean"),
        None,
        id="TestBooleansCarryNoCategory.test_a_boolean_named_for_what_it_toggles_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("wants_postal_address", ["true", "false"], classification="boolean"),
        None,
        id="TestBooleansCarryNoCategory.test_a_boolean_named_for_what_it_toggles_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("enforce_strong_password", ["true", "false"], classification="boolean"),
        None,
        id="TestBooleansCarryNoCategory.test_a_boolean_named_for_what_it_toggles_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("branch_name", _ORGANISATIONS),
        None,
        id="TestOrganisationNames.test_a_head_naming_an_organisation_place_or_label_vetoes",
    ),
    pytest.param(
        lambda: detect("vendor_name", _ORGANISATIONS),
        None,
        id="TestOrganisationNames.test_a_head_naming_an_organisation_place_or_label_vetoes",
    ),
    pytest.param(
        lambda: detect("supplier_name", _ORGANISATIONS),
        None,
        id="TestOrganisationNames.test_a_head_naming_an_organisation_place_or_label_vetoes",
    ),
    pytest.param(
        lambda: detect("region_name", _ORGANISATIONS),
        None,
        id="TestOrganisationNames.test_a_head_naming_an_organisation_place_or_label_vetoes",
    ),
    pytest.param(
        lambda: detect("status_name", _ORGANISATIONS),
        None,
        id="TestOrganisationNames.test_a_head_naming_an_organisation_place_or_label_vetoes",
    ),
    pytest.param(
        lambda: detect("site_name", _ORGANISATIONS),
        None,
        id="TestOrganisationNames.test_a_head_naming_an_organisation_place_or_label_vetoes",
    ),
    pytest.param(
        lambda: detect("name", _ORGANISATIONS, table="sites"),
        None,
        id="TestOrganisationNames.test_a_bare_name_in_a_table_of_non_persons_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("name", _ORGANISATIONS, table="stores"),
        None,
        id="TestOrganisationNames.test_a_bare_name_in_a_table_of_non_persons_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("name", _ORGANISATIONS, table="accounts"),
        None,
        id="TestOrganisationNames.test_a_bare_name_in_a_table_of_non_persons_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("name", _ORGANISATIONS, table="suppliers"),
        None,
        id="TestOrganisationNames.test_a_bare_name_in_a_table_of_non_persons_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("name", _ORGANISATIONS, table="companies"),
        None,
        id="TestOrganisationNames.test_a_bare_name_in_a_table_of_non_persons_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("affiliate_commission", []),
        None,
        id="TestCompanyMoneyIsNotEmployment.test_money_that_is_not_a_persons_pay_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("agency_commission", []),
        None,
        id="TestCompanyMoneyIsNotEmployment.test_money_that_is_not_a_persons_pay_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("vendor_compensation", []),
        None,
        id="TestCompanyMoneyIsNotEmployment.test_money_that_is_not_a_persons_pay_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("refund_compensation", []),
        None,
        id="TestCompanyMoneyIsNotEmployment.test_money_that_is_not_a_persons_pay_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("preferred_way_to_pay", []),
        None,
        id="TestCompanyMoneyIsNotEmployment.test_money_that_is_not_a_persons_pay_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("supplier_vat_number", []),
        None,
        id="TestCompanyIdentifiersAreNotNationalIds.test_a_tax_id_held_by_an_organisation_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("merchant_tax_id", []),
        None,
        id="TestCompanyIdentifiersAreNotNationalIds.test_a_tax_id_held_by_an_organisation_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("vendor_vat_number", []),
        None,
        id="TestCompanyIdentifiersAreNotNationalIds.test_a_tax_id_held_by_an_organisation_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("business_tax_id", []),
        None,
        id="TestCompanyIdentifiersAreNotNationalIds.test_a_tax_id_held_by_an_organisation_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("name", _COMPANIES),
        None,
        id="TestPersonalName.test_an_ambiguous_column_of_companies_is_not",
    ),
    pytest.param(
        lambda: detect("widget_count", _PEOPLE),
        None,
        id="TestPersonalName.test_an_unrelated_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("cohort_name", ["prod-eu-1", "prod-us-2"]),
        None,
        id="TestPersonalName.test_an_unlisted_head_still_reaches_value_corroboration",
    ),
    pytest.param(
        lambda: detect("firstname", _PEOPLE),
        None,
        id="TestPersonalName.test_a_glued_token_is_not_decomposed",
    ),
    pytest.param(
        lambda: detect("address_line_1", _STREETS),
        None,
        id="TestPostalAddress.test_a_head_anchored_qualifier_is_a_stated_gap",
    ),
    pytest.param(
        lambda: detect("city", ["London", "Vienna"]),
        None,
        id="TestGeolocation.test_a_city_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("postcode", ["811 01"]),
        None,
        id="TestGeolocation.test_a_postcode_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("total", ["55000"]),
        None,
        id="TestGeolocation.test_an_ordinary_numeric_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("age", ["34", "51", "22"]),
        None,
        id="TestDateOfBirth.test_an_age_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("created_at", []),
        None,
        id="TestDateOfBirth.test_an_event_timestamp_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("updated_at", []),
        None,
        id="TestDateOfBirth.test_an_event_timestamp_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("id_number", ["123-00-6789"] * 10),
        None,
        id="TestNationalId.test_an_ssn_shaped_invalid_group_does_not_corroborate",
    ),
    pytest.param(
        lambda: detect("id_number", ["123-45-0000"] * 10),
        None,
        id="TestNationalId.test_an_ssn_shaped_invalid_serial_does_not_corroborate",
    ),
    pytest.param(
        lambda: detect("zip4", ["94103-1234"]),
        None,
        id="TestNationalId.test_a_zip4_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("account_number", ["ACCT-100042"]),
        None,
        id="TestFinancialAccount.test_an_internal_account_number_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("account_number", []),
        None,
        id="TestFinancialAccount.test_a_numeric_account_number_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("card_last4", ["1111"]),
        None,
        id="TestFinancialAccount.test_a_tokenised_card_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("key", ["theme", "locale", "timezone"]),
        None,
        id="TestCredential.test_a_settings_table_key_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("checksum", ["9f86d081884c7d65"], assigned={"hex": 1}),
        None,
        id="TestCredential.test_a_checksum_column_is_not_flagged_by_hex_alone",
    ),
    pytest.param(
        lambda: detect("is_secret", [], classification="boolean"),
        None,
        id="TestCredentialNames.test_a_boolean_named_for_a_secret_carries_nothing",
    ),
    pytest.param(
        lambda: detect("payload", [jwt({"kid": "seedbank"})]),
        None,
        id="TestCredentialValues.test_a_dotted_token_without_alg_is_no_secret",
    ),
    pytest.param(
        lambda: detect("number", ["5551234567"]),
        None,
        id="TestContact.test_a_bare_number_column_is_not_flagged_by_name_alone",
    ),
    pytest.param(
        lambda: detect("number", ["1000042"]),
        None,
        id="TestContact.test_an_order_number_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("id", ["a" * 20], assigned={"uuid": 1}),
        None,
        id="TestOnlineIdentifier.test_a_uuid_column_is_not_flagged_by_shape",
    ),
    pytest.param(
        lambda: detect("username", ["jane.doe"]),
        None,
        id="TestOnlineIdentifier.test_a_username_column_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("remote", [], assigned={"ip": 3}),
        None,
        id="TestShapeShares.test_an_empty_draw_carries_no_shape",
    ),
    pytest.param(
        lambda: detect("name", ["Ada Lovelace", "acme", "x1"]),
        None,
        id="TestValueCorroborationBoundaries.test_a_third_of_the_sample_is_not",
    ),
    pytest.param(
        lambda: detect("name", []),
        None,
        id="TestValueCorroborationBoundaries.test_an_ambiguous_name_with_no_sample_is_not_flagged",
    ),
    pytest.param(
        lambda: detect("name", ["Lakeside Botanical Society"], table="sites"),
        None,
        id="TestAPersonAttachedToAThing.test_a_bare_name_in_a_table_of_non_persons_stays_unflagged",
    ),
    pytest.param(
        lambda: detect("table_owner", ["etl_admin", "reporting_ro"]),
        None,
        id="TestAPersonAttachedToAThing.test_machine_values_under_a_person_word_do_not_corroborate",
    ),
]


@pytest.mark.parametrize(("call", "expected"), _EQUALS)
def test_detect_reads_each_value_as_expected(call: Any, expected: Any) -> None:
    assert call() == expected


@pytest.mark.parametrize(("call", "expected"), _IS)
def test_detect_reads_each_value_as_a_flag(call: Any, expected: Any) -> None:
    assert call() is expected
