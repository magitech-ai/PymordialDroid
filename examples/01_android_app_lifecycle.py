"""Implement the PymordialController contract against a fake device and
drive an AndroidApp through its lifecycle — no hardware required.

    python examples/01_android_app_lifecycle.py
"""

from pymordial import PymordialImage, PymordialScreen

from pymordialdroid import AndroidApp, AndroidController


class FakeAndroidController(AndroidController):
    """An AndroidController whose fake device has every element visible."""

    def __init__(self) -> None:
        # Bypass real device wiring; we only exercise the contract surface.
        self._apps: dict[str, AndroidApp] = {}

    def add_app(self, app: AndroidApp) -> None:
        # Mirror AndroidController.add_app: register AND attach the controller,
        # which is what makes app.open()/close() work without arguments.
        self._apps[app.app_name.lower().replace("-", "_")] = app
        app.pymordial_controller = self

    def capture_screen(self) -> bytes | None:
        return b"fake-screenshot"

    def click_coord(self, coords: tuple[int, int], times: int = 1) -> bool:
        print(f"    tap {coords} x{times}")
        return True

    def click_element(
        self, element, times=1, screenshot_img_bytes=None, max_tries=1
    ) -> bool:
        coords = self.find_element(element)
        return coords is not None and self.click_coord(coords, times)

    def click_elements(self, elements, screenshot_img_bytes=None, max_tries=1) -> bool:
        return all(self.click_element(e, max_tries=max_tries) for e in elements)

    def find_element(
        self, element, pymordial_screenshot=None, max_tries=1
    ) -> tuple[int, int] | None:
        if element.position is not None:
            return (int(element.position[0]), int(element.position[1]))
        return (0, 0)

    def is_element_visible(
        self, element, pymordial_screenshot=None, max_tries=None
    ) -> bool:
        return True

    def open_app(
        self, app_name: str, package_name: str, timeout: int, wait_time: int
    ) -> bool:
        print(f"    launch {package_name!r} (timeout={timeout}s, wait={wait_time}s)")
        return True

    def close_app(self, package_name: str, timeout: int, wait_time: int) -> bool:
        print(f"    force-stop {package_name!r}")
        return True

    def read_text(self, image_path, case_sensitive=False, strategy=None) -> list[str]:
        return ["SETTINGS", "DISPLAY", "ABOUT PHONE"]

    def check_text(
        self, text_to_find: str, image_path, case_sensitive=False, strategy=None
    ) -> bool:
        return text_to_find.lower() in " ".join(self.read_text(image_path)).lower()

    def _resolve_plugin(self, name, default_factory, configure_found_plugin=None):
        return default_factory()


def main() -> None:
    # 1. Model the app: a screen, an element, and the ready marker.
    display_screen = PymordialScreen(name="display")
    display_screen.add_element(
        PymordialImage(
            label="about_phone", filepath="assets/about_phone.png", confidence=0.85
        )
    )

    settings = AndroidApp(
        app_name="Settings",
        package_name="com.android.settings",
        ready_element=PymordialImage(
            label="settings_header", filepath="assets/header.png", confidence=0.9
        ),
    )
    settings.add_screen(display_screen)

    # 2. Register and drive the lifecycle. AndroidController.add_app()
    #    attaches itself to the app, so open()/close() need no argument.
    controller = FakeAndroidController()
    controller.add_app(settings)

    if settings.open(timeout=60, wait_time=2):
        print("state after open:", settings.app_state.current_state)  # READY
    else:
        # Still LOADING — retry the wait without relaunching.
        settings.wait_until_ready(timeout=30)
        print("state after waiting:", settings.app_state.current_state)

    # 3. Interact via screens/elements and OCR helpers.
    about = settings.get_screen("display").get_element("about_phone")
    controller.click_element(about)
    print("phrase present:", controller.check_text("about phone", b""))

    # 4. Tear down.
    settings.close(timeout=30, wait_time=2)
    print("state after close:", settings.app_state.current_state)  # CLOSED


if __name__ == "__main__":
    main()
