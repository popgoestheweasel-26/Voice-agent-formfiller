from app.notes import sanitize_notes


def test_strips_scripts_and_attributes():
    out = sanitize_notes('<p onclick="x()">Hi <strong class="a">there</strong></p><script>alert(1)</script>')
    assert out == "<p>Hi <strong>there</strong></p>"


def test_unknown_tags_are_unwrapped():
    assert sanitize_notes("<div><p>Text</p></div>") == "<p>Text</p>"


def test_plain_text_becomes_paragraphs_and_lists():
    out = sanitize_notes("Discussed Q4.\n\n- Send model by Friday\n- Book follow-up")
    assert out == "<p>Discussed Q4.</p><ul><li>Send model by Friday</li><li>Book follow-up</li></ul>"


def test_text_is_escaped():
    assert sanitize_notes("A < B & C") == "<p>A &lt; B &amp; C</p>"
