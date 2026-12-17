"""PII and secret redaction (SPEC §10)."""
import pytest

import answer
import graph
import ingest
import pii
from conftest import SAMPLE_DIR


def _verhoeff_complete(prefix11: str) -> str:
    """Append the Verhoeff check digit to 11 digits -> a checksum-valid 12-digit Aadhaar-like number."""
    for d in "0123456789":
        if pii.verhoeff_valid(prefix11 + d):
            return prefix11 + d
    raise AssertionError


AADHAAR = _verhoeff_complete("23456789012")
AADHAAR_SPACED = f"{AADHAAR[:4]} {AADHAAR[4:8]} {AADHAAR[8:]}"


@pytest.mark.parametrize("text, kind, leaked", [
    ("mail me at rakesh.k@example.com please", "EMAIL", "rakesh.k@example.com"),
    ("call +91 98765 43210 after 5", "PHONE", "98765 43210"),
    ("my number is 9876543210", "PHONE", "9876543210"),
    ("US office +1 415 555 0132", "PHONE", "415 555 0132"),
    ("card 4111 1111 1111 1111 was charged", "CREDIT_CARD", "4111 1111 1111 1111"),
    (f"aadhaar {AADHAAR_SPACED}", "AADHAAR", AADHAAR_SPACED),
    ("PAN is ABCPE1234F", "PAN", "ABCPE1234F"),
    ("SSN 123-45-6789", "SSN", "123-45-6789"),
    ("salary account number 123456789012 at HDFC", "BANK_ACCOUNT", "123456789012"),
    ("passport no: K1234567", "PASSPORT", "K1234567"),
    ("my password is Hunter2!x", "PASSWORD", "Hunter2!x"),
    ("vpn pwd=S3cr3t#2026", "PASSWORD", "S3cr3t#2026"),
    ("here is my key gsk_abcdefghijklmnopqrstuvwxyz123456", "API_KEY", "gsk_abcdefghijklmnopqrstuvwxyz123456"),
    ("aws AKIAIOSFODNN7EXAMPLE", "API_KEY", "AKIAIOSFODNN7EXAMPLE"),
    ("api_key: 9f8e7d6c5b4a39281706", "API_KEY", "9f8e7d6c5b4a39281706"),
    ("DATABASE_URL=postgres://admin:SuperSecret1@db.internal:5432/app", "CONNECTION_STRING", "SuperSecret1"),
    ("token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U", "JWT", "eyJhbGci"),
    ("-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END RSA PRIVATE KEY-----", "PRIVATE_KEY", "MIIEowIBAAKCAQEA"),
])
def test_detects_and_redacts(text, kind, leaked):
    result = pii.redact(text)
    assert kind in result.counts, result.counts
    assert f"[REDACTED_{kind}]" in result.text
    assert leaked not in result.text


@pytest.mark.parametrize("text", [
    "VPN error GP-1001 when connecting",
    "What is the L3 laptop limit of INR 100,000?",
    "Passwords must be at least 14 characters and rotate every 90 days",
    "I forgot my password, how do I reset it?",
    "Ticket #1234 was raised on 2026-12-16",
    "My laptop IP is 10.20.30.40 and the build is version 2.21.0",
    "Order 123456789012 shipped",                       # 12 digits but fails Verhoeff
    "The refund period is 30 days and notice is 60 days",
    "Requests are fulfilled within 5 working days",
    "asset tag 4111111111111112",                        # 16 digits, fails Luhn
])
def test_everyday_it_text_is_not_redacted(text):
    result = pii.redact(text)
    assert not result.found, result.counts
    assert result.text == text


def test_checksums():
    assert pii.luhn_valid("4111111111111111") and not pii.luhn_valid("4111111111111112")
    assert pii.verhoeff_valid(AADHAAR) and not pii.verhoeff_valid(AADHAAR[:-1] + str((int(AADHAAR[-1]) + 1) % 10))


def test_alerts_distinguish_secrets_from_personal_data():
    alerts = pii.user_alerts(pii.redact("password: abc123xyz and mail me at a@b.co"))
    assert len(alerts) == 2
    assert "never share passwords" in alerts[0] and "a password" in alerts[0]
    assert "an email address" in alerts[1]
    assert pii.user_alerts(pii.redact("how do I set up VPN?")) == []


def test_output_redaction_keeps_contact_details():
    text = "Email hr@company.com or call +91 98765 43210. Card 4111 1111 1111 1111. Key gsk_abcdefghijklmnopqrstuvwxyz123456"
    result = pii.redact(text, pii.OUTPUT_KINDS)
    assert "hr@company.com" in result.text and "98765 43210" in result.text
    assert "[REDACTED_CREDIT_CARD]" in result.text and "[REDACTED_API_KEY]" in result.text


# --------------------------------------------------------------------------- end to end

def test_chat_message_is_redacted_everywhere_and_user_alerted(sample_corpus, fake_llm, caplog):
    fake_llm.routes["laptop"] = {"intents": ["policy_question"]}
    with caplog.at_level("INFO"):
        r = graph.run_turn("p1", "alice", "My password is Hunter2!x and my phone is 9876543210, how do I request a new laptop?")
    assert len(r["alerts"]) == 2 and "change or revoke it now" in r["alerts"][0]
    assert r["message"].startswith("My password is [REDACTED_PASSWORD]") and "9876543210" not in r["message"]
    assert r["outcome"] == "answered"
    for prompt in fake_llm.prompts:                       # never sent to the LLM
        assert "Hunter2!x" not in prompt and "9876543210" not in prompt
        assert "[REDACTED_PASSWORD]" in prompt
    state = graph.get_graph().get_state(graph._config("p1")).values
    assert "Hunter2!x" not in str(state) and "9876543210" not in str(state)   # nor stored
    assert "Hunter2!x" not in caplog.text and '"event": "pii_redacted_input"' in caplog.text


def test_ticket_body_contains_only_redacted_text(sample_corpus, fake_llm):
    import tickets

    fake_llm.routes["meeting room"] = {"intents": ["policy_question"]}
    graph.run_turn("p2", "alice", "Book a meeting room, my email is alice@example.com")
    r = graph.resume_turn("p2", "alice", "yes")
    body = tickets.get_ticket(r["ticket_id"])["comments"][0]["body"]
    assert "alice@example.com" not in body and "[REDACTED_EMAIL]" in body
    assert r["alerts"] == []


def test_answer_is_redacted_on_the_way_out(sample_corpus, fake_llm, monkeypatch):
    fake_llm.routes["laptop"] = {"intents": ["policy_question"]}
    real = answer.generate

    def leaky(query, sources):
        result = real(query, sources)
        result.text += " Use card 4111 1111 1111 1111."
        return result

    monkeypatch.setattr(graph.answer_mod, "generate", leaky)
    r = graph.run_turn("p3", "alice", "How do I request a new laptop?")
    assert "4111" not in r["answer"] and "[REDACTED_CREDIT_CARD]" in r["answer"]


def test_clean_message_has_no_alerts(sample_corpus, fake_llm):
    fake_llm.routes["laptop"] = {"intents": ["policy_question"]}
    assert graph.run_turn("p4", "alice", "How do I request a new laptop?")["alerts"] == []


def test_document_upload_reports_pii(clean_db, source_dir):
    path = source_dir / "contacts.md"
    path.write_text("# Contacts\n\nHR: hr@company.com, +91 98765 43210.\n\nDB: postgres://app:Pa55word@db:5432/x")
    warnings = ingest.ingest_file(path).warnings
    assert len(warnings) == 1 and warnings[0].startswith("contains secrets/credentials")
    assert "email address x1" in warnings[0] and "phone number x1" in warnings[0]


def test_sample_documents_have_no_false_positives():
    for name in ("it_policy.md", "hr_policy.md"):
        assert not pii.redact((SAMPLE_DIR / name).read_text()).found, name
