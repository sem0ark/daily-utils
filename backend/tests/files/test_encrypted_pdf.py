import pymupdf
import pytest
from backend.files.encrypted_pdf import decrypt_pdf, encrypt_pdf


def test_round_trip() -> None:
    source_document = pymupdf.open()
    source_document.new_page().insert_text((72, 72), "test")
    source = source_document.tobytes()
    source_document.close()
    encrypted = encrypt_pdf(source, "secret")
    assert encrypted != source
    decrypted = pymupdf.open(stream=decrypt_pdf(encrypted, "secret"), filetype="pdf")
    assert decrypted.page_count == 1
    assert "test" in decrypted[0].get_text()
    decrypted.close()


def test_wrong_password_fails() -> None:
    source_document = pymupdf.open()
    source_document.new_page()
    source = source_document.tobytes()
    source_document.close()
    with pytest.raises(ValueError, match="Invalid encrypted PDF"):
        decrypt_pdf(encrypt_pdf(source, "secret"), "wrong")
