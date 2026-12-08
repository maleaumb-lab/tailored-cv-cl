"""Job Spotter: splitting a pasted block into offers, guessing the fields, reading files.
Every offer, person and company here is invented."""
from __future__ import annotations

import io

import pytest

from tailored import spotter_text
from tailored.job_ads import JobAdError
from test_job_ads import _pdf_with_text

EN_OFFER = """Job title: Field Service Engineer (m/f/d)
Company: Nordvik Pumps
Location: Rotterdam, Netherlands
Contract type: Permanent contract
Start date: March 2027

Nordvik Pumps is a family-owned maker of industrial pumps. You will install and service our
pumps for customers across the region, with a team of twelve engineers. We offer training and
a company car. Fluent English is required; Dutch is a plus.
"""

FR_OFFER = """Poste : Chargée de communication (H/F)
Entreprise : Maison Elbaz
Lieu : Bordeaux, France
Type de contrat : CDD
Date de début : septembre 2027

Maison Elbaz est une maison de négoce familiale. Vous serez en charge de la communication
interne et externe, avec une équipe de cinq personnes. Nous recherchons une personne
organisée et curieuse, avec une première expérience en agence.
"""

EN_FREE = """Logistics Coordinator

Calvane Freight is hiring a Logistics Coordinator to join our planning team. The position is
based in Antwerp. This is a full-time role starting in January 2027. You will plan transport
for our customers and work with the warehouse team every day.
"""

FR_FREE = """Responsable des achats

Rejoignez Brivel Matériaux, distributeur de matériaux de construction. Poste basé à Nantes,
en CDI, à partir de février 2027. Vous piloterez les achats et les relations avec nos
fournisseurs, en lien avec la direction commerciale et les équipes des agences.
"""

ALERT = """Your job alert: 3 new jobs for "analyst"

Here are the latest jobs that match your alert.

Data Analyst
Alder & Finch
Lyon, France
View job: https://jobs.example.com/view/1001

Junior Data Analyst (H/F)
Tessaly Labs
Geneva, Switzerland
View job: https://jobs.example.com/view/1002

Analyste données
Brivel Matériaux
Nantes (44)
Voir l'offre https://jobs.example.com/view/1003

You receive this email because you created an alert. Unsubscribe at any time.
"""


# ---------- splitting ----------


def test_one_offer_stays_one():
    assert spotter_text.split_offers(EN_OFFER) == [EN_OFFER.strip()]
    assert spotter_text.split_offers(FR_FREE) == [FR_FREE.strip()]


def test_empty_text_has_no_offer():
    assert spotter_text.split_offers("   \n\n ") == []


def test_separator_lines_split_offers():
    text = EN_OFFER + "\n-----\n" + FR_OFFER + "\n* * *\n" + EN_FREE + "\n=====\nok\n"
    pieces = spotter_text.split_offers(text)
    assert len(pieces) == 3  # "ok" is too short to be an offer
    assert pieces[0].startswith("Job title: Field Service Engineer")
    assert pieces[1].startswith("Poste : Chargée de communication")
    assert pieces[2].startswith("Logistics Coordinator")


def test_a_repeated_title_label_splits_offers():
    text = "Two offers copied from a results page\n\n" + EN_OFFER + "\n" + FR_OFFER
    pieces = spotter_text.split_offers(text)
    assert len(pieces) == 2
    assert pieces[0].startswith("Job title:")
    assert pieces[1].startswith("Poste :")


def test_an_alert_email_splits_at_its_view_job_lines():
    pieces = spotter_text.split_offers(ALERT)
    assert len(pieces) == 3
    assert pieces[0].split("\n")[0] == "Data Analyst"  # the email's opening lines are left out
    assert pieces[1].split("\n")[0] == "Junior Data Analyst (H/F)"
    assert pieces[2].split("\n")[0] == "Analyste données"
    assert all("Unsubscribe" not in p for p in pieces)  # the footer is not an offer


def test_a_block_is_cut_into_at_most_the_limit():
    block = "\n---\n".join("Offer number %d: a role with enough words to count as an offer here." % i for i in range(150))
    assert len(spotter_text.split_offers(block)) == spotter_text.MAX_OFFERS


# ---------- fields ----------


def test_english_labels():
    fields = spotter_text.extract(EN_OFFER)
    assert fields == {
        "title": "Field Service Engineer",
        "company": "Nordvik Pumps",
        "city": "Rotterdam",
        "country": "Netherlands",
        "contract": "Permanent contract",
        "start_date": "March 2027",
        "language": "en",
    }


def test_french_labels():
    fields = spotter_text.extract(FR_OFFER)
    assert fields == {
        "title": "Chargée de communication",
        "company": "Maison Elbaz",
        "city": "Bordeaux",
        "country": "France",
        "contract": "CDD",
        "start_date": "septembre 2027",
        "language": "fr",
    }


def test_english_free_text():
    fields = spotter_text.extract(EN_FREE)
    assert fields["title"] == "Logistics Coordinator"
    assert fields["company"] == "Calvane Freight"
    assert fields["city"] == "Antwerp"
    assert fields["contract"] == "full-time"
    assert fields["start_date"] == "January 2027"
    assert fields["language"] == "en"


def test_french_free_text():
    fields = spotter_text.extract(FR_FREE)
    assert fields["title"] == "Responsable des achats"
    assert fields["company"] == "Brivel Matériaux"
    assert fields["city"] == "Nantes"
    assert fields["contract"] == "CDI"
    assert fields["start_date"] == "février 2027"
    assert fields["language"] == "fr"


def test_alert_blocks_give_title_company_and_place():
    pieces = spotter_text.split_offers(ALERT)
    first, second, third = (spotter_text.extract(p) for p in pieces)
    assert (first["title"], first["company"], first["city"], first["country"]) == ("Data Analyst", "Alder & Finch", "Lyon", "France")
    assert (second["title"], second["company"], second["city"], second["country"]) == (
        "Junior Data Analyst", "Tessaly Labs", "Geneva", "Switzerland")
    assert (third["title"], third["company"], third["city"]) == ("Analyste données", "Brivel Matériaux", "Nantes")


def test_nothing_found_gives_empty_fields():
    fields = spotter_text.extract("we need someone good. apply soon please, thanks for reading this.")
    assert fields["company"] == "" and fields["city"] == "" and fields["contract"] == "" and fields["start_date"] == ""


def test_immediate_start_words():
    assert spotter_text.extract("Accountant\n\nWe need an accountant as soon as possible for our team.")["start_date"] == "as soon as possible"
    assert spotter_text.extract("Comptable\n\nPoste à pourvoir dès que possible dans notre équipe.")["start_date"] == "dès que possible"


def test_fields_are_capped():
    fields = spotter_text.extract("Job title: " + "Very " * 100 + "Long Title\n\nThe rest of the offer text.")
    assert len(fields["title"]) <= spotter_text.MAX_FIELD


# ---------- links ----------


@pytest.mark.parametrize("link", ["https://jobs.example.com/view/1", "http://example.org/a?b=c#d"])
def test_web_links_are_kept(link):
    assert spotter_text.clean_link(link) == link


@pytest.mark.parametrize("link", [
    "javascript:alert(1)", "file:///etc/passwd", "ftp://example.com/x", "https://exa mple.com",
    "https://", "mailto:someone@example.com", "", None, 42, "https://example.com/\x07",
    "https://example.com/" + "a" * 3000,
])
def test_other_links_are_refused(link):
    assert spotter_text.clean_link(link) is None


@pytest.mark.parametrize("link", [
    "https://user:pass@jobs.example.com/1", "https://user@jobs.example.com", "https://jobs.example.com\\@evil.example",
    "https://jobs.example.com/‮exe.pdf", "https://jobs.example.com/a​b", "https://jobs.example.com/\x00",
    "https://jobs.example.com/" + "a" * 2000, "ftp://jobs.example.com", "javascript:alert(1)", "file:///etc/passwd",
])
def test_clean_link_refuses_userinfo_backslashes_format_characters_and_long_links(link):
    assert spotter_text.clean_link(link) is None


def test_clean_link_keeps_plain_web_addresses():
    assert spotter_text.clean_link(" https://jobs.example.com/view/7?ref=a@b ") == "https://jobs.example.com/view/7?ref=a@b"
    assert spotter_text.clean_link("http://jobs.example.com") == "http://jobs.example.com"


def test_find_link_takes_the_first_web_address():
    assert spotter_text.find_link("See (https://jobs.example.com/view/7). Or javascript:x") == "https://jobs.example.com/view/7"
    assert spotter_text.find_link("no address here") is None


# ---------- files ----------


def _email(parts, subject="New jobs for you"):
    from email.message import EmailMessage

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = "alerts@jobs.example.com"
    message["To"] = "camille.durand@example.com"
    first = True
    for kind, body in parts:
        if kind == "plain":
            if first:
                message.set_content(body)
            else:
                message.add_alternative(body)
        elif kind == "html":
            if first:
                message.set_content(body, subtype="html")
            else:
                message.add_alternative(body, subtype="html")
        elif kind == "attachment":
            message.add_attachment(body.encode("utf-8"), maintype="text", subtype="plain", filename="other.txt")
        first = False
    return bytes(message)


def test_eml_plain_text_is_read_and_attachments_ignored(tmp_path):
    raw = _email([("plain", ALERT), ("attachment", "Job title: Secret Attachment Role\nnot read")])
    path = tmp_path / "alert.eml"
    path.write_bytes(raw)
    text = spotter_text.file_text(path)
    assert "Alder & Finch" in text
    assert "Secret Attachment Role" not in text


def test_eml_html_only_becomes_text_without_scripts_or_remote_content(tmp_path):
    html = (
        "<html><head><title>Alert</title><style>p{color:red}</style></head><body>"
        "<script>document.write('evil')</script>"
        "<p>Data Analyst</p><p>Alder &amp; Finch</p><p>Lyon, France</p>"
        '<img src="https://tracker.example.com/pixel.png">'
        '<a href="https://jobs.example.com/view/1">View job</a></body></html>'
    )
    path = tmp_path / "alert.eml"
    path.write_bytes(_email([("html", html)]))
    text = spotter_text.file_text(path)
    assert "Data Analyst" in text and "Alder & Finch" in text
    assert "evil" not in text and "color:red" not in text and "<" not in text


def test_eml_with_both_parts_prefers_the_plain_text(tmp_path):
    path = tmp_path / "alert.eml"
    path.write_bytes(_email([("plain", "Plain version of the offer text, long enough."), ("html", "<p>HTML version</p>")]))
    text = spotter_text.file_text(path)
    assert "Plain version" in text and "HTML version" not in text


def test_eml_without_text_is_refused(tmp_path):
    path = tmp_path / "empty.eml"
    path.write_bytes(_email([("attachment", "only an attachment")]))
    with pytest.raises(JobAdError) as info:
        spotter_text.file_text(path)
    assert info.value.code == "no_text"


def test_garbage_eml_is_plain_text_at_most(tmp_path):
    # No headers: the parser reads it as a plain body. It comes back as text (control
    # characters are stripped when an offer is kept), never as an error other than JobAdError.
    path = tmp_path / "noise.eml"
    path.write_bytes(bytes(range(256)) * 10)
    try:
        text = spotter_text.file_text(path)
    except JobAdError as exc:
        assert exc.code in ("no_text", "unreadable")
    else:
        assert isinstance(text, str) and len(text) <= spotter_text.MAX_PASTE


def _encoded_words_email(size):
    # The reviewer's shape: a filename made of repeated RFC 2047 encoded words. The structured
    # header parser of policy.default is quadratic on it (140 KB took 1.6 s and 771 MB).
    words = b"=?utf-8?q?a?= " * (size // 14)
    return (
        b"From: alerts@jobs.example.com\r\nSubject: Alert\r\nMIME-Version: 1.0\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b'Content-Disposition: inline; filename="' + words + b'"\r\n\r\n'
        b"Export Sales Manager at Nordvik Pumps, Lyon, France.\r\n"
    )


@pytest.mark.parametrize("size", [140 * 1024, 3 * 1024 * 1024])
def test_hostile_encoded_word_headers_are_refused_fast_with_bounded_memory(tmp_path, size):
    import time
    import tracemalloc

    path = tmp_path / "hostile.eml"
    path.write_bytes(_encoded_words_email(size))
    tracemalloc.start()
    start = time.perf_counter()
    try:
        with pytest.raises(JobAdError) as info:
            spotter_text.file_text(path)
        took = time.perf_counter() - start
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert info.value.code == "unreadable"
    assert took < 1.0, took
    assert peak < 80 * 1024 * 1024, peak  # a few copies of the 3 MB file at most


def test_small_hostile_header_is_never_parsed_structurally(tmp_path):
    # Under the 64 KB cap: read, and fast, because the header is only looked at as a string.
    import time

    raw = _encoded_words_email(40 * 1024)
    start = time.perf_counter()
    try:
        spotter_text.email_text(raw)
    except JobAdError:
        pass
    assert time.perf_counter() - start < 0.5


def test_eml_with_too_many_or_too_deep_parts_is_refused():
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText

    wide = MIMEMultipart()
    for i in range(spotter_text.MAX_EMAIL_PARTS + 5):
        wide.attach(MIMEText("part %d" % i))
    with pytest.raises(JobAdError):
        spotter_text.email_text(wide.as_bytes())
    deep = inner = MIMEMultipart()
    for _ in range(spotter_text.MAX_EMAIL_DEPTH + 3):
        child = MIMEMultipart()
        inner.attach(child)
        inner = child
    inner.attach(MIMEText("Export Sales Manager at Nordvik Pumps"))
    with pytest.raises(JobAdError):
        spotter_text.email_text(deep.as_bytes())


def test_eml_charsets_are_decoded_by_hand_with_a_safe_fallback():
    body = "Chargée de communication à Bordeaux, Maison Elbaz recrute."
    for charset, fallback in (("latin-1", False), ("utf-8", False), ("base64_codec", True), ("no-such-charset", True)):
        encoded = body.encode("latin-1" if not fallback and charset == "latin-1" else "utf-8")
        raw = (
            b"Subject: x\r\nContent-Type: text/plain; charset=" + charset.encode() + b"\r\n"
            b"Content-Transfer-Encoding: 8bit\r\n\r\n" + encoded
        )
        assert "Maison Elbaz" in spotter_text.email_text(raw)
        assert "Chargée" in spotter_text.email_text(raw), charset


@pytest.mark.parametrize("charset", ["punycode", "utf-7", "idna", "hz", "x-unknown"])
def test_eml_slow_or_exotic_charsets_are_read_as_utf8_quickly(charset):
    import time

    body = ("Sales Manager at Nordvik Pumps. " + "a" * 1_460_000).encode("ascii")
    for kind in ("plain", "html"):
        raw = (
            b"Subject: x\r\nContent-Type: text/" + kind.encode() + b"; charset=" + charset.encode() + b"\r\n"
            b"Content-Transfer-Encoding: 8bit\r\n\r\n" + body
        )
        started = time.perf_counter()
        text = spotter_text.email_text(raw)
        assert time.perf_counter() - started < 1.5, charset
        assert "Nordvik Pumps" in text


def test_eml_usual_charsets_are_still_decoded():
    body = "Chargée de communication à Bordeaux"
    for charset in ("iso-8859-15", "windows-1252", "macintosh", "utf-16"):
        raw = (
            b"Subject: x\r\nContent-Type: text/plain; charset=" + charset.encode() + b"\r\n"
            b"Content-Transfer-Encoding: base64\r\n\r\n" + __import__("base64").b64encode(body.encode(charset))
        )
        assert "Chargée de communication" in spotter_text.email_text(raw), charset
    jp = "営業マネージャー"
    raw = (b"Subject: x\r\nContent-Type: text/plain; charset=shift_jis\r\nContent-Transfer-Encoding: base64\r\n\r\n"
           + __import__("base64").b64encode(jp.encode("shift_jis")))
    assert jp in spotter_text.email_text(raw)


def test_txt_md_pdf_docx(tmp_path):
    (tmp_path / "a.txt").write_text(EN_OFFER, encoding="utf-8")
    (tmp_path / "b.md").write_text("# " + FR_FREE, encoding="utf-8")
    pdf = _pdf_with_text(tmp_path / "c.pdf", "Warehouse Manager at Calvane Freight")
    import docx

    document = docx.Document()
    for line in EN_FREE.split("\n"):
        document.add_paragraph(line)
    document.save(str(tmp_path / "d.docx"))
    assert "Nordvik Pumps" in spotter_text.file_text(tmp_path / "a.txt")
    assert "Brivel" in spotter_text.file_text(tmp_path / "b.md")
    assert "Warehouse Manager" in spotter_text.file_text(pdf)
    assert "Calvane Freight" in spotter_text.file_text(tmp_path / "d.docx")


@pytest.mark.parametrize("name, data, code", [
    ("offer.exe", b"MZ\x90\x00", "bad_type"),
    ("offer.html", b"<p>x</p>", "bad_type"),
    ("empty.txt", b"", "no_text"),
    ("empty.eml", b"", "no_text"),
    ("broken.pdf", b"%PDF-1.4\nnot a pdf", "unreadable"),
    ("broken.docx", b"PK\x03\x04 not really a zip", "unreadable"),
])
def test_hostile_files(tmp_path, name, data, code):
    path = tmp_path / name
    path.write_bytes(data)
    with pytest.raises(JobAdError) as info:
        spotter_text.file_text(path)
    assert info.value.code == code


def test_files_over_the_limit_are_refused(tmp_path):
    for name in ("big.eml", "big.txt"):
        path = tmp_path / name
        with open(path, "wb") as fh:
            fh.seek(spotter_text.MAX_FILE_BYTES + 1)
            fh.write(b"x")
        with pytest.raises(JobAdError) as info:
            spotter_text.file_text(path)
        assert info.value.code == "too_big"


def test_html_text_survives_broken_markup():
    assert spotter_text.html_text("<p>Hello<b>world</p><<<>>") .startswith("Hello")
