
"""Check the production build in Chromium against the local Flask service."""

import argparse
from pathlib import Path
import sys
from threading import Thread

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flood.api import app


PAGES = [
    ("Overview", "Mumbai Flood Overview", "map", "#map[data-grid-count='2080']"),
    ("Forecast", "One-hour forecast", "forecast", "#result-rows a:first-child"),
    ("Historical Events", "Historical events", "history", "#history-timeline button"),
    ("Model Analysis", "Model analysis", "analysis", ".pr-chart svg"),
    ("Data Explorer", "Data explorer", "layers", "#dataset-list article"),
    ("Project Information", "Project information", "project", "#project-stats .stat"),
]


def run_prediction(page, signature):
    run = page.get_by_role("button", name="Run prediction", exact=True)
    with page.expect_response(lambda response: "/api/predictions?" in response.url and signature in response.url,
                              timeout=30000) as response:
        run.click()
    assert response.value.ok, response.value.text()
    return response.value.json()


def find_grid(page, cell):
    page.get_by_label("Study cell ID").fill(cell)
    page.get_by_role("button", name="Find", exact=True).click()
    expect(page.locator(".cell-heading")).to_contain_text(cell)


def navigate(page, label):
    if page.evaluate("matchMedia('(max-width: 850px)').matches"):
        page.wait_for_function("document.querySelector('#sidebar').inert || document.querySelector('#app.nav-open')")
        toggle = page.locator("#toggle-sidebar")
        if toggle.get_attribute("aria-expanded") == "false":
            toggle.click()
    page.get_by_role("navigation").get_by_role("link", name=label, exact=True).click()


def check(page, url):
    page.route("https://**/*", lambda route: route.abort())
    errors = []
    page.on("pageerror", lambda error: errors.append(error.stack or str(error)))
    with page.expect_response(lambda response: "/api/predictions?mode=historical" in response.url, timeout=30000) as received:
        page.goto(url)
    initial = received.value.json()
    assert received.value.ok and initial["summary"]["available_cells"] == 1798
    assert initial["selected_model"] == "random_forest_C"
    assert initial["summary"]["unavailable_cells"] == 282
    expect(page.locator("#map")).to_have_attribute("data-grid-count", "2080", timeout=20000)
    expect(page.locator("#forecast-status")).to_contain_text("Historical Replay")
    expect(page.locator(".top-status")).to_contain_text("Backend connected")
    expect(page.locator("#sidebar-status")).to_contain_text("9 / 9 fitted models ready")
    expect(page.locator(".leaflet-control-attribution")).to_contain_text("Source: EC JRC/Google")
    expect(page.get_by_role("navigation").get_by_role("link")).to_have_count(6)
    page.evaluate("location.hash = '__proto__'")
    expect(page.get_by_role("heading", name="Mumbai Flood Overview")).to_be_visible()

    cell = next(row["grid_id"] for row in initial["predictions"][800:] if row["prediction_status"] == "available")
    unavailable_cell = next(row["grid_id"] for row in initial["predictions"] if row["prediction_status"] != "available")
    find_grid(page, unavailable_cell)
    expect(page.locator(".cell-identity")).to_contain_text("Unavailable")
    expect(page.locator(".cell-explanation")).to_contain_text("geographic inputs")
    page.get_by_role("button", name="Clear selected grid").click()
    expect(page.locator("#cell-detail")).to_contain_text("Highest model probabilities")
    find_grid(page, cell)
    page.locator('summary').get_by_text("Terrain", exact=True).click()
    expect(page.locator("#cell-detail").get_by_text("Mean elevation", exact=True)).to_be_visible()
    page.locator('summary').get_by_text("Model information", exact=True).click()
    expect(page.locator("#cell-detail").get_by_text("Classification threshold")).to_be_visible()
    view = page.locator("#map")
    bounds = view.bounding_box()
    center = {"x": bounds["width"] / 2, "y": bounds["height"] / 2}
    view.hover(position=center)
    expect(page.locator(".leaflet-tooltip").first).to_contain_text(cell)
    expect(page.locator(".leaflet-tooltip").first).to_contain_text("Valid")
    page.get_by_label("Study cell ID").fill("invalid")
    view.click(position=center)
    expect(page.get_by_label("Study cell ID")).to_have_value(cell)
    page.get_by_role("button", name="Zoom in", exact=True).click()
    pane = page.locator("#map .leaflet-map-pane")
    before_drag = pane.evaluate("(pane) => pane.style.transform")
    box = view.bounding_box()
    x, y = box["x"] + center["x"], box["y"] + center["y"]
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 50, y + 35, steps=6)
    page.mouse.up()
    assert pane.evaluate("(pane) => pane.style.transform") != before_drag
    page.get_by_role("button", name="Zoom out", exact=True).click()
    page.get_by_role("button", name="Fit study area").click()
    page.get_by_role("button", name="Expand map workspace").click()
    expect(page.get_by_role("button", name="Exit expanded map")).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_label("Algorithm")).to_be_visible()
    expect(page.locator(".cell-heading")).to_contain_text(cell)
    page.keyboard.press("Escape")
    expect(page.get_by_role("button", name="Expand map workspace")).to_have_attribute("aria-pressed", "false")
    page.get_by_role("button", name="Collapse navigation").click()
    expect(page.locator("#app")).to_have_class("nav-collapsed")
    page.get_by_role("button", name="Expand navigation").click()

    page.locator("#layer-disclosure summary").click()
    for layer, legend in (("rainfall", "Previous completed hour"), ("elevation", "Mean elevation"),
                          ("slope", "Mean slope"), ("relief", "Terrain relief"), ("land", "Built-up fraction"),
                          ("drainage", "Mapped drain density"), ("grid", "Nominal 500 m grid"),
                          ("incidents", "Dated waterlogging report"), ("satellite", "OPERA detection frequency")):
        page.get_by_label("Grid shading").select_option(layer)
        expect(page.locator("#legend")).to_contain_text(legend)
    with page.expect_response(lambda response: "/api/history/satellite/opera?" in response.url) as received:
        page.get_by_label("Satellite overpass").select_option("opera:S1A-61181")
    assert received.value.ok and received.value.json()["values"]
    expect(page.locator("#map-message")).to_contain_text("NASA OPERA")
    for name, endpoint in (("Mumbai ward boundaries", "wards"), ("Storm-water drains", "drains"), ("Manhole locations", "manholes")):
        with page.expect_response(lambda response: response.url.endswith(f"/api/layers/{endpoint}"), timeout=30000) as received:
            page.get_by_role("checkbox", name=name).check()
        assert received.value.ok
        expect(page.locator("#legend")).to_contain_text(name, timeout=20000)
        page.get_by_role("checkbox", name=name).uncheck()
    page.get_by_role("checkbox", name="Street basemap").uncheck()
    page.get_by_label("Grid shading").select_option("probability")
    page.get_by_label("Risk filter").select_option("very_high")
    expect(page.locator("#map-message")).to_contain_text("risk filter are dimmed")
    page.get_by_label("Ward", exact=True).select_option("A")
    expect(page.locator("#map-message")).to_contain_text("outside ward A")
    page.get_by_role("slider", name="Grid opacity").press("ArrowRight")
    expect(page.locator("#opacity-value")).to_have_text("65%")
    page.keyboard.press("Escape")
    expect(page.get_by_label("Grid shading")).not_to_be_visible()


    navigate(page, "Forecast")
    expect(page.get_by_role("heading", name="One-hour forecast")).to_be_visible()
    expect(page.get_by_role("heading", name="Probability distribution")).to_be_visible()
    requested = []
    page.on("request", lambda request: requested.append(request.url) if "/api/predictions?" in request.url else None)
    page.get_by_label("Rainfall mode").select_option("scenario")
    for label, depth in (("Oldest hour (mm)", "2"), ("Middle hour (mm)", "8"), ("Latest hour (mm)", "31")):
        page.get_by_label(label).fill(depth)
    expect(page.locator("#forecast-status")).to_contain_text("Previous result")
    assert not requested, requested
    first = run_prediction(page, "2%2C8%2C31")
    assert first["summary"]["available_cells"] == 1798
    expect(page.get_by_role("heading", name="Scenario rainfall")).to_be_visible()
    page.get_by_label("Algorithm").select_option("logistic_regression")
    page.get_by_label("Model inputs").select_option("A")
    assert len(requested) == 1, requested
    result = run_prediction(page, "model=logistic_regression_A")
    assert result["values"][cell] != first["values"][cell]
    expect(page.locator("#forecast-status")).to_contain_text("Logistic Regression A")
    page.get_by_label("Risk filter").select_option("unavailable")
    expect(page.locator("#result-rows tr").first).to_contain_text("Unavailable")
    page.get_by_label("Risk filter").select_option("")
    page.get_by_label("Prediction status").select_option("flood")
    expect(page.locator("#result-rows tr").first).to_contain_text("Flood")
    page.get_by_label("Prediction status").select_option("")
    expected = next(row for row in result["predictions"] if row["grid_id"] == cell)
    page.get_by_label("Ward", exact=True).select_option(expected["ward"])
    page.get_by_label("Search grid ID").fill(cell)
    expect(page.locator("#result-rows tr")).to_have_count(1)
    page.get_by_label("Sort results").select_option("ascending")
    expect(page.locator("#result-rows")).to_contain_text(f"{expected['flood_probability'] * 100:.1f}".rstrip("0").rstrip(".") + "%")
    page.locator("#result-rows").get_by_role("link", name=cell).click()
    expect(page.locator(".cell-heading")).to_contain_text(cell)
    expect(page.locator(".cell-identity")).to_contain_text("Logistic Regression A")
    expect(page.get_by_label("Rainfall mode")).to_have_value("scenario")
    page.get_by_label("Rainfall mode").select_option("current")
    expect(page.locator("#forecast-status")).to_contain_text("Current prediction unavailable")
    expect(page.get_by_role("heading", name="Current rainfall availability")).to_be_visible()
    expect(page.locator(".cell-identity")).to_contain_text("Unavailable")

    navigate(page, "Historical Events")
    page.get_by_label("Search reports or dates").fill("Andheri")
    expect(page.locator("#history-content")).to_contain_text("Andheri Subway")
    page.get_by_label("Search reports or dates").clear()
    page.get_by_role("combobox", name="Event", exact=True).select_option("2025-08-18-19")
    page.get_by_label("Historical date").select_option("2025-08-19")
    expect(page.locator("#history-content")).to_contain_text("Andheri Subway")
    expect(page.locator("#map")).to_have_attribute("data-grid-count", "2080")
    page.get_by_label("Rainfall archive").select_option("NASA_GPM_3IMERGHH_V07_FINAL")
    expect(page.locator("#event-rainfall")).to_contain_text("NASA IMERG")
    with page.expect_response(lambda response: "mode=historical" in response.url and "model=logistic_regression_A" in response.url) as received:
        page.get_by_role("button", name="Run historical replay").click()
    assert received.value.ok
    expect(page.locator("#forecast-status")).to_contain_text("Historical Replay")
    page.get_by_label("Rainfall archive").select_option("UCI_CHRS_PERSIANN_CCS_HOURLY")
    dates = page.get_by_label("Historical date")
    date_value = dates.locator("option").last.get_attribute("value")
    dates.select_option(date_value)
    issues = page.get_by_label("Issue time (IST)")
    issue = issues.locator("option").last.get_attribute("value")
    issues.select_option(issue)
    replay = run_prediction(page, "source=UCI_CHRS_PERSIANN_CCS_HOURLY")
    assert replay["issue_time"] == issue
    expect(page.locator("#forecast-status")).to_contain_text("Historical Replay")
    navigate(page, "Overview")
    find_grid(page, cell)
    view_position = page.locator("#map-coordinates").inner_text()
    geometry_canvas = page.locator("#map .leaflet-overlay-pane canvas").element_handle()
    page.get_by_label("Algorithm").select_option("random_forest")
    page.get_by_label("Model inputs").select_option("C")
    assert run_prediction(page, "model=random_forest_C")["selected_model"] == "random_forest_C"
    expect(page.locator(".cell-heading")).to_contain_text(cell)
    expect(page.locator(".cell-identity")).to_contain_text("Random Forest C")
    expect(page.locator("#map-coordinates")).to_have_text(view_position)
    assert geometry_canvas.evaluate("canvas => canvas.isConnected")
    page.get_by_label("Rainfall mode").select_option("scenario")
    page.get_by_label("Latest hour (mm)").fill("100")
    scenario = run_prediction(page, "2%2C8%2C100")
    assert scenario["summary"]["available_cells"] == 1798
    expect(page.locator("#forecast-status")).to_contain_text("Outside the recorded training dataset range")
    expect(page.locator(".cell-identity")).to_contain_text("Random Forest C")

    navigate(page, "Model Analysis")
    expect(page.locator(".metric-table tbody tr")).to_have_count(9)
    page.get_by_label("Inspect fitted model").select_option("xgboost_B")
    expect(page.locator("#model-detail")).to_contain_text("Confusion matrix")
    expect(page.locator("#model-detail")).to_contain_text("normalized gain")
    expect(page.locator(".pr-chart svg")).to_be_visible()
    page.locator(".pr-chart svg").hover(position={"x": 200, "y": 90})
    expect(page.locator(".plot-value")).to_contain_text("Precision")
    navigate(page, "Data Explorer")
    expect(page.locator("#map")).to_have_attribute("data-grid-count", "2080")
    page.get_by_label("Grid shading").select_option("relief")
    expect(page.locator("#legend")).to_contain_text("Terrain relief")
    page.get_by_label("Find a dataset").fill("IMERG")
    expect(page.locator("#dataset-list")).to_contain_text("NASA GPM IMERG Final V07")
    navigate(page, "Project Information")
    expect(page.get_by_role("heading", name="Simulation-trained ML research prototype")).to_be_visible()
    expect(page.locator(".workflow li")).to_have_count(8)
    assert page.request.get(url + "documentation/phase4").ok

    for width, height in ((1920, 1080), (1440, 900), (1366, 768), (820, 1180)):
        page.set_viewport_size({"width": width, "height": height})
        navigate(page, "Overview")
        expect(page.locator("#map")).to_have_attribute("data-grid-count", "2080")
        page.get_by_role("button", name="Fit study area").click()
        if width < 900:
            page.locator("#legend").scroll_into_view_if_needed()
        legend = page.locator("#legend").bounding_box()
        assert legend["y"] + legend["height"] <= height, (width, height, legend)
        page.wait_for_function("document.documentElement.scrollWidth === innerWidth")
    page.set_viewport_size({"width": 390, "height": 844})
    for name, title, _, selector in PAGES:
        navigate(page, name)
        # Accessible page headings and width checks cover table overflow as well as maps.
        expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
        expect(page.locator(selector).first).to_be_attached()
        page.wait_for_function("document.documentElement.scrollWidth === innerWidth")
        if name == "Overview":
            expect(page.get_by_label("Rainfall mode")).not_to_be_visible()
            page.locator("#map-input-disclosure summary").click()
            expect(page.get_by_label("Rainfall mode")).to_be_visible()
    assert not errors, errors


def check_touch(browser, url):
    page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    page.route("https://**/*", lambda route: route.abort())
    page.goto(url)
    expect(page.locator("#forecast-status")).to_contain_text("Historical Replay", timeout=30000)
    page.locator("#layer-disclosure summary").tap()
    page.get_by_label("Grid shading").select_option("elevation")
    expect(page.locator("#legend")).to_contain_text("Mean elevation")
    page.locator("#layer-disclosure summary").evaluate("node => node.scrollIntoView({block: 'center'})")
    page.locator("#layer-disclosure summary").tap()
    page.get_by_role("button", name="Fit study area").tap()
    page.get_by_role("button", name="Expand navigation").tap()
    page.get_by_role("navigation").get_by_role("link", name="Forecast", exact=True).tap()
    expect(page.get_by_role("heading", name="One-hour forecast")).to_be_visible()
    row = page.locator("#result-rows a").first
    cell = row.text_content()
    row.tap()
    expect(page.locator(".cell-heading")).to_contain_text(cell)
    page.close()


def capture(browser, url, directory):
    directory.mkdir(exist_ok=True, parents=True)
    for kind, viewport in (("desktop", {"width": 1440, "height": 900}), ("mobile", {"width": 390, "height": 844})):
        page = browser.new_page(viewport=viewport, is_mobile=kind == "mobile", has_touch=kind == "mobile")
        page.route("https://**/*", lambda route: route.abort())
        page.goto(url)
        expect(page.locator("#forecast-status")).to_contain_text("Historical Replay", timeout=30000)
        for title, _, slug, ready in PAGES:
            if slug != "map":
                navigate(page, title)
            expect(page.locator(ready).first).to_be_attached(timeout=20000)
            if slug in {"map", "history", "layers"}:
                expect(page.locator(".leaflet-control-attribution")).to_contain_text("Source: EC JRC/Google")
            page.evaluate("window.scrollTo(0, 0)")
            page.screenshot(path=directory / f"{kind}-{slug}.png", animations="disabled",
                            full_page=kind == "desktop" and slug != "map")
        page.close()
    for width, height in ((1920, 1080), (1366, 768)):
        page = browser.new_page(viewport={"width": width, "height": height})
        page.route("https://**/*", lambda route: route.abort())
        page.goto(url)
        expect(page.locator("#forecast-status")).to_contain_text("Historical Replay", timeout=30000)
        expect(page.locator("#map")).to_have_attribute("data-grid-count", "2080")
        page.screenshot(path=directory / f"desktop-map-{width}x{height}.png", animations="disabled")
        page.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser-executable", help="Use an installed Chromium-family browser instead of Playwright Chromium")
    parser.add_argument("--screenshots", type=Path, help="Save desktop and mobile final application captures")
    args = parser.parse_args()
    server = make_server("127.0.0.1", 0, app, threaded=True)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=args.browser_executable, headless=True,
                                                 args=["--disable-background-networking"])
            base = f"http://127.0.0.1:{server.server_port}/"
            check(browser.new_page(viewport={"width": 1440, "height": 900}), base)
            check_touch(browser, base)
            if args.screenshots:
                capture(browser, base, args.screenshots)
            browser.close()
    finally:
        server.shutdown()
    print("Passed desktop and mobile browser checks across all six application pages.")

