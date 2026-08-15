from freeland_davinci.resolve import ResolveAdapter


class AppService:
    def __init__(self, adapter: ResolveAdapter):
        self.adapter = adapter

    def version(self) -> dict:
        return self.adapter.product()

    def page(self) -> dict:
        return {"page": self.adapter.current_page()}

    def open_page(self, page: str) -> dict:
        success = self.adapter.open_page(page)
        return {"page": page.lower(), "opened": success}
