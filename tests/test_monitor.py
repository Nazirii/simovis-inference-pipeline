from app.api.pipeline import MONITOR_PAGE, monitor_page


def test_monitor_page_is_served():
    assert MONITOR_PAGE.is_file()
    resp = monitor_page()
    assert resp.media_type == "text/html"
    html = MONITOR_PAGE.read_text(encoding="utf-8")
    for url in ("/pipeline/status", "/violations", "/cameras", "preview.jpg", "/auth/login"):
        assert url in html
