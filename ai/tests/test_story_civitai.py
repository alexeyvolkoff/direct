import core_service


def test_markdown_to_civitai_html_formats_story_chapters():
    md = (
        "> When boundaries dissolve into light and touch.\n\n"
        "### Chapter I: The Awakening\n\n"
        "The **morning** began as a *soft whisper* through linen curtains.\n\n"
        "Second paragraph with [Direct](https://imagine.direct).\n\n"
        "- Beat one\n"
        "- Beat two"
    )
    html = core_service._markdown_to_civitai_html(md)
    assert "<blockquote><p>When boundaries dissolve into light and touch.</p></blockquote>" in html
    assert "<h3>Chapter I: The Awakening</h3>" in html
    assert "<p>The <strong>morning</strong> began as a <em>soft whisper</em> through linen curtains.</p>" in html
    assert '<a href="https://imagine.direct" target="_blank" rel="noopener noreferrer">Direct</a>' in html
    assert "<ul><li>Beat one</li><li>Beat two</li></ul>" in html

    # Existing HTML is passed through untouched
    already_html = "<blockquote><p>Hi</p></blockquote><h3>One</h3>"
    assert core_service._markdown_to_civitai_html(already_html) == already_html


def test_sanitize_story_markdown_links_resolves_tokens_and_repairs_hallucinated_timestamps():
    files = [
        "KREA_00466_20261212_161902.png",
        "KREA_00487_20261212_172138.png",
        "KREA_00510_20261212_211348.png",
        "KREA_00518_20261213_104812.png",
        "KREA_00591_20261214_150827.png",
        "KREA_00597_20261214_153404.png",
    ]
    md = (
        "# Echoes\n\n"
        "![Opening](./FRAME_1)\n\n"
        "![June](./KREA_00487_20261214_150827.png)\n\n"
        "![Scene](./KREA_00510_20261213_104812.png)\n\n"
        "![Bogus](./DOES_NOT_EXIST_999.png)\n\n"
        "![Finale](./FRAME_6)\n"
    )
    fixed = core_service._sanitize_story_markdown_links(md, files)
    assert "![Opening](./KREA_00466_20261212_161902.png)" in fixed
    assert "![June](./KREA_00487_20261212_172138.png)" in fixed
    assert "![Scene](./KREA_00510_20261212_211348.png)" in fixed
    assert "![Finale](./KREA_00597_20261214_153404.png)" in fixed
    assert "DOES_NOT_EXIST_999.png" not in fixed
